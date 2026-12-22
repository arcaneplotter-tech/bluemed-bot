# -*- coding: utf-8 -*-
"""بنك الأسئلة الخاص بالطالب: بيرفعه بنفسه (لحد 400 سؤال) ومش بيظهر لباقي الطلبة. الأدمن بيقدر يشوفه ويديره."""
import json

import admin
import config
import db
import importer
import quiz
import tree
from tg import TGError
from ui import b, kb, mk_token
from util import esc

LIMIT = config.MAX_PRIVATE_QUESTIONS     # لو اتغيّر في الكود (اختبارات) بيتفوق على الإعدادات


def limit_for(uid):
    """2.4.3: حد البنك الخاص للطالب: استثناءه ← الإعداد العام ← الافتراضي (400)."""
    if LIMIT != config.MAX_PRIVATE_QUESTIONS:
        return LIMIT
    import settings
    return settings.get("private_limit", uid)


def file_limit_bytes(uid):
    import settings
    return settings.get("student_file_mb", uid) * 1024 * 1024


def count(uid):
    return db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=?", (uid,))[0]


def bank_screen(ctx, ev):
    uid = ev.user_id
    n = count(uid)
    t = mk_token(uid)
    txt = ["📁 <b>بنكي الخاص</b>",
           "عندك %d سؤال من %d%s." % (n, limit_for(uid), " (وصلت للحد، امسح شوية لو عايز ترفع أكتر)" if n >= limit_for(uid) else ""),
           "الأسئلة دي بتظهرلك إنت بس بين الطلبة، ومش بتدخل في إحصائيات الكلية."]
    rows = []
    if n:
        rows.append([b("📚 تصفّح بنكي (%d)" % n, "su", t, "br")])
    if n < limit_for(uid):
        rows.append([b("📤 ارفع أسئلة", "su", t, "up")])
    rows.append([b("📥 نزّل القالب", "su", t, "tpl")])
    if n:
        rows.append([b("🗑 امسح بنكي كله", "su", t, "clr")])
    rows.append([b("📋 القائمة", "mn", t, "home")])
    ev.show("\n".join(txt), kb(*rows))


def upload_prompt(ctx, ev):
    ctx.set_state(ev.user_id, "stu_up", ev.chat_id)
    left = max(0, limit_for(ev.user_id) - count(ev.user_id))
    ev.send("📤 ابعتلي ملف الأسئلة (Excel أو CSV أو JSON).\n"
            "فاضل لك مكان لـ %d سؤال.\n\n"
            "الأعمدة المهمة: type و prompt و choice_1 و choice_2 و accepted.\n"
            "لو حابب ترتّبهم في أقسام زوّد عمود path، مثلاً: أمراض باطنة > قلب.\n"
            "لو مفيش path هتتحط كلها تحت «بنكي».\n"
            "محتاج القالب؟ دوس «نزّل القالب» من بنكي الخاص.\n\n"
            "ولو غيّرت رأيك ابعت /cancel." % left)


def handle_document(ctx, ev, doc):
    if not ev.private:
        return
    name = doc.get("file_name") or "file"
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    size = doc.get("file_size") or 0
    if ext not in ("xlsx", "csv", "json"):
        ev.send("الملف لازم يكون Excel أو CSV أو JSON.")
        return
    if size > file_limit_bytes(ev.user_id):
        ev.send("الملف كبير (%.1f ميجا). الحد الأقصى %d ميجا." % (size / 1048576.0, file_limit_bytes(ev.user_id) // 1048576))
        return
    ev.send("⏳ بقرا الملف...")
    import threading
    threading.Thread(target=admin._heavy, args=(ctx, ev.chat_id, _do_upload, ev.user_id, doc["file_id"], name, ext),
                     daemon=True).start()


def _do_upload(ctx, chat_id, uid, file_id, name, ext):
    try:
        data = ctx.client.get_file_bytes(file_id)
    except TGError as e:
        ctx.send(chat_id, "ماقدرتش أنزّل الملف (%s). جرّب تبعته تاني." % esc(e.desc or e.code))
        return
    left = limit_for(uid) - count(uid)
    if left <= 0:
        ctx.send(chat_id, "بنكك وصل للحد (%d سؤال). امسح شوية الأول أو امسح البنك كله وارفع من جديد." % limit_for(uid))
        return
    bid, info = importer.create_preview(uid, name, data, ext, owner=uid, default_path=["بنكي"], limit=left)
    if "fatal" in info:
        ctx.send(chat_id, "الملف ماينفعش:\n%s" % esc(info["fatal"]))
        return
    ctx.clear_state(uid)
    head, sample = importer.preview_texts(bid, info, name, student=True)
    t = mk_token(uid, {"batch": bid})
    if not info["valid"]:
        ctx.send(chat_id, head)
        return
    ctx.send(chat_id, head, kb([b("✅ ضيفهم لبنكي (%d)" % len(info["valid"]), "su", t, "ok%d" % bid)],
                               [b("❌ إلغاء", "su", t, "no%d" % bid)]))


def _my_batch(uid, bid):
    r = db.q1("SELECT * FROM import_batches WHERE id=? AND admin_id=? AND owner_id=?", (bid, uid, uid))
    return r


def on_action(ctx, ev, extra, data):
    uid = ev.user_id
    if extra == "home":
        bank_screen(ctx, ev)
    elif extra == "up":
        upload_prompt(ctx, ev)
    elif extra == "tpl":
        blob = importer.template_xlsx()
        if blob is None:
            blob = importer.template_csv()
            ctx.document(uid, "template.csv", blob, "قالب الأسئلة", "text/csv")
        else:
            ctx.document(uid, "template.xlsx", blob, "قالب الأسئلة. الأمثلة جواه active=no بس مش هتفرق، أسئلتك بتتفعّل لوحدها.",
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    elif extra == "br":
        root = tree.owner_root(uid)
        if not root:
            bank_screen(ctx, ev)
            return
        quiz.node_screen(ctx, ev, root)
    elif extra == "clr":
        t = mk_token(uid)
        ev.show("متأكد إنك عايز تمسح بنكك كله (%d سؤال)؟ ده ماينفعش يترجّع." % count(uid),
                kb([b("أيوه امسحه", "su", t, "clry"), b("لأ", "su", t, "home")]))
    elif extra == "clry":
        import adminx
        ids = [r[0] for r in db.qa("SELECT id FROM questions WHERE owner_id=?", (uid,))]
        adminx.delete_questions(ids)
        ev.show("اتمسح بنكك (%d سؤال)." % len(ids), kb([b("📁 بنكي", "su", mk_token(uid), "home")]))
    elif extra.startswith("ok") or extra.startswith("no"):
        try:
            bid = int(extra[2:])
        except ValueError:
            return
        if not _my_batch(uid, bid):
            ev.show("الدفعة دي مش بتاعتك.", kb([b("📁 بنكي", "su", mk_token(uid), "home")]))
            return
        if extra.startswith("no"):
            importer.set_status(bid, "cancelled")
            ev.show("تمام، ألغيت الرفع.", kb([b("📁 بنكي", "su", mk_token(uid), "home")]))
            return
        b0 = _my_batch(uid, bid)
        if b0["status"] == "preview" and b0["valid_count"] > limit_for(uid) - count(uid):
            importer.set_status(bid, "cancelled")
            ev.show("المكان اتملى في الأثناء. ألغيت الرفع.", kb([b("📁 بنكي", "su", mk_token(uid), "home")]))
            return
        r = importer.commit_batch(bid)
        if r is None:
            ev.show("الرفع ده اتنفذ قبل كده.", kb([b("📁 بنكي", "su", mk_token(uid), "home")]))
            return
        ev.show("تمام، ضفت %d سؤال لبنكك. دلوقتي عندك %d." % (r["written"], count(uid)),
                kb([b("📚 تصفّح بنكي", "su", mk_token(uid), "br")], [b("📋 القائمة", "mn", mk_token(uid), "home")]))
