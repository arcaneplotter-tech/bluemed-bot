# -*- coding: utf-8 -*-
"""2.6.0: صوت السؤال (إدراج يدوي بعد إنشاء السؤال).

- الأدمن يفتح السؤال ويدوس «🎧 صوت» وتبعتله ملف صوت أو رسالة صوتية؛ تتحفظ مع السؤال.
- الطالب يسمع الصوت قبل نص السؤال في الجلسة (زي الصورة بالظبط).
- كل صوت له معرّف فريد (link_code): لينك t.me/<bot>?start=au<code> يفتح البوت ويبعته.
  ده اللي بيتحط زر «استمع للصوت» في ملف الـ PDF."""
import hashlib
import os
import secrets

import config
import i18n
import db
from tg import Job, TGError
from ui import b, kb, mk_token
from util import esc, now

MAX = config.MAX_FILE_BYTES
MIME_EXT = {"audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/mp4": "m4a", "audio/x-m4a": "m4a",
            "audio/aac": "aac", "audio/ogg": "ogg", "audio/opus": "opus", "application/ogg": "ogg",
            "audio/wav": "wav", "audio/x-wav": "wav", "audio/webm": "webm"}


def get(qid):
    return db.q1("SELECT * FROM question_audio WHERE question_id=?", (qid,))


def has(qid):
    return db.q1("SELECT 1 FROM question_audio WHERE question_id=?", (qid,)) is not None


def url(ctx, qid):
    r = get(qid)
    return "https://t.me/%s?start=au%s" % (ctx.username, r["link_code"]) if r else None


def job(ctx, chat_id, qid, caption=None, on_ok=None):
    """يبعت صوت السؤال: بمعرّف تليجرام لو موجود، وإلا برفع الملف المحفوظ."""
    def fn(client):
        a = get(qid)
        if not a:
            return None
        path = config.BASE / a["path"]
        p = {"chat_id": chat_id}
        if caption:
            p["caption"] = caption
        if a["file_id"]:
            try:
                return client.call("sendAudio", dict(p, audio=a["file_id"]))
            except TGError as e:
                if e.code != 400 or "chat" in e.desc.lower() or not path.exists():
                    raise
        if not path.exists():
            return None
        res = client.call("sendAudio", p, files={"audio": (path.name, path.read_bytes(), "application/octet-stream")})
        au = res["audio"]
        with db.shared():
            db.ex("UPDATE question_audio SET file_id=?, file_unique_id=? WHERE question_id=?",
                  (au["file_id"], au.get("file_unique_id"), qid))
        return res
    ctx.sq.put(Job(fn=fn, chat_id=chat_id, on_ok=on_ok))


def by_link(ctx, ev, code):
    """لينك الصوت من الـ PDF: يبعت الصوت للسؤال اللي معاه المعرّف ده."""
    code = (code or "").strip()
    # token_urlsafe بيرجّع [A-Za-z0-9_-] — الفحص القديم بـ isalnum كان بيرفض الكود اللي فيه - أو _
    # فكان اللينك بيفشل بالحظ (~50% من الأكواد) ويظهر كأن الصوت «مش موجود». قبلنا كل حروف token_urlsafe.
    ok_code = bool(code) and len(code) <= 64 and all(c.isalnum() or c in "_-" for c in code)
    r = db.q1("""SELECT a.question_id, q.prompt FROM question_audio a JOIN questions q ON q.id=a.question_id
                 WHERE a.link_code=? AND q.active=1 AND q.owner_id IN (0, ?)""", (code, ev.user_id)) \
        if ok_code else None
    L = i18n.lang_of(ev.user_id)
    if not r or not ev.private:
        ev.send(i18n.t("au.missing", L))
        return
    job(ctx, ev.chat_id, r["question_id"], caption=i18n.t("au.caption", L, q=esc(r["prompt"][:200])))
    ev.send(i18n.t("au.sending", L), kb([b(i18n.t("menu.home", L), "mn", mk_token(ev.user_id), "home")]))


def _ext(mime, data):
    ext = MIME_EXT.get((mime or "").lower())
    if not ext and data[:4] == b"OggS":
        ext = "ogg"
    if not ext and data[:4] == b"RIFF" and data[8:12] in (b"WAVE",):
        ext = "wav"
    return ext


def save(ctx, ev, qid, file_id, size, mime):
    """ينزّل الصوت، يحفظه، يحدث معرّفه الفريد، ويرجع (ok, msg)."""
    if size and size > MAX:
        return False, "⛔ الملف أكبر من 20 ميجا (حد تليجرام لتحميل الملفات)."
    try:
        data = ctx.client.get_file_bytes(file_id, MAX)
    except TGError as e:
        return False, "❌ مقدرتش أنزّل الصوت (%s)." % esc(e.desc or e.code)
    ext = _ext(mime, data)
    if not ext:
        return False, "⛔ الصيغة مش مدعومة. ابعت mp3 أو m4a أو ogg أو wav، أو رسالة صوتية."
    if len(data) > MAX:
        return False, "⛔ الملف أكبر من 20 ميجا."
    sha = hashlib.sha256(data).hexdigest()
    rel = "media/%s/a-%s.%s" % (qid, sha[:16], ext)
    path = config.BASE / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    tmp.write_bytes(data)
    os.replace(str(tmp), str(path))
    with db.tx():
        old = db.q1("SELECT path, link_code FROM question_audio WHERE question_id=?", (qid,))
        code = old["link_code"] if old and old["link_code"] else secrets.token_urlsafe(9)
        db.ex("INSERT OR REPLACE INTO question_audio(question_id,path,sha256,file_id,file_unique_id,link_code,"
              "added_by,created_at) VALUES(?,?,?,NULL,NULL,?,?,?)", (qid, rel, sha, code, ev.user_id, now()))
        db.ex("UPDATE questions SET updated_at=? WHERE id=?", (now(), qid))
    if old and old["path"] != rel:
        try:
            (config.BASE / old["path"]).unlink()
        except OSError:
            pass
    return True, rel


def remove(qid):
    r = get(qid)
    if not r:
        return False
    with db.tx():
        db.ex("DELETE FROM question_audio WHERE question_id=?", (qid,))
    try:
        (config.BASE / r["path"]).unlink()
    except OSError:
        pass
    return True


# ------------------------------------------------------------ جانب الأدمن
def admin_prompt(ctx, ev, qid, edit=False, wait=True):
    import quiz
    q = quiz.get_question(qid)
    if not q:
        ev.show("السؤال مش موجود.")
        return
    if wait:
        ctx.set_state(ev.user_id, "ad_audio", ev.chat_id, qid=qid)
    else:
        ctx.clear_state(ev.user_id)      # بعد الحفظ مفيش انتظار: رسالة صوت تانية ما تغيّرش السؤال بالغلط
    a = get(qid)
    t = mk_token(ev.user_id)
    txt = ["🎧 <b>صوت السؤال</b> <code>%s</code>" % qid, quiz.render_rich(esc(quiz.short(q["prompt"], 300)))]
    if a:
        txt.append("\n✅ فيه صوت محفوظ: <code>%s</code>" % a["path"].rsplit("/", 1)[-1])
    else:
        txt.append("\nلسه مفيش صوت للسؤال ده.")
    txt.append("\nابعت ملف صوت (mp3 / m4a / ogg / wav) أو رسالة صوتية، لحد 20 ميجا.")
    rows = []
    if a:
        rows.append([b("▶️ اسمع الصوت", "ad", t, "ap:" + qid), b("🗑 شيل الصوت", "ad", t, "ar:" + qid)])
        if not wait:
            rows.append([b("🔁 بدّل الصوت", "ad", t, "ea:" + qid)])
    rows.append([b("↩️ رجوع للسؤال", "ad", t, "eq:" + qid)])
    (ev.show if edit else ev.send)("\n".join(txt), kb(*rows))


def admin_start(ctx, ev, qid, data):
    admin_prompt(ctx, ev, qid, edit=True)


def admin_play(ctx, ev, qid, data):
    if not has(qid):
        ev.send("مفيش صوت محفوظ للسؤال ده.")
        return
    job(ctx, ev.chat_id, qid, caption="🎧 صوت السؤال %s" % qid)


def admin_remove(ctx, ev, qid, data):
    remove(qid)
    admin_prompt(ctx, ev, qid, edit=True) if db.q1("SELECT 1 FROM questions WHERE id=?", (qid,)) else \
        ev.show("🗑 الصوت اتشال.")


def handle_incoming(ctx, ev, file_id, size, mime):
    """رسالة صوت/ملف صوت وصلت من الأدمن وهو في وضع «صوت السؤال»."""
    if not ev.private or not db.is_admin(ev.user_id):
        return False
    st = ctx.get_state(ev.user_id)
    if not (st and st["k"] == "ad_audio" and st["chat"] == ev.chat_id):
        return False
    qid = st["qid"]
    if not db.q1("SELECT 1 FROM questions WHERE id=?", (qid,)):
        ctx.clear_state(ev.user_id)
        ev.send("السؤال اتحذف.")
        return True
    ev.send("⏳ بحفظ الصوت…")
    ok, msg = save(ctx, ev, qid, file_id, size, mime)
    ctx.clear_state(ev.user_id)
    if not ok:
        ev.send(msg)
        return True
    job(ctx, ev.chat_id, qid, caption="✅ الصوت اتحفظ للسؤال %s" % qid)
    admin_prompt(ctx, ev, qid, wait=False)
    return True
