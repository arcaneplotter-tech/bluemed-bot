# -*- coding: utf-8 -*-
"""سيرفر تليجرام وهمي للاختبار المحلي فقط."""
import json
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def parse_multipart(body, ctype):
    m = re.search(r"boundary=(.+)", ctype)
    bnd = ("--" + m.group(1)).encode()
    fields, files = {}, {}
    for part in body.split(bnd)[1:]:
        if part.startswith(b"--"):
            break
        head, _, data = part.partition(b"\r\n\r\n")
        data = data[:-2] if data.endswith(b"\r\n") else data
        hs = head.decode("utf-8", "replace")
        name = re.search(r'name="([^"]*)"', hs).group(1)
        fn = re.search(r'filename="([^"]*)"', hs)
        if fn:
            files[name] = (fn.group(1), data)
        else:
            fields[name] = data.decode("utf-8")
    return fields, files


class Mock(object):
    def __init__(self, token):
        self.token = token
        self.lock = threading.Lock()
        self.updates = []
        self.uid = 1000
        self.mid = 0
        self.sent = []           # كل نداءات الإرسال
        self.messages = {}       # id -> {chat, text, markup}
        self.callback_answers = []
        self.commands = {}
        self.files = {}          # file_id -> bytes
        self.fail_chats = {}
        self.forum = {}          # chat_id → True (جروب بتوبيكات)
        self.topics = {}         # chat_id → {thread_id: name}
        self.topic_seq = 100
        self.left = []           # الجروبات اللي البوت خرج منها
        self.reject_blockquote = False
        self.calls = []
        mock = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _send(self, obj, code=200):
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                m = re.match(r"/file/bot[^/]+/(.+)", self.path)
                fid = m.group(1) if m else None
                if fid in mock.files:
                    d = mock.files[fid]
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(d)))
                    self.end_headers()
                    self.wfile.write(d)
                else:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(n)
                ctype = self.headers.get("Content-Type", "")
                m = re.match(r"/bot([^/]+)/(\w+)", self.path)
                if not m or m.group(1) != mock.token:
                    return self._send({"ok": False, "error_code": 401, "description": "Unauthorized"}, 401)
                method = m.group(2)
                files = {}
                if ctype.startswith("multipart"):
                    params, files = parse_multipart(body, ctype)
                    for k in ("reply_markup",):
                        if k in params:
                            params[k] = json.loads(params[k])
                else:
                    params = json.loads(body or b"{}")
                try:
                    res = mock.handle(method, params, files)
                except MockErr as e:
                    return self._send({"ok": False, "error_code": e.code, "description": e.desc})
                self._send({"ok": True, "result": res})

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    @property
    def base(self):
        return "http://127.0.0.1:%d" % self.port

    def stop(self):
        self.srv.shutdown()

    # ---- المنطق ----
    def handle(self, method, p, files):
        self.calls.append((method, p))
        if method == "getMe":
            return {"id": 1, "is_bot": True, "username": "TestBot"}
        if method == "deleteWebhook":
            return True
        if method == "getUpdates":
            off = p.get("offset", 0)
            end = time.time() + min(p.get("timeout", 0), 1)
            while True:
                with self.lock:
                    self.updates = [u for u in self.updates if u["update_id"] >= off]
                    out = list(self.updates[:100])
                if out or time.time() >= end:
                    return out
                time.sleep(0.05)
        chat = p.get("chat_id")
        if isinstance(chat, str) and chat.lstrip("-").isdigit():
            chat = int(chat)
            p["chat_id"] = chat
        if method == "createForumTopic":
            if not self.forum.get(chat):
                raise MockErr(400, "Bad Request: chat is not a forum")
            with self.lock:
                self.topic_seq += 1
                tid = self.topic_seq
                self.topics.setdefault(chat, {})[tid] = p.get("name")
            return {"message_thread_id": tid}
        if method == "leaveChat":
            with self.lock:
                self.left.append(chat)
            return True
        if method == "createForumTopic":
            if not self.forum.get(chat):
                raise MockErr(400, "Bad Request: chat is not a forum")
            with self.lock:
                self.topic_seq += 1
                tid = self.topic_seq
                self.topics.setdefault(chat, {})[tid] = p.get("name")
            return {"message_thread_id": tid}
        if method == "leaveChat":
            with self.lock:
                self.left.append(chat)
            return True
        if method == "answerCallbackQuery":
            self.callback_answers.append(p)
            return True
        if method == "getFile":
            if p["file_id"] not in self.files:
                raise MockErr(400, "Bad Request: invalid file_id")
            return {"file_id": p["file_id"], "file_path": p["file_id"]}
        if chat in self.fail_chats:
            c, d = self.fail_chats[chat]
            raise MockErr(c, d)
        if method == "copyMessage":
            # 2.7.0: نسخ رسالة من جروب التخزين (البديل الاحتياطي لو file_id فشل)
            with self.lock:
                orig = [r for r in self.sent
                        if r.get("id") == p.get("message_id") and r.get("chat_id") == p.get("from_chat_id")]
                orig = orig[-1] if orig else None
            if not orig:
                raise MockErr(400, "Bad Request: message to copy not found")
            params = dict(orig.get("params") or {})
            for k in ("chat_id", "message_thread_id", "reply_markup"):
                params.pop(k, None)
            with self.lock:
                self.mid += 1
                mid = self.mid
            rec = {"method": "copyMessage", "chat_id": chat, "id": mid, "text": orig.get("text", ""),
                   "markup": None, "params": dict(params, chat_id=chat), "files": {}}
            res = {"message_id": mid, "chat": {"id": chat}}
            for k in ("document", "audio", "video", "voice"):
                if isinstance(params.get(k), str):
                    res[k] = {"file_id": params[k], "file_unique_id": "u" + params[k]}
            if isinstance(params.get("photo"), str):
                res["photo"] = [{"file_id": params["photo"], "file_unique_id": "u" + params["photo"]}]
            with self.lock:
                self.sent.append(rec)
                self.messages[mid] = {"chat": chat, "text": rec["text"], "markup": None}
            return res
        if method == "sendMediaGroup":
            # 2.7.0: مجموعة وسائط في رسالة واحدة
            for it in (p.get("media") or []):
                if it.get("media") not in self.files:
                    raise MockErr(400, "Bad Request: wrong file identifier/HTTP URL specified")
            with self.lock:
                self.mid += 1
                mid = self.mid
            media = p.get("media") or []
            rec = {"method": "sendMediaGroup", "chat_id": chat, "id": mid, "text": "",
                   "markup": p.get("reply_markup"), "params": dict(p, chat_id=chat), "files": {},
                   "count": len(media)}
            with self.lock:
                self.sent.append(rec)
                self.messages[mid] = {"chat": chat, "text": "", "markup": None}
            return [{"message_id": mid, "chat": {"id": chat}} for _ in media]
        if method in ("sendMessage", "editMessageText"):
            self._check_text(p)
        if method in ("sendMessage", "sendPhoto", "sendDocument", "sendAudio", "sendVideo"):
            with self.lock:
                self.mid += 1
                mid = self.mid
            rec = {"method": method, "chat_id": chat, "id": mid, "text": p.get("text") or p.get("caption", ""),
                   "markup": p.get("reply_markup"), "params": p, "files": {k: v for k, v in files.items()}}
            res = {"message_id": mid, "chat": {"id": chat}}
            if method == "sendAudio":
                if files:
                    fid = "AU" + secrets.token_hex(6)
                    self.files[fid] = files["audio"][1]
                    rec["uploaded"] = True
                else:
                    fid = p["audio"]
                    if fid not in self.files:
                        raise MockErr(400, "Bad Request: wrong file identifier/HTTP URL specified")
                    rec["by_file_id"] = fid
                res["audio"] = {"file_id": fid, "file_unique_id": "u" + fid, "file_size": len(self.files[fid])}
            if method == "sendVideo":
                if files:
                    fid = "VI" + secrets.token_hex(6)
                    self.files[fid] = files["video"][1]
                    rec["uploaded"] = True
                else:
                    fid = p["video"]
                    if fid not in self.files:
                        raise MockErr(400, "Bad Request: wrong file identifier/HTTP URL specified")
                    rec["by_file_id"] = fid
                res["video"] = {"file_id": fid, "file_unique_id": "u" + fid, "file_size": len(self.files[fid])}
            if method == "sendVideo":
                if files:
                    fid = "VI" + secrets.token_hex(6)
                    self.files[fid] = files["video"][1]
                    rec["uploaded"] = True
                else:
                    fid = p["video"]
                    if fid not in self.files:
                        raise MockErr(400, "Bad Request: wrong file identifier/HTTP URL specified")
                    rec["by_file_id"] = fid
                res["video"] = {"file_id": fid, "file_unique_id": "u" + fid, "file_size": len(self.files[fid])}
            if method == "sendDocument":
                if files:
                    fid = "DOC" + secrets.token_hex(6)
                    self.files[fid] = files["document"][1]
                    rec["uploaded"] = True
                else:
                    fid = p["document"]
                    if fid not in self.files:
                        raise MockErr(400, "Bad Request: wrong file identifier/HTTP URL specified")
                    rec["by_file_id"] = fid
                res["document"] = {"file_id": fid, "file_unique_id": "u" + fid, "file_size": len(self.files[fid])}
            if method == "sendPhoto":
                if files:
                    fid = "PH" + secrets.token_hex(6)
                    self.files[fid] = files["photo"][1]
                    rec["uploaded"] = True
                else:
                    fid = p["photo"]
                    if fid not in self.files:
                        raise MockErr(400, "Bad Request: wrong file identifier/HTTP URL specified")
                    rec["by_file_id"] = fid
                res["photo"] = [{"file_id": fid + "s", "file_unique_id": "u" + fid}, {"file_id": fid, "file_unique_id": "u" + fid}]
                self.files[fid + "s"] = self.files[fid]
            with self.lock:
                self.sent.append(rec)
                self.messages[mid] = {"chat": chat, "text": rec["text"], "markup": rec["markup"]}
            return res
        if method == "deleteMessage":
            with self.lock:
                if p["message_id"] not in self.messages:
                    raise MockErr(400, "Bad Request: message to delete not found")
                self.messages.pop(p["message_id"])
                self.sent.append({"method": method, "chat_id": chat, "id": p["message_id"], "text": "", "markup": None, "params": p})
            return True
        if method in ("editMessageText", "editMessageReplyMarkup"):
            mid = p["message_id"]
            with self.lock:
                msg = self.messages.get(mid)
                if not msg:
                    raise MockErr(400, "Bad Request: message to edit not found")
                if method == "editMessageText":
                    msg["text"] = p["text"]
                msg["markup"] = p.get("reply_markup")
                self.sent.append({"method": method, "chat_id": chat, "id": mid, "text": msg["text"],
                                  "markup": msg["markup"], "params": p})
            return True
        if method == "setMyCommands":
            with self.lock:
                scope = p.get("scope") or ({"type": "default", "language_code": p["language_code"]}
                                           if p.get("language_code") else {"type": "default"})
                self.commands[json.dumps(scope, sort_keys=True)] = p["commands"]
            return True
        if method == "deleteMyCommands":
            with self.lock:
                scope = p.get("scope") or ({"type": "default", "language_code": p["language_code"]}
                                           if p.get("language_code") else {"type": "default"})
                self.commands.pop(json.dumps(scope, sort_keys=True), None)
            return True
        raise MockErr(400, "unknown method")

    def _check_text(self, p):
        """يحاكي رفض تليجرام: >4096 نص ظاهر، أو HTML مش متوازن / تاج مش مسموح."""
        import util
        txt = p.get("text") or ""
        if p.get("parse_mode") == "HTML":
            if not util.html_balanced(txt):
                raise MockErr(400, "Bad Request: can't parse entities")
            vis = util.visible_len(txt)
        else:
            vis = len(txt)
        if vis > 4096:
            raise MockErr(400, "Bad Request: message is too long")
        if self.reject_blockquote and "<blockquote" in txt:
            raise MockErr(400, "Bad Request: can't parse entities: unsupported blockquote")

    # ---- أدوات الاختبار ----
    def _push(self, kind, obj):
        with self.lock:
            self.uid += 1
            self.updates.append({"update_id": self.uid, kind: obj})

    def user(self, uid, name="Student"):
        return {"id": uid, "is_bot": False, "first_name": name, "username": "u%d" % uid}

    def say(self, uid, text, chat_type="private", chat_id=None, name="Student", **extra):
        m = {"message_id": 1, "from": self.user(uid, name), "chat": {"id": chat_id or uid, "type": chat_type}, "text": text}
        m.update(extra)
        self._push("message", m)

    def send_doc(self, uid, filename, data, size=None, mime="application/octet-stream"):
        fid = "DOC" + secrets.token_hex(5)
        self.files[fid] = data
        m = {"message_id": 1, "from": self.user(uid), "chat": {"id": uid, "type": "private"},
             "document": {"file_id": fid, "file_name": filename, "file_size": size if size is not None else len(data),
                          "mime_type": mime}}
        self._push("message", m)

    def send_photo(self, uid, data, caption=None, group=None):
        fid = "UP" + secrets.token_hex(5)
        self.files[fid] = data
        m = {"message_id": 1, "from": self.user(uid), "chat": {"id": uid, "type": "private"},
             "photo": [{"file_id": fid, "file_size": len(data)}]}
        if caption:
            m["caption"] = caption
        if group:
            m["media_group_id"] = group     # ألبوم
        self._push("message", m)

    def send_audio(self, uid, data, mime="audio/mpeg", voice=False):
        fid = "AUD" + secrets.token_hex(5)
        self.files[fid] = data
        m = {"message_id": 1, "from": self.user(uid), "chat": {"id": uid, "type": "private"}}
        m["voice" if voice else "audio"] = {"file_id": fid, "file_size": len(data), "mime_type": mime}
        self._push("message", m)

    def press(self, uid, data, msg_id, chat_type="private", chat_id=None):
        cq = {"id": "cb" + secrets.token_hex(4), "from": self.user(uid),
              "message": {"message_id": msg_id, "chat": {"id": chat_id or uid, "type": chat_type}}, "data": data}
        self._push("callback_query", cq)
        return cq["id"]

    def msgs_to(self, chat):
        return [m for m in self.sent if m["chat_id"] == chat]

    def screen(self, chat):
        """آخر رسالة (بعد التعديلات) في الشات."""
        with self.lock:
            ids = [i for i, m in self.messages.items() if m["chat"] == chat]
        return self.messages[max(ids)] if ids else None

    def find_button(self, chat, text_part, last=1):
        """يدور في آخر رسائل الشات على زر نصه فيه text_part. يرجع (msg_id, callback_data)."""
        with self.lock:
            items = sorted((i, m) for i, m in self.messages.items() if m["chat"] == chat)
        for i, m in reversed(items[-12:]):
            for row in (m["markup"] or {}).get("inline_keyboard", []):
                for bt in row:
                    if text_part in bt["text"]:
                        return i, bt["callback_data"]
        return None

    def click(self, uid, text_part, chat_type="private", chat_id=None):
        r = self.find_button(chat_id or uid, text_part)
        assert r, "button %r not found" % text_part
        self.press(uid, r[1], r[0], chat_type, chat_id)
        return r


class MockErr(Exception):
    def __init__(self, code, desc):
        self.code, self.desc = code, desc
