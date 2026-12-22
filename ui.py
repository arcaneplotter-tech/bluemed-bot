# -*- coding: utf-8 -*-
"""سياق التشغيل، الحدث، الأزرار، والتوكنز."""
import json
import secrets
import threading

import db
from tg import Job, TGError
from util import now, fold_pages, plain

EMPTY_KB = {"inline_keyboard": []}


class Ctx(object):
    def __init__(self, cfg, client, sq):
        self.cfg = cfg
        self.client = client
        self.sq = sq
        self.username = ""
        self.pdfq = None           # 2.6.0: طابور تجهيز ملفات PDF
        self.web = None            # 2.6.0: سيرفر صفحة «تقدمي» (webserve.Server)
        self.bot_id = None         # 2.6.0: رقم البوت (لمقارنة عضوية الجروبات)
        self.states = {}
        self._slock = threading.Lock()
        self.flood = {}                      # uid -> حالة الحماية من التكرار
        self.admin_code = []
        self.admin_fail = []
        self._locks = {}
        self._llock = threading.Lock()
        self.stop = threading.Event()

    def user_lock(self, uid):
        with self._llock:
            lk = self._locks.get(uid)
            if lk is None:
                lk = self._locks[uid] = threading.Lock()
            return lk

    # ---- حالة المحادثة (في الذاكرة) ----
    def set_state(self, uid, kind, chat, **kw):
        st = dict(k=kind, chat=chat, exp=now() + 1800)
        st.update(kw)
        with self._slock:
            self.states[uid] = st
        return st

    def get_state(self, uid):
        with self._slock:
            st = self.states.get(uid)
            if st and st["exp"] < now():
                self.states.pop(uid, None)
                return None
            return st

    def clear_state(self, uid):
        with self._slock:
            self.states.pop(uid, None)

    # ---- الإرسال ----
    def _plain_job(self, chat_id, text, kb=None, method="sendMessage", **extra):
        """نسخة نص عادي (من غير parse_mode) كخطة بديلة لو تليجرام رفض الـ entities."""
        p = {"chat_id": chat_id, "text": (plain(text) or "…")[:4096], "disable_web_page_preview": True}
        p.update(extra)
        if kb:
            p["reply_markup"] = kb
        return Job(method, p, chat_id=chat_id)

    def send(self, chat_id, text, kb=None, prio=0, html=True, on_ok=None, on_err=None, fold=None):
        """fold: None/False = زي ما هو. True أو رقم = رسالة إدارية طويلة: تتطوي في expandable blockquote
        وتتقسم لو عدّت الحد (الرقم = عدد أسطر الراس اللي تفضل ظاهرة، أو استخدم FOLD_MARK)."""
        if fold and html:
            pages = fold_pages(text, head_lines=1 if fold is True else int(fold))
            for i, pg in enumerate(pages):
                last = i == len(pages) - 1
                p = {"chat_id": chat_id, "text": pg, "disable_web_page_preview": True, "parse_mode": "HTML"}
                if kb and last:
                    p["reply_markup"] = kb
                self.sq.put(Job("sendMessage", p, fallback=self._plain_job(chat_id, pg, kb if last else None),
                                on_ok=on_ok if last else None, on_err=on_err if last else None,
                                chat_id=chat_id), prio)
            return
        p = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
        if html:
            p["parse_mode"] = "HTML"
        if kb:
            p["reply_markup"] = kb
        self.sq.put(Job("sendMessage", p, on_ok=on_ok, on_err=on_err, chat_id=chat_id), prio)

    def edit(self, chat_id, msg_id, text, kb=None, fold=None):
        if fold:
            pages = fold_pages(text, head_lines=1 if fold is True else int(fold))
            first = pages[0]
            single = len(pages) == 1
            fb2 = self._plain_job(chat_id, first, kb if single else None)
            fb = Job("sendMessage", {"chat_id": chat_id, "text": first, "parse_mode": "HTML",
                                     "disable_web_page_preview": True,
                                     **({"reply_markup": kb} if (kb and single) else {})},
                     fallback=fb2, chat_id=chat_id)
            p = {"chat_id": chat_id, "message_id": msg_id, "text": first, "parse_mode": "HTML",
                 "disable_web_page_preview": True, "reply_markup": (kb if single else None) or EMPTY_KB}
            self.sq.put(Job("editMessageText", p, fallback=fb, chat_id=chat_id))
            for i, pg in enumerate(pages[1:], 1):
                last = i == len(pages) - 1
                q = {"chat_id": chat_id, "text": pg, "disable_web_page_preview": True, "parse_mode": "HTML"}
                if kb and last:
                    q["reply_markup"] = kb
                self.sq.put(Job("sendMessage", q, fallback=self._plain_job(chat_id, pg, kb if last else None),
                                chat_id=chat_id))
            return
        p = {"chat_id": chat_id, "message_id": msg_id, "text": text, "parse_mode": "HTML",
             "disable_web_page_preview": True, "reply_markup": kb or EMPTY_KB}
        fb = Job("sendMessage", {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
                                 "disable_web_page_preview": True,
                                 **({"reply_markup": kb} if kb else {})}, chat_id=chat_id)
        self.sq.put(Job("editMessageText", p, fallback=fb, chat_id=chat_id))

    def delete(self, chat_id, msg_id):
        if msg_id:
            self.sq.put(Job("deleteMessage", {"chat_id": chat_id, "message_id": msg_id}, chat_id=chat_id))

    def edit_markup(self, chat_id, msg_id, kb=None):
        self.sq.put(Job("editMessageReplyMarkup",
                        {"chat_id": chat_id, "message_id": msg_id,
                         "reply_markup": kb or EMPTY_KB}, chat_id=chat_id))

    def document(self, chat_id, filename, data, caption=None, mime="application/octet-stream",
                 on_err=None):
        p = {"chat_id": chat_id}
        if caption:
            p["caption"] = caption
        self.sq.put(Job("sendDocument", p, files={"document": (filename, data, mime)},
                        chat_id=chat_id, on_err=on_err))


class Ev(object):
    def __init__(self, ctx, user, chat, msg_id=None, cb_id=None, text=None, raw=None):
        self.ctx = ctx
        self.user_id = user["id"]
        self.name = (user.get("first_name") or "") + (" " + user["last_name"] if user.get("last_name") else "")
        self.username = user.get("username") or ""
        self.chat_id = chat["id"]
        self.private = chat.get("type") == "private"
        self.msg_id = msg_id
        self.cb_id = cb_id
        self.text = text
        self.raw = raw or {}
        self._answered = False

    def send(self, text, kb=None, fold=None):
        # 2.4.3: أي رسالة بتطلب إدخال نص وفيها "/cancel" بتاخد زرار إلغاء تلقائي (من غير ما المستخدم يكتب أمر)
        if kb is None and self.private and "/cancel" in (text or ""):
            kb = {"inline_keyboard": [[b("❌ إلغاء", "mn", mk_token(self.user_id), "cx")]]}
        self.ctx.send(self.chat_id, text, kb, fold=fold)

    def show(self, text, kb=None, fold=None):
        if self.cb_id and self.private and self.msg_id:
            self.ctx.edit(self.chat_id, self.msg_id, text, kb, fold=fold)
        else:
            self.ctx.send(self.chat_id, text, kb, fold=fold)

    def answer(self, text=None, alert=False):
        if not self.cb_id or self._answered:
            return
        self._answered = True
        p = {"callback_query_id": self.cb_id}
        if text:
            p["text"] = text
            if alert:
                p["show_alert"] = True
        try:
            self.ctx.client.call("answerCallbackQuery", p, retries=1)
        except TGError:
            pass


# ---- الأزرار والتوكنز ----
def mk_token(user_id, data=None, sid=None, qid=None, ttl=86400):
    tok = secrets.token_hex(5)
    db.ex("INSERT INTO callback_tokens(token,user_id,session_id,qid,data,expires_at) VALUES(?,?,?,?,?,?)",
          (tok, user_id, sid, qid, json.dumps(data, ensure_ascii=False) if data is not None else None,
           now() + ttl))
    return tok


def cbd(action, tok, extra=""):
    s = "v2|%s|%s" % (action, tok)
    if extra != "":
        s += "|%s" % extra
    assert len(s.encode("utf-8")) <= 64, s
    return s


def b(text, action, tok, extra=""):
    t = str(text)
    if len(t) > 60:
        t = t[:59] + "…"
    return {"text": t, "callback_data": cbd(action, tok, extra)}


def urlb(text, url):
    return {"text": str(text)[:60], "url": url}


def kb(*rows):
    return {"inline_keyboard": [list(r) for r in rows if r]}
