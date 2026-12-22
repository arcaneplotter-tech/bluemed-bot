# -*- coding: utf-8 -*-
"""2.6.0: جروب التخزين والتوبيكات.

الأدمن يعمل جروب (يفضل supergroup)، يضيف البوت أدمن فيه، ويحط رقم الجروب في bot_config.json
تحت storage_group_id. البوت:
  - ينشئ فيه توبيكات ثابتة: النسخ الاحتياطية / الصور / الأصوات / الفيديو / الملفات.
  - يبعت كل نسخة احتياطية تلقائية لتوبيك «النسخ الاحتياطية» (بجانب رسائل الأدمن).
  - يخزن فيه ملفات الأرشيف بمعرّف مرجعي (مثلاً AUD-3F9A) ويرجّعها لما تطلب.
  - **ما يفضلش في أي جروب تاني**: لو اتضاف لجروب مش الرسمي، يبعت رقمه ويلفس (leaveChat)."""
import logging
import json
import re
import secrets
import threading
import time
from urllib.parse import quote

import config
import db
import i18n
from tg import Job, TGError
from ui import b, kb, mk_token, urlb
from util import esc, now
import admin

log = logging.getLogger("storage")
TOPICS = (("backup", "💾 النسخ الاحتياطية"), ("image", "🖼 الصور"), ("audio", "🎧 الأصوات"),
          ("video", "🎬 الفيديو"), ("doc", "📄 الملفات"))
KIND_OF = {"photo": "image", "audio": "audio", "voice": "audio", "video": "video", "document": "doc"}
METHOD = {"image": "sendPhoto", "audio": "sendAudio", "video": "sendVideo", "doc": "sendDocument", "backup": "sendDocument"}
FIELD = {"image": "photo", "audio": "audio", "video": "video", "doc": "document", "backup": "document"}
CODE = {"image": "IMG", "audio": "AUD", "video": "VID", "doc": "DOC", "backup": "BAK", "custom": "CUS"}
NOTICE = ("⚠️ البوت ده بيشتغل بس مع جروب التخزين الرسمي، ومش مسموح له يفضل في جروبات تانية.\n"
          "هخرج من الجروب ده دلوقتي. لو ده المفروض يكون جروب التخزين: خد الرقم ده وحطه في "
          "bot_config.json تحت storage_group_id وبعدين ضيفني تاني.\n<b>Chat ID:</b> <code>%d</code>")


def gid(ctx):
    try:
        return int(ctx.cfg.get("storage_group_id") or 0)
    except (TypeError, ValueError):
        return 0


def enabled(ctx):
    return gid(ctx) != 0


def tme_link(chat_id, thread_id, message_id):
    """رابط تليجرام الدائم لرسالة جوه جروب (للأعضاء/الأدمن بس — ما يتبعتش لطلبة).
    جروب -100123 → t.me/c/123/... ولو الرسالة جوه توبيك: t.me/c/<id>/<thread>/<msg>."""
    s = str(chat_id or 0)
    if s.startswith("-100"):
        s = s[4:]
    return "https://t.me/c/%s/%d/%d" % (s, thread_id, message_id) if thread_id else \
        "https://t.me/c/%s/%d" % (s, message_id)


def backfill_links(ctx):
    """2.7.0: يكمل link و chat_id للصفوف القديمة (message_id متسجل بالفعل)."""
    if not enabled(ctx):
        return 0
    g = gid(ctx)
    rows = db.qa("SELECT id, topic_id, message_id FROM media_store "
                 "WHERE link IS NULL AND message_id IS NOT NULL")
    n = 0
    with db.tx():
        for r in rows:
            db.ex("UPDATE media_store SET chat_id=?, link=? WHERE id=?",
                  (g, tme_link(g, r["topic_id"], r["message_id"]), r["id"]))
            n += 1
    return n


def recalc_links(ctx, new_gid):
    """أداة «تحديث رقم الجروب»: الجروب اتبدّل رقمه → نعيد بناء كل الروابط. يرجع عدد الصفوف."""
    rows = db.qa("SELECT id, topic_id, message_id FROM media_store WHERE message_id IS NOT NULL")
    with db.tx():
        for r in rows:
            db.ex("UPDATE media_store SET chat_id=?, link=? WHERE id=?",
                  (new_gid, tme_link(new_gid, r["topic_id"], r["message_id"]), r["id"]))
    return len(rows)


# ------------------------------------------------------------ التوبيكات
def _topic_row(kind, topic_id=None):
    return db.q1("SELECT * FROM store_topics WHERE kind=?", (kind,)) if topic_id is None else \
        db.q1("SELECT * FROM store_topics WHERE kind='custom' AND thread_id=?", (topic_id,))


def topic_id(ctx, kind, topic_id_=None):
    """رقم التوبيك (ينشئه لو أول مرة). يرجّع None لو مش موجود ومقدرش يتعمل."""
    r = _topic_row(kind, topic_id_)
    if r and r["thread_id"]:
        return r["thread_id"]
    name = dict(TOPICS).get(kind) or (r["name"] if r else kind)
    try:
        res = ctx.client.call("createForumTopic", {"chat_id": gid(ctx), "name": name[:128]})
    except TGError as e:
        log.warning("createForumTopic %s failed: %s", kind, e)
        return None
    tid = res.get("message_thread_id")
    if not tid:
        return None
    with db.tx():
        db.ex("INSERT OR REPLACE INTO store_topics(kind,thread_id,name,created_at) VALUES(?,?,?,?)",
              (kind if topic_id_ is None else "custom", tid, name, now()))
    return tid


def ensure_topics(ctx):
    if not enabled(ctx):
        return 0
    n = 0
    for kind, _name in TOPICS:
        if topic_id(ctx, kind):
            n += 1
    return n


def custom_topic(ctx, name):
    if not enabled(ctx):
        return None
    try:
        res = ctx.client.call("createForumTopic", {"chat_id": gid(ctx), "name": name[:128]})
    except TGError as e:
        raise ValueError(str(e.desc or e))
    tid = res.get("message_thread_id")
    with db.tx():
        db.ex("INSERT INTO store_topics(kind,thread_id,name,created_at) VALUES('custom',?,?,?)", (tid, name[:128], now()))
    return tid


def post(ctx, kind, file_id, name="", caption="", meta=None, topic=None):
    """يرفع ملف (بمعرّف تليجرام) لتوبيك ويحفظ سجله. يرجّع الكود المرجعي أو None."""
    if not enabled(ctx):
        return None
    tid = topic if (topic and _topic_row(None, topic)) else topic_id(ctx, kind)
    if not tid:
        return None
    p = {"chat_id": gid(ctx), "message_thread_id": tid, FIELD.get(kind, "document"): file_id}
    if caption:
        p["caption"] = caption[:1000]
    meta = meta or {}
    code = "%s-%s" % (CODE.get(kind, "FIL"), secrets.token_hex(2).upper())
    try:
        res = ctx.client.call(METHOD.get(kind, "sendDocument"), p)
    except TGError as e:
        log.warning("store post failed: %s", e)
        return None
    with db.tx():
        db.ex("""INSERT INTO media_store(code,kind,topic_id,message_id,file_id,file_unique_id,name,size,mime,duration,
                 width,height,caption,admin_id,created_at,chat_id,link) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (code, kind, tid, res.get("message_id"), file_id, meta.get("file_unique_id"), (name or "")[:200],
               meta.get("size"), meta.get("mime"), meta.get("duration"), meta.get("width"), meta.get("height"),
               caption[:500], meta.get("admin_id"), now(), gid(ctx),
               tme_link(gid(ctx), tid, res.get("message_id"))))
    return code


def _file_id_of(kind, msg):
    """يستخرج file_id من رسالة (photo قايمة، والباقي مفاتيح مباشرة)."""
    if not msg:
        return None
    v = msg.get(FIELD.get(kind, "document"))
    if isinstance(v, list):
        v = v[-1] if v else None
    return (v or {}).get("file_id")


def send_stored(ctx, chat_id, row, extra=None):
    """يرجّع ملف من الأرشيف لشات (بمعرّف تليجرام).
    2.7.0: لو file_id فشل (بوت جديد/ملف منتهي) بيجرّب copyMessage من الجروب
    وبعدين يحدّث file_id المخزّن من الرسالة الجديدة."""
    p = {"chat_id": chat_id, FIELD.get(row["kind"], "document"): row["file_id"]}
    if row["caption"]:
        p["caption"] = row["caption"]
    p.update(extra or {})

    def fn(client):
        try:
            return client.call(METHOD.get(row["kind"], "sendDocument"), p)
        except TGError as e:
            if not row["message_id"] or not row["chat_id"] or e.code != 400:
                raise
            try:      # نسخة احتياطية من رسالة الجروب نفسها (مش محتاجة file_id)
                cp = {"chat_id": chat_id, "from_chat_id": row["chat_id"], "message_id": row["message_id"]}
                if (extra or {}).get("protect_content"):
                    cp["protect_content"] = True
                res = client.call("copyMessage", cp)
            except TGError:
                raise e
            fid = _file_id_of(row["kind"], res)
            if fid:
                db.ex("UPDATE media_store SET file_id=? WHERE id=?", (fid, row["id"]))
            return res
    ctx.sq.put(Job(fn=fn, chat_id=chat_id))


def post_backup(ctx, path, label=""):
    """النسخة الاحتياطية الجديدة بتتبعت لتوبيك النسخ في الجروب (لو الجروب مفعّل)."""
    if not enabled(ctx):
        return False
    import backup
    tid = topic_id(ctx, "backup")
    if not tid:
        return False

    def fn(client):
        n = 0
        try:
            plan = backup.split_plan(path)
        except OSError as e:
            log.warning("backup to group: %s", e)
            return 0
        for part, off, ln in plan:
            data = backup.read_part(path, off, ln)
            code = "BAK-%s" % secrets.token_hex(2).upper()
            try:
                res = client.call("sendDocument", {"chat_id": gid(ctx), "message_thread_id": tid,
                                                   "caption": "💾 %s" % (label or path.name)},
                                  files={"document": (part, data, "application/octet-stream")})
            except TGError as e:
                log.warning("backup to group failed: %s", e)
                continue
            with db.tx():
                db.ex("""INSERT INTO media_store(code,kind,topic_id,message_id,file_id,file_unique_id,name,size,
                         mime,caption,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                      (code, "backup", tid, res.get("message_id"), res["document"]["file_id"],
                       res["document"].get("file_unique_id"), part, len(data), "application/octet-stream",
                       "💾 %s" % (label or path.name), now()))
            n += 1
        return n
    ctx.sq.put(Job(fn=fn))
    return True


# ------------------------------------------------------------ الحماية: أي جروب تاني = خروج
def on_member(ctx, m):
    """تحديث عضوية (my_chat_member) في جروب: المقارنة دايمًا برقم الجروب الرسمي فقط."""
    chat = m.get("chat") or {}
    if chat.get("type") in ("private", None) or not chat.get("id"):
        return
    cid = int(chat["id"])
    new = m.get("new_chat_member") or {}
    st = new.get("status")
    is_me = (ctx.bot_id and new.get("id") == ctx.bot_id) or \
        (ctx.username and (new.get("username") or "").lower() == ctx.username.lower())
    if cid == gid(ctx):
        if is_me and st in ("member", "administrator"):
            _welcome(ctx, cid)
        return
    if not is_me or st in ("left", "kicked"):
        return
    try:
        ctx.client.call("sendMessage", {"chat_id": cid, "text": NOTICE % cid, "parse_mode": "HTML"}, retries=1)
    except TGError as e:
        log.warning("notice to %s failed: %s", cid, e)
    leave(ctx, cid)


def leave(ctx, cid):
    try:
        ctx.client.call("leaveChat", {"chat_id": cid}, retries=1)
        log.warning("left non-storage chat %s", cid)
    except TGError as e:
        log.warning("leaveChat %s failed: %s", cid, e)


def on_group_message(ctx, m):
    """أي رسالة في جروب مش الرسمي (وصلت بالخطأ) = البوت لسه هناك، فنخرج."""
    chat = m.get("chat") or {}
    if chat.get("type") in ("private", None) or not chat.get("id"):
        return
    if int(chat["id"]) == gid(ctx):
        return
    leave(ctx, int(chat["id"]))


def _welcome(ctx, cid):
    def fn(client):
        ensure_topics(ctx)
        return client.call("sendMessage", {"chat_id": cid, "text": "✅ البوت مربوط بالجروب ده كجروب التخزين. "
                                                                   "التوبيكات جاهزة."})
    ctx.sq.put(Job(fn=fn))


# ------------------------------------------------------------ أرشيف الأدمن
BATCH_MAX = 50        # أقصى عدد ملفات في دفعة الرفع الجماعي
BATCH_DELAY = 2.5     # ثواني الصمت اللي بتقفل الدفعة وتجيب الرسالة المجمّعة
_timers, _tlock = {}, threading.Lock()


def _kind_meta(m):
    """نوع الملف من رسالة تليجرام + بياناته الوصفية."""
    if m.get("photo"):
        return "photo", m["photo"][-1], {"size": m["photo"][-1].get("file_size")}
    if m.get("voice"):
        f = m["voice"]
        return "voice", f, {"size": f.get("file_size"), "mime": f.get("mime_type"), "duration": f.get("duration")}
    if m.get("audio"):
        f = m["audio"]
        return "audio", f, {"size": f.get("file_size"), "mime": f.get("mime_type"), "duration": f.get("duration"),
                            "name": f.get("file_name")}
    if m.get("video"):
        f = m["video"]
        return "video", f, {"size": f.get("file_size"), "mime": f.get("mime_type"), "duration": f.get("duration"),
                            "width": f.get("width"), "height": f.get("height"), "name": f.get("file_name")}
    if m.get("animation"):
        f = m["animation"]
        return "animation", f, {"size": f.get("file_size"), "mime": f.get("mime_type"), "duration": f.get("duration"),
                                "width": f.get("width"), "height": f.get("height"), "name": f.get("file_name")}
    f = m.get("document")
    if f:
        return "doc", f, {"size": f.get("file_size"), "mime": f.get("mime_type"), "name": f.get("file_name")}
    return None, None, None


def handle_incoming(ctx, ev, m):
    """ملف بعته الأدمن وهو في وضع «رفع للأرشيف» → يتخزن ويتجمع لحد ما الدفعة تقفل. True = اتعاملت معاه.
    2.7.0: رفع متتابع — مفيش رسالة لكل ملف؛ رسالة واحدة مجمّعة بعد ما الملفات توقف (أو «تم»)."""
    st = ctx.get_state(ev.user_id)
    if not (st and st["k"] == "ad_store" and st.get("chat") == ev.chat_id):
        return False
    if not enabled(ctx):
        ev.send("⚠️ جروب التخزين مش متظبط (storage_group_id).", admin._bk(ev.user_id, "arc", "↩️ الأرشيف"))
        return True
    kind, f, meta = _kind_meta(m)
    if not f:
        ev.send("⚠️ ابعت ملف أو صورة أو صوت أو فيديو.")
        return True
    batch = st.get("batch") or []
    if len(batch) >= BATCH_MAX:
        _finalize(ctx, ev.user_id)
        ev.send("⛔ الحد %d ملف في الدفعة الواحدة. اللي عدّى ده في دفعة جديدة." % BATCH_MAX)
        st = ctx.get_state(ev.user_id)
        batch = (st or {}).get("batch") or []
        if len(batch) >= BATCH_MAX:
            return True
    # الأرشيف بيشتغل بمعرّف تليجرام (file_id) من غير تحميل على السيرفر، فحد الـ 20 ميجا (حد getFile) مش بيخصه.
    meta["caption"] = (m.get("caption") or "").strip()
    meta["admin_id"] = ev.user_id
    name = (meta.get("name") or f["file_id"])[:200]
    code = post(ctx, KIND_OF.get(kind, "doc"), f["file_id"], name, meta.get("caption") or "",
                meta, st.get("topic") or None)
    if not code:
        ev.send("⚠️ مقدرتش أخزّن الملف في الأرشيف. اتأكد إن الجروب الرسمي مفعّل والبوت أدمن فيه.")
        return True
    row = db.q1("SELECT id FROM media_store WHERE code=?", (code,))
    batch.append({"id": row["id"], "code": code, "name": name})
    # batch_at بعشري (time.time) — المقارنة بالثواني الصحيحة كانت بتفوّت المؤقّت بالكسور
    st = ctx.set_state(ev.user_id, "ad_store", ev.chat_id, topic=st.get("topic"), batch=batch, batch_at=time.time())
    st["exp"] = now() + 600          # مهلة الدفعة: 10 دقايق سكون
    _schedule(ctx, ev.user_id)
    return True


def _schedule(ctx, uid):
    """مؤقّت الدفعة: بعد BATCH_DELAY ثانية صمت تُرسَل الرسالة المجمّعة."""
    with _tlock:
        old = _timers.pop(uid, None)
        if old:
            old.cancel()
        tm = threading.Timer(BATCH_DELAY, _fire, (ctx, uid))
        tm.daemon = True
        _timers[uid] = tm
    tm.start()


def _finalize(ctx, uid, note=None):
    """يقفل الدفعة: رسالة واحدة فيها الأكواد + أزرار تم/رابط للكل/كمّل + رجوع للأرشيف."""
    st = ctx.get_state(uid)
    batch = (st or {}).get("batch") or []
    if st:
        ctx.set_state(uid, "ad_store", st.get("chat"), topic=st.get("topic"), batch=[], batch_at=st.get("batch_at"))
    if not batch:
        return
    lines = ["🗄 <b>اتخزن %d ملف في الأرشيف:</b>" % len(batch)]
    for it in batch[:BATCH_MAX]:
        lines.append("• <code>%s</code> %s" % (it["code"], esc(short(it["name"], 40))))
    ids = [it["id"] for it in batch]
    tk = mk_token(uid, {"b": ids})
    if note:
        lines.append(note)
    ctx.send(st.get("chat"), "\n".join(lines),
             kb([b("✅ تم", "ad", tk, "arcd"), b("➕ كمّل", "ad", tk, "arcq"),
                 b("🔗 اعمل رابط للكل", "ad", tk, "arcb")],
                [b("↩️ الأرشيف", "ad", mk_token(uid), "arc")]))


def _fire(ctx, uid):
    """شغّل المؤقّت: لو الدفعة سكتت فعلاً اجلب الرسالة المجمّعة."""
    with _tlock:
        _timers.pop(uid, None)
    st = ctx.get_state(uid)
    if st and st["k"] == "ad_store" and st.get("batch") and time.time() - st.get("batch_at", 0) >= BATCH_DELAY - 0.3:
        _finalize(ctx, uid)


def post_index_part(ctx):
    """2.7.0: يبعت فهرس الأرشيف JSON لتوبيك النسخ جنب النسخة الاحتياطية (خطة إنقاذ مستقلة عن القاعدة)."""
    if not enabled(ctx):
        return False
    tid = topic_id(ctx, "backup")
    if not tid:
        return False
    data = json.dumps(index_data(), ensure_ascii=False, indent=1).encode("utf-8")

    def fn(client):
        try:
            return client.call("sendDocument",
                               {"chat_id": gid(ctx), "message_thread_id": tid, "caption": "📇 فهرس الأرشيف"},
                               files={"document": ("archive_index.json", data, "application/json")})
        except TGError as e:
            log.warning("index part failed: %s", e)
            return None
    ctx.sq.put(Job(fn=fn))
    return True


def screen(ctx, ev):
    counts = {r["kind"]: r["n"] for r in db.qa("SELECT kind, COUNT(*) n FROM media_store GROUP BY kind")}
    t = mk_token(ev.user_id)
    if not enabled(ctx):
        ev.show("🗄 <b>الأرشيف</b>\nجروب التخزين لسه مش متظبط. اعمل جروب بتوبيكات (Supergroup مع Topics)، "
                "ضيف البوت أدمن، وابعت /id جوه الجروب عشان يطلع لك رقمه، وحطه في bot_config.json تحت "
                "<code>storage_group_id</code>.", kb(admin._bk(ev.user_id, "bk", "↩️ النسخ الاحتياطي")))
        return
    lines = ["🗄 <b>الأرشيف</b> (جروب التخزين)", "التوبيكات:"]
    for kind, name in TOPICS:
        lines.append("• %s: %d ملف" % (name, counts.get(kind, 0)))
    per_topic = {r["topic_id"]: r["n"] for r in db.qa("SELECT topic_id, COUNT(*) n FROM media_store GROUP BY topic_id")}
    custom = db.qa("SELECT thread_id, name FROM store_topics WHERE kind='custom'")
    for r in custom:
        lines.append("• 📁 %s: %d ملف" % (esc(r["name"]), per_topic.get(r["thread_id"], 0)))
    rows = [[b("📤 رفع ملف للأرشيف", "ad", t, "arcu"), b("📚 آخر الملفات", "ad", t, "arcl")],
            [b("🔗 روابط المشاركة", "ad", t, "ars"), b("➕ توبيك مخصص", "ad", t, "arcn")]]
    for r in custom[:8]:
        rows.append([b("📤 رفع إلى %s" % esc(r["name"]), "ad", t, "arcc:%d" % r["thread_id"])])
    rows.append([b("📤 تصدير الفهرس", "ad", t, "arce"), b("📥 استرجاع فهرس", "ad", t, "arci")])
    rows.append([b("➕ ملف من رابط رسالة", "ad", t, "arcf"), b("🔄 تحديث رقم الجروب", "ad", t, "arcw")])
    rows.append(admin._bk(ev.user_id, "bk", "↩️ النسخ الاحتياطي"))
    r = db.q1("SELECT COUNT(*) FROM media_store WHERE kind<>'backup'")
    lines.append("\nإجمالي الملفات المؤرشفة: %d" % (r[0] or 0))
    ev.show("\n".join(lines), kb(*rows))


def start_upload(ctx, ev, topic=None):
    """2.7.0: وضع الرفع المتتابع — ابعت الملفات ورا بعض، والبوت بيرد برسالة واحدة مجمّعة."""
    st = ctx.set_state(ev.user_id, "ad_store", ev.chat_id, topic=topic, batch=[], batch_at=time.time())
    st["exp"] = now() + 600          # سكون 10 دقايق = خروج تلقائي
    t = mk_token(ev.user_id)
    ev.send("🗄 ابعت الملفات دلوقتي (صورة / صوت / فيديو / أي ملف، وحتى ألبوم)."
            "\nبخزّنهم كلهم وبعتلك رسالة واحدة بالأكواد. لحد %d ملف في الدفعة." % BATCH_MAX,
            kb([b("⬅️ إلغاء الرفع", "ad", t, "arcx"), b("✅ خلصت الرفع", "ad", t, "arcd")]))


def cancel_upload(ctx, ev):
    """إلغاء وضع الرفع (مخرج واضح من أي شاشة رفع)."""
    st = ctx.get_state(ev.user_id)
    with _tlock:
        tm = _timers.pop(ev.user_id, None)
        if tm:
            tm.cancel()
    if st and st["k"] == "ad_store" and st.get("batch"):
        _finalize(ctx, ev.user_id, "⬅️ الرفع اتلغى.")     # الأكواد اتخزنت خلاص، نظهرها
    ctx.clear_state(ev.user_id)
    ev.show("تمام، اتلغى وضع الرفع.", kb([b("↩️ الأرشيف", "ad", mk_token(ev.user_id), "arc"),
                                            b("📋 القائمة", "mn", mk_token(ev.user_id), "home")]))


def finish_upload(ctx, ev, data=None):
    """«✅ تم»: يقفل الدفعة اللي لسه ويرجّع للأرشيف."""
    st = ctx.get_state(ev.user_id)
    if st and st["k"] == "ad_store" and st.get("batch"):
        _finalize(ctx, ev.user_id, "✅ تم.")
    ctx.clear_state(ev.user_id)
    ev.show("✅ خلصنا الرفع — الملفات كلها في الأرشيف.",
            kb([b("↩️ الأرشيف", "ad", mk_token(ev.user_id), "arc"),
                b("📋 القائمة", "mn", mk_token(ev.user_id), "home")]))


def continue_upload(ctx, ev):
    """«➕ كمّل»: الوضع شغال أصلاً — بس تأكيد لطيف."""
    ev.answer("كمّل رفع، الباب مفتوح 👌")


def bundle_from_batch(ctx, ev, data):
    """«🔗 اعمل رابط للكل»: رابط واحد لكل ملفات الدفعة الأخيرة."""
    ids = [int(i) for i in (data.get("b") or [])]
    if not ids:
        ev.show("مفيش دفعة أخيرة.", kb([b("↩️ الأرشيف", "ad", mk_token(ev.user_id), "arc")]))
        return
    _ = create_bundle(ctx, ev, ids, "دفعة أرشيف")


def list_files(ctx, ev, page=0):
    rows = db.qa("SELECT * FROM media_store WHERE kind<>'backup' ORDER BY id DESC LIMIT 12 OFFSET ?", (page * 12,))
    if not rows:
        ev.show("الأرشيف فاضي لسه.", kb(admin._bk(ev.user_id, "arc", "↩️ الأرشيف")))
        return
    t = mk_token(ev.user_id)
    kb_rows = [[b("%s %s" % (r["code"], esc(short(r["name"] or r["kind"]))), "ad", t, "arcg:%d" % r["id"])]
               for r in rows]
    if rows:
        kb_rows.append([b("▶️ المزيد", "ad", t, "arcl:%d" % (page + 1))])
    kb_rows.append(admin._bk(ev.user_id, "arc", "↩️ الأرشيف"))
    ev.show("📚 <b>آخر الملفات</b> (صفحة %d)" % (page + 1), kb(*kb_rows))


KIND_ICON = {"image": "🖼", "audio": "🎧", "video": "🎬", "doc": "📄", "backup": "💾"}


def _hsize(n):
    if not n:
        return "—"
    for unit in ("بايت", "ك.ب", "م.ب"):
        if n < 1024:
            return "%d %s" % (n, unit)
        n /= 1024
    return "%d ج.ب" % n


def file_screen(ctx, ev, sid):
    """تفاصيل ملف مؤرشف: الإرسال، الاسم، الرابط الدائم، المشاركة، الحذف."""
    r = db.q1("SELECT * FROM media_store WHERE id=? AND kind<>'backup'", (sid,))
    if not r:
        ev.show("الملف مش موجود (اتحذف غالباً).", kb(admin._bk(ev.user_id, "arc", "↩️ الأرشيف")))
        return
    t = mk_token(ev.user_id, {"f": sid})
    topic = _topic_row(None, r["topic_id"]) or {"name": "—"}
    lib = db.q1("SELECT COUNT(*) n FROM lib_files WHERE media_id=?", (sid,))[0]
    lines = ["%s <b>%s</b> — %s" % (KIND_ICON.get(r["kind"], "📄"), r["code"], esc(r["name"] or "")),
             "النوع: %s • الحجم: %s" % (r["kind"], _hsize(r["size"])),
             "التوبيك: %s" % esc(topic["name"] or "—")]
    if lib:
        lines.append("📎 منشور في المكتبة (%d قسم)" % lib)
    if r["caption"]:
        lines.append("الوصف: %s" % esc(short(r["caption"], 120)))
    if r["link"]:
        lines.append("\n🔗 <b>رابط الجروب الدائم:</b>\n%s" % r["link"])   # للأدمن بس — ما يتبعتش لطلبة
    rows = [[b("📤 ابعتني", "ad", t, "arcs:%d" % sid), b("🔗 رابط مشاركة", "ad", t, "arso:%d" % sid)],
            [b("✏️ الاسم", "ad", t, "arcm:%d" % sid), b("🗑 حذف", "ad", t, "arck:%d" % sid)],
            [b("📎 انشر للمكتبة", "ad", t, "arcp:%d" % sid)]]
    rows.append(admin._bk(ev.user_id, "arc", "↩️ الأرشيف"))
    ev.show("\n".join(lines), kb(*rows))


def fetch(ctx, ev, sid):
    r = db.q1("SELECT * FROM media_store WHERE id=? AND kind<>'backup'", (sid,))
    if not r:
        ev.send("الملف مش موجود.")
        return
    send_stored(ctx, ev.chat_id, r)
    t = mk_token(ev.user_id, {"f": sid})
    ev.send("📤 ببعتلك <code>%s</code>" % r["code"],
            kb(admin._bk(ev.user_id, "arc", "↩️ الأرشيف")))


def delete_file(ctx, ev, sid, sure=False):
    """حذف ملف من الأرشيف: بيشيل نشره في المكتبة ويلغي روابط المشاركة اللي فيه."""
    r = db.q1("SELECT * FROM media_store WHERE id=? AND kind<>'backup'", (sid,))
    if not r:
        ev.show("الملف مش موجود أصلاً.", kb(admin._bk(ev.user_id, "arc", "↩️ الأرشيف")))
        return
    if not sure:
        t = mk_token(ev.user_id, {"f": sid})
        ev.show("🗑 تحذف <b>%s</b>؟ متأكد؟\nالحذف بيشيله من المكتبة ويلغي روابط المشاركة اللي عليه."
                % esc(r["code"]),
                kb([b("✅ احذف", "ad", t, "arck:%d:y" % sid), b("إلغاء", "ad", t, "arcg:%d" % sid)]))
        return
    n = 0
    for lr in db.qa("SELECT code, file_ids FROM share_links WHERE revoked=0"):
        if sid in json.loads(lr["file_ids"]):
            db.ex("UPDATE share_links SET revoked=1 WHERE code=?", (lr["code"],))
            n += 1
    with db.tx():
        db.ex("DELETE FROM lib_files WHERE media_id=?", (sid,))
        db.ex("DELETE FROM media_store WHERE id=?", (sid,))
    ev.show("🗑 اتحذف %s (اتلغى معاه %d رابط مشاركة)." % (esc(r["code"]), n),
            kb(admin._bk(ev.user_id, "arc", "↩️ الأرشيف")))


def rename_start(ctx, ev, sid):
    r = db.q1("SELECT * FROM media_store WHERE id=? AND kind<>'backup'", (sid,))
    if not r:
        ev.show("الملف مش موجود.", kb(admin._bk(ev.user_id, "arc", "↩️ الأرشيف")))
        return
    ctx.set_state(ev.user_id, "ad_arcname", ev.chat_id, sid=sid)
    ev.send("✏️ اكتب اسم العرض الجديد للملف <code>%s</code>:" % r["code"],
           kb([b("⬅️ إلغاء", "ad", mk_token(ev.user_id, {"f": sid}), "arcg:%d" % sid)]))


def rename_done(ctx, ev, text):
    st = ctx.get_state(ev.user_id)
    sid = (st or {}).get("sid")
    name = text.strip()[:200]
    if not sid or not name:
        ev.send("الاسم فاضي أو الملف مش موجود.")
        return
    db.ex("UPDATE media_store SET name=? WHERE id=?", (name, sid))
    ctx.clear_state(ev.user_id)
    file_screen(ctx, ev, sid)


# ------------------------------------------------------------ روابط المشاركة
def bot_link(ctx, payload):
    return "https://t.me/%s?start=%s" % (ctx.username or "BOT", payload)


def create_link(ctx, ids, kind="bundle", title="", by=None, audience="all", protect=0,
                expires_at=None, max_uses=None):
    """رابط مشاركة جديد (كود عشوائي غير قابل للتخمين)."""
    code = secrets.token_urlsafe(6)
    db.ex("""INSERT INTO share_links(code,kind,file_ids,title,created_by,created_at,expires_at,max_uses,
              revoked,uses,audience,protect) VALUES(?,?,?,?,?,?,?,?,0,0,?,?)""",
          (code, kind, json.dumps([int(i) for i in ids]), title or "", by, now(),
           int(expires_at) if expires_at else None, int(max_uses) if max_uses else 0, audience, 1 if protect else 0))
    return db.q1("SELECT * FROM share_links WHERE code=?", (code,))


def file_share_link(ctx, ev, sid):
    """رابط مشاركة لملف واحد (يعيد استعمال الموجود)."""
    r = db.q1("SELECT * FROM media_store WHERE id=? AND kind<>'backup'", (sid,))
    if not r:
        ev.show("الملف مش موجود.", kb(admin._bk(ev.user_id, "arc", "↩️ الأرشيف")))
        return
    for lr in db.qa("SELECT * FROM share_links WHERE kind='file' AND revoked=0"):
        if json.loads(lr["file_ids"]) == [sid]:
            link_screen(ctx, ev, lr["code"])
            return
    lr = create_link(ctx, [sid], "file", r["name"] or r["code"], by=ev.user_id)
    link_screen(ctx, ev, lr["code"])


def create_bundle(ctx, ev, ids, title=""):
    """رابط واحد لمجموعة ملفات (كلها غير النسخ الاحتياطية)."""
    ids = [int(i) for i in ids]
    rows = db.qa("SELECT id, kind FROM media_store WHERE kind<>'backup'")
    ok = [i for i in ids if i in {r["id"] for r in rows}]
    if not ok:
        ev.show("مفيش ملفات صالحة للرابط ده.", kb(admin._bk(ev.user_id, "arc", "↩️ الأرشيف")))
        return
    lr = create_link(ctx, ok, "bundle", title, by=ev.user_id)
    link_screen(ctx, ev, lr["code"])


def link_status(r):
    if r["revoked"]:
        return "⛔ ملغي"
    if r["expires_at"] and r["expires_at"] < now():
        return "⏰ منتهي"
    if r["max_uses"] and r["uses"] >= r["max_uses"]:
        return "🔒 خلصت استعمالاته"
    return "✅ شغال"


def links_screen(ctx, ev, page=0):
    rows = db.qa("SELECT * FROM share_links ORDER BY created_at DESC LIMIT 10 OFFSET ?", (page * 10,))
    t = mk_token(ev.user_id)
    if not rows:
        ev.show("🔗 <b>روابط المشاركة</b>\nلسه مفيش روابط. اعملها من شاشة أي ملف (🔗 رابط مشاركة) "
                "أو من رسالة دفعة الرفع (🔗 اعمل رابط للكل).",
                kb(admin._bk(ev.user_id, "arc", "↩️ الأرشيف")))
        return
    kb_rows = [[b("🔗 %s · %d فتح · %s" % (r["code"][:10], r["uses"], link_status(r)), "ad", t, "arsi:%s" % r["code"])]
               for r in rows]
    nav = []
    if page > 0:
        nav.append(b("◀️", "ad", t, "ars:%d" % (page - 1)))
    if len(rows) == 10:
        nav.append(b("▶️", "ad", t, "ars:%d" % (page + 1)))
    if nav:
        kb_rows.append(nav)
    kb_rows.append(admin._bk(ev.user_id, "arc", "↩️ الأرشيف"))
    ev.show("🔗 <b>روابط المشاركة</b> (صفحة %d)" % (page + 1), kb(*kb_rows))


def link_screen(ctx, ev, code):
    r = db.q1("SELECT * FROM share_links WHERE code=?", (code,))
    if not r:
        ev.show("الرابط مش موجود.", kb(admin._bk(ev.user_id, "ars", "↩️ الروابط")))
        return
    t = mk_token(ev.user_id, {"c": code})
    files = json.loads(r["file_ids"])
    lines = ["🔗 <b>رابط مشاركة</b>", "<code>%s</code>" % bot_link(ctx, "f" + code)]
    if r["title"]:
        lines.append("العنوان: %s" % esc(r["title"]))
    lines.append("الملفات: %d • الفتحات: %d" % (len(files), r["uses"]))
    lines.append("الجمهور: %s • الحماية من التحويل: %s" %
                 ("أي حد معاه الرابط" if r["audience"] == "all" else "طلبة البوت بس",
                  "مفعّلة" if r["protect"] else "مقفولة"))
    if r["expires_at"]:
        lines.append("ينتهي: %s" % _fmt_date(r["expires_at"]))
    if r["max_uses"]:
        lines.append("حد الفتحات: %d" % r["max_uses"])
    lines.append("الحالة: %s" % link_status(r))
    rows = [[urlb("📤 شارك الرابط", "https://t.me/share/url?url=" + quote(bot_link(ctx, "f" + code), safe=""))]]
    if r["revoked"]:
        rows.append([b("♻️ فعّل تاني", "ad", t, "arsr:%s" % code)])
    else:
        rows.append([b("⛔ إلغاء الرابط", "ad", t, "arsx:%s" % code)])
    rows.append([b("⚙️ إعدادات", "ad", t, "arsd:%s" % code)])
    rows.append([b("↩️ الروابط", "ad", t, "ars:0"), b("↩️ الأرشيف", "ad", t, "arc")])
    ev.show("\n".join(lines), kb(*rows))


def link_settings(ctx, ev, code):
    r = db.q1("SELECT * FROM share_links WHERE code=?", (code,))
    if not r:
        ev.show("الرابط مش موجود.", kb(admin._bk(ev.user_id, "ars", "↩️ الروابط")))
        return
    t = mk_token(ev.user_id, {"c": code})
    rows = [[b("الصلاحية: %s" % ("بلا نهاية" if not r["expires_at"] else _fmt_date(r["expires_at"])),
               "ad", t, "arst:%s:e" % code),
             b("حد الفتحات: %s" % ("بلا" if not r["max_uses"] else str(r["max_uses"])), "ad", t, "arst:%s:m" % code)],
            [b("الجمهور: %s" % ("أي حد" if r["audience"] == "all" else "طلبة البوت"), "ad", t, "arst:%s:a" % code),
             b("الحماية: %s" % ("✅" if r["protect"] else "❌"), "ad", t, "arst:%s:p" % code)]]
    rows.append([b("↩️ الرابط", "ad", t, "arsi:%s" % code)])
    ev.show("⚙️ <b>إعدادات الرابط</b> <code>%s</code>\nدوس على أي إعداد عشان تتقلب قيمته." % code[:10],
            kb(*rows))


def link_toggle(ctx, ev, code, what):
    r = db.q1("SELECT * FROM share_links WHERE code=?", (code,))
    if not r:
        ev.show("الرابط مش موجود.", kb(admin._bk(ev.user_id, "ars", "↩️ الروابط")))
        return
    if what == "e":          # الصلاحية: بلا ← يوم ← أسبوع ← بلا
        cur = r["expires_at"]
        new = now() + 86400 if not cur else (None if cur - now() > 2 * 86400 else now() + 7 * 86400)
        db.ex("UPDATE share_links SET expires_at=? WHERE code=?", (new, code))
    elif what == "m":        # حد الفتحات: بلا ← 10 ← 100 ← بلا
        cur = r["max_uses"]
        new = 10 if not cur else (None if cur > 10 else 100)
        db.ex("UPDATE share_links SET max_uses=? WHERE code=?", (new, code))
    elif what == "a":
        db.ex("UPDATE share_links SET audience=? WHERE code=?",
              ("students" if r["audience"] == "all" else "all", code))
    elif what == "p":
        db.ex("UPDATE share_links SET protect=1-protect WHERE code=?", (code,))
    link_settings(ctx, ev, code)


def link_revoke(ctx, ev, code, sure=False):
    r = db.q1("SELECT * FROM share_links WHERE code=?", (code,))
    if not r:
        ev.show("الرابط مش موجود.", kb(admin._bk(ev.user_id, "ars", "↩️ الروابط")))
        return
    if not sure:
        t = mk_token(ev.user_id, {"c": code})
        ev.show("متأكد إنك عايز تلغي الرابط ده؟ اللي معاه الرابط مش هيقدر يفتحه تاني.",
                kb([b("✅ ألغيه", "ad", t, "arsx:%s:y" % code), b("إلغاء", "ad", t, "arsi:%s" % code)]))
        return
    db.ex("UPDATE share_links SET revoked=1 WHERE code=?", (code,))
    ev.answer("اتلغى ✅")
    link_screen(ctx, ev, code)


def link_renew(ctx, ev, code):
    db.ex("UPDATE share_links SET revoked=0 WHERE code=?", (code,))
    link_screen(ctx, ev, code)


def get_link(code):
    """يرجّع الرابط لو صالح للفتح (مش ملغي/منتهي/مخلص)."""
    r = db.q1("SELECT * FROM share_links WHERE code=?", (code or "",))
    if not r or r["revoked"]:
        return None
    if r["expires_at"] and r["expires_at"] < now():
        return None
    if r["max_uses"] and r["uses"] >= r["max_uses"]:
        return None
    return r


def open_link(ctx, ev, code, known=True):
    """/start f&lt;code&gt;: استقبال ملفات الرابط. يرجّع رسالة ودّية لو الرابط خلص."""
    L = i18n.lang_of(ev.user_id)
    r = get_link(code)
    if not r:
        ev.send(i18n.t("sl.expired", L))
        return
    if r["audience"] == "students" and not known:
        ev.send(i18n.t("sl.students_only", L))
        return
    ids = json.loads(r["file_ids"])
    files, missing = [], 0
    for i in ids:
        row = db.q1("SELECT * FROM media_store WHERE id=? AND kind<>'backup'", (i,))
        if row:
            files.append(row)
        else:
            missing += 1
    if not files:
        ev.send(i18n.t("sl.gone", L))
        return
    extra = {"protect_content": True} if r["protect"] else None
    if len(files) == 1:
        send_stored(ctx, ev.chat_id, files[0], extra)
    else:
        _send_many(ctx, ev.chat_id, files, extra)
    db.ex("UPDATE share_links SET uses=uses+1 WHERE code=?", (r["code"],))
    db.ex("INSERT INTO share_opens(code,user_id,opened_at) VALUES(?,?,?)", (r["code"], ev.user_id, now()))
    lines = [i18n.t("sl.done", L, n=len(files))]
    if r["title"]:
        lines.append(i18n.t("sl.title", L, t=esc(r["title"])))
    if missing:
        lines.append(i18n.t("sl.missing", L, n=missing))
    ev.send("\n".join(lines), kb([b(i18n.t("menu.library", L), "lib", mk_token(ev.user_id), "root"),
                                  b(i18n.t("menu.home", L), "mn", mk_token(ev.user_id), "home")]))


def _send_many(ctx, chat_id, files, extra=None):
    """إرسال مجموعة ملفات: متجانسة وصغيرة → sendMediaGroup، وإلا تباعاً بالترتيب."""
    kinds = {f["kind"] for f in files}
    if 2 <= len(files) <= 10 and len(kinds) == 1 and files[0]["kind"] in ("image", "video", "audio", "doc"):
        media = [{"type": FIELD.get(f["kind"], "document"), "media": f["file_id"]} for f in files]
        p = {"chat_id": chat_id, "media": media}
        if extra:
            p.update(extra)
        ctx.sq.put(Job("sendMediaGroup", p, chat_id=chat_id))
        return
    for f in files:      # مختلطة أو كتير: واحدة واحدة بالترتيب
        send_stored(ctx, chat_id, f, extra)


def _fmt_date(ts):
    import time as _t
    return _t.strftime("%Y-%m-%d %H:%M", _t.localtime(ts))


# ------------------------------------------------------------ الفهرس (إنقاذ الأرشيف)
def index_data():
    """الفهرس الكامل: كل اللي محتاجه تعيد بناء media_store لو القاعدة اتمسحت."""
    files = []
    for r in db.qa("SELECT * FROM media_store ORDER BY id"):
        files.append({"id": r["id"], "code": r["code"], "kind": r["kind"], "name": r["name"], "size": r["size"],
                      "mime": r["mime"], "caption": r["caption"], "topic_id": r["topic_id"],
                      "chat_id": r["chat_id"], "message_id": r["message_id"], "file_id": r["file_id"],
                      "file_unique_id": r["file_unique_id"], "link": r["link"], "created_at": r["created_at"],
                      "published": db.q1("SELECT 1 FROM lib_files WHERE media_id=?", (r["id"],)) is not None})
    return {"version": 1, "exported_at": now(), "files": files}


def export_index(ctx, ev):
    idx = index_data()
    data = json.dumps(idx, ensure_ascii=False, indent=1).encode("utf-8")
    ev.send("📤 ببعتلك فهرس الأرشيف كامل (%d ملف). خليه في مكان أمين: بيهرب لو القاعدة اتمسحت." % len(idx["files"]))
    ctx.sq.put(Job("sendDocument", {"chat_id": ev.chat_id},
                   files={"document": ("archive_index.json", data, "application/json")}, chat_id=ev.chat_id))


def import_start(ctx, ev):
    ctx.set_state(ev.user_id, "ad_arcidx", ev.chat_id)
    ev.send("📥 ابعت دلوقتي ملف <code>archive_index.json</code> اللي صدّرته قبل كده.",
            kb([b("⬅️ إلغاء", "ad", mk_token(ev.user_id), "arc")]))


def import_index(ctx, ev, m):
    """استرجاع الفهرس من ملف: يعيد بناء صفوف media_store (من غير تكرار)."""
    f = m.get("document") or {}
    try:
        data = ctx.client.get_file_bytes(f.get("file_id"), 20 * 1024 * 1024)
    except Exception as e:
        ev.send("⚠️ مقدرتش أنزّل الملف (%s)." % esc(str(e)))
        return
    try:
        idx = json.loads(data.decode("utf-8"))
        files = idx["files"]
    except Exception:
        ev.send("⚠️ الملف ده مش فهرس أرشيف صالح.")
        return
    n = 0
    with db.tx():
        for it in files:
            if not it.get("code") or db.q1("SELECT 1 FROM media_store WHERE code=?", (it["code"],)):
                continue
            # نحافظ على نفس الـ id الأصلي عشان روابط المشاركة والمكتبة (بيشاوروا على id) يفضلوا شغالين
            db.ex("""INSERT INTO media_store(id,code,kind,topic_id,message_id,file_id,file_unique_id,name,size,
                     mime,caption,admin_id,created_at,chat_id,link) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (it.get("id"), it["code"], it.get("kind"), it.get("topic_id"), it.get("message_id"),
                   it.get("file_id"), it.get("file_unique_id"), it.get("name"), it.get("size"), it.get("mime"),
                   it.get("caption"), ev.user_id, it.get("created_at"), it.get("chat_id"), it.get("link")))
            n += 1
    ctx.clear_state(ev.user_id)
    ev.send("✅ اتضاف %d ملف من الفهرس (اللي موجودين عدّينا بنفس أكوادهم)." % n,
            kb(admin._bk(ev.user_id, "arc", "↩️ الأرشيف")))


LINK_RE = re.compile(r"t\.me/c/(\d+)(?:/(\d+))?/(\d+)")


def add_from_link_start(ctx, ev):
    ctx.set_state(ev.user_id, "ad_arcf", ev.chat_id)
    ev.send("➕ الصق رابط الرسالة من جروب التخزين (شكله: <code>https://t.me/c/…/…/…</code>)."
            "\nهربطها بكود مرجعي جوه الأرشيف.",
            kb([b("⬅️ إلغاء", "ad", mk_token(ev.user_id), "arc")]))


def add_from_link(ctx, ev, text):
    """ربط رسالة موجودة في الجروب بالأرشيف: بينسخها لتوبيكها ويسجلها بكود."""
    m = LINK_RE.search(text or "")
    if not m:
        ev.send("⚠️ مش شايف رابط صحيح. لازم يبدأ بـ t.me/c/ ورقم الجروب.")
        return
    cid = int("-100" + m.group(1))
    tid = int(m.group(2)) if m.group(2) else None
    mid = int(m.group(3))
    try:
        res = ctx.client.call("copyMessage", {"chat_id": gid(ctx), "message_thread_id": tid,
                                              "from_chat_id": cid, "message_id": mid})
    except TGError as e:
        ev.send("⚠️ تليجرام رفض: %s" % esc(e.desc or e.code))
        return
    kind = "doc"
    for k, fld in (("image", "photo"), ("audio", "audio"), ("video", "video"), ("doc", "document")):
        if fld in (res or {}):
            kind = k
            break
    fid = _file_id_of(kind, res)
    code = "%s-%s" % (CODE.get(kind, "FIL"), secrets.token_hex(2).upper())
    with db.tx():
        db.ex("""INSERT INTO media_store(code,kind,topic_id,message_id,file_id,file_unique_id,name,size,caption,
                 admin_id,created_at,chat_id,link) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (code, kind, tid, res.get("message_id"), fid, (res or {}).get("file_unique_id"),
               "من رابط رسالة", None, "", ev.user_id, now(), gid(ctx),
               tme_link(gid(ctx), tid, res.get("message_id"))))
    ctx.clear_state(ev.user_id)
    ev.send("🗄 اتسجّل بالكود <code>%s</code>" % code, kb(admin._bk(ev.user_id, "arc", "↩️ الأرشيف")))


def update_gid_start(ctx, ev):
    ctx.set_state(ev.user_id, "ad_arcgid", ev.chat_id)
    ev.send("🔄 ابعت رقم الجروب الجديد (بصيغة -100… أو زي ما ظهرلك من /id)."
            "\nهعيد بناء روابط كل الملفات المؤرشفة بالرقم الجديد.",
            kb([b("⬅️ إلغاء", "ad", mk_token(ev.user_id), "arc")]))


def update_gid(ctx, ev, text):
    s = (text or "").strip().lstrip()
    try:
        g = int(s)
    except ValueError:
        ev.send("⚠️ الرقم مش مفهوم. ابعت الرقم زي ما ظهر من /id.")
        return
    if g > 0:
        g = int("-100" + str(g))       # الرقم من غير شرطة سالبة؟ نضيف بادئة الجروب
    if g > -1000:
        ev.send("⚠️ الرقم شكله مش رقم جروب. جرب تاني أو اسأل /id جوه الجروب.")
        return
    n = recalc_links(ctx, g)
    ctx.clear_state(ev.user_id)
    ev.send("✅ اتحدّثت روابط %d ملف بالجروب الجديد." % n,
            kb(admin._bk(ev.user_id, "arc", "↩️ الأرشيف")))


def short(s, n=30):
    return s if len(s) <= n else s[:n - 1] + "…"
