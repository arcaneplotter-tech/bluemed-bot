# -*- coding: utf-8 -*-
"""2.6.0: سيرفر الويب — خيط جوه عملية البوت بيقدّم صفحة «تقدمي» وAPI قراءة فقط.

- الصفحة: web/index.html (ملف واحد). الـ API: /api/v1/... (شوف do_GET / do_POST).
- أي حاجة تلمس القاعدة بتتنفذ على خيط واحد ثابت (مش على خيوط الطلبات) عشان يفضل
  للويب اتصال SQLite واحد بس، وكل القراءات بتعدي من أقفال db.py العادية.
- لو البورت مشغول أو حصلت أي مشكلة: البوت بيكمّل عادي من غير الويب."""
import json
import logging
import os
import queue
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import config
import db
import learn
import progress
from plugins import registry
import quizzes
import web
import webquiz
from tg import Job
from util import now

log = logging.getLogger("web")
INDEX = Path(__file__).resolve().parent / "web" / "index.html"
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline' https://telegram.org; style-src 'self' 'unsafe-inline'; "
       "connect-src 'self'; img-src 'self' data: blob:; frame-ancestors 'none'; base-uri 'none'")
AUTH_PATHS = ("/api/v1/auth/telegram", "/api/v1/auth/web/exchange", "/api/v1/auth/logout")
RATE_SEC, RATE_N = 60, 60          # 60 طلب كتابة في الدقيقة لكل عنوان
MAX_BODY = 16384
_lock = threading.Lock()
_hits = {}                         # ip → [أوقات المحاولات]


def _rate_ok(ip):
    t = time.time()
    with _lock:
        v = [x for x in _hits.get(ip, ()) if t - x < RATE_SEC]
        if len(v) >= RATE_N:
            _hits[ip] = v
            return False
        v.append(t)
        _hits[ip] = v
        if len(_hits) > 5000:
            for k in [k for k, xs in _hits.items() if t - xs[-1] >= RATE_SEC]:
                del _hits[k]
    return True


def _tg_login(uid, cfg):
    """بعد نجاح توقيع initData: لازم يكون كلّم البوت قبل كده، وبعدها جلسة ويب."""
    if not db.q1("SELECT 1 FROM users WHERE user_id=?", (uid,)):
        raise LookupError("unknown user")
    if not db.user_allowed(cfg, uid):
        raise LookupError("not allowed")
    return web.new_session(uid)


class Server(object):
    def __init__(self, ctx, host, port):
        self.ctx, self.host, self.port = ctx, host, port
        self.httpd = None
        self.q = queue.Queue()
        self.worker = threading.Thread(target=self._db_loop, name="webdb", daemon=True)

    def _db_loop(self):
        """خيط واحد ثابت لكل حاجة تلمس القاعدة (اتصال SQLite واحد للويب)."""
        while True:
            item = self.q.get()
            if item is None:
                return
            fn, done, box = item
            try:
                box[0] = fn()
            except BaseException as e:        # noqa: بيرجع الاستثناء للمنتظر
                box[0] = e
            done.set()

    def call(self, fn, timeout=15.0):
        """ينفذ fn على خيط القاعدة ويستنى نتيجته."""
        box, done = [TimeoutError("db busy")], threading.Event()
        self.q.put((fn, done, box))
        if not done.wait(timeout):
            raise TimeoutError("db busy")
        if isinstance(box[0], BaseException):
            raise box[0]
        return box[0]

    def start(self):
        self.httpd = ThreadingHTTPServer((self.host, self.port), _handler(self))
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.worker.start()
        threading.Thread(target=self.httpd.serve_forever, name="web", daemon=True).start()
        return self

    def stop(self):
        try:
            if self.httpd:
                self.httpd.shutdown()
                self.httpd.server_close()
        except Exception:
            pass
        self.q.put(None)


def _int_arg(path, key, default=None):
    """قيمة رقمية من query string."""
    q = urlparse(path).query
    for part in q.split("&"):
        k, _, v = part.partition("=")
        if k == key:
            try:
                return int(v)
            except (TypeError, ValueError):
                return default
    return default


def _handler(srv):
    ctx = srv.ctx

    class H(BaseHTTPRequestHandler):
        server_version = "BLUEMED"

        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype, html=False):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")      # اللينك لمرة واحدة ما يتبعتش في Referer
            if html:
                self.send_header("Content-Security-Policy", CSP)
            allow = (ctx.cfg.get("web_allow_origin") or "").strip()
            if allow and self.headers.get("Origin") == allow:
                self.send_header("Access-Control-Allow-Origin", allow)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code, obj):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _err(self, code, msg):
            self._json(code, {"code": code, "message": msg})

        def _guard(self, fn):
            try:
                fn()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except webquiz.WebError as e:
                try:
                    obj = {"code": e.status, "message": e.message}
                    if e.reason:
                        obj["reason"] = e.reason
                    self._json(e.status, obj)
                except Exception:
                    pass
            except ValueError:
                self._err(400, "البيانات المرسلة مش سليمة")
            except LookupError:
                self._err(403, "الحساب ده مش معروف عند البوت. افتح البوت وابدأ منه الأول.")
            except TimeoutError:
                self._err(503, "السيرفر مشغول لحظة، جرّب بعد شوية")
            except Exception:
                log.exception("web request failed")
                try:
                    self._err(500, "حصل خطأ في السيرفر")
                except Exception:
                    pass

        def do_GET(self):
            self._guard(self._get)

        def do_POST(self):
            self._guard(self._post)

        def do_OPTIONS(self):
            self._send(204, b"", "text/plain")

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise ValueError("too big")
            raw = self.rfile.read(n) if n else b""
            if not raw:
                return {}
            obj = json.loads(raw.decode("utf-8"))
            if not isinstance(obj, dict):
                raise ValueError("not an object")
            return obj

        def _bearer(self):
            a = self.headers.get("Authorization") or ""
            return a[7:].strip() if a[:7].lower() == "bearer " else None

        def _uid(self, tok):
            """صاحب الجلسة، أو None لو الجلسة مش سليمة أو الحساب موقوف/مش مسموح."""
            if not tok:
                return None

            def fn():
                uid = web.uid_of_token(tok)
                return uid if uid is not None and db.user_allowed(ctx.cfg, uid) else None
            return srv.call(fn)

        def _client_ip(self):
            """عنوان العميل. X-Forwarded-For بيتصدق بس لو الطلب جاي من البروكسي المحدد في الكونفيج."""
            ip = self.client_address[0]
            proxy = str(ctx.cfg.get("web_trusted_proxy") or "").strip()
            fwd = self.headers.get("X-Forwarded-For")
            if proxy and ip == proxy and fwd:
                return fwd.split(",")[-1].strip() or ip
            return ip

        def _limited(self, key):
            if _rate_ok(key):
                return False
            self._err(429, "محاولات كتير. استنى دقيقة وجرّب تاني.")
            return True

        def _plugin(self, method, p, uid):
            """مسارات الإضافات. يرجّع True لو المسار تبع إضافة (اتعالج أو اترفض)."""
            hit = registry.route(ctx, method, p)
            if not hit:
                return False
            name, fn, auth = hit
            if auth != "public":
                if uid is None:
                    self._err(401, "مفيش جلسة. افتح الصفحة من البوت.")
                    return True
                # مسارات الأدمن محتاجة جلسة أدمن (مرحلة 3)؛ لحد ما تتعمل، مقفولة
                if auth != "student":
                    self._err(403, "مش متاح.")
                    return True
            fn(self, uid, p)
            return True

        def _get(self):
            p = urlparse(self.path).path
            if p in ("/", "/index.html"):
                try:
                    body = INDEX.read_bytes()
                except OSError:
                    self._err(503, "صفحة الويب مش موجودة على السيرفر")
                    return
                from config import BRAND
                if BRAND != "BLUE MED":
                    body = body.replace(b"BLUE MED", BRAND.encode("utf-8")).replace(
                        b'class="logo">BM<', ('class="logo">%s<' % BRAND[:2]).encode("utf-8"))
                self._send(200, body, "text/html; charset=utf-8", html=True)
                return
            if p == "/healthz":
                self._json(200, {"ok": True})
                return
            tok = self._bearer()
            uid = self._uid(tok)
            if self._plugin("GET", p, uid):
                return
            if p == "/api/v1/auth/me":
                if uid is None:
                    self._err(401, "مفيش جلسة. افتح الصفحة من البوت.")
                    return
                u = srv.call(lambda: db.q1("SELECT first_name FROM users WHERE user_id=?", (uid,)))
                self._json(200, {"id": uid, "name": (u["first_name"] if u else None) or "طالب"})
                return
            if p == "/api/v1/student/progress":
                if uid is None:
                    self._err(401, "مفيش جلسة. افتح الصفحة من البوت.")
                    return
                self._json(200, srv.call(lambda: progress.student_progress(uid)))
                return
            # ---------- 2.7.0 (البند D): حل الأسئلة من الويب ----------
            D_PREFIXES = ("/api/v1/home", "/api/v1/tree", "/api/v1/tags", "/api/v1/quizzes",
                          "/api/v1/quiz/", "/api/v1/session/", "/api/v1/qimg/", "/api/v1/profile")
            if uid is None and p.startswith(D_PREFIXES):
                self._err(401, "مفيش جلسة. افتح الصفحة من البوت.")
                return
            if p == "/api/v1/profile":
                self._json(200, srv.call(lambda: webquiz.profile_data(uid)))
                return
            if p == "/api/v1/home":
                def home():
                    n = db.q1("SELECT COUNT(*) FROM questions WHERE active=1 AND owner_id=0")[0]
                    return {"n": n, "due": learn.due_count(uid),
                            "quizzes": len(quizzes.open_quizzes(50)),
                            "session": webquiz.current_session(uid)}
                self._json(200, srv.call(home))
                return
            if p == "/api/v1/tree":
                self._json(200, srv.call(lambda: webquiz.tree_data(uid, _int_arg(self.path, "node", 0) or 0)))
                return
            if p == "/api/v1/tags":
                self._json(200, srv.call(webquiz.tags_data))
                return
            if p == "/api/v1/quizzes":
                self._json(200, srv.call(webquiz.quizzes_data))
                return
            if p.startswith("/api/v1/quiz/"):
                rest = p[len("/api/v1/quiz/"):]
                base = rest.rsplit("/", 1)[0] if rest.endswith("/board") else rest
                try:
                    zid = int(base)
                except ValueError:
                    self._err(400, "رقم اختبار مش سليم")
                    return
                if rest.endswith("/board"):
                    self._json(200, srv.call(lambda: webquiz.quiz_board(uid, zid)))
                else:
                    self._json(200, srv.call(lambda: webquiz.quiz_intro(uid, zid)))
                return
            if p == "/api/v1/session/current":
                self._json(200, srv.call(lambda: webquiz.current_session(uid)))
                return
            if p.startswith("/api/v1/session/") and p.endswith("/question"):
                sid = p.split("/")[4]
                self._json(200, srv.call(lambda: webquiz.question_at(uid, sid, _int_arg(self.path, "pos"))))
                return
            if p.startswith("/api/v1/session/") and p.endswith("/summary"):
                sid = p.split("/")[4]
                self._json(200, srv.call(lambda: webquiz.finish(uid, sid)))   # مقفولة أصلاً = بيرجّع الملخص بس
                return
            if p.startswith("/api/v1/qimg/"):
                qid = p.split("/")[4].split(".")[0]
                img = srv.call(lambda: webquiz.image_row(uid, qid))
                if not img or not img["path"]:
                    self._err(404, "مفيش صورة.")
                    return
                import config
                try:
                    body = (config.BASE / img["path"]).read_bytes()
                except OSError:
                    self._err(404, "مفيش صورة.")
                    return
                self._send(200, body, (img["mime"] if "mime" in img.keys() else None) or "image/jpeg")
                return
            self._err(404, "الصفحة مش موجودة")

        def _post(self):
            p = urlparse(self.path).path
            if p not in AUTH_PATHS and not p.startswith("/api/v1/"):
                self._err(404, "الصفحة مش موجودة")
                return
            # ع6: بعد الدخول الحد لكل طالب، وقبله لكل عنوان
            tok = self._bearer()
            uid = None if p in AUTH_PATHS else self._uid(tok)
            if self._limited("u%d" % uid if uid is not None else self._client_ip()):
                return
            if self._plugin("POST", p, uid):
                return
            body = self._body()
            if p == "/api/v1/auth/telegram":
                uid = web.verify_init_data(body.get("init_data"), ctx.cfg.get("token"))
                if uid is None:
                    self._err(401, "توقيع تليجرام مش سليم.")
                    return
                tok, exp = srv.call(lambda: _tg_login(uid, ctx.cfg))
                self._json(200, {"token": tok, "expires_at": exp})
                return
            if p == "/api/v1/auth/web/exchange":
                res = srv.call(lambda: web.exchange(body.get("code")))
                if res is None:
                    self._err(401, "اللينك ده مش شغال (اتستخدم قبل كده أو وقته خلص). اطلب لينك جديد من البوت.")
                    return
                self._json(200, {"token": res[0], "expires_at": res[1]})
                return
            if p == "/api/v1/auth/logout":
                tok = self._bearer()
                if tok:
                    srv.call(lambda: web.logout(tok))
                self._json(200, {"ok": True})
                return
            # ---------- 2.7.0: كتابة (كله بجلسة + rate limit) ----------
            if uid is None:
                self._err(401, "مفيش جلسة. افتح الصفحة من البوت.")
                return
            if p == "/api/v1/session/start":
                scope = body.get("scope") or {}
                if not isinstance(scope, dict) or not isinstance(scope.get("k", "node"), str):
                    self._err(400, "البيانات المرسلة مش سليمة")
                    return
                self._json(200, srv.call(lambda: webquiz.start_session(
                    uid, scope, body.get("mode") or "o", body.get("n"), body.get("quiz_id"))))
                return
            if p.startswith("/api/v1/session/") and p.endswith("/answer"):
                sid = p.split("/")[4]
                qid = body.get("qid")
                ans = body.get("body")
                if not isinstance(qid, str) or len(qid) > 64 or not isinstance(ans, dict):
                    self._err(400, "البيانات المرسلة مش سليمة")
                    return
                self._json(200, srv.call(lambda: webquiz.answer(uid, sid, qid, ans)))
                return
            if p.startswith("/api/v1/session/") and p.endswith("/goto"):
                sid = p.split("/")[4]
                pos = body.get("pos")
                if not isinstance(pos, int) or pos < 0:
                    self._err(400, "البيانات المرسلة مش سليمة")
                    return
                self._json(200, srv.call(lambda: webquiz.question_at(uid, sid, pos)))
                return
            if p.startswith("/api/v1/session/") and p.endswith("/finish"):
                sid = p.split("/")[4]
                self._json(200, srv.call(lambda: webquiz.finish(uid, sid)))
                return
            if p == "/api/v1/profile":
                self._json(200, srv.call(lambda: webquiz.profile_save(
                    uid, body.get("qid"), body.get("value"), bool(body.get("skip")))))
                return
            if p == "/api/v1/star":
                qid = body.get("qid")
                if not isinstance(qid, str) or len(qid) > 64:
                    self._err(400, "البيانات المرسلة مش سليمة")
                    return
                self._json(200, srv.call(lambda: webquiz.star_toggle(uid, qid)))
                return
            if p == "/api/v1/report":
                self._json(200, srv.call(lambda: webquiz.report(uid, body.get("qid"), body.get("note"))))
                return
            if p == "/api/v1/search":
                self._json(200, srv.call(lambda: {"ids": webquiz.search_ids(uid, body.get("q"))}))
                return
            self._err(404, "الصفحة مش موجودة")

    return H


def _menu(ctx):
    """زرار المنيو في تليجرام يفتح الصفحة كـ Mini App (محتاج عنوان https عام)."""
    base = web.public_url(ctx)
    if not base.startswith("https://"):
        return
    url = base.rstrip("/") + "/"

    def fn(client):
        return client.call("setChatMenuButton", {"menu_button": {"type": "web_app", "text": "🌐 تقدمي",
                                                                 "web_app": {"url": url}}})
    ctx.sq.put(Job(fn=fn))


def start(ctx):
    """يشغّل السيرفر جوه عملية البوت. أي فشل = رسالة في اللوج والبوت يكمّل."""
    if getattr(ctx, "web", None):
        return ctx.web
    if not web.enabled(ctx):
        return None
    port = ctx.cfg.get("web_port")
    if port is None:
        try:
            port = int(os.environ.get("PORT") or 8080)
        except ValueError:
            port = 8080
    try:
        ctx.web = Server(ctx, str(ctx.cfg.get("web_host") or "0.0.0.0"), int(port)).start()
        if not INDEX.exists():
            log.warning("web: index.html missing — page will not load")
        log.info("web: listening on %s:%s", ctx.web.host, ctx.web.port)
        print("🌐 الويب شغال على البورت %s" % ctx.web.port, flush=True)
        _menu(ctx)
    except Exception as e:
        ctx.web = None
        log.warning("web: could not start (%s) — bot continues without web", e)
    return ctx.web


def stop(ctx):
    srv = getattr(ctx, "web", None)
    if srv:
        srv.stop()
        ctx.web = None
