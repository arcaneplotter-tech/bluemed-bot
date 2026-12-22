# -*- coding: utf-8 -*-
"""عميل تليجرام (http.client، اتصال دائم لكل خيط) + طابور الإرسال."""
import http.client
import itertools
import json
import logging
import queue
import secrets
import threading
import time
from urllib.parse import urlparse

import config

log = logging.getLogger("tg")


class TGError(Exception):
    def __init__(self, code, desc="", retry_after=None):
        Exception.__init__(self, "%s %s" % (code, desc))
        self.code = code
        self.desc = desc or ""
        self.retry_after = retry_after


def _multipart(params, files):
    b = "----bm" + secrets.token_hex(12)
    parts = []
    for k, v in params.items():
        if v is None:
            continue
        if not isinstance(v, (str, int, float)):
            v = json.dumps(v, ensure_ascii=False)
        parts.append(('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n'
                      % (b, k, v)).encode("utf-8"))
    for k, (fn, data, ctype) in files.items():
        fn = fn.replace('"', "")
        parts.append(('--%s\r\nContent-Disposition: form-data; name="%s"; filename="%s"\r\n'
                      'Content-Type: %s\r\n\r\n' % (b, k, fn, ctype)).encode("utf-8"))
        parts.append(data)
        parts.append(b"\r\n")
    parts.append(("--%s--\r\n" % b).encode())
    return b"".join(parts), "multipart/form-data; boundary=" + b


class Client:
    def __init__(self, token, base="https://api.telegram.org"):
        u = urlparse(base)
        self.tls = u.scheme == "https"
        self.host = u.hostname
        self.port = u.port or (443 if self.tls else 80)
        self.prefix = u.path.rstrip("/")
        self.token = token
        self._tl = threading.local()

    def _conn(self, timeout):
        d = getattr(self._tl, "d", None)
        if d is None:
            d = self._tl.d = {}
        c = d.get(timeout)
        if c is None:
            cls = http.client.HTTPSConnection if self.tls else http.client.HTTPConnection
            c = d[timeout] = cls(self.host, self.port, timeout=timeout)
        return c

    def _drop(self, timeout):
        d = getattr(self._tl, "d", {})
        c = d.pop(timeout, None)
        if c:
            try:
                c.close()
            except Exception:
                pass

    def _http(self, verb, path, body, headers, timeout):
        c = self._conn(timeout)
        c.request(verb, path, body=body, headers=headers)
        r = c.getresponse()
        return r.status, r.read()

    def call(self, method, params=None, files=None, timeout=30, retries=3):
        params = params or {}
        if files:
            body, ctype = _multipart(params, files)
        else:
            body = json.dumps(params, ensure_ascii=False).encode("utf-8")
            ctype = "application/json"
        headers = {"Content-Type": ctype, "Content-Length": str(len(body))}
        path = "%s/bot%s/%s" % (self.prefix, self.token, method)
        attempt = 0
        rl = 0
        while True:
            try:
                status, data = self._http("POST", path, body, headers, timeout)
                js = json.loads(data.decode("utf-8", "replace"))
            except (OSError, http.client.HTTPException, ValueError) as e:
                self._drop(timeout)
                attempt += 1
                if attempt > retries:
                    raise TGError(0, "network:%s" % type(e).__name__)
                if attempt > 1:
                    time.sleep(min(0.5 * 2 ** attempt, 5))
                continue
            if js.get("ok"):
                return js.get("result")
            code = js.get("error_code", status)
            ra = (js.get("parameters") or {}).get("retry_after")
            if code == 429 and rl < 5:
                rl += 1
                time.sleep(min(ra or 1, 60) + 0.2)
                continue
            if code >= 500 and attempt < retries:
                attempt += 1
                time.sleep(min(attempt, 3))
                continue
            raise TGError(code, js.get("description", ""), ra)

    def download(self, file_path, limit=config.MAX_FILE_BYTES):
        path = "%s/file/bot%s/%s" % (self.prefix, self.token, file_path)
        for attempt in range(3):
            try:
                c = self._conn(60)
                c.request("GET", path)
                r = c.getresponse()
                data = r.read(limit + 1)
                if r.status != 200:
                    raise TGError(r.status, "download failed")
                if len(data) > limit:
                    raise TGError(413, "too large")
                return data
            except (OSError, http.client.HTTPException):
                self._drop(60)
                time.sleep(0.5 * (attempt + 1))
        raise TGError(0, "network:download")

    def get_file_bytes(self, file_id, limit=config.MAX_FILE_BYTES):
        info = self.call("getFile", {"file_id": file_id})
        return self.download(info["file_path"], limit)


class Job(object):
    __slots__ = ("method", "params", "files", "fallback", "on_ok", "on_err", "fn", "chat_id")

    def __init__(self, method=None, params=None, files=None, fallback=None, on_ok=None,
                 on_err=None, fn=None, chat_id=None):
        self.method = method
        self.params = params
        self.files = files
        self.fallback = fallback
        self.on_ok = on_ok
        self.on_err = on_err
        self.fn = fn
        self.chat_id = chat_id


class SendQueue(object):
    """طابور واحد وعامل واحد. أقل من SEND_RATE رسالة/ثانية. الأولوية 0 للتفاعل و1 للبث."""

    def __init__(self, client, rate=config.SEND_RATE, on_blocked=None):
        self.client = client
        self.interval = 1.0 / rate
        self.on_blocked = on_blocked
        self.q = queue.PriorityQueue()
        self._seq = itertools.count()
        self._next = 0.0
        self.sent = 0
        self.t = threading.Thread(target=self._run, name="sender", daemon=True)

    def start(self):
        self.t.start()

    def restart(self):
        """م1: لو خيط الإرسال مات نعمل واحد جديد على نفس الطابور."""
        self.t = threading.Thread(target=self._run, name="sender", daemon=True)
        self.t.start()

    def put(self, job, prio=0):
        self.q.put((prio, next(self._seq), job))

    def stop(self):
        self.q.put((99, next(self._seq), None))

    def join(self, timeout=10):
        end = time.time() + timeout
        while self.q.unfinished_tasks and time.time() < end:
            time.sleep(0.05)

    def _run(self):
        while True:
            prio, _, job = self.q.get()
            try:
                if job is None:
                    return
                wait = self._next - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                self._next = max(time.monotonic(), self._next) + self.interval
                self._do(job, prio)
            except Exception:
                log.exception("sender crash")
            finally:
                self.q.task_done()

    def _do(self, job, prio):
        try:
            if job.fn:
                res = job.fn(self.client)
            else:
                res = self.client.call(job.method, job.params, job.files)
            self.sent += 1
            if job.on_ok:
                try:
                    job.on_ok(res)
                except Exception:
                    log.exception("on_ok failed")
        except TGError as e:
            if e.code == 400 and "not modified" in e.desc.lower():
                return
            if e.code == 403 and job.chat_id and job.chat_id > 0 and self.on_blocked:
                try:
                    self.on_blocked(job.chat_id)
                except Exception:
                    log.exception("on_blocked failed")
            elif job.fallback is not None:
                self.put(job.fallback, prio)
            log.warning("send failed %s: %s", job.method or "fn", e)
            if job.on_err:
                try:
                    job.on_err(e)
                except Exception:
                    log.exception("on_err failed")
