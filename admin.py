# -*- coding: utf-8 -*-
"""لوحة الأدمن: الصلاحيات، الرفع، التعديل، الصور، التقارير، الطلاب، البث، الإعدادات."""
import csv
import hashlib
import hmac
import io
import json
import logging
import os
import re
import threading
import zipfile

import backup
import config
import db
import importer
import quiz
from plugins import registry
import tree
import undo
from tg import Job, TGError
from ui import b, kb, mk_token
from util import csv_safe, esc, fmt_ts, norm_search, now, short

log = logging.getLogger("admin")

PERM_LABELS = {"upload": "رفع وتعديل", "reports": "التقارير", "broadcast": "البث",
               "backup": "النسخ الاحتياطي", "progress": "الطلاب", "admins": "الأدمنز والإعدادات"}


import adminx  # noqa: E402  (آخر الاستيرادات: بيستخدم دوال من هنا وقت التشغيل بس)


def need(ctx, ev, perm):
    if not ev.private:
        return False
    if db.has_perm(ev.user_id, perm):
        return True
    ev.send("⛔ مش معاك صلاحية (%s)." % perm)
    return False


def _bk(uid, extra="pn", label="↩️ لوحة الأدمن"):
    return [b(label, "ad", mk_token(uid), extra)]


# ------------------------------------------------------------ أول أدمن وأوامر الصلاحيات
def claim_admin(ctx, ev, code):
    if not ev.private:
        return
    ctx.admin_fail[:] = [t for t in ctx.admin_fail if t > now() - 600]
    if len(ctx.admin_fail) >= 10:
        return
    if not ctx.admin_code:
        ev.send("مفيش كود أدمن شغال دلوقتي.")
        return
    if not hmac.compare_digest(ctx.admin_code[0].encode(), code.strip().encode()):
        ctx.admin_fail.append(now())
        ev.send("الكود غلط.")
        return
    with db.tx():
        db.ex("INSERT OR IGNORE INTO admins(user_id,granted_by,created_at) VALUES(?,?,?)", (ev.user_id, ev.user_id, now()))
        for p in config.PERMS:
            db.ex("INSERT OR IGNORE INTO admin_perms(user_id,perm) VALUES(?,?)", (ev.user_id, p))
    ctx.admin_code[:] = []
    ev.send("✅ بقيت الأدمن ومعاك كل الصلاحيات. افتح /menu ← لوحة الأدمن.")
    _resync_commands(ctx)


def _resync_commands(ctx):
    """2.4.2: بعد أي تغيير في الأدمنز نحدّث قايمة / في تليجرام (في خيط عشان ما نعطّلش الرد)."""
    import commands_menu
    threading.Thread(target=commands_menu.sync, args=(ctx.client,), daemon=True, name="cmdsync").start()


def cmd_grant(ctx, ev, args):
    if not need(ctx, ev, "admins"):
        return
    parts = args.split()
    try:
        uid = int(parts[0])
        perms = [p for p in parts[1].replace("،", ",").split(",") if p]
    except (IndexError, ValueError):
        ev.send("الاستخدام: /grant <user_id> <perm,perm>\nالصلاحيات: " + ", ".join(p for p in config.PERMS if p != "admins"))
        return
    bad = [p for p in perms if p not in config.PERMS or p == "admins"]
    if bad or not perms:
        ev.send("صلاحية غير مسموحة: %s (admins ما بتتمنحش بالأمر)" % esc(",".join(bad) or "-"))
        return
    with db.tx():
        db.ex("INSERT OR IGNORE INTO admins(user_id,granted_by,created_at) VALUES(?,?,?)", (uid, ev.user_id, now()))
        for p in perms:
            db.ex("INSERT OR IGNORE INTO admin_perms(user_id,perm) VALUES(?,?)", (uid, p))
    ev.send("✅ اتمنح %d: %s" % (uid, ", ".join(perms)))
    _resync_commands(ctx)


def cmd_revoke(ctx, ev, args):
    if not need(ctx, ev, "admins"):
        return
    parts = args.split()
    try:
        uid = int(parts[0])
    except (IndexError, ValueError):
        ev.send("الاستخدام: /revoke <user_id> [perm,perm]  (من غير perm = سحب الكل)")
        return
    perms = [p for p in parts[1].replace("،", ",").split(",") if p] if len(parts) > 1 else list(config.PERMS)
    with db.tx():
        if "admins" in perms and db.has_perm(uid, "admins"):
            others = db.q1("SELECT COUNT(*) FROM admin_perms WHERE perm='admins' AND user_id<>?", (uid,))[0]
            if others == 0:
                ev.send("⛔ ده آخر أدمن معاه صلاحية admins. مينفعش تتسحب.")
                return
        for p in perms:
            db.ex("DELETE FROM admin_perms WHERE user_id=? AND perm=?", (uid, p))
        if not db.q1("SELECT 1 FROM admin_perms WHERE user_id=?", (uid,)):
            db.ex("DELETE FROM admins WHERE user_id=?", (uid,))
    ev.send("✅ اتسحب من %d: %s" % (uid, ", ".join(perms)))
    _resync_commands(ctx)


# ------------------------------------------------------------ اللوحة
def panel(ctx, ev):
    """2.7.0: اللوحة مقسّمة مجموعات (شجرة: شاشة واحدة في المرة) — كل زرار قديم لسه شغال جوه مجموعته."""
    if not ev.private or not db.is_admin(ev.user_id):
        return
    t = mk_token(ev.user_id)
    has = lambda p: db.has_perm(ev.user_id, p)
    rows = []
    if has("upload"):
        rows.append([b("➕ الأسئلة والاختبارات", "ad", t, "gq")])
    rows.append([b("📎 المكتبة", "ad", t, "lib:0")])
    if has("progress") or has("reports"):
        rows.append([b("👥 الطلاب والتقارير", "ad", t, "gu")])
    if has("backup"):
        rows.append([b("💾 نسخ وأرشيف", "ad", t, "gb")])
    if has("admins") or has("broadcast"):
        rows.append([b("⚙️ إعدادات وأدمنز", "ad", t, "gs")])
    rows.append([b("📋 القائمة", "mn", t, "home")])
    c = db.q1("SELECT SUM(active) a, COUNT(*) n FROM questions WHERE owner_id=0")
    ev.show("🛠 <b>لوحة الأدمن</b>\nالأسئلة: %d (فعّال %d)" % (c["n"] or 0, c["a"] or 0), kb(*rows))


def _a_gq(ctx, ev, arg, data):
    """➕ الأسئلة والاختبارات: رفع، تعديل، عمليات جماعية، تصنيف، صور، جودة، الاختبارات."""
    t = mk_token(ev.user_id)
    nimg = db.q1("SELECT COUNT(*) FROM questions q WHERE needs_image=1 AND NOT EXISTS "
                 "(SELECT 1 FROM question_images i WHERE i.question_id=q.id)")[0]
    rows = [[b("➕ رفع أسئلة", "ad", t, "up"), b("✏️ تعديل سؤال", "ad", t, "ed")],
            [b("🧰 عمليات جماعية", "ad", t, "bkp"), b("📂 التصنيف", "ad", t, "tr:0")],
            [b("📝 الاختبارات", "ad", t, "zl"), b("🖼 محتاجة صورة (%d)" % nimg, "ad", t, "ig")]]
    if db.has_perm(ev.user_id, "reports"):
        rows.append([b("📈 جودة الأسئلة", "ad", t, "qa")])
    rows.append(_bk(ev.user_id))
    ev.show("➕ <b>الأسئلة والاختبارات</b>", kb(*rows))


def _a_gu(ctx, ev, arg, data):
    """👥 الطلاب والتقارير: الطلاب، النشاط، التقارير."""
    t = mk_token(ev.user_id)
    nrep = db.q1("SELECT COUNT(*) FROM reports WHERE status='open'")[0]
    rows = []
    if db.has_perm(ev.user_id, "progress"):
        rows.append([b("👥 الطلاب", "ad", t, "us:0"), b("📊 النشاط", "ad", t, "an")])
    if db.has_perm(ev.user_id, "reports"):
        rows.append([b("🚩 التقارير (%d)" % nrep, "ad", t, "rl:0")])
    if db.has_perm(ev.user_id, "admins"):
        rows.append([b("🎓 أسئلة الملف الشخصي", "ad", t, "prf")])
    rows.append(_bk(ev.user_id))
    ev.show("👥 <b>الطلاب والتقارير</b>", kb(*rows))


def _a_gb(ctx, ev, arg, data):
    """💾 نسخ وأرشيف: النسخ الاحتياطي، الأرشيف."""
    t = mk_token(ev.user_id)
    rows = [[b("💾 النسخ الاحتياطي", "ad", t, "bk"), b("🗄 الأرشيف", "ad", t, "arc")]]
    rows.append(_bk(ev.user_id))
    ev.show("💾 <b>نسخ وأرشيف</b>", kb(*rows))


def _a_gs(ctx, ev, arg, data):
    """⚙️ إعدادات وأدمنز: البث، الإعدادات، الأدمنز."""
    t = mk_token(ev.user_id)
    rows = []
    if db.has_perm(ev.user_id, "broadcast"):
        rows.append([b("📣 بث", "ad", t, "bm")])
    if db.has_perm(ev.user_id, "admins"):
        rows.append([b("⚙️ الإعدادات", "ad", t, "st"), b("🔑 الأدمنز", "ad", t, "al")])
    rows.append(_bk(ev.user_id))
    ev.show("⚙️ <b>إعدادات وأدمنز</b>", kb(*rows))


def on_action(ctx, ev, trow, extra):
    uid = ev.user_id
    if not ev.private or not db.is_admin(uid):
        ev.answer("الزر ده خلص")
        return
    key, _, arg = extra.partition(":")
    ev.answer()
    data = json.loads(trow["data"]) if trow["data"] else {}
    P = {"pn": None, "gq": None, "gu": None, "gb": None, "gs": None,
         "up": "upload", "ed": "upload", "ig": "upload", "tp": "upload", "ex": "upload",
         "nw": "upload", "fm": "upload", "fs": "upload", "fc": "upload", "eq": "upload", "ef": "upload",
         "et": "upload", "ei": "upload", "dl1": "upload", "dl2": "upload", "kc": "upload", "kr": "upload",
         "kx": "upload", "is": "upload", "in": "upload", "ix": "upload",
         "ea": "upload", "ap": "upload", "ar": "upload",
         "arc": "backup", "arcu": "backup", "arcl": "backup", "arcn": "backup", "arcc": "backup", "arcg": "backup",
         "arcs": "backup", "arcm": "backup", "arck": "backup", "arso": "backup", "arcq": "backup",
         "arcd": "backup", "arcb": "backup", "arcx": "backup", "ars": "backup", "arsi": "backup",
         "arsx": "backup", "arsr": "backup", "arsd": "backup", "arst": "backup", "arce": "backup",
         "arci": "backup", "arcf": "backup", "arcw": "backup", "arcp": "backup",
         "lib": "upload", "libp": "upload", "libn": "upload", "libr": "upload", "libm": "upload",
         "libmv": "upload", "libd": "upload", "libo": "upload", "libl": "upload", "libx": "upload",
         "libp2": "upload", "libn2": "upload",
         "rl": "reports", "ro": "reports", "rc": "reports",
         "us": "progress", "uo": "progress", "ut": "progress", "ud1": "progress", "ud2": "progress", "ud3": "progress",
         "xa": "progress", "bm": "broadcast", "ba": "broadcast", "bg": "broadcast", "bx": "broadcast",
         "bk": "backup", "bn": "backup", "bt": "backup", "bi": "backup", "bd": "backup", "bp": "backup",
         "bcf": "backup", "bcx": "backup", "bsv": "backup", "bsp": "backup",
         "st": "admins", "sr": "admins", "ss": "admins", "al": "admins",
         "sf": "admins", "sm": "admins", "sw": "admins", "swk": "admins"}
    P.update(adminx.PERMS)
    plug = None
    if key not in P:
        plug = registry.admin_entry(ctx, key)
        if not plug:
            return
        P[key] = plug[2]
    if P[key] and not need(ctx, ev, P[key]):
        return
    ctx.clear_state(uid) if key in ("pn", "up", "ed", "bm", "bk", "us:") else None
    # 2.4.2: أي زرار جديد بيلغي إدخال نص معلّق (كلمة تأكيد، اسم فرع...) عشان كلمة تتكتب بعدين ما تنفذش حاجة قديمة
    _st = ctx.get_state(uid)
    if _st and _st["k"] in ("ad_cfw", "ad_nnode", "ad_nrename", "ad_newpath", "ad_setval", "ad_setusers", "ad_setuserval",
                               "ad_prfnew", "ad_prfname", "ad_prfopts"):
        ctx.clear_state(uid)
    if plug:
        registry.call(plug[0], "button", plug[1], ctx, ev, arg, data)
        return
    fn = adminx.FUNCS.get(key) or globals().get("_a_" + key)
    if fn:
        fn(ctx, ev, arg, data)


def _a_pn(ctx, ev, arg, data):
    panel(ctx, ev)


# ------------------------------------------------------------ الرفع
def _a_up(ctx, ev, arg, data):
    t = mk_token(ev.user_id)
    rows = [[b("📝 سؤال واحد", "ad", t, "nw")],
            [b("📄 قالب Excel", "ad", t, "tp:xlsx"), b("📄 قالب CSV", "ad", t, "tp:csv"), b("📄 JSON", "ad", t, "tp:json")],
            [b("📤 تصدير الأسئلة CSV", "ad", t, "ex:q")], [b("↩️ رجوع", "ad", t, "pn")]]
    ev.show("➕ <b>رفع أسئلة</b>\nابعتلي هنا في الخاص ملف <b>xlsx / csv / json</b> (حد أقصى 20 ميجا) "
            "وهعرضلك معاينة قبل الاعتماد.\nأو أضف سؤال واحد بالأزرار.\n"
            "<i>الجداول: حطها جوه prompt بين ``` و ```.</i>", kb(*rows))


def _a_tp(ctx, ev, arg, data):
    if arg == "xlsx":
        d = importer.template_xlsx()
        if d is None:
            ev.send("مكتبة openpyxl مش متسطبة، هبعتلك CSV.")
            arg = "csv"
        else:
            ctx.document(ev.chat_id, "questions_template.xlsx", d, "قالب الأسئلة")
            return
    if arg == "csv":
        ctx.document(ev.chat_id, "questions_template.csv", importer.template_csv(), "قالب CSV", "text/csv")
    elif arg == "json":
        ctx.document(ev.chat_id, "questions_template.json", importer.template_json(), "قالب JSON", "application/json")


def _pack(ctx, ev, name, data, caption):
    if len(data) > 20 * 1024 * 1024:
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(name, data)
        data, name = bio.getvalue(), name + ".zip"
    if len(data) > 49 * 1024 * 1024:
        ev.send("الملف أكبر من حد إرسال تليجرام (50 ميجا). قلّل مدة الاحتفاظ أو خد نسخة احتياطية.")
        return
    ctx.document(ev.chat_id, name, data, caption)


def questions_csv():
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["id"] + importer.COLS)
    for q in db.qa("SELECT * FROM questions WHERE owner_id=0 ORDER BY rowid"):
        raw = importer.to_raw(q)
        w.writerow([csv_safe(q["id"])] + [csv_safe(raw.get(c, "")) for c in importer.COLS])
    return out.getvalue().encode("utf-8-sig")


def answers_csv():
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["user_id", "name", "username", "question_id", "session_id", "payload", "correct_now", "answered_at"])
    cur = db.conn().execute("""SELECT a.user_id, u.first_name, u.username, a.session_id, a.payload, a.answered_at, q.*
                               FROM answers a JOIN questions q ON q.id=a.question_id
                               LEFT JOIN users u ON u.user_id=a.user_id ORDER BY a.id""")
    for r in cur:
        try:
            ok = quiz.is_correct(r, json.loads(r["payload"]))
        except ValueError:
            ok = False
        w.writerow([csv_safe(x) for x in (r["user_id"], r["first_name"], r["username"], r["id"], r["session_id"],
                                          r["payload"], "yes" if ok else "no", fmt_ts(r["answered_at"]))])
    return out.getvalue().encode("utf-8-sig")


def _a_ex(ctx, ev, arg, data):
    if arg == "q":
        _pack(ctx, ev, "questions_export.csv", questions_csv(), "📤 كل الأسئلة")


def _a_xa(ctx, ev, arg, data):
    _pack(ctx, ev, "answers_export.csv", answers_csv(), "📤 الإجابات الحالية (ضمن مدة الاحتفاظ)")


# ---- استقبال الملفات ----
def handle_document(ctx, ev, doc):
    if not ev.private or not db.is_admin(ev.user_id):
        return
    name = doc.get("file_name") or "file"
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    size = doc.get("file_size") or 0
    st = ctx.get_state(ev.user_id)
    if st and st["k"] == "ad_audio" and (doc.get("mime_type") or "").lower().startswith(("audio/", "application/ogg")):
        import audio
        return audio.handle_incoming(ctx, ev, doc["file_id"], size, doc.get("mime_type"))
    is_part = bool(backup.PART_RE.match(name))
    if ext not in ("xlsx", "csv", "json", "zip") and not is_part and not (st and st["k"] == "ad_img" and (doc.get("mime_type") or "").startswith("image/")):
        ev.send("الامتداد مش مدعوم. المسموح: xlsx / csv / json / zip.")
        return
    if size > config.MAX_FILE_BYTES:
        ev.send("⛔ الملف أكبر من 20 ميجا (حجمه %.1f ميجا). اتقبل ملفات لحد 20 ميجا بس، قسّمه أو صغّره."
                % (size / 1048576.0))
        return
    if st and st["k"] == "ad_img" and (doc.get("mime_type") or "").startswith("image/"):
        handle_photo(ctx, ev, doc["file_id"], size)
        return
    if is_part:
        if not need(ctx, ev, "backup"):
            return
        threading.Thread(target=_heavy, args=(ctx, ev.chat_id, _stage_part, ev.user_id, doc["file_id"], name),
                         daemon=True).start()
        return
    if ext == "zip":
        if not need(ctx, ev, "backup"):
            return
        threading.Thread(target=_heavy, args=(ctx, ev.chat_id, _stage_restore, ev.user_id, doc["file_id"]),
                         daemon=True).start()
        return
    if not need(ctx, ev, "upload"):
        return
    ev.send("⏳ بحلل الملف…")
    threading.Thread(target=_heavy, args=(ctx, ev.chat_id, _do_import, ev.user_id, doc["file_id"], name, ext),
                     daemon=True).start()


def _heavy(ctx, chat_id, fn, *a):
    try:
        with db.shared():
            fn(ctx, chat_id, *a)
    except Exception:
        log.exception("heavy job failed")
        ctx.send(chat_id, "❌ حصلت مشكلة غير متوقعة أثناء المعالجة. شوف اللوج.")


def _do_import(ctx, chat_id, uid, file_id, name, ext):
    try:
        data = ctx.client.get_file_bytes(file_id)
    except TGError as e:
        ctx.send(chat_id, "❌ مقدرتش أنزّل الملف (%s)." % esc(e.desc or e.code))
        return
    bid, info = importer.create_preview(uid, name, data, ext)
    if "fatal" in info:
        ctx.send(chat_id, "❌ <b>دفعة %d اترفضت</b>\n%s" % (bid, esc(info["fatal"])))
        return
    send_preview(ctx, chat_id, uid, bid, info)


def send_preview(ctx, chat_id, uid, bid, info=None):
    """يعرض (أو يعيد عرض) معاينة دفعة: ملخص + أول 20 سؤال + أزرار الاعتماد واختيار المسار."""
    info = info or importer.load_info(bid)
    src = db.q1("SELECT source_name FROM import_batches WHERE id=?", (bid,))
    head, sample = importer.preview_texts(bid, info, src["source_name"] if src else "")
    if sample:
        ctx.send(chat_id, sample, fold=True)
    t = mk_token(uid, {"batch": bid})
    ctx.send(chat_id, head, fold=True, kb=kb([b("✅ اعتماد الصالح فقط", "ad", t, "kc:%d" % bid)],
                               [b("🛑 رفض الكل إذا وُجد باطل", "ad", t, "kr:%d" % bid)],
                               [b("📂 حطها جوه فرع موجود", "ad", t, "ki:%d" % bid),
                                b("↩️ المسار زي الملف", "ad", t, "kb:%d" % bid)],
                               [b("❌ إلغاء", "ad", t, "kx:%d" % bid)]))


def _a_ki(ctx, ev, arg, data):
    adminx.picker(ctx, ev, 0, "imp", {"bid": int(arg)},
                  "اختار الفرع اللي هتتحط جواه الأسئلة (المسار اللي في الملف هيتحط تحته):")


def _a_kb(ctx, ev, arg, data):
    ok, msg = importer.reroot_batch(int(arg), [])
    if not ok:
        ev.send("⛔ " + esc(msg))
        return
    send_preview(ctx, ev.chat_id, ev.user_id, int(arg))


def _a_kc(ctx, ev, arg, data):
    bid = int(arg)
    nodes_before = db.q1("SELECT COUNT(*) FROM nodes")[0]
    try:
        with undo.op(ev.user_id, "استيراد دفعة %d" % bid) as o:
            r = importer.commit_batch(bid)
            if r is None:
                o.record = False
            else:
                o.created = r["ids"]
    except Exception:
        log.exception("commit failed")
        ev.show("❌ الاستيراد فشل <b>ومفيش سؤال اتكتب</b> (العملية كلها اتلغت). الدفعة لسه موجودة، جرّب تاني أو الغيها.",
                kb(_bk(ev.user_id)))
        return
    if r is None:
        ev.show("الدفعة %d اتعالجت قبل كده." % bid, kb(_bk(ev.user_id)))
        return
    b0 = db.q1("SELECT total, valid_count, invalid_count FROM import_batches WHERE id=?", (bid,))
    dups = db.q1("SELECT COUNT(*) FROM import_rows WHERE batch_id=? AND valid=2", (bid,))[0]
    new_nodes = db.q1("SELECT COUNT(*) FROM nodes")[0] - nodes_before
    txt = ("✅ <b>الدفعة %d اتعتمدت</b>\n• اتكتب: <b>%d</b> سؤال%s\n• اتخطّى مكرر: %d\n• صفوف باطلة اتجاهلت: %d\n• فروع جديدة اتعملت: %d"
           % (bid, r["written"], (" (منهم %d بصورة)" % r["with_image"]) if r["with_image"] else "",
              dups, b0["invalid_count"], new_nodes))
    d = undo.describe()
    rows = []
    if d and o.info.get("log_id") == d["id"]:
        rows.append([b("↩️ تراجع عن الاستيراد", "ad", mk_token(ev.user_id), "uu1:%d" % d["id"])])
        txt += "\n\n<i>تقدر تتراجع عنه لمدة %d دقيقة (طول ما محصلش عملية بعده ومفيش طالب جاوب على أسئلته).</i>" % d["mins_left"]
    rows.append(_bk(ev.user_id))
    ev.show(txt, kb(*rows))
    if r.get("lost_images"):
        ev.send("⚠️ %d سؤال صورته ضاعت وقت الاعتماد، فاتكتبوا <b>مقفولين</b> ومستنيين صورة." % r["lost_images"])
    if r["need_image"]:
        ev.send("🖼 في %d سؤال محتاج صورة." % len(r["need_image"]))
        img_start(ctx, ev, r["need_image"])


def _a_kr(ctx, ev, arg, data):
    bid = int(arg)
    row = db.q1("SELECT status, invalid_count FROM import_batches WHERE id=?", (bid,))
    if not row or row["status"] != "preview":
        ev.show("الدفعة اتعالجت قبل كده.", kb(_bk(ev.user_id)))
        return
    if row["invalid_count"] > 0:
        importer.set_status(bid, "rejected")
        ev.show("🛑 الدفعة %d اترفضت بالكامل ومفيش سؤال اتكتب." % bid, kb(_bk(ev.user_id)))
    else:
        _a_kc(ctx, ev, arg, data)


def _a_kx(ctx, ev, arg, data):
    importer.set_status(int(arg), "cancelled")
    ev.show("اتلغت الدفعة %s." % arg, kb(_bk(ev.user_id)))


# ------------------------------------------------------------ نموذج الأسئلة (جديد/تعديل)
PROMPTS = {
    "type": "اختار نوع السؤال:", "prompt": "✏️ ابعت نص السؤال (الجداول بين ``` و ```):",
    "tags": "🏷 ابعت الوسوم مفصولة بفاصلة (أو - لو مفيش):",
    "path": "📂 ابعت مكان السؤال في الشجرة، المستويات بـ > (من 1 لـ 8)\nمثال أكاديمي: Basic Sciences > Anatomy > Upper Limb > Lecture 3\nمثال كلينيكال: Surgery > Lecture 2",
    "shuffle": "السؤال ده يقبل خلط ترتيب الاختيارات؟ (لا لو فيه «كل ما سبق» أو «A و B»)",
    "lecture_kind": "نوع المحاضرة:", "needs_image": "السؤال محتاج صورة؟",
    "explanation": "💡 ابعت الشرح (أو - لو مفيش):", "active": "تفعيل السؤال للطلاب؟"}
BUTTON_STEPS = {"type": ["single", "multi", "written", "matching"], "lecture_kind": ["theory", "practical", "case"],
                "needs_image": ["yes", "no"], "active": ["yes", "no"], "shuffle": ["yes", "no"]}
NEW_STEPS = ["type", "prompt", "choices", "accepted", "tags", "path", "lecture_kind", "shuffle",
             "needs_image", "explanation", "active"]
EDIT_STEPS = {"prompt": ["prompt"], "keys": ["choices", "accepted"], "expl": ["explanation"], "tags": ["tags"],
              "cls": ["path", "lecture_kind", "shuffle"]}


def _step_prompt(key, raw):
    if key == "choices":
        return ("ابعت الأزواج، كل زوج في سطر بالشكل:  يسار => يمين  (من 2 لـ 6)" if raw.get("type") == "matching"
                else "ابعت الخيارات، كل خيار في سطر (من 2 لـ 6):")
    if key == "accepted":
        return {"single": "رقم الخيار الصح (1 = أول خيار):", "multi": "أرقام الخيارات الصح بفاصلة مثل 1,3:",
                "written": "الإجابات المقبولة مفصولة بـ | :"}[raw["type"]]
    return PROMPTS[key]


def _skip_step(key, raw):
    t = raw.get("type")
    return (key == "choices" and t == "written") or (key == "accepted" and t == "matching") or \
        (key == "shuffle" and t in ("written", "matching"))


def form_start(ctx, ev, mode, steps, raw, qid=None):
    st = ctx.set_state(ev.user_id, "ad_form", ev.chat_id, mode=mode, steps=steps, i=0, raw=raw, qid=qid)
    form_ask(ctx, ev, st)


def form_ask(ctx, ev, st):
    while st["i"] < len(st["steps"]) and _skip_step(st["steps"][st["i"]], st["raw"]):
        st["i"] += 1
    if st["i"] >= len(st["steps"]):
        return form_finish(ctx, ev, st)
    key = st["steps"][st["i"]]
    txt = _step_prompt(key, st["raw"]) + "\n(/cancel للإلغاء)"
    if key in BUTTON_STEPS:
        opts = BUTTON_STEPS[key]
        t = mk_token(ev.user_id, {"o": opts})
        ev.send(txt, kb([b(o, "ad", t, "fm:%d" % i) for i, o in enumerate(opts)]))
    else:
        ev.send(txt)


def _a_fm(ctx, ev, arg, data):
    st = ctx.get_state(ev.user_id)
    if not st or st["k"] != "ad_form":
        ev.send("الجلسة خلصت. ابدأ من جديد.")
        return
    key = st["steps"][st["i"]]
    opts = data.get("o", [])
    if key not in BUTTON_STEPS or opts != BUTTON_STEPS[key]:
        return
    st["raw"][key] = opts[int(arg)]
    st["i"] += 1
    form_ask(ctx, ev, st)


def form_text(ctx, ev, st, text):
    key = st["steps"][st["i"]]
    raw = st["raw"]
    if key in BUTTON_STEPS:
        ev.send("اختار من الأزرار.")
        return
    text = text.strip()
    if key == "choices":
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        if not 2 <= len(lines) <= 6:
            ev.send("لازم من 2 لـ 6 سطور. جرب تاني.")
            return
        for i in range(6):
            raw["choice_%d" % (i + 1)] = lines[i] if i < len(lines) else ""
    elif key in ("tags", "explanation"):
        raw[key] = "" if text == "-" else text
    else:
        if not text:
            ev.send("مينفعش فاضي.")
            return
        raw[key] = text
    st["i"] += 1
    form_ask(ctx, ev, st)


def form_finish(ctx, ev, st):
    norm, errs = importer.validate_row(st["raw"])
    if errs:
        ctx.clear_state(ev.user_id)
        ev.send("❌ السؤال مش صالح:\n" + "\n".join("• " + esc(e) for e in errs) + "\n\nابدأ من جديد.",
                kb(_bk(ev.user_id)))
        return
    if st["mode"] == "edit":
        ctx.clear_state(ev.user_id)
        importer.update_question(st["qid"], norm)
        ev.send("✅ اتحدّث السؤال.")
        show_question_admin(ctx, ev, st["qid"])
        return
    st["norm"] = norm
    t = mk_token(ev.user_id)
    ev.send("🔍 <b>معاينة</b>\n" + _norm_view(norm), fold=True, kb=kb([b("✅ حفظ", "ad", t, "fs"), b("❌ إلغاء", "ad", t, "fc")]))


def _norm_view(n):
    lines = ["[%s] %s" % (n["type"], esc(short(n["prompt"], 200)))]
    for i, c in enumerate(n["choices"]):
        lines.append("  %d) %s" % (i + 1, esc(("%s ⇄ %s" % (c["left"], c["right"])) if isinstance(c, dict) else c)))
    lines.append("المفتاح: %s" % esc(json.dumps([a + 1 if isinstance(a, int) else a for a in n["accepted"]], ensure_ascii=False)))
    lines.append("%s (%s)" % (esc(" › ".join(n["path"])), n["lecture_kind"]))
    lines.append("active=%s  needs_image=%s  shuffle=%s" % ("yes" if n["active"] else "no", "yes" if n["needs_image"] else "no",
                                                         "yes" if n.get("shuffle_ok") else "no"))
    return "\n".join(lines)


def _a_nw(ctx, ev, arg, data):
    form_start(ctx, ev, "new", list(NEW_STEPS), {f"choice_{i}": "" for i in range(1, 7)})


def _a_fs(ctx, ev, arg, data):
    st = ctx.get_state(ev.user_id)
    if not st or st["k"] != "ad_form" or "norm" not in st:
        ev.send("مفيش سؤال معلّق للحفظ.")
        return
    ctx.clear_state(ev.user_id)
    with db.tx():
        qid = importer.insert_question(st["norm"])
    ev.send("✅ اتحفظ السؤال.")
    if st["norm"]["needs_image"]:
        img_start(ctx, ev, [qid])
    else:
        show_question_admin(ctx, ev, qid)


def _a_fc(ctx, ev, arg, data):
    ctx.clear_state(ev.user_id)
    ev.show("اتلغى.", kb(_bk(ev.user_id)))


# ------------------------------------------------------------ تعديل سؤال
def _a_ed(ctx, ev, arg, data):
    ctx.set_state(ev.user_id, "ad_find", ev.chat_id)
    ev.send("✏️ ابعت كلمة بحث أو الـ id بتاع السؤال (q_...). /cancel للإلغاء.")


def find_question(ctx, ev, text):
    text = text.strip()
    if re.match(r"^q_[0-9a-f]{12}$", text):
        if db.q1("SELECT 1 FROM questions WHERE id=?", (text,)):
            ctx.clear_state(ev.user_id)
            show_question_admin(ctx, ev, text)
            return
    words = [w for w in norm_search(text).split(" ") if w]
    sql, args = "SELECT id, prompt, active, owner_id FROM questions WHERE 1=1", []
    for w in words[:5]:
        sql += " AND search_text LIKE ? ESCAPE '\\'"
        args.append("%" + quiz._like_esc(w) + "%")
    rows = db.qa(sql + " ORDER BY rowid LIMIT 15", args)
    if not rows:
        ev.send("ملقيتش. جرب كلمة تانية.")
        return
    ctx.clear_state(ev.user_id)
    t = mk_token(ev.user_id)
    ev.send("نتايج البحث:", kb(*[[b("%s%s %s" % ("👤" if r["owner_id"] > 0 else ("📝" if r["owner_id"] < 0 else ""),
                                               "🟢" if r["active"] else "⚪️", short(r["prompt"], 45)), "ad", t, "eq:" + r["id"])]
                                for r in rows]))


def show_question_admin(ctx, ev, qid, edit=False):
    q = quiz.get_question(qid)
    if not q:
        ev.send("السؤال مش موجود.")
        return
    img = db.q1("SELECT 1 FROM question_images WHERE question_id=?", (qid,))
    ch = json.loads(q["choices"])
    acc = json.loads(q["accepted"])
    lines = ["<code>%s</code>" % qid, "[%s] %s | %s" % (q["type"], "🟢 فعّال" if q["active"] else "⚪️ غير فعّال",
                                                      "🖼 فيه صورة" if img else ("⚠️ محتاج صورة" if q["needs_image"] else "من غير صورة")),
             "📂 %s (%s)%s" % (esc(quiz.qpath(q)), q["lecture_kind"], " 🔀 يقبل الخلط" if q["shuffle_ok"] else ""),
             "🏷 " + esc(", ".join(json.loads(q["tags"])) or "-"), "", quiz.render_rich(q["prompt"]), ""]
    if q["type"] in ("single", "multi"):
        for i, c in enumerate(ch):
            lines.append("%s %s) %s" % ("✅" if i in acc else "▫️", quiz.L[i], esc(c)))
    elif q["type"] == "written":
        lines.append("المقبول: " + esc(" | ".join(acc)))
    else:
        for c in ch:
            lines.append("• %s ⇄ %s" % (esc(c["left"]), esc(c["right"])))
    if q["explanation"]:
        lines += ["", "💡 " + esc(short(q["explanation"], 300))]
    if q["owner_id"] > 0:
        ow = db.q1("SELECT first_name, username FROM users WHERE user_id=?", (q["owner_id"],))
        lines += ["", "👤 من بنك الطالب: %s %s (ID %d)" % (esc(ow["first_name"] if ow else "?"),
                                                       ("@" + esc(ow["username"])) if ow and ow["username"] else "", q["owner_id"])]
    elif q["owner_id"] < 0:
        lines += ["", "📝 سؤال خاص باختبار (مش في البنك العام)"]
    st = db.q1("SELECT n, ok FROM qstats WHERE question_id=?", (qid,))
    if st and st["n"]:
        lines += ["", "📈 %d%% جاوبوها صح (%d طالب)" % (round(100.0 * st["ok"] / st["n"]), st["n"])]
    t = mk_token(ev.user_id)
    rows = [[b("✏️ النص", "ad", t, "ef:prompt:" + qid), b("🔑 الخيارات والمفتاح", "ad", t, "ef:keys:" + qid)],
            [b("💬 الشرح", "ad", t, "ef:expl:" + qid), b("🏷 الوسوم", "ad", t, "ef:tags:" + qid),
             b("📁 التصنيف", "ad", t, "ef:cls:" + qid)],
            [b("⚪️ إيقاف" if q["active"] else "🟢 تفعيل", "ad", t, "et:" + qid), b("🖼 صورة", "ad", t, "ei:" + qid),
             b("🎧 صوت", "ad", t, "ea:" + qid), b("🗑 حذف", "ad", t, "dl1:" + qid)]]
    if q["owner_id"] > 0:
        rows.append([b("📋 انسخه للبنك العام", "ad", t, "pm:" + qid)])
    rows.append(_bk(ev.user_id))
    if img and not edit:
        quiz._photo_job(ctx, ev.chat_id, qid)
    (ev.show if edit else ev.send)("\n".join(lines), kb(*rows), fold=True)


def _a_eq(ctx, ev, arg, data):
    show_question_admin(ctx, ev, arg)


def _a_ef(ctx, ev, arg, data):
    field, _, qid = arg.partition(":")
    q = quiz.get_question(qid)
    if not q or field not in EDIT_STEPS:
        return
    form_start(ctx, ev, "edit", list(EDIT_STEPS[field]), importer.to_raw(q), qid)


def _a_et(ctx, ev, arg, data):
    q = quiz.get_question(arg)
    if not q:
        return
    if not q["active"] and q["needs_image"] and not db.q1("SELECT 1 FROM question_images WHERE question_id=?", (arg,)):
        ev.send("⚠️ السؤال ده محتاج صورة. ارفع صورته الأول (🖼 صورة) أو غيّر الحالة.")
        return
    db.ex("UPDATE questions SET active=?, updated_at=? WHERE id=?", (0 if q["active"] else 1, now(), arg))
    show_question_admin(ctx, ev, arg, edit=True)


def _a_dl1(ctx, ev, arg, data):
    t = mk_token(ev.user_id)
    ev.show("🗑 متأكد إنك عايز تحذف السؤال ده؟", kb([b("✅ أيوه احذف", "ad", t, "dl2:" + arg), b("إلغاء", "ad", t, "eq:" + arg)]))


def _a_dl2(ctx, ev, arg, data):
    n = db.q1("SELECT (SELECT COUNT(*) FROM answers WHERE question_id=?) + (SELECT COUNT(*) FROM reports WHERE question_id=?) "
              "+ (SELECT COUNT(*) FROM stars WHERE question_id=?)", (arg, arg, arg))[0]
    n = n  # الحذف الجماعي (🧰) بيمسح كل ده بتأكيد مضاعف لو عايز
    if n:
        ev.send("⛔ مينفعش تحذفه: عليه إجابات أو تقارير أو نجوم (%d). أوقف تفعيله بدل الحذف." % n)
        return
    with db.tx():
        db.ex("DELETE FROM question_images WHERE question_id=?", (arg,))
        db.ex("DELETE FROM questions WHERE id=?", (arg,))
        db.ex("DELETE FROM srs WHERE question_id=?", (arg,))
        db.ex("DELETE FROM qstats WHERE question_id=?", (arg,))
    db.ex("DELETE FROM question_audio WHERE question_id=?", (arg,))
    ev.show("🗑 اتحذف.", kb(_bk(ev.user_id)))


# ------------------------------------------------------------ الصور
def img_start(ctx, ev, qids, activate=True, edit=False):
    st = ctx.set_state(ev.user_id, "ad_img", ev.chat_id, qids=list(qids), i=0, activate=activate)
    img_prompt(ctx, ev, st, edit)


def _a_ig(ctx, ev, arg, data):
    rows = db.qa("SELECT id FROM questions q WHERE needs_image=1 AND NOT EXISTS "
                 "(SELECT 1 FROM question_images i WHERE i.question_id=q.id) ORDER BY rowid")
    if not rows:
        ev.send("مفيش أسئلة محتاجة صورة. 👍")
        return
    img_start(ctx, ev, [r[0] for r in rows], edit=True)


def _a_ei(ctx, ev, arg, data):
    img_start(ctx, ev, [arg], activate=False, edit=True)


# 2.6.0: جروب التخزين والأرشيف (المنطق في storage.py)
def _a_arc(ctx, ev, arg, data):
    import storage
    storage.screen(ctx, ev)


def _a_arcu(ctx, ev, arg, data):
    import storage
    storage.start_upload(ctx, ev)


def _a_arcl(ctx, ev, arg, data):
    import storage
    storage.list_files(ctx, ev, int(arg) if arg.isdigit() else 0)


def _a_arcn(ctx, ev, arg, data):
    ctx.set_state(ev.user_id, "ad_stopic", ev.chat_id)
    ev.send("✍️ اكتب اسم التوبيك الجديد (لحد 128 حرف).")


def _a_arcc(ctx, ev, arg, data):
    import storage
    storage.start_upload(ctx, ev, int(arg) if arg.isdigit() else None)


def _a_arcg(ctx, ev, arg, data):
    import storage
    storage.file_screen(ctx, ev, int(arg) if arg.isdigit() else 0)


def _a_arcs(ctx, ev, arg, data):
    import storage
    storage.fetch(ctx, ev, int(arg) if arg.isdigit() else 0)


def _a_arcm(ctx, ev, arg, data):
    import storage
    storage.rename_start(ctx, ev, int(arg) if arg.isdigit() else 0)


def _a_arck(ctx, ev, arg, data):
    import storage
    sid, _, sure = arg.partition(":")
    storage.delete_file(ctx, ev, int(sid) if sid.isdigit() else 0, sure == "y")


def _a_arso(ctx, ev, arg, data):
    import storage
    storage.file_share_link(ctx, ev, int(arg) if arg.isdigit() else 0)


def _a_arcq(ctx, ev, arg, data):
    import storage
    storage.continue_upload(ctx, ev)


def _a_arcd(ctx, ev, arg, data):
    import storage
    storage.finish_upload(ctx, ev, data)


def _a_arcb(ctx, ev, arg, data):
    import storage
    storage.bundle_from_batch(ctx, ev, data)


def _a_arcx(ctx, ev, arg, data):
    import storage
    storage.cancel_upload(ctx, ev)


def _a_ars(ctx, ev, arg, data):
    import storage
    storage.links_screen(ctx, ev, int(arg) if arg.isdigit() else 0)


def _a_arsi(ctx, ev, arg, data):
    import storage
    storage.link_screen(ctx, ev, arg)


def _a_arsx(ctx, ev, arg, data):
    import storage
    code, _, sure = arg.partition(":")
    storage.link_revoke(ctx, ev, code, sure == "y")


def _a_arsr(ctx, ev, arg, data):
    import storage
    storage.link_renew(ctx, ev, arg)


def _a_arsd(ctx, ev, arg, data):
    import storage
    storage.link_settings(ctx, ev, arg)


def _a_arst(ctx, ev, arg, data):
    import storage
    code, _, what = arg.partition(":")
    storage.link_toggle(ctx, ev, code, what)


def _a_arce(ctx, ev, arg, data):
    import storage
    storage.export_index(ctx, ev)


def _a_arci(ctx, ev, arg, data):
    import storage
    storage.import_start(ctx, ev)


def _a_arcf(ctx, ev, arg, data):
    import storage
    storage.add_from_link_start(ctx, ev)


def _a_arcw(ctx, ev, arg, data):
    import storage
    storage.update_gid_start(ctx, ev)


# 2.7.0: مكتبة الطلاب (المنطق في library.py)
def _a_lib(ctx, ev, arg, data):
    import library
    nid = int(arg) if arg.isdigit() else 0
    if nid:
        library.adm_node(ctx, ev, nid)
    else:
        library.adm_screen(ctx, ev, 0)


def _a_libp(ctx, ev, arg, data):
    import library
    nid, _, pg = arg.partition(":")
    library.adm_screen(ctx, ev, int(nid) if nid.isdigit() else 0, int(pg) if pg.isdigit() else 0)


def _a_libn(ctx, ev, arg, data):
    import library
    library.node_new_start(ctx, ev, int(arg) if arg.isdigit() else 0)


def _a_libr(ctx, ev, arg, data):
    import library
    library.node_rename_start(ctx, ev, int(arg) if arg.isdigit() else 0)


def _a_libm(ctx, ev, arg, data):
    import library
    library.node_move_pick(ctx, ev, int(arg) if arg.isdigit() else 0)


def _a_libmv(ctx, ev, arg, data):
    import library
    nid, _, parent = arg.partition(":")
    library.node_move(ctx, ev, int(nid) if nid.isdigit() else 0, int(parent) if parent.isdigit() else 0)


def _a_libd(ctx, ev, arg, data):
    import library
    nid, _, sure = arg.partition(":")
    library.node_del(ctx, ev, int(nid) if nid.isdigit() else 0, sure == "y")


def _a_libo(ctx, ev, arg, data):
    import library
    nid, _, how = arg.partition(":")
    library.node_order(ctx, ev, int(nid) if nid.isdigit() else 0, how)


def _a_libl(ctx, ev, arg, data):
    import library
    library.link_by_code_start(ctx, ev)


def _a_libx(ctx, ev, arg, data):
    import library
    library.unpublish(ctx, ev, int(arg) if arg.isdigit() else 0)


def _a_libp2(ctx, ev, arg, data):
    import library
    sid, _, nid = arg.partition(":")
    library.publish_to(ctx, ev, int(sid) if sid.isdigit() else 0, int(nid) if nid.isdigit() else 0)


def _a_libn2(ctx, ev, arg, data):
    import library
    library.node_new_for_publish(ctx, ev, int(arg) if arg.isdigit() else 0)


def _a_arcp(ctx, ev, arg, data):
    import library
    library.publish_pick(ctx, ev, int(arg) if arg.isdigit() else 0)


# 2.6.0: صوت السؤال (المنطق في audio.py)
def _a_ea(ctx, ev, arg, data):
    import audio
    audio.admin_start(ctx, ev, arg, data)


def _a_ap(ctx, ev, arg, data):
    import audio
    audio.admin_play(ctx, ev, arg, data)


def _a_ar(ctx, ev, arg, data):
    import audio
    audio.admin_remove(ctx, ev, arg, data)


def img_prompt(ctx, ev, st, edit=False):
    out = ev.show if edit else ev.send      # زرار = تعديل نفس الرسالة، رسالة/صورة من الأدمن = رسالة جديدة
    if st["i"] >= len(st["qids"]):
        ctx.clear_state(ev.user_id)
        out("✅ خلصت جولة الصور.", kb(_bk(ev.user_id)))
        return
    q = quiz.get_question(st["qids"][st["i"]])
    t = mk_token(ev.user_id)
    rows = [[b("⏭ فعّله من غير صورة", "ad", t, "is"), b("🚫 سيبه غير فعّال", "ad", t, "in")],
            [b("⏹ إيقاف الجولة", "ad", t, "ix")]]
    out("🖼 سؤال %d من %d\n<code>%s</code>\n%s\n\nابعت الصورة (jpg/png/webp، لحد 10 ميجا)."
        % (st["i"] + 1, len(st["qids"]), q["id"], quiz.render_rich(short(q["prompt"], 400))), kb(*rows))


def _img_state(ctx, ev):
    st = ctx.get_state(ev.user_id)
    return st if st and st["k"] == "ad_img" else None


def _a_is(ctx, ev, arg, data):
    st = _img_state(ctx, ev)
    if st:
        qid = st["qids"][st["i"]]
        db.ex("UPDATE questions SET active=1, needs_image=0, updated_at=? WHERE id=?", (now(), qid))
        st["i"] += 1
        img_prompt(ctx, ev, st, True)


def _a_in(ctx, ev, arg, data):
    st = _img_state(ctx, ev)
    if st:
        st["i"] += 1
        img_prompt(ctx, ev, st, True)


def _a_ix(ctx, ev, arg, data):
    ctx.clear_state(ev.user_id)
    ev.show("اتوقفت جولة الصور. تقدر تكملها من اللوحة.", kb(_bk(ev.user_id)))


def _magic(data):
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def handle_photo(ctx, ev, file_id, size=0):
    if not db.is_admin(ev.user_id):
        return
    st = _img_state(ctx, ev)
    if not st:
        cap = (ev.raw.get("caption") or "").strip()
        if not (cap and quiz.get_question(cap)):
            ev.send("🖼 مفيش جولة صور شغالة. افتح السؤال من لوحة الأدمن واضغط «🖼 صورة»، "
                    "أو ابعت الصورة وفي الكابشن رقم السؤال (ID).")
            return
        if not need(ctx, ev, "upload"):
            return
        st = ctx.set_state(ev.user_id, "ad_img", ev.chat_id, qids=[cap], i=0, activate=False)
    if not need(ctx, ev, "upload"):
        return
    if size and size > config.MAX_PHOTO_BYTES:
        ev.send("⛔ الصورة أكبر من 10 ميجا (حد تليجرام للصور).")
        return
    qid = st["qids"][st["i"]]
    try:
        data = ctx.client.get_file_bytes(file_id, config.MAX_FILE_BYTES)
    except TGError as e:
        ev.send("❌ مقدرتش أنزّل الصورة (%s)." % esc(e.desc or e.code))
        return
    ext = _magic(data)
    if not ext:
        ev.send("⛔ الصيغة مش مدعومة. ابعت jpg أو png أو webp.")
        return
    if len(data) > config.MAX_PHOTO_BYTES:
        ev.send("⛔ الصورة أكبر من 10 ميجا (حد تليجرام للصور).")
        return
    sha = hashlib.sha256(data).hexdigest()
    rel = "media/%s/%s.%s" % (qid, sha, ext)
    path = config.BASE / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    tmp.write_bytes(data)
    os.replace(str(tmp), str(path))
    fid = uid_ = None
    try:
        res = ctx.client.call("sendPhoto", {"chat_id": ev.chat_id, "caption": "✅ اتحفظت للسؤال %s" % qid},
                              files={"photo": (path.name, data, "application/octet-stream")})
        ph = res["photo"][-1]
        fid, uid_ = ph["file_id"], ph.get("file_unique_id")
    except TGError as e:
        if e.code == 400:
            path.unlink()
            ev.send("❌ تليجرام رفض الصورة: %s" % esc(e.desc))
            return
        ev.send("⚠️ الصورة اتحفظت على السيرفر، ورفعها لتليجرام هيتم تلقائياً عند أول عرض.")
    with db.tx():
        old = db.q1("SELECT path FROM question_images WHERE question_id=?", (qid,))
        db.ex("INSERT OR REPLACE INTO question_images(question_id,path,sha256,file_id,file_unique_id) VALUES(?,?,?,?,?)",
              (qid, rel, sha, fid, uid_))
        db.ex("UPDATE questions SET needs_image=1, updated_at=? WHERE id=?", (now(), qid))
        if st.get("activate"):
            db.ex("UPDATE questions SET active=1, updated_at=? WHERE id=?", (now(), qid))
    if old and old["path"] != rel:
        try:
            (config.BASE / old["path"]).unlink()
        except OSError:
            pass
    st["i"] += 1
    img_prompt(ctx, ev, st)


# ------------------------------------------------------------ التقارير
def _a_rl(ctx, ev, arg, data):
    page = int(arg or 0)
    rows = db.qa("""SELECT r.id, r.note, r.question_id, u.first_name, q.prompt FROM reports r
                    LEFT JOIN users u ON u.user_id=r.user_id LEFT JOIN questions q ON q.id=r.question_id
                    WHERE r.status='open' ORDER BY r.id LIMIT 6 OFFSET ?""", (page * 5,))
    if not rows:
        ev.show("مفيش تقارير مفتوحة. 👍", kb(_bk(ev.user_id)))
        return
    t = mk_token(ev.user_id)
    lines = ["🚩 <b>التقارير المفتوحة</b>"]
    btn = []
    for r in rows[:5]:
        lines.append("#%d — %s — %s\n   «%s»" % (r["id"], esc(r["first_name"] or "?"), esc(short(r["prompt"], 50)), esc(short(r["note"], 80))))
        btn.append([b("فتح #%d" % r["id"], "ad", t, "ro:%d" % r["id"])])
    if len(rows) > 5:
        btn.append([b("التالي ▶️", "ad", t, "rl:%d" % (page + 1))])
    btn.append(_bk(ev.user_id))
    ev.show("\n".join(lines), kb(*btn), fold=True)


def _a_ro(ctx, ev, arg, data):
    r = db.q1("SELECT r.*, u.first_name FROM reports r LEFT JOIN users u ON u.user_id=r.user_id WHERE r.id=?", (int(arg),))
    if not r:
        return
    t = mk_token(ev.user_id)
    ev.send("🚩 تقرير #%d من %s (%s)\nالحالة: %s\n«%s»" % (r["id"], esc(r["first_name"] or "?"), fmt_ts(r["created_at"]),
                                                       r["status"], esc(r["note"])),
            kb([b("✅ قفل التقرير", "ad", t, "rc:%d" % r["id"])]))
    show_question_admin(ctx, ev, r["question_id"])


def _a_rc(ctx, ev, arg, data):
    db.ex("UPDATE reports SET status='closed', closed_at=?, closed_by=? WHERE id=?", (now(), ev.user_id, int(arg)))
    ev.send("✅ اتقفل التقرير #%s." % arg, kb(_bk(ev.user_id, "rl:0", "🚩 التقارير")))


# ------------------------------------------------------------ الطلاب
def _a_us(ctx, ev, arg, data):
    page = int(arg or 0)
    total = db.q1("SELECT COUNT(*) FROM users")[0]
    rows = db.qa("""SELECT u.*, (SELECT COUNT(*) FROM answers a WHERE a.user_id=u.user_id) AS n FROM users u
                    ORDER BY last_seen DESC LIMIT 10 OFFSET ?""", (page * 10,))
    t = mk_token(ev.user_id)
    lines = ["👥 <b>الطلاب</b> (%d)" % total]
    btn = []
    for r in rows:
        lines.append("• %s %s — <code>%d</code> — %d إجابة — %s%s" % (esc(r["first_name"]), ("@" + esc(r["username"])) if r["username"] else "",
                                                                  r["user_id"], r["n"], fmt_ts(r["last_seen"]), " 🚫" if r["blocked"] else ""))
        btn.append([b("%s (%d)" % (short(r["first_name"] or str(r["user_id"]), 25), r["n"]), "ad", t, "uo:%d" % r["user_id"])])
    nav = []
    if page > 0:
        nav.append(b("◀️", "ad", t, "us:%d" % (page - 1)))
    if (page + 1) * 10 < total:
        nav.append(b("▶️", "ad", t, "us:%d" % (page + 1)))
    if nav:
        btn.append(nav)
    btn.append([b("📤 CSV كل الإجابات", "ad", t, "xa")])
    btn.append(_bk(ev.user_id))
    ev.show("\n".join(lines), kb(*btn), fold=True)


def _a_uo(ctx, ev, arg, data):
    uid = int(arg)
    u = db.q1("SELECT * FROM users WHERE user_id=?", (uid,))
    if not u:
        return
    n = db.q1("SELECT COUNT(*) FROM answers WHERE user_id=?", (uid,))[0]
    sa = db.q1("SELECT solve_all FROM user_settings WHERE user_id=?", (uid,))
    off = sa is not None and sa["solve_all"] == 0
    t = mk_token(ev.user_id)
    ev.show("👤 %s %s\nID: <code>%d</code>\nإجابات محفوظة: %d\nآخر ظهور: %s\n🏆 حل كل: %s"
            % (esc(u["first_name"]), ("@" + esc(u["username"])) if u["username"] else "", uid, n, fmt_ts(u["last_seen"]),
               "مقفول" if off else "مفتوح"),
            kb([b("🏆 %s حل كل" % ("فتح" if off else "قفل"), "ad", t, "ut:%d" % uid)],
               [b("🗑 مسح تقدمه", "ad", t, "ud1:%d" % uid)], _bk(ev.user_id, "us:0", "↩️ الطلاب")))


def _a_ut(ctx, ev, arg, data):
    uid = int(arg)
    sa = db.q1("SELECT solve_all FROM user_settings WHERE user_id=?", (uid,))
    new = 1 if (sa is not None and sa["solve_all"] == 0) else 0
    db.ex("INSERT OR REPLACE INTO user_settings(user_id,solve_all) VALUES(?,?)", (uid, new))
    _a_uo(ctx, ev, arg, data)


def _a_ud1(ctx, ev, arg, data):
    t = mk_token(ev.user_id)
    ev.show("⚠️ هتمسح كل إجابات الطالب ده. متأكد؟", kb([b("⚠️ أيوه كمّل", "ad", t, "ud2:" + arg)], [b("إلغاء", "ad", t, "uo:" + arg)]))


def _a_ud2(ctx, ev, arg, data):
    t = mk_token(ev.user_id)
    ev.show("🛑 تأكيد أخير: مسح تقدم الطالب %s نهائياً." % esc(arg),
            kb([b("نعم احذف", "ad", t, "ud3:" + arg)], [b("إلغاء", "ad", t, "uo:" + arg)]))


def _a_ud3(ctx, ev, arg, data):
    if not db.has_perm(ev.user_id, "progress"):
        return
    n = db.ex("DELETE FROM answers WHERE user_id=?", (int(arg),)).rowcount
    ev.show("✅ اتمسح %d إجابة." % n, kb(_bk(ev.user_id, "us:0", "↩️ الطلاب")))


# ------------------------------------------------------------ الإعدادات والأدمنز
FLOOD_PRESETS = {"off": (0, 10, 0, "مقفولة"), "soft": (40, 10, 20, "متساهلة"), "mid": (25, 10, 30, "متوسطة"),
                 "hard": (12, 10, 120, "صارمة")}


def _a_st(ctx, ev, arg, data):
    t = mk_token(ev.user_id)
    sa = db.get_int("solve_all_enabled", 1)
    fe, fw, fm = db.get_int("flood_events", 25), db.get_int("flood_window", 10), db.get_int("flood_mute", 30)
    ftxt = "مقفولة" if fe <= 0 else "أكتر من %d ضغطة في %d ثانية = إيقاف %d ثانية" % (fe, fw, fm)
    wk, rm = db.get_int("weekly_report", 1), db.get_int("reminders_enabled", 1)
    ev.show("⚙️ <b>الإعدادات</b>\n⏳ مدة الاحتفاظ بالإجابات: %d يوم\n🏆 حل كل الأسئلة: %s\n🛡 الحماية من التكرار: %s\n"
            "📈 التقرير الأسبوعي للأدمن: %s\n🔔 تذكيرات الطلاب: %s"
            % (quiz.retention_days(), "مفتوح" if sa else "مقفول", ftxt, "شغال" if wk else "مقفول",
               "مسموحة" if rm else "متوقفة"),
            kb([b(str(d), "ad", t, "sr:%d" % d) for d in (1, 3, 7, 14, 30, 60, 90)],
               [b("🧩 كل الإعدادات (حد البنك الخاص، النسخ، التوقيت...)", "ad", t, "sg")],
               [b("🏆 %s حل كل للجميع" % ("قفل" if sa else "فتح"), "ad", t, "ss")],
               [b("🛡 " + v[3], "ad", t, "sf:" + k) for k, v in FLOOD_PRESETS.items()],
               [b("🔔 %s التذكيرات" % ("وقف" if rm else "شغّل"), "ad", t, "sm"),
                b("📈 %s التقرير الأسبوعي" % ("وقف" if wk else "شغّل"), "ad", t, "swk")],
               _bk(ev.user_id)))


def _a_sf(ctx, ev, arg, data):
    v = FLOOD_PRESETS.get(arg)
    if v:
        db.set_setting("flood_events", v[0])
        db.set_setting("flood_window", v[1])
        db.set_setting("flood_mute", v[2])
    _a_st(ctx, ev, "", data)


def _a_sm(ctx, ev, arg, data):
    db.set_setting("reminders_enabled", 0 if db.get_int("reminders_enabled", 1) else 1)
    _a_st(ctx, ev, "", data)


def _a_swk(ctx, ev, arg, data):
    db.set_setting("weekly_report", 0 if db.get_int("weekly_report", 1) else 1)
    _a_st(ctx, ev, "", data)


def _a_sr(ctx, ev, arg, data):
    d = int(arg)
    if 1 <= d <= 365:
        db.set_setting("answer_ttl_days", d)
    _a_st(ctx, ev, "", data)


def _a_ss(ctx, ev, arg, data):
    db.set_setting("solve_all_enabled", 0 if db.get_int("solve_all_enabled", 1) else 1)
    _a_st(ctx, ev, "", data)


def _a_al(ctx, ev, arg, data):
    lines = ["🔑 <b>الأدمنز</b>"]
    for a in db.qa("SELECT a.user_id, u.first_name FROM admins a LEFT JOIN users u ON u.user_id=a.user_id"):
        perms = [r[0] for r in db.qa("SELECT perm FROM admin_perms WHERE user_id=?", (a["user_id"],))]
        lines.append("• %s <code>%d</code>: %s" % (esc(a["first_name"] or ""), a["user_id"], ", ".join(perms)))
    lines.append("\n/grant &lt;user_id&gt; &lt;perm,perm&gt;\n/revoke &lt;user_id&gt; [perm,perm]\nالصلاحيات: "
                 + ", ".join(config.PERMS))
    ev.show("\n".join(lines), kb(_bk(ev.user_id)), fold=True)


# ------------------------------------------------------------ البث
def _a_bm(ctx, ev, arg, data):
    ctx.set_state(ev.user_id, "ad_bctext", ev.chat_id)
    ev.send("📣 ابعت نص البث (نص عادي بس). /cancel للإلغاء.")


def _aud_ask(ctx, ev, st):
    t = mk_token(ev.user_id)
    ev.send("اختار الجمهور:", kb([b("👥 كل المستخدمين", "ad", t, "ba:all")], [b("🔢 قايمة IDs", "ad", t, "ba:ids")],
                                 [b("❓ جاوبوا سؤال معين", "ad", t, "ba:q")], [b("🏷 وسم", "ad", t, "ba:tag")],
                                 [b("🎓 حسب الملف الشخصي", "ad", t, "prbq")]))


def _a_ba(ctx, ev, arg, data):
    st = ctx.get_state(ev.user_id)
    if not st or "text" not in st:
        ev.send("ابدأ البث من اللوحة.")
        return
    if arg == "all":
        st["aud"] = {"kind": "all"}
        _bc_confirm(ctx, ev, st)
    else:
        st["k"] = "ad_bcarg"
        st["aud"] = {"kind": arg}
        ev.send({"ids": "ابعت الـ user_ids (مفصولة بمسافة أو سطر):", "q": "ابعت id السؤال (q_...):",
                 "tag": "ابعت اسم الوسم:"}[arg])


def bc_text(ctx, ev, st, text):
    if st["k"] == "ad_bctext":
        st["text"] = text
        st["k"] = "ad_bcwait"
        _aud_ask(ctx, ev, st)
    elif st["k"] == "ad_bcarg":
        st["aud"]["arg"] = text.strip()
        _bc_confirm(ctx, ev, st)


def resolve_audience(aud):
    k, a = aud["kind"], aud.get("arg")
    if k == "all":
        rows = db.qa("SELECT user_id FROM users WHERE blocked=0")
    elif k == "ids":
        ids = [int(x) for x in re.findall(r"-?\d+", a or "")]
        return list(dict.fromkeys(ids))
    elif k == "prof":
        import profile
        return profile.audience(aud["q"], aud.get("opts"), aud.get("none"))
    elif k == "q":
        rows = db.qa("SELECT DISTINCT a.user_id FROM answers a JOIN users u ON u.user_id=a.user_id "
                     "WHERE a.question_id=? AND u.blocked=0", (a,))
    else:
        pat = '%"' + quiz._like_esc(json.dumps(a, ensure_ascii=False)[1:-1]) + '"%'
        rows = db.qa("""SELECT user_id FROM sessions WHERE tag=? AND user_id IN (SELECT user_id FROM users WHERE blocked=0)
                        UNION SELECT s.user_id FROM stars s JOIN questions q ON q.id=s.question_id
                        WHERE q.tags LIKE ? ESCAPE '\\' AND s.user_id IN (SELECT user_id FROM users WHERE blocked=0)""", (a, pat))
    return [r[0] for r in rows]


def _bc_confirm(ctx, ev, st):
    st["k"] = "ad_bcwait"
    n = len(resolve_audience(st["aud"]))
    t = mk_token(ev.user_id)
    ev.send("📣 <b>مسودة البث</b>\n\n%s\n\nالجمهور: %d مستخدم" % (esc(st["text"]), n),
            kb([b("✅ ابعت", "ad", t, "bg"), b("❌ إلغاء", "ad", t, "bx")]))


def _a_bx(ctx, ev, arg, data):
    ctx.clear_state(ev.user_id)
    ev.show("اتلغى البث.", kb(_bk(ev.user_id)))


def _a_bg(ctx, ev, arg, data):
    st = ctx.get_state(ev.user_id)
    if not st or "aud" not in st:
        ev.send("مفيش مسودة.")
        return
    ctx.clear_state(ev.user_id)
    uids = resolve_audience(st["aud"])
    run_broadcast(ctx, ev.user_id, ev.chat_id, st["text"], uids, st["aud"])


def run_broadcast(ctx, admin_id, chat_id, text, uids, aud):
    bid = db.ex("INSERT INTO broadcasts(admin_id,text,audience,status,total,created_at) VALUES(?,?,?,?,?,?)",
                (admin_id, text, json.dumps(aud, ensure_ascii=False), "sending", len(uids), now())).lastrowid
    cnt = {"sent": 0, "failed": 0, "blocked": 0}
    lk = threading.Lock()
    total = len(uids)

    def finish():
        with db.shared():
            db.ex("UPDATE broadcasts SET status='done', sent=?, failed=?, blocked=?, finished_at=? WHERE id=?",
                  (cnt["sent"], cnt["failed"], cnt["blocked"], now(), bid))
        ctx.send(chat_id, "📣 البث #%d خلص: وصل %d، فشل %d، حاظرين البوت %d (من %d)."
                 % (bid, cnt["sent"], cnt["failed"], cnt["blocked"], total))

    def bump(k):
        with lk:
            cnt[k] += 1
            done = sum(cnt.values()) == total
        if done:
            finish()

    if not total:
        finish()
        return
    ctx.send(chat_id, "📣 بدأ البث #%d لـ %d مستخدم…" % (bid, total))
    for u in uids:
        ctx.sq.put(Job("sendMessage", {"chat_id": u, "text": text, "disable_web_page_preview": True}, chat_id=u,
                       on_ok=lambda r: bump("sent"),
                       on_err=lambda e: bump("blocked" if e.code == 403 else "failed")), prio=1)


# ------------------------------------------------------------ النسخ الاحتياطي
def _a_bk(ctx, ev, arg, data):
    t = mk_token(ev.user_id)
    hrs = db.get_int("backup_every_hours", 24)
    last = db.get_int("last_backup_at", 0)
    rows = [[b("💾 نسخة الآن", "ad", t, "bn"), b("⬇️ آخر نسخة", "ad", t, "bd")],
            [b(("✅ " if hrs == h else "") + ("إيقاف" if h == 0 else "%dس" % h), "ad", t, "bt:%d" % h) for h in (0, 24, 48, 168)],
            [b("📥 استيراد نسخة", "ad", t, "bi"), b("🗂 من ملف على السيرفر", "ad", t, "bsv")]]
    if backup.prev_exists():
        rows.append([b("🧹 احذف النسخة السابقة", "ad", t, "bp")])
    rows.append(_bk(ev.user_id))
    ev.show("💾 <b>النسخ الاحتياطي</b>\nالتلقائي: كل %s\nآخر نسخة: %s\nمحلياً: %d ملف"
            % ("%d ساعة" % hrs if hrs else "— (متوقف)", fmt_ts(last) if last else "-", len(backup.list_local())), kb(*rows))


def _a_bn(ctx, ev, arg, data):
    ev.send("⏳ بعمل النسخة…")

    def job():
        p = backup.create()
        ctx.send(ev.chat_id, "✅ النسخة جاهزة: %s" % esc(p.name))
        send_backup_file(ctx, ev.chat_id, p)
    threading.Thread(target=_heavy, args=(ctx, ev.chat_id, lambda c, ch: job()), daemon=True).start()


def send_backup_file(ctx, chat_id, p):
    plan = backup.split_plan(p)
    if len(plan) == 1:
        ctx.document(chat_id, p.name, p.read_bytes(), "💾 نسخة %s (بدون التوكن)" % config.BRAND, "application/zip")
        return
    ctx.send(chat_id, "📦 النسخة كبيرة (%.1f ميجا) فهتتبعت على %d أجزاء. لاستعادتها ابعت الأجزاء كلها هنا بنفس أسمائها "
             "(بأي ترتيب)، أو اختار «من ملف على السيرفر» لو لسه موجودة في backups/."
             % (p.stat().st_size / 1048576.0, len(plan)))
    for i, (nm, off, ln) in enumerate(plan):
        ctx.document(chat_id, nm, backup.read_part(p, off, ln),
                     "💾 %s — جزء %d/%d" % (p.name, i + 1, len(plan)), "application/octet-stream")


def _a_bd(ctx, ev, arg, data):
    files = backup.list_local()
    if not files:
        ev.send("مفيش نسخ محلية. اعمل نسخة الأول.")
        return
    send_backup_file(ctx, ev.chat_id, files[-1])


def _a_bt(ctx, ev, arg, data):
    h = int(arg)
    if h in (0, 24, 48, 168):
        db.set_setting("backup_every_hours", h)
    _a_bk(ctx, ev, "", data)


def _a_bi(ctx, ev, arg, data):
    ctx.set_state(ev.user_id, "ad_zip", ev.chat_id)
    ev.send("📥 ابعت ملف النسخة (zip حتى 20 ميجا، أو الأجزاء .part01-of-0N لو النسخة كبيرة). هعرضلك معاينة قبل ما أستبدل أي حاجة.")


def _a_bp(ctx, ev, arg, data):
    backup.delete_prev()
    ev.send("🧹 اتحذفت النسخة السابقة.")


def _stage_part(ctx, chat_id, uid, file_id, name):
    try:
        data = ctx.client.get_file_bytes(file_id)
        base, have, tot, joined = backup.add_part(name, data)
    except backup.BackupError as e:
        ctx.send(chat_id, "❌ %s" % esc(str(e)))
        return
    except TGError as e:
        ctx.send(chat_id, "❌ مقدرتش أنزّل الجزء (%s)" % esc(e.desc))
        return
    if joined is None:
        miss = [i for i in range(1, tot + 1) if i not in have]
        ctx.send(chat_id, "📦 استلمت %d من %d أجزاء. الناقص: %s" % (len(have), tot, "، ".join(map(str, miss))))
        return
    _stage_restore(ctx, chat_id, uid, None, data=joined)


def _a_bsv(ctx, ev, arg, data):
    files = list(reversed(backup.list_local()))[:8]
    if not files:
        ev.show("مفيش نسخ على السيرفر.", kb(_bk(ev.user_id, "bk")))
        return
    t = mk_token(ev.user_id)
    rows = [[b("%s (%.1fMB)" % (p.name[14:-4] if len(p.name) > 18 else p.name, p.stat().st_size / 1048576.0),
               "ad", t, "bsp:%d" % i)] for i, p in enumerate(files)]
    rows.append(_bk(ev.user_id, "bk", "↩️ رجوع"))
    ev.show("🗂 <b>استعادة من ملف على السيرفر</b>\nاختار النسخة:", kb(*rows))


def _a_bsp(ctx, ev, arg, data):
    files = list(reversed(backup.list_local()))[:8]
    try:
        p = files[int(arg)]
    except (ValueError, IndexError):
        ev.show("القائمة اتغيرت، افتحها تاني.", kb(_bk(ev.user_id, "bsv", "🗂 القائمة")))
        return
    ev.send("⏳ بفحص %s…" % esc(p.name))
    threading.Thread(target=_heavy, args=(ctx, ev.chat_id, _stage_restore, ev.user_id, None, p.read_bytes()),
                     daemon=True).start()


def _stage_restore(ctx, chat_id, uid, file_id, data=None):
    if backup.prev_exists():
        ctx.send(chat_id, "⛔ فيه نسخة سابقة لسه موجودة. احذفها الأول من قائمة النسخ الاحتياطي.")
        return
    try:
        if data is None:
            data = ctx.client.get_file_bytes(file_id)
        info = backup.stage_restore(data)
    except backup.BackupError as e:
        ctx.send(chat_id, "❌ %s" % esc(str(e)))
        return
    except TGError as e:
        ctx.send(chat_id, "❌ مقدرتش أنزّل الملف (%s)" % esc(e.desc))
        return
    t = mk_token(uid, {"dir": info["dir"]})
    ctx.send(chat_id, "📥 <b>معاينة النسخة</b>\nإصدار: %s\nوقت النسخ: %s\nأسئلة: %d\nصور: %d\n\n"
             "%s%s⚠️ الاستيراد هيستبدل القاعدة الحالية (بتتحفظ كـ .prev)."
             % (esc(info["version"]), esc(info["created"]), info["questions"], info["images"],
                ("🔧 " + esc(info["fixes"]) + "\n\n") if info.get("fixes") else "",
                "ℹ️ نسخة قاعدة بس: الصور الحالية هتفضل زي ما هي.\n\n" if info.get("db_only") else ""),
             kb([b("✅ استبدل دلوقتي", "ad", t, "bcf"), b("❌ إلغاء", "ad", t, "bcx")]))


def _a_bcf(ctx, ev, arg, data):
    d = data.get("dir")
    adminx.ask_typed(ctx, ev, "استعادة", "📥 <b>استبدال القاعدة بالنسخة دي</b>",
                     "القاعدة الحالية (كل الأسئلة والطلبة والإجابات) هتتحفظ كنسخة .prev وتتبدل بمحتوى النسخة.\n"
                     "الشجرة هتتفحص بعد الاستبدال، ولو فيها مشكلة بترجع القاعدة القديمة تلقائياً.",
                     "restore", {"dir": d}, "bk", "❌ إلغاء")


def _do_restore(ctx, ev, p):
    d = p.get("dir")
    ev.send("⏳ بستورد النسخة… الردود هتقف ثواني.")

    def run():
        try:
            backup.apply_restore(d)
            ctx.send(ev.chat_id, "✅ تم استيراد النسخة، والشجرة اتفحصت وسليمة. القديمة محفوظة كـ .prev (احذفها لما تتأكد).")
        except backup.BackupError as e:
            ctx.send(ev.chat_id, "❌ فشل الاستيراد ورجعت الوضع القديم: %s" % esc(str(e)))
        except Exception:
            log.exception("restore failed")
            ctx.send(ev.chat_id, "❌ فشل الاستيراد (اتحاول الرجوع للقديم). شوف اللوج.")
    threading.Thread(target=run, daemon=True).start()


def _a_bcx(ctx, ev, arg, data):
    backup.discard_stage(data.get("dir"))
    ev.show("اتلغى.", kb(_bk(ev.user_id)))


# ------------------------------------------------------------ نصوص الحالات
def on_state_text(ctx, ev, st, text):
    k = st["k"]
    if not ev.private or not db.is_admin(ev.user_id):
        ctx.clear_state(ev.user_id)
        return
    if registry.on_state(ctx, ev, st, text):
        return
    if k.startswith("ad_prf"):
        import profileui
        profileui.on_admin_text(ctx, ev, st, text)
        return
    if k == "ad_form":
        form_text(ctx, ev, st, text)
    elif k == "ad_find":
        find_question(ctx, ev, text)
    elif k in ("ad_bctext", "ad_bcarg"):
        bc_text(ctx, ev, st, text)
    elif k == "ad_img":
        ev.send("ابعت صورة أو اختار من الأزرار.")
    elif k == "ad_stopic":
        import storage
        name = text.strip()
        if not name:
            ev.send("اكتب اسم للتوبيك.")
            return
        try:
            storage.custom_topic(ctx, name)
        except ValueError as e:
            ev.send("⚠️ تليجرام رفض التوبيك: %s" % esc(e))
            return
        ctx.clear_state(ev.user_id)
        storage.screen(ctx, ev)
        return
    elif k == "ad_store":
        import storage
        # 2.7.0: نص وهو رافع ملفات = غالباً خلص: نقفل الدفعة الحالية ونبقى في وضع الرفع
        if st.get("batch"):
            storage._finalize(ctx, ev.user_id, "قفلتنا الدفعة دي. ابعت ملفات تانية أو دوس «تم».")
            st = ctx.get_state(ev.user_id) or {}
        ev.send("🗄 ابعت ملف (صورة / صوت / فيديو / مستند)، أو دوس «تم» لما تخلص.")
    elif k == "ad_arcname":
        import storage
        storage.rename_done(ctx, ev, text)
        return
    elif k == "ad_arcgid":
        import storage
        storage.update_gid(ctx, ev, text)
        return
    elif k == "ad_arcf":
        import storage
        storage.add_from_link(ctx, ev, text)
        return
    elif k == "ad_arcidx":
        ev.send("📥 ابعت ملف الفهرس (JSON) نفسه، مش نص.")
    elif k == "ad_libname":
        import library
        library.node_new(ctx, ev, text, st.get("parent") or 0, st.get("publish"))
        return
    elif k == "ad_libren":
        import library
        library.node_rename(ctx, ev, text)
        return
    elif k == "ad_libcode":
        # كود ملف من الأرشيف: نفلتره ونفتح شاشة نشره للمكتبة
        import library, re as _re
        code = _re.sub(r"[^A-Za-z0-9_\-]", "", text.strip().upper())
        row = db.q1("SELECT id FROM media_store WHERE code=? AND kind<>'backup'", (code,))
        if not row:
            ev.send("⚠️ مفيش ملف بالكود ده في الأرشيف.")
            return
        ctx.clear_state(ev.user_id)
        library.publish_pick(ctx, ev, row["id"])
        return
    elif k == "ad_audio":
        ev.send("ابعت ملف صوت أو رسالة صوتية، أو دوّس «رجوع للسؤال».")
    elif k == "ad_zip":
        ev.send("ابعت ملف zip.")
    else:
        adminx.on_state_text(ctx, ev, st, text)
