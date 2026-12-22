# -*- coding: utf-8 -*-
"""لوحة الأدمن (الجزء 2): التصنيف، العمليات الجماعية، الاختبارات، النشاط وجودة الأسئلة."""
import json
import logging
import os
import re
import shutil

import admin
import config
import db
import importer
import learn
import quiz
import quizzes
import tree
import undo
from ui import b, kb, mk_token, urlb
from util import csv_safe, esc, fmt_ts, norm_search, now, short

log = logging.getLogger("adminx")

PERMS = {"tr": "upload", "trc": "upload", "trx": "upload", "trn": "upload", "trm": "upload", "trl": "upload", "trd": "upload", "trp": "upload", "trpa": "upload",
         "pk": "upload", "po": "upload",
         "bkp": "upload", "bkn": "upload", "bkf": "upload", "bkq": "upload", "bkt": "upload", "bkc": "upload",
         "bkb": "upload", "bkpn": "upload", "bka": "upload", "bkx": "upload", "bkl": "upload",
         "zl": "upload", "zn": "upload", "zu": "upload", "zq": "upload", "zc": "upload", "zo": "upload", "zv": "upload", "zs": "upload",
         "zd1": "upload", "zd2": "upload", "zb": "upload", "zx": "upload", "zk": "upload",
         "us": "progress", "uo": "progress", "usq": "progress", "ub": "progress", "ubx": "progress", "ubd1": "upload", "ubd2": "upload",
         "upm": "upload", "pm": "upload", "un": "progress", "uex": "progress", "ua": "progress", "uq": "progress",
         "an": "progress", "uu1": "upload", "uu2": "upload", "ki": "upload", "kb": "upload", "qa": "reports", "qah": "reports", "qas": "reports"}
FUNCS = {}


def _reg(fn):
    FUNCS[fn.__name__[3:]] = fn
    return fn


def _bk(ev, extra="pn", label="↩️ لوحة الأدمن"):
    return admin._bk(ev.user_id, extra, label)


def _like(s):
    return quiz._like_esc(s)


# ============================================================ تأكيد بكلمة مكتوبة + نتيجة + تراجع
CONFIRM = {}        # act -> fn(ctx, ev, payload)


def ask_typed(ctx, ev, word, title, lines, act, payload, back="pn", back_label="❌ إلغاء"):
    """شاشة تأكيد: بتشرح إيه اللي هيحصل وكام سؤال هيتأثر وتطلب كلمة تتكتب. مفيش تنفيذ قبلها."""
    ctx.set_state(ev.user_id, "ad_cfw", ev.chat_id, word=word, act=act, payload=payload)
    ev.show("%s\n\n%s\n\n✍️ للتأكيد اكتب كلمة <b>%s</b> بالظبط (/cancel للإلغاء). لحد ما تكتبها مفيش حاجة هتتغير."
            % (title, lines, esc(word)), kb(_bk(ev, back, back_label)))


def delete_impact(ids):
    """م3: (عدد الجلسات المفتوحة اللي فيها الأسئلة دي، عدد الاختبارات اللي فيها الأسئلة دي)."""
    sessions = set()
    for i in range(0, len(ids), 400):
        ch = ids[i:i + 400]
        sessions.update(r[0] for r in db.qa(
            "SELECT DISTINCT s.id FROM sessions s JOIN session_items it ON it.session_id=s.id "
            "WHERE s.status='open' AND it.question_id IN (%s)" % ",".join("?" * len(ch)), ch))
    idset, quizzes_n = set(ids), 0
    for r in db.qa("SELECT qids FROM quizzes"):
        try:
            if idset.intersection(json.loads(r[0] or "[]")):
                quizzes_n += 1
        except ValueError:
            pass
    return len(sessions), quizzes_n


def _run_confirmed(ctx, ev, st, text):
    if text.strip() != st["word"]:
        ev.send("الكلمة مش مطابقة. اكتب «%s» بالظبط، أو /cancel عشان تلغي." % esc(st["word"]))
        return
    ctx.clear_state(ev.user_id)
    fn = CONFIRM.get(st["act"])
    if fn is None:
        ev.send("⛔ العملية دي مبقتش متاحة. ابدأ من جديد.")
        return
    try:
        fn(ctx, ev, st["payload"])
    except Exception:
        log.exception("confirmed action failed: %s", st["act"])
        ev.send("⚠️ حصل خطأ أثناء التنفيذ. اتسجل في اللوج. العملية كانت في معاملة واحدة فمفيش حاجة اتغيرت، "
                "ممكن تراجع الأرقام وتجرب تاني.", kb(_bk(ev)))


def _leftovers(ev, old_parent=None):
    """2.4.3: بعد أي نقل/دمج/حذف: لو فضل فرع فاضي (خصوصاً الأب القديم) نعرض زرار مسحه مباشرة."""
    rows, tok = [], mk_token(ev.user_id)
    nid, top = old_parent, None
    while nid:
        n = tree.get(nid)
        if not n or n["owner_id"] or undo.subtree_question_ids(nid):
            break
        top = n
        nid = n["parent_id"]
    if top:
        rows.append([b("🗑 امسح «%s» (بقى فاضي)" % short(top["name"], 22), "ad", tok, "trx:%d" % top["id"])])
    total = tree.empty_roots(0)[1]
    if total:
        rows.append([b("🧹 الفروع الفاضية (%d)" % total, "ad", tok, "trp:0")])
    return rows


def _result(ev, text, back=None, log_id=None, extra=None):
    """شاشة نتيجة بالأرقام + زرار تراجع لو العملية اتسجلت."""
    rows = []
    if log_id:
        d = undo.describe()
        if d and d["id"] == log_id:
            rows.append([b("↩️ تراجع عن العملية دي", "ad", mk_token(ev.user_id), "uu1:%d" % log_id)])
            text += "\n\n<i>تقدر تتراجع عنها لمدة %d دقيقة (طول ما محصلش عملية بعدها).</i>" % d["mins_left"]
    rows.extend(extra or [])
    rows.append(back or _bk(ev))
    ev.show(text, kb(*rows))


@_reg
def _a_uu1(ctx, ev, arg, data):
    d = undo.describe()
    if not d or d["id"] != int(arg or 0):
        ev.show("⛔ مفيش عملية تنفع تتراجع دلوقتي (يا إما عدّى الوقت، يا إما حصلت عملية بعدها، يا إما اتراجعت).", kb(_bk(ev)))
        return
    t = mk_token(ev.user_id)
    ev.show("↩️ هتتراجع عن: <b>%s</b>\nباقي %d دقيقة.\nمتأكد؟" % (esc(d["label"]), d["mins_left"]),
            kb([b("✅ أيوه تراجع", "ad", t, "uu2:%d" % d["id"]), b("❌ لأ", "ad", t, "pn")]))


@_reg
def _a_uu2(ctx, ev, arg, data):
    try:
        msg = undo.undo(int(arg or 0))
    except undo.UndoError as e:
        ev.show("⛔ %s" % esc(str(e)), kb(_bk(ev)))
        return
    ev.show("✅ <b>تم التراجع.</b>\n" + msg, kb(_bk(ev, "tr:0", "↩️ التصنيف")))


# ============================================================ اختيار مكان في الشجرة (مشترك)
class _Abort(Exception):
    pass


def _dest_names(nid, mk):
    return (tree.names(nid) if nid else []) + list(mk or [])


def _materialize(nid, mk):
    """2.4.2: المسار الجديد اللي الأدمن كتبه بيتعمل هنا (جوه العملية المسجلة) مش قبل التأكيد،
    فلو لغى أو فشل ماتتسابش عقد فاضية."""
    if not mk:
        return nid
    return tree.create_under(nid, mk)[0]


def _split_new_path(path):
    """يقسم المسار المكتوب لـ (أعمق عقدة عامة موجودة، الأسماء الناقصة)."""
    parent = 0
    for i, name in enumerate(path):
        r = db.q1("SELECT id FROM nodes WHERE parent_id=? AND name=? AND owner_id=0", (parent, name))
        if r is None:
            return parent, path[i:]
        parent = r[0]
    return parent, []


def picker(ctx, ev, nid, purpose, pctx=None, title="اختار المكان"):
    node = tree.get(nid) if nid else None
    kids = tree.children(nid, active_only=False)
    tok = mk_token(ev.user_id, {"p": purpose, "c": pctx or {}, "n": nid})
    rows = [[b("📂 %s (%d)" % (k["name"], k["cnt"]), "ad", tok, "pk:%d" % k["id"])] for k in kids[:20]]
    rows.append([b("✅ اختار %s" % ("ده: " + short(node["name"], 25) if node else "كل البنك (الجذر)"), "ad", tok, "po:%d" % nid)])
    if purpose in ("mvq", "mvn", "promote", "adopt"):
        rows.append([b("🆕 اكتب مسار جديد", "ad", tok, "po:new")])
    if purpose == "qz":
        rows.append([b("📤 أرفع أسئلة خاصة بالاختبار (ملف)", "ad", tok, "zu")])
    rows.append([b("⬆️ فوق", "ad", tok, "pk:%d" % (node["parent_id"] if node else 0))] if node else [])
    rows.append([b("❌ إلغاء", "ad", tok, "po:x")])
    ev.show("📂 <b>%s</b>\nالمكان الحالي: %s" % (esc(title), esc(" › ".join(tree.names(nid)) if nid else "الجذر")), kb(*rows))


@_reg
def _a_pk(ctx, ev, arg, data):
    picker(ctx, ev, int(arg or 0), data.get("p"), data.get("c"))


@_reg
def _a_po(ctx, ev, arg, data):
    p, c = data.get("p"), data.get("c") or {}
    if arg == "x":
        ev.show("اتلغى.", kb(_bk(ev)))
        return
    if arg == "new":
        ctx.set_state(ev.user_id, "ad_newpath", ev.chat_id, p=p, c=c)
        ev.send("📝 ابعت المسار الجديد بالشكل: Surgery > Breast > Lecture 1  (/cancel للإلغاء)")
        return
    _picked(ctx, ev, p, c, int(arg))


def _picked(ctx, ev, purpose, c, nid):
    mk = c.get("mk") or []
    if purpose == "bulk":
        spec = dict(c.get("spec") or {})
        spec["n"] = nid
        _bulk_set(ctx, ev, spec)
    elif purpose == "mvq":
        spec = c.get("spec") or {}
        ids = bulk_ids(spec)
        if not ids:
            ev.send("مفيش أسئلة.")
            return
        if nid == 0 and not mk:
            ev.send("لازم تختار مكان محدد (مش الجذر).")
            return
        moved, skipped = len(ids), {}
        if not mk:
            try:
                moved, skipped = tree.move_questions(ids, nid, dry=True)
            except ValueError as e:
                ev.send("⛔ " + esc(str(e)))
                return
        dest = " › ".join(_dest_names(nid, mk))
        ask_typed(ctx, ev, "انقل", "📦 <b>نقل أسئلة جماعي</b>",
                  "الفلتر:\n%s\n\nالمطابق: <b>%d</b> سؤال\nإلى: <b>%s</b>\n\n%s\nمسار الأسئلة المنقولة هيتغير، والطلبة هيلاقوها في المكان الجديد."
                  % (_spec_text(spec), len(ids), esc(dest), tree.move_report(moved, skipped).replace("اتنقل", "هيتنقل").replace("اتجاهلت", "هيتجاهل")),
                  "mvq", {"ids": ids, "nid": nid, "mk": mk}, "bkb", "🧰 رجوع للفلتر")
    elif purpose == "mvn":
        err = tree.move(c["nid"], nid, dry=True)
        back = _bk(ev, "tr:%d" % c["nid"], "↩️ التصنيف")
        node = tree.get(c["nid"])
        if not node:
            ev.show("⛔ العقدة مبقتش موجودة.", kb(back))
            return
        if err and mk and err.startswith("هي أصلاً"):
            err = None
        if err and not mk and err.startswith("المكان الجديد فيه عقدة اسمها"):
            dst = tree.clash_target(c["nid"], nid)
            plan = tree.merge_plan(c["nid"], dst) if dst else {"error": err}
            if plan.get("error"):
                ev.show("⛔ " + esc(plan["error"]), kb(back))
                return
            ask_typed(ctx, ev, "ادمج", "🔀 <b>دمج فرعين بنفس الاسم</b>",
                      "في «%s» فيه فرع اسمه «%s» بالفعل.\nلو كملت: كل اللي جوه «%s» (من: %s) هيتحط جوه الفرع الموجود ده، "
                      "والفروع المتطابقة جواهم هتتدمج كمان، وبعدها الفرع الفاضي بتاع «%s» بيتشال.\n"
                      "الأسئلة اللي هتتنقل: <b>%d</b> · فروع هتتدمج: <b>%d</b> · فروع هتتنقل: <b>%d</b>\n"
                      "<i>تقدر تتراجع عنها بعدها.</i>"
                      % (esc(" › ".join(tree.names(nid)) if nid else "الجذر"), esc(node["name"]), esc(node["name"]),
                         esc(" › ".join(tree.names(node["parent_id"])) or "الجذر"), esc(node["name"]),
                         plan["questions"], plan["merged"], plan["moved"]),
                      "mgn", {"src": c["nid"], "dst": dst}, "tr:%d" % c["nid"], "↩️ التصنيف")
            return
        if err:
            ev.show("⛔ " + esc(err), kb(back))
            return
        qn = len(undo.subtree_question_ids(c["nid"]))
        ask_typed(ctx, ev, "انقل", "📦 <b>نقل عقدة</b>",
                  "العقدة: <b>%s</b>\nمن: %s\nإلى: <b>%s</b>%s\nالأسئلة اللي هتتحرك معاها: <b>%d</b> (ومسارها هيتحدّث)"
                  % (esc(node["name"]), esc(" › ".join(tree.names(node["parent_id"])) or "الجذر"),
                     esc(" › ".join(_dest_names(nid, mk)) or "الجذر"),
                     (" (فروع جديدة هتتعمل: %d)" % len(mk)) if mk else "", qn),
                  "mvn", {"nid": c["nid"], "to": nid, "mk": mk}, "tr:%d" % c["nid"], "↩️ التصنيف")
    elif purpose == "adopt":
        spec = c.get("spec") or {}
        ids = bulk_ids(spec)
        if not ids:
            ev.send("مفيش أسئلة.")
            return
        if nid == 0 and not mk:
            ev.send("لازم تختار مكان محدد في البنك العام (مش الجذر).")
            return
        ask_typed(ctx, ev, "انقل", "📥 <b>نقل من البنك الخاص/الاختبارات للبنك العام</b>",
                  "الفلتر:\n%s\n\nالأسئلة: <b>%d</b>\nهتبقى تحت: <b>%s</b>\n"
                  "• هتبقى <b>غير فعّالة</b> لحد ما تراجعها وتفعّلها.\n• المكرر (موجود في العام) هيتخطّى.\n"
                  "• بعد النقل الأسئلة دي هتبقى ملك البنك العام ومش هتظهر في بنك الطالب."
                  % (_spec_text(spec), len(ids), esc(" › ".join(_dest_names(nid, mk)))),
                  "adopt", {"ids": ids, "nid": nid, "mk": mk}, "bkb", "🧰 رجوع للفلتر")
    elif purpose == "imp":
        if nid == 0:
            ev.send("اختار فرع محدد (أو استخدم زرار «المسار زي الملف»).")
            return
        bid = c["bid"]
        ok, msg = importer.reroot_batch(bid, tree.names(nid))
        if not ok:
            ev.send("⛔ " + esc(msg))
            return
        admin.send_preview(ctx, ev.chat_id, ev.user_id, bid)
    elif purpose == "qz":
        _quiz_node_picked(ctx, ev, nid)
    elif purpose == "promote":
        if nid == 0 and not mk:
            ev.send("اختار مكان محدد في البنك العام (مش الجذر).")
            return
        ids = [c["q"]] if c.get("q") else [r[0] for r in db.qa("SELECT id FROM questions WHERE owner_id=? ORDER BY rowid", (c["uid"],))]
        created = []
        try:
            with undo.op(ev.user_id, "نسخ %d سؤال للبنك العام" % len(ids)) as o:
                nid = _materialize(nid, mk)
                copied, skipped = promote(ids, nid, created)
                o.created = created
                o.record = bool(copied) or bool(mk)
        except ValueError as e:
            ev.send("⛔ " + esc(str(e)) + "\nمفيش حاجة اتغيرت.")
            return
        t = mk_token(ev.user_id)
        _result(ev, "اتنسخ <b>%d</b> سؤال إلى «%s»%s.\nاتعملوا <b>غير فعّالين</b> عشان تراجعهم الأول، وبعدها فعّلهم من العمليات الجماعية."
                % (copied, esc(" › ".join(tree.names(nid))), (" (وتخطّيت %d مكرر)" % skipped) if skipped else ""),
                _bk(ev), o.info.get("log_id"))


def _act_mvq(ctx, ev, p):
    ids, nid, mk = p["ids"], p["nid"], p.get("mk") or []
    try:
        with undo.op(ev.user_id, "نقل %d سؤال إلى «%s»" % (len(ids), " › ".join(_dest_names(nid, mk))), ids) as o:
            nid = _materialize(nid, mk)
            moved, skipped = tree.move_questions(ids, nid)
            o.record = moved > 0 or bool(mk)
    except ValueError as e:
        ev.show("⛔ " + esc(str(e)) + "\nمفيش حاجة اتغيرت.", kb(_bk(ev, "bkb", "🧰 رجوع للفلتر")))
        return
    _result(ev, "✅ " + tree.move_report(moved, skipped, esc(" › ".join(tree.names(nid)))),
            _bk(ev, "bkb", "🧰 رجوع للفلتر"), o.info.get("log_id"), extra=_leftovers(ev))


def _act_mvn(ctx, ev, p):
    nid, to, mk = p["nid"], p["to"], p.get("mk") or []
    node = tree.get(nid)
    if not node:
        ev.show("⛔ العقدة مبقتش موجودة.", kb(_bk(ev)))
        return
    qids = undo.subtree_question_ids(nid)
    err = None
    old_parent = node["parent_id"]
    try:
        with undo.op(ev.user_id, "نقل العقدة «%s»" % node["name"], qids) as o:
            to = _materialize(to, mk)
            err = tree.move(nid, to)
            if err:
                raise _Abort(err)
    except (_Abort, ValueError) as e:
        err = str(e)
    if err:
        ev.show("⛔ " + esc(err) + "\nمفيش حاجة اتغيرت.", kb(_bk(ev, "tr:%d" % nid, "↩️ التصنيف")))
        return
    _result(ev, "✅ اتنقلت العقدة «%s» إلى «%s».\nاتحدّث مسار <b>%d</b> سؤال."
            % (esc(node["name"]), esc(" › ".join(tree.names(to)) if to else "الجذر"), len(qids)),
            _bk(ev, "tr:%d" % nid, "↩️ التصنيف"), o.info.get("log_id"), extra=_leftovers(ev, old_parent))


def _act_mgn(ctx, ev, p):
    src, dst = p["src"], p["dst"]
    a, d = tree.get(src), tree.get(dst)
    if not a or not d:
        ev.show("⛔ واحد من الفرعين مبقاش موجود. ارجع للتصنيف وجرّب تاني.", kb(_bk(ev, "tr:0", "↩️ التصنيف")))
        return
    qids = undo.subtree_question_ids(src) + undo.subtree_question_ids(dst)
    old_parent = a["parent_id"]
    try:
        with undo.op(ev.user_id, "دمج «%s» في «%s»" % (a["name"], " › ".join(tree.names(dst))), qids) as o:
            st = tree.merge(src, dst)
            if tree.verify():
                raise ValueError("الشجرة بعد الدمج مش سليمة")
    except ValueError as e:
        ev.show("⛔ " + esc(str(e)) + "\nمفيش حاجة اتغيرت.", kb(_bk(ev, "tr:0", "↩️ التصنيف")))
        return
    _result(ev, "✅ اتدمج «%s» جوه «%s».\nاتنقل <b>%d</b> سؤال، واتدمج %d فرع واتنقل %d."
            % (esc(a["name"]), esc(" › ".join(tree.names(dst))), st["questions"], st["merged"], st["moved"]),
            _bk(ev, "tr:%d" % dst, "↩️ التصنيف"), o.info.get("log_id"), extra=_leftovers(ev, old_parent))


def _act_adopt(ctx, ev, p):
    ids, nid, mk = p["ids"], p["nid"], p.get("mk") or []
    try:
        with undo.op(ev.user_id, "نقل %d سؤال للبنك العام" % len(ids), ids) as o:
            nid = _materialize(nid, mk)
            n, skipped = tree.adopt(ids, nid)
            o.record = n > 0 or bool(mk)
    except ValueError as e:
        ev.show("⛔ " + esc(str(e)) + "\nمفيش حاجة اتغيرت.", kb(_bk(ev, "bkb", "🧰 رجوع للفلتر")))
        return
    _result(ev, "✅ " + tree.adopt_report(n, skipped, esc(" › ".join(tree.names(nid)))),
            _bk(ev, "bkb", "🧰 رجوع للفلتر"), o.info.get("log_id"), extra=_leftovers(ev))


def _act_rename(ctx, ev, p):
    nid, new = p["nid"], p["new"]
    node = tree.get(nid)
    if not node:
        ev.send("⛔ العقدة مبقتش موجودة.")
        return
    qids = undo.subtree_question_ids(nid)
    old = node["name"]
    with undo.op(ev.user_id, "إعادة تسمية «%s» إلى «%s»" % (old, new), qids) as o:
        err = tree.rename(nid, new)
        o.record = err is None
    if err:
        ev.send("⛔ " + esc(err) + "\nمفيش حاجة اتغيرت.")
        return
    _result(ev, "✅ اتغير الاسم من «%s» إلى «%s».\nاتحدّث مسار <b>%d</b> سؤال." % (esc(old), esc(new), len(qids)),
            _bk(ev, "tr:%d" % nid, "↩️ التصنيف"), o.info.get("log_id"))


def _act_prune(ctx, ev, p):
    days = p.get("days")
    with undo.op(ev.user_id, "مسح العقد الفاضية") as o:
        n = tree.prune_empty(days)
        o.record = n > 0
    _result(ev, "🧹 اتمسح <b>%d</b> عقدة فاضية." % n if n else "مفيش عقد اتمسحت.", _bk(ev, "tr:0", "↩️ التصنيف"), o.info.get("log_id"))


def _act_prune1(ctx, ev, p):
    nid = p["nid"]
    node = tree.get(nid)
    if not node:
        ev.show("الفرع ده اتمسح قبل كده.", kb(_bk(ev, "trp:0", "↩️ الفروع الفاضية")))
        return
    name = " › ".join(tree.names(nid))
    try:
        with undo.op(ev.user_id, "مسح الفرع الفاضي «%s»" % name) as o:
            n = tree.delete_empty_subtree(nid)
    except ValueError as e:
        ev.show("⛔ " + esc(str(e)) + "\nمفيش حاجة اتمسحت.", kb(_bk(ev, "trp:0", "↩️ الفروع الفاضية")))
        return
    _result(ev, "🗑 اتمسح الفرع «%s» (%d عقدة)." % (esc(name), n), _bk(ev, "trp:0", "↩️ الفروع الفاضية"), o.info.get("log_id"))


def _act_del(ctx, ev, p):
    import backup
    ids = p["ids"]
    try:
        bk = backup.create()
    except Exception:
        log.exception("pre-delete backup failed")
        ev.send("⛔ مقدرتش أعمل نسخة احتياطية قبل الحذف، فالحذف اتلغى ومفيش حاجة اتمسحت.", kb(_bk(ev)))
        return
    n_ans = sum(db.q1("SELECT COUNT(*) FROM answers WHERE question_id IN (%s)" % ",".join("?" * len(ch)), ch)[0]
                for ch in [ids[i:i + 400] for i in range(0, len(ids), 400)])
    tree.delete_questions(ids)
    ev.show("🗑 اتحذف <b>%d</b> سؤال نهائياً (ومعاهم %d إجابة طلاب وكل النجوم والتقارير والصور).\n"
            "💾 اتعملت نسخة احتياطية قبل الحذف: <code>%s</code>\n"
            "<i>الحذف مفيهوش «تراجع». لو غلطت، استورد النسخة دي من قائمة النسخ الاحتياطي.</i>\n"
            "الفروع الفاضية فضلت زي ما هي (تقدر تمسحها من الزرار اللي تحت)." % (len(ids), n_ans, esc(bk.name)),
            kb(*(_leftovers(ev) + [_bk(ev)])))


CONFIRM.update({"restore": lambda ctx, ev, p: admin._do_restore(ctx, ev, p), "mvq": _act_mvq, "mvn": _act_mvn, "adopt": _act_adopt, "mgn": _act_mgn, "rename": _act_rename,
                "prune": _act_prune, "prune1": _act_prune1, "del": _act_del})


# ============================================================ متصفح التصنيف
@_reg
def _a_tr(ctx, ev, arg, data):
    nid = int(arg or 0)
    node = tree.get(nid) if nid else None
    if nid and not node:
        nid, node = 0, None
    kids = tree.children(nid, active_only=False)
    tok = mk_token(ev.user_id)
    own = db.q1("SELECT COUNT(*), SUM(active) FROM questions WHERE node_id=?", (nid,)) if nid else None
    total = tree.count_subtree(nid, active_only=False)
    act = tree.count_subtree(nid, active_only=True)
    lines = ["📂 <b>%s</b>" % esc(" › ".join(tree.names(nid)) if nid else "الجذر (كل التصنيف)"),
             "أسئلة في الشجرة: %d (فعّال %d)" % (total, act)]
    if own and own[0]:
        lines.append("أسئلة مباشرة هنا: %d" % own[0])
    rows = [[b("📂 %s (%d)" % (k["name"], k["cnt"]), "ad", tok, "tr:%d" % k["id"])] for k in kids[:25]]
    if len(kids) > 25:
        lines.append("… و %d عقدة كمان (استخدم 🧰 للتحكم الجماعي)" % (len(kids) - 25))
    rows.append([b("➕ فرع جديد هنا", "ad", tok, "trc:%d" % nid)])
    if node:
        rows.append([b("✏️ إعادة تسمية", "ad", tok, "trn:%d" % nid), b("📦 نقل", "ad", tok, "trm:%d" % nid)])
        rows.append([b("🔗 رابط", "ad", tok, "trl:%d" % nid), b("🧰 عمليات على ده", "ad", tok, "bkn:%d" % nid)])
        if not node["owner_id"] and total == 0:
            rows.append([b("🗑 امسح الفرع ده (فاضي)", "ad", tok, "trx:%d" % nid)])
        rows.append([b("⬆️ فوق", "ad", tok, "tr:%d" % node["parent_id"])])
    else:
        rows.append([b("🧹 الفروع الفاضية (%d)" % tree.empty_roots(0)[1], "ad", tok, "trp:0")])
        d = undo.describe()
        if d:
            rows.append([b("↩️ تراجع: %s" % short(d["label"], 28), "ad", tok, "uu1:%d" % d["id"])])
    rows.append(_bk(ev))
    ev.show("\n".join(lines), kb(*rows), fold=True)


@_reg
def _a_trc(ctx, ev, arg, data):
    nid = int(arg or 0)
    node = tree.get(nid) if nid else None
    if nid and (not node or node["owner_id"]):
        ev.show("⛔ مينفعش تضيف فرع هنا.", kb(_bk(ev, "tr:0", "↩️ التصنيف")))
        return
    ctx.set_state(ev.user_id, "ad_nnode", ev.chat_id, nid=nid)
    ev.send("➕ هتضيف فرع جديد تحت: <b>%s</b>\nابعت الاسم (أو أكتر من مستوى بفاصل &gt; زي: Term 7 &gt; Abdomen). /cancel للإلغاء."
            % esc(" › ".join(tree.names(nid)) if nid else "الجذر"))


@_reg
def _a_trn(ctx, ev, arg, data):
    ctx.set_state(ev.user_id, "ad_nrename", ev.chat_id, nid=int(arg))
    ev.send("✏️ ابعت الاسم الجديد للعقدة (/cancel للإلغاء):")


@_reg
def _a_trm(ctx, ev, arg, data):
    picker(ctx, ev, 0, "mvn", {"nid": int(arg)}, "انقل العقدة تحت:")


@_reg
def _a_trl(ctx, ev, arg, data):
    node = tree.get(int(arg))
    if not node:
        return
    link = quiz.node_link(ctx, node)
    ev.send("🔗 <b>%s</b>\n<code>%s</code>\nالرابط ده بيفتح الأسئلة دي للطالب مباشرة (حتى لو اتنقلت أو اتغير اسمها)."
            % (esc(" › ".join(tree.names(node["id"]))), link),
            kb([urlb("📤 شارك", quiz.share_url(link, node["name"]))]))


PRUNE_PAGE = 8


@_reg
def _a_trp(ctx, ev, arg, data):
    """2.4.3: شاشة الفروع الفاضية: كل فرع فاضي بزرار مسح، ومسح الكل بكلمة تأكيد، حتى الجديدة."""
    page = max(0, int(arg or 0))
    roots, total = tree.empty_roots(0)
    old_n = len(tree.empty_nodes()[0])
    back = _bk(ev, "tr:0", "↩️ التصنيف")
    if not roots:
        ev.show("🧹 مفيش فروع فاضية. كل الفروع فيها أسئلة. 👍", kb(back))
        return
    tok = mk_token(ev.user_id)
    chunk = roots[page * PRUNE_PAGE:(page + 1) * PRUNE_PAGE]
    rows = [[b("🗑 %s (%d)" % (short(x["path"], 34), x["nodes"]), "ad", tok, "trx:%d" % x["id"])] for x in chunk]
    nav = []
    if page > 0:
        nav.append(b("◀️", "ad", tok, "trp:%d" % (page - 1)))
    if (page + 1) * PRUNE_PAGE < len(roots):
        nav.append(b("▶️", "ad", tok, "trp:%d" % (page + 1)))
    if nav:
        rows.append(nav)
    rows.append([b("🧹 امسح كل الفاضي (%d فرع)" % total, "ad", tok, "trpa")])
    rows.append(back)
    ev.show("🧹 <b>الفروع الفاضية</b> (بدون أي سؤال، فعّال أو غير فعّال)\n"
            "الإجمالي: <b>%d</b> فرع في <b>%d</b> مجموعة (منهم %d أقدم من %d أيام).\n"
            "الرقم بين القوسين = عدد الفروع جواها.\n<i>اضغط على فرع لمسحه لوحده. فيه تراجع بعد المسح.</i>\n"
            "الطلبة مبيشوفوش الفروع الفاضية أصلاً؛ بتظهرلك إنت بس." % (total, len(roots), old_n, config.PRUNE_MIN_AGE_DAYS),
            kb(*rows))


@_reg
def _a_trpa(ctx, ev, arg, data):
    roots, total = tree.empty_roots(0)
    if not roots:
        ev.show("🧹 مفيش فروع فاضية.", kb(_bk(ev, "tr:0", "↩️ التصنيف")))
        return
    shown = "\n".join("• " + esc(x["path"]) for x in roots[:15])
    more = ("\n… و %d مجموعة كمان" % (len(roots) - 15)) if len(roots) > 15 else ""
    ask_typed(ctx, ev, "امسح", "🧹 <b>مسح كل الفروع الفاضية</b>",
              "هتتمسح <b>%d</b> فرع (حتى الجديدة):\n%s%s\n\nمفيش أسئلة هتتأثر (الفروع دي مفيهاش ولا سؤال)." % (total, shown, more),
              "prune", {"days": 0}, "trp:0", "↩️ الفروع الفاضية")


@_reg
def _a_trx(ctx, ev, arg, data):
    nid = int(arg or 0)
    node = tree.get(nid)
    back = _bk(ev, "trp:0", "↩️ الفروع الفاضية")
    if not node:
        ev.show("الفرع ده اتمسح قبل كده.", kb(back))
        return
    qn = len(undo.subtree_question_ids(nid))
    if qn or node["owner_id"]:
        ev.show("⛔ الفرع ده مش فاضي (فيه %d سؤال) أو تابع لبنك خاص، فمش هتمسحه." % qn, kb(back))
        return
    k = db.q1("SELECT COUNT(*) FROM nodes WHERE ppath LIKE ?", (node["ppath"] + "%",))[0]
    ask_typed(ctx, ev, "امسح", "🗑 <b>مسح فرع فاضي</b>",
              "الفرع: <b>%s</b>\nعدد الفروع اللي هتتمسح (هو وأبناؤه): <b>%d</b>\nمفيهوش ولا سؤال.\n<i>الروابط العميقة القديمة ليه هتبطّل. وفيه تراجع.</i>"
              % (esc(" › ".join(tree.names(nid))), k), "prune1", {"nid": nid}, "trp:0", "↩️ الفروع الفاضية")


# ============================================================ العمليات الجماعية
STATUS_LABEL = {"all": "الكل", "active": "فعّال", "inactive": "غير فعّال", "noimg": "محتاج صورة", "reported": "عليه بلاغ",
                "suspicious": "مشبوه", "unseen": "محدش جاوبه", "quizonly": "أسئلة اختبارات", "private": "أسئلة الطلاب"}


def bulk_ids(spec):
    sql, where, args = "SELECT q.id FROM questions q", [{"quizonly": "q.owner_id=-1", "private": "q.owner_id>0"}.get(spec.get("s"), "q.owner_id=0")], []
    if spec.get("n"):
        node = tree.get(spec["n"])
        if not node:
            return []
        sql += " JOIN nodes n ON n.id=q.node_id"
        where.append("n.ppath LIKE ?")
        args.append(node["ppath"] + "%")
    if spec.get("u"):
        where.append("q.owner_id=?")
        args.append(int(spec["u"]))
    for w in [w for w in norm_search(spec.get("q", "")).split(" ") if w][:5]:
        where.append("q.search_text LIKE ? ESCAPE '\\'")
        args.append("%" + _like(w) + "%")
    if spec.get("t"):
        where.append("q.tags LIKE ? ESCAPE '\\'")
        args.append('%"' + _like(json.dumps(spec["t"], ensure_ascii=False)[1:-1]) + '"%')
    s = spec.get("s", "all")
    if s == "active":
        where.append("q.active=1")
    elif s == "inactive":
        where.append("q.active=0")
    elif s == "noimg":
        where.append("q.needs_image=1 AND NOT EXISTS (SELECT 1 FROM question_images i WHERE i.question_id=q.id)")
    elif s == "reported":
        where.append("EXISTS (SELECT 1 FROM reports r WHERE r.question_id=q.id AND r.status='open')")
    elif s == "unseen":
        where.append("NOT EXISTS (SELECT 1 FROM qstats st WHERE st.question_id=q.id)")
    sql += (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY q.rowid"
    ids = [r[0] for r in db.qa(sql, args)]
    if s == "suspicious":
        sus = {r["id"] for r, _a, _b, _c in learn.suspicious_questions(500)}
        ids = [i for i in ids if i in sus]
    return ids


def _spec_text(spec):
    parts = []
    if spec.get("n"):
        parts.append("📂 " + " › ".join(tree.names(spec["n"])))
    if spec.get("q"):
        parts.append("🔎 «%s»" % spec["q"])
    if spec.get("t"):
        parts.append("🏷 " + spec["t"])
    parts.append("📌 " + STATUS_LABEL.get(spec.get("s", "all"), "الكل"))
    return "\n".join(esc(p) for p in parts)


def _bulk_set(ctx, ev, spec):
    ctx.set_state(ev.user_id, "ad_bulk", ev.chat_id, spec=spec)
    ids = bulk_ids(spec)
    t = mk_token(ev.user_id)
    rows = [[b("📂 اختار مكان", "ad", t, "bkpn"), b("🔎 كلمة بحث", "ad", t, "bkq"), b("🏷 وسم", "ad", t, "bkt")],
            [b(("✅ " if spec.get("s", "all") == k else "") + v, "ad", t, "bkf:" + k) for k, v in list(STATUS_LABEL.items())[:4]],
            [b(("✅ " if spec.get("s") == k else "") + v, "ad", t, "bkf:" + k) for k, v in list(STATUS_LABEL.items())[4:]],
            [b("🧹 صفّر الفلتر", "ad", t, "bkc")]]
    if ids:
        rows += [[b("🟢 فعّل الكل", "ad", t, "bka:on"), b("⚪️ أوقف الكل", "ad", t, "bka:off")],
                 [b("📁 انقل لمكان", "ad", t, "bka:mv"), b("🗑 احذف", "ad", t, "bka:del")],
                 [b("🏷➕ أضف وسم", "ad", t, "bka:tadd"), b("🏷➖ شيل وسم", "ad", t, "bka:trm")],
                 [b("📋 اعرض أول 10", "ad", t, "bkl"), b("📤 CSV", "ad", t, "bka:csv")]]
    rows.append(_bk(ev))
    ev.show("🧰 <b>العمليات الجماعية</b>\n%s\n\n<b>الأسئلة اللي مطابقة: %d</b>" % (_spec_text(spec), len(ids)), kb(*rows))


def _spec(ctx, ev):
    st = ctx.get_state(ev.user_id)
    return dict(st["spec"]) if st and "spec" in st else {}


@_reg
def _a_bkp(ctx, ev, arg, data):
    _bulk_set(ctx, ev, {})


@_reg
def _a_bkb(ctx, ev, arg, data):
    """رجوع لشاشة العمليات مع الاحتفاظ بالفلتر."""
    _bulk_set(ctx, ev, _spec(ctx, ev))


@_reg
def _a_bkn(ctx, ev, arg, data):
    _bulk_set(ctx, ev, {"n": int(arg)})


@_reg
def _a_bkf(ctx, ev, arg, data):
    spec = _spec(ctx, ev)
    spec["s"] = arg if arg in STATUS_LABEL else "all"
    _bulk_set(ctx, ev, spec)


@_reg
def _a_bkc(ctx, ev, arg, data):
    _bulk_set(ctx, ev, {})


@_reg
def _a_bkpn(ctx, ev, arg, data):
    picker(ctx, ev, 0, "bulk", {"spec": _spec(ctx, ev)}, "فلتر بمكان في الشجرة:")


@_reg
def _a_bkq(ctx, ev, arg, data):
    ctx.set_state(ev.user_id, "ad_bq", ev.chat_id, spec=_spec(ctx, ev), what="q")
    ev.send("🔎 ابعت كلمة البحث (أو - لمسح الفلتر). /cancel للإلغاء:")


@_reg
def _a_bkt(ctx, ev, arg, data):
    ctx.set_state(ev.user_id, "ad_bq", ev.chat_id, spec=_spec(ctx, ev), what="t")
    ev.send("🏷 ابعت اسم الوسم (أو - لمسح الفلتر). /cancel للإلغاء:")


@_reg
def _a_bkl(ctx, ev, arg, data):
    spec = _spec(ctx, ev)
    ids = bulk_ids(spec)[:10]
    t = mk_token(ev.user_id)
    rows = []
    for i in ids:
        q = quiz.get_question(i)
        rows.append([b("%s %s" % ("🟢" if q["active"] else "⚪️", short(q["prompt"], 45)), "ad", t, "eq:" + i)])
    rows.append(_bk(ev, "bkb", "🧰 رجوع للفلتر"))
    ev.show("📋 أول %d سؤال:" % len(ids), kb(*rows))


def _confirm(ctx, ev, act, n, extra_arg="", warn=""):
    t = mk_token(ev.user_id, {"act": act, "arg": extra_arg, "spec": _spec(ctx, ev), "n": n})
    labels = {"on": "تفعيل", "off": "إيقاف", "del": "حذف نهائي", "tadd": "إضافة وسم", "trm": "شيل وسم"}
    ev.show("%s هتعمل <b>%s</b> لـ <b>%d</b> سؤال:\n%s\n\nتأكيد؟" % (warn, labels.get(act, act), n, _spec_text(_spec(ctx, ev))),
            kb([b("✅ أيوه نفّذ", "ad", t, "bkx:" + act), b("❌ إلغاء", "ad", t, "bkb")]))


@_reg
def _a_bka(ctx, ev, arg, data):
    spec = _spec(ctx, ev)
    ids = bulk_ids(spec)
    if not ids:
        ev.send("مفيش أسئلة مطابقة للفلتر ده.")
        return
    if arg in ("on", "off"):
        _confirm(ctx, ev, arg, len(ids))
    elif arg == "del":
        n_ans = sum(db.q1("SELECT COUNT(*) FROM answers WHERE question_id IN (%s)" % ",".join("?" * len(ch)), ch)[0]
                    for ch in [ids[i:i + 400] for i in range(0, len(ids), 400)])
        n_sess, n_quiz = delete_impact(ids)
        ask_typed(ctx, ev, "احذف", "🗑 <b>حذف نهائي — خطر</b>",
                  "الفلتر:\n%s\n\nهتتمسح <b>%d</b> سؤال، ومعاهم <b>%d</b> إجابة طلاب وكل النجوم والتقارير والصور والمراجعة بتاعتهم.\n"
                  "جلسات مفتوحة هتتأثر: <b>%d</b> · اختبارات فيها الأسئلة دي: <b>%d</b>\n"
                  "⚠️ ده نهائي ومفيهوش تراجع. هعمل نسخة احتياطية قبل الحذف مباشرة عشان تقدر ترجع منها."
                  % (_spec_text(spec), len(ids), n_ans, n_sess, n_quiz), "del", {"ids": ids}, "bkb", "🧰 رجوع للفلتر")
    elif arg == "mv":
        if spec.get("s") in ("private", "quizonly") or spec.get("u"):
            picker(ctx, ev, 0, "adopt", {"spec": spec}, "انقل %d سؤال (خاص/اختبار) للبنك العام تحت:" % len(ids))
            return
        picker(ctx, ev, 0, "mvq", {"spec": spec}, "انقل %d سؤال إلى:" % len(ids))
    elif arg in ("tadd", "trm"):
        ctx.set_state(ev.user_id, "ad_btag", ev.chat_id, spec=spec, mode=arg)
        ev.send("🏷 ابعت اسم الوسم اللي %s (/cancel للإلغاء):" % ("هتضيفه" if arg == "tadd" else "هتشيله"))
    elif arg == "csv":
        rows = [quiz.get_question(i) for i in ids]
        import csv as _csv
        import io
        out = io.StringIO()
        w = _csv.writer(out)
        w.writerow(["id"] + importer.COLS)
        for q in rows:
            raw = importer.to_raw(q)
            w.writerow([csv_safe(q["id"])] + [csv_safe(raw.get(c, "")) for c in importer.COLS])
        admin._pack(ctx, ev, "questions_selection.csv", out.getvalue().encode("utf-8-sig"), "📤 %d سؤال" % len(ids))


def delete_questions(ids):
    """حذف جماعي كامل (بيمسح كمان الصور). مابيمسحش عقد (المسح يدوي من التصنيف)."""
    tree.delete_questions(ids)


def _retag(q, tags):
    n = {"prompt": q["prompt"], "explanation": q["explanation"], "tags": tags, "path": json.loads(q["path"]),
         "choices": json.loads(q["choices"])}
    db.ex("UPDATE questions SET tags=?, search_text=?, updated_at=? WHERE id=?",
          (json.dumps(tags, ensure_ascii=False), importer._search_text(n), now(), q["id"]))


@_reg
def _a_bkx(ctx, ev, arg, data):
    spec, act, a = data.get("spec") or {}, data.get("act"), data.get("arg", "")
    ids = bulk_ids(spec)
    if not ids:
        ev.send("مفيش أسئلة مطابقة للفلتر ده.")
        return
    if act == "on":
        n = skipped = 0
        with undo.op(ev.user_id, "تفعيل %d سؤال" % len(ids), ids) as o:
            for i in ids:
                q = quiz.get_question(i)
                if q["needs_image"] and not db.q1("SELECT 1 FROM question_images WHERE question_id=?", (i,)):
                    skipped += 1
                    continue
                db.ex("UPDATE questions SET active=1, updated_at=? WHERE id=?", (now(), i))
                n += 1
            o.record = n > 0
        _result(ev, "🟢 اتفعّل %d سؤال%s." % (n, (" (وتخطّيت %d لسه محتاجين صورة)" % skipped) if skipped else ""),
                _bk(ev, "bkb", "🧰 رجوع للفلتر"), o.info.get("log_id"))
    elif act == "off":
        with undo.op(ev.user_id, "إيقاف %d سؤال" % len(ids), ids) as o:
            for i in range(0, len(ids), 400):
                ch = ids[i:i + 400]
                db.ex("UPDATE questions SET active=0, updated_at=? WHERE id IN (%s)" % ",".join("?" * len(ch)), [now()] + ch)
        _result(ev, "⚪️ اتوقف %d سؤال." % len(ids), _bk(ev, "bkb", "🧰 رجوع للفلتر"), o.info.get("log_id"))
    elif act == "del":
        ev.show("⛔ الحذف بقى بكلمة تأكيد مكتوبة. ارجع للفلتر واضغط «احذف» من جديد.", kb(_bk(ev, "bkb", "🧰 رجوع للفلتر")))
    elif act in ("tadd", "trm"):
        with db.tx():
            for i in ids:
                q = quiz.get_question(i)
                tags = json.loads(q["tags"])
                if act == "tadd" and a not in tags and len(tags) < 10:
                    tags.append(a)
                elif act == "trm" and a in tags:
                    tags.remove(a)
                else:
                    continue
                _retag(q, tags)
        ev.show("✅ تمام (%s الوسم «%s»)." % ("اتضاف" if act == "tadd" else "اتشال", esc(a)), kb(_bk(ev, "bkb", "🧰 رجوع للفلتر")))


# ============================================================ الاختبارات
@_reg
def _a_zl(ctx, ev, arg, data):
    qs = db.qa("SELECT * FROM quizzes ORDER BY id DESC LIMIT 20")
    t = mk_token(ev.user_id)
    rows = [[b("➕ اختبار جديد", "ad", t, "zn")]]
    for z in qs:
        n = db.q1("SELECT COUNT(*) FROM quiz_attempts WHERE quiz_id=? AND attempt_no=1", (z["id"],))[0]
        rows.append([b("%s %s (%d)" % ("🟢" if z["status"] == "open" else "🔒", short(z["title"], 35), n), "ad", t, "zv:%d" % z["id"])])
    rows.append(_bk(ev))
    ev.show("📝 <b>الاختبارات</b> (الرقم = عدد المشاركين)", kb(*rows))


@_reg
def _a_zn(ctx, ev, arg, data):
    ctx.set_state(ev.user_id, "ad_ztitle", ev.chat_id)
    ev.send("📝 ابعت <b>عنوان الاختبار</b> (/cancel للإلغاء):")


def _quiz_node_picked(ctx, ev, nid):
    st = ctx.get_state(ev.user_id)
    if not st or st["k"] != "ad_zw":
        ev.send("الجلسة خلصت. ابدأ الاختبار من جديد.")
        return
    st["nid"] = nid
    avail = len(tree.subtree_qids(nid))
    if not avail:
        ev.send("المكان ده مفيهوش أسئلة فعّالة. اختار مكان تاني.")
        picker(ctx, ev, 0, "qz", {}, "اختار مكان الأسئلة:")
        return
    t = mk_token(ev.user_id)
    opts = [10, 20, 30, 50]
    rows = [[b("الكل (%d)" % avail, "ad", t, "zc:0")] + [b(str(n), "ad", t, "zc:%d" % n) for n in opts if n < avail]]
    ev.show("📝 «%s»\nالمكان: %s\nالأسئلة المتاحة: %d\n\nكام سؤال في الاختبار؟ (اتختار عشوائي لو أقل من الكل). تقدر تكتب رقم كمان."
            % (esc(st["title"]), esc(" › ".join(tree.names(nid)) if nid else "كل البنك"), avail), kb(*rows))
    st["k"] = "ad_zw"
    st["ask_count"] = True


@_reg
def _a_zc(ctx, ev, arg, data):
    st = ctx.get_state(ev.user_id)
    if not st or st["k"] != "ad_zw":
        return
    st["count"] = int(arg)
    st["ask_count"] = False
    _quiz_options(ctx, ev)


def _quiz_options(ctx, ev):
    st = ctx.get_state(ev.user_id)
    t = mk_token(ev.user_id)
    rows = [[b("🔀 خلط الأسئلة: %s" % ("✅" if st["sq"] else "❌"), "ad", t, "zo:q")],
            [b("🔀 خلط الاختيارات (للأسئلة اللي بتقبل): %s" % ("✅" if st["sc"] else "❌"), "ad", t, "zo:c")],
            [b("📋 الإجابة: %s" % ("بعد كل سؤال" if st["fb"] == "instant" else "في الآخر (ويقدر يرجع ويغيّر)"), "ad", t, "zo:f")],
            [b("✅ أنشئ الاختبار", "ad", t, "zo:go")], [b("❌ إلغاء", "ad", t, "zo:x")]]
    ev.show("⚙️ <b>إعدادات «%s»</b>\nعدد الأسئلة: %s" % (esc(st["title"]), st["count"] or "الكل"), kb(*rows))


@_reg
def _a_zo(ctx, ev, arg, data):
    st = ctx.get_state(ev.user_id)
    if not st or st["k"] != "ad_zw":
        ev.send("الجلسة خلصت.")
        return
    if arg == "q":
        st["sq"] = not st["sq"]
    elif arg == "c":
        st["sc"] = not st["sc"]
    elif arg == "f":
        st["fb"] = "end" if st["fb"] == "instant" else "instant"
    elif arg == "x":
        ctx.clear_state(ev.user_id)
        ev.show("اتلغى.", kb(_bk(ev, "zl", "📝 الاختبارات")))
        return
    elif arg == "go":
        import random
        own_file = bool(st.get("qids"))
        ids = list(st["qids"]) if own_file else tree.subtree_qids(st["nid"])
        random.shuffle(ids)
        if st["count"]:
            ids = ids[:st["count"]]
        z = quizzes.create(ev.user_id, st["title"], ids, st["sq"], st["sc"], st["fb"],
                           "أسئلة مرفوعة للاختبار ده بس" if own_file else (" › ".join(tree.names(st["nid"])) if st["nid"] else "كل البنك"))
        ctx.clear_state(ev.user_id)
        ev.show("✅ اتعمل الاختبار «%s» (%d سؤال)." % (esc(z["title"]), len(ids)), kb(_bk(ev, "zv:%d" % z["id"], "📝 افتح الاختبار")))
        return
    _quiz_options(ctx, ev)


@_reg
def _a_zv(ctx, ev, arg, data):
    z = quizzes.get(int(arg))
    if not z:
        return
    s = quizzes.stats(z["id"])
    link = quiz.quiz_link(ctx, z)
    t = mk_token(ev.user_id)
    lines = ["📝 <b>%s</b> %s" % (esc(z["title"]), "🟢 مفتوح" if z["status"] == "open" else "🔒 مقفول"),
             "المكان: %s" % esc(z["scope_desc"] or "-"), "الأسئلة: %d  |  الإجابة: %s  |  خلط أسئلة: %s  |  خلط اختيارات: %s"
             % (len(json.loads(z["qids"])), "فوري" if z["feedback"] == "instant" else "في الآخر", "نعم" if z["shuffle_q"] else "لا",
                "نعم" if z["shuffle_c"] else "لا"),
             "", "👥 المشاركين (أول محاولة): %d   🔁 كل المحاولات: %d" % (s["participants"], s["attempts"])]
    if s["participants"]:
        lines.append("📊 المتوسط: %d%%   ⏱ متوسط الوقت: %s   🥇 أعلى درجة: %d" % (s["avg_pct"], quiz._fmt_dur(s["avg_time"]), s["best"]))
        if s["hard"]:
            lines.append("\n<b>أصعب الأسئلة (أول محاولة):</b>")
            for h in s["hard"]:
                lines.append("• %d%% صح (%d) — %s" % (round(100.0 * h["ok"] / h["n"]), h["n"], esc(short(h["prompt"] or "(اتحذف)", 55))))
    lines.append("\n🔗 <code>%s</code>" % link)
    rows = [[b("🏆 المتصدرين بالأسماء", "ad", t, "zb:%d" % z["id"]), b("📤 CSV", "ad", t, "zx:%d" % z["id"])],
            [b("🔒 اقفل" if z["status"] == "open" else "🔓 افتح", "ad", t, "zs:%d" % z["id"]), b("🗑 احذف", "ad", t, "zd1:%d" % z["id"])],
            [urlb("📤 شارك الرابط", quiz.share_url(link, z["title"]))], _bk(ev, "zl", "📝 الاختبارات")]
    ev.show("\n".join(lines), kb(*rows), fold=True)


@_reg
def _a_zs(ctx, ev, arg, data):
    z = quizzes.get(int(arg))
    if z:
        db.ex("UPDATE quizzes SET status=? WHERE id=?", ("closed" if z["status"] == "open" else "open", z["id"]))
    _a_zv(ctx, ev, arg, data)


@_reg
def _a_zd1(ctx, ev, arg, data):
    t = mk_token(ev.user_id)
    ev.show("🗑 هتحذف الاختبار ونتايجه نهائياً. متأكد؟", kb([b("✅ أيوه احذف", "ad", t, "zd2:" + arg), b("إلغاء", "ad", t, "zv:" + arg)]))


@_reg
def _a_zd2(ctx, ev, arg, data):
    z = quizzes.get(int(arg))
    own = []
    if z:
        ids = json.loads(z["qids"])
        for i in range(0, len(ids), 400):
            ch = ids[i:i + 400]
            own += [r[0] for r in db.qa("SELECT id FROM questions WHERE owner_id=-1 AND id IN (%s)" % ",".join("?" * len(ch)), ch)]
    quizzes.delete(int(arg))
    if own:
        delete_questions(own)
    ev.show("🗑 اتحذف.", kb(_bk(ev, "zl", "📝 الاختبارات")))


@_reg
def _a_zb(ctx, ev, arg, data):
    z = quizzes.get(int(arg))
    if not z:
        return
    rows = db.qa("""SELECT a.*, u.first_name, u.username FROM quiz_attempts a LEFT JOIN users u ON u.user_id=a.user_id
                    WHERE a.quiz_id=? AND a.attempt_no=1""", (z["id"],))
    rows = sorted(rows, key=lambda r: (-r["score"], r["duration"]))[:20]
    lines = ["🏆 <b>%s</b> (أسماء حقيقية للأدمن)" % esc(z["title"])]
    for i, r in enumerate(rows, 1):
        lines.append("%d. %s %s — %d/%d • %s" % (i, esc(r["first_name"] or "?"), ("@" + esc(r["username"])) if r["username"] else "",
                                               r["score"], r["total"], quiz._fmt_dur(r["duration"])))
    if not rows:
        lines.append("لسه محدش.")
    ev.show("\n".join(lines), kb(_bk(ev, "zv:%d" % z["id"], "↩️ الاختبار")), fold=True)


@_reg
def _a_zx(ctx, ev, arg, data):
    z = quizzes.get(int(arg))
    if z:
        admin._pack(ctx, ev, "quiz_%d_results.csv" % z["id"], quizzes.results_csv(z["id"]), "📤 نتايج «%s»" % z["title"])


@_reg
def _a_zu(ctx, ev, arg, data):
    st = ctx.get_state(ev.user_id)
    if not st or st["k"] != "ad_zw":
        ev.send("الجلسة خلصت. ابدأ الاختبار من الأول.")
        return
    st["await_file"] = True
    ev.send("📤 ابعت ملف أسئلة الاختبار (xlsx أو csv أو json).\n"
            "الأسئلة دي بتفضل للاختبار ده بس، ومش بتدخل البنك العام ولا بتظهر للطلاب برا الاختبار.\n"
            "عمود path مش لازم هنا. /cancel للإلغاء.")


def handle_quiz_file(ctx, ev, doc):
    import threading
    name = doc.get("file_name") or "file"
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in ("xlsx", "csv", "json"):
        ev.send("الامتداد مش مدعوم. المسموح: xlsx / csv / json.")
        return
    if (doc.get("file_size") or 0) > config.MAX_FILE_BYTES:
        ev.send("الملف أكبر من 20 ميجا.")
        return
    ev.send("⏳ بقرا الملف...")
    threading.Thread(target=admin._heavy, args=(ctx, ev.chat_id, _do_quiz_file, ev.user_id, doc["file_id"], name, ext),
                     daemon=True).start()


def _do_quiz_file(ctx, chat_id, uid, file_id, name, ext):
    from tg import TGError
    st = ctx.get_state(uid)
    if not st or st["k"] != "ad_zw":
        return
    try:
        data = ctx.client.get_file_bytes(file_id)
    except TGError as e:
        ctx.send(chat_id, "ماقدرتش أنزّل الملف (%s)." % esc(e.desc or e.code))
        return
    bid, info = importer.create_preview(uid, name, data, ext, owner=-1, default_path=[st["title"][:60]])
    if "fatal" in info:
        ctx.send(chat_id, "❌ الملف اترفض:\n%s" % esc(info["fatal"]))
        return
    head, sample = importer.preview_texts(bid, info, name)
    if sample:
        ctx.send(chat_id, sample, fold=True)
    t = mk_token(uid, {"batch": bid})
    rows = []
    if info["valid"]:
        rows.append([b("✅ اعتمد وكمّل (%d سؤال)" % len(info["valid"]), "ad", t, "zq:ok%d" % bid)])
    rows.append([b("❌ إلغاء", "ad", t, "zq:no%d" % bid)])
    ctx.send(chat_id, head, kb(*rows), fold=True)


@_reg
def _a_zq(ctx, ev, arg, data):
    st = ctx.get_state(ev.user_id)
    bid = int(arg[2:])
    if arg.startswith("no"):
        importer.set_status(bid, "cancelled")
        ev.show("اتلغى الرفع.", kb(_bk(ev, "zl", "📝 الاختبارات")))
        return
    if not st or st["k"] != "ad_zw":
        ev.send("الجلسة خلصت. ابدأ الاختبار من الأول.")
        return
    r = importer.commit_batch(bid)
    if r is None:
        ev.send("الدفعة دي اتعالجت قبل كده.")
        return
    st["qids"] = r["ids"]
    st["nid"] = -1
    st["count"] = 0
    st["await_file"] = False
    st["ask_count"] = False
    _quiz_options(ctx, ev)



# ============================================================ الطلاب والمستخدمين
FILTERS = {"a": "الأحدث ظهوراً", "n": "الأكتر إجابات", "b": "عندهم بنك خاص", "s": "الأعلى سلسلة", "x": "الموقوفين"}
_STU_SQL = """SELECT u.*, (SELECT COUNT(*) FROM answers a WHERE a.user_id=u.user_id) AS n,
              (SELECT COUNT(*) FROM questions q WHERE q.owner_id=u.user_id) AS bank,
              COALESCE((SELECT streak FROM user_stats s WHERE s.user_id=u.user_id), 0) AS streak FROM users u"""


def _stu_rows(f, limit, offset):
    where, order = "", "ORDER BY u.last_seen DESC"
    if f == "n":
        order = "ORDER BY n DESC, u.last_seen DESC"
    elif f == "b":
        where, order = "WHERE bank>0", "ORDER BY bank DESC"
    elif f == "s":
        order = "ORDER BY streak DESC, u.last_seen DESC"
    elif f == "x":
        where = "WHERE u.banned=1"
    sql = "SELECT * FROM (%s) u %s %s LIMIT ? OFFSET ?" % (_STU_SQL, where, order.replace("u.", "u."))
    return db.qa(sql, (limit, offset))


def _stu_total(f):
    if f == "b":
        return db.q1("SELECT COUNT(DISTINCT owner_id) FROM questions WHERE owner_id>0")[0]
    if f == "x":
        return db.q1("SELECT COUNT(*) FROM users WHERE banned=1")[0]
    return db.q1("SELECT COUNT(*) FROM users")[0]


def _stu_line(r):
    flags = (" 🚫" if r["banned"] else "") + (" 🔕" if r["blocked"] else "") + (" 📁%d" % r["bank"] if r["bank"] else "")
    return "• %s %s — %d إجابة%s — %s" % (esc(r["first_name"] or "?"), ("@" + esc(r["username"])) if r["username"] else "",
                                       r["n"], flags, fmt_ts(r["last_seen"]))


@_reg
def _a_us(ctx, ev, arg, data):
    arg = arg or "a0"
    f = arg[0] if arg[0] in FILTERS else "a"
    page = int(arg[1:] or 0) if arg[1:].isdigit() else 0
    total = _stu_total(f)
    rows = _stu_rows(f, 8, page * 8)
    t = mk_token(ev.user_id)
    lines = ["👥 <b>الطلاب</b> — %s (%d)" % (FILTERS[f], total)]
    btn = []
    for r in rows:
        lines.append(_stu_line(r))
        btn.append([b("%s (%d)" % (short(r["first_name"] or str(r["user_id"]), 22), r["n"]), "ad", t, "uo:%d" % r["user_id"])])
    if not rows:
        lines.append("مفيش حد هنا.")
    nav = []
    if page > 0:
        nav.append(b("◀️", "ad", t, "us:%s%d" % (f, page - 1)))
    if (page + 1) * 8 < total:
        nav.append(b("▶️", "ad", t, "us:%s%d" % (f, page + 1)))
    if nav:
        btn.append(nav)
    keys = list(FILTERS)
    btn.append([b(("✅ " if k == f else "") + FILTERS[k], "ad", t, "us:%s0" % k) for k in keys[:3]])
    btn.append([b(("✅ " if k == f else "") + FILTERS[k], "ad", t, "us:%s0" % k) for k in keys[3:]])
    btn.append([b("🔎 دوّر على طالب", "ad", t, "usq"), b("📤 CSV الطلاب", "ad", t, "uex")])
    btn.append([b("📤 CSV كل الإجابات", "ad", t, "xa")])
    btn.append(_bk(ev))
    ev.show("\n".join(lines), kb(*btn), fold=True)


@_reg
def _a_usq(ctx, ev, arg, data):
    ctx.set_state(ev.user_id, "ad_usq", ev.chat_id)
    ev.send("ابعت اسم الطالب أو اليوزر أو رقمه (ID). /cancel للإلغاء.")


def _find_students(text):
    text = text.strip().lstrip("@")
    if text.isdigit():
        return db.qa(_STU_SQL + " WHERE u.user_id=?", (int(text),))
    like = "%" + text.replace("%", "").replace("_", "") + "%"
    return db.qa(_STU_SQL + " WHERE u.first_name LIKE ? OR u.username LIKE ? ORDER BY u.last_seen DESC LIMIT 10", (like, like))


@_reg
def _a_uo(ctx, ev, arg, data):
    uid = int(arg)
    u = db.q1("SELECT * FROM users WHERE user_id=?", (uid,))
    if not u:
        ev.send("الطالب ده مش موجود.")
        return
    n = db.q1("SELECT COUNT(*) FROM answers WHERE user_id=?", (uid,))[0]
    bank = db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=?", (uid,))[0]
    att = db.q1("SELECT COUNT(*) FROM quiz_attempts WHERE user_id=?", (uid,))[0]
    srs_n = db.q1("SELECT COUNT(*) FROM srs WHERE user_id=?", (uid,))[0]
    st = db.q1("SELECT * FROM user_stats WHERE user_id=?", (uid,))
    streak, best = learn.user_streak(uid)
    sa = db.q1("SELECT solve_all FROM user_settings WHERE user_id=?", (uid,))
    off = sa is not None and sa["solve_all"] == 0
    t = mk_token(ev.user_id)
    lines = ["👤 <b>%s</b> %s" % (esc(u["first_name"] or "?"), ("@" + esc(u["username"])) if u["username"] else ""),
             "ID: <code>%d</code>" % uid,
             "أول ظهور: %s   آخر ظهور: %s" % (fmt_ts(u["first_seen"]), fmt_ts(u["last_seen"])),
             "إجابات محفوظة: %d   أسئلة اتراجعت: %d" % (n, srs_n),
             "🔥 السلسلة: %d (أفضل %d)   محتاج مراجعة: %d" % (streak, best, learn.due_count(uid)),
             "📝 محاولات اختبارات: %d   📁 بنكه الخاص: %d سؤال" % (att, bank),
             "🏆 حل كل: %s" % ("مقفول" if off else "مفتوح")]
    import profile
    for q in profile.questions():
        a = profile.answer_row(uid, q["id"])
        lines.append("🎓 %s: %s" % (esc(q["label_ar"]), esc(profile.display(q, a["value"] if a else None))))
    if u["banned"]:
        lines.append("🚫 <b>الحساب موقوف</b>")
    if u["blocked"]:
        lines.append("🔕 حاجب البوت (الرسايل مش بتوصله)")
    rows = []
    if bank:
        rows.append([b("📁 بنكه الخاص (%d)" % bank, "ad", t, "ub:%d:0" % uid)])
    rows.append([b("📊 إجاباته CSV", "ad", t, "ua:%d" % uid), b("📝 اختباراته", "ad", t, "uq:%d" % uid)])
    rows.append([b("🏆 %s حل كل" % ("فتح" if off else "قفل"), "ad", t, "ut:%d" % uid),
                 b("✅ فك الإيقاف" if u["banned"] else "🚫 أوقف الحساب", "ad", t, "un:%d" % uid)])
    rows.append([b("🗑 مسح تقدمه", "ad", t, "ud1:%d" % uid)])
    rows.append(_bk(ev, "us:a0", "↩️ الطلاب"))
    ev.show("\n".join(lines), kb(*rows), fold=True)


@_reg
def _a_un(ctx, ev, arg, data):
    uid = int(arg)
    if db.is_admin(uid):
        ev.send("ده أدمن، مينفعش توقفه من هنا.")
        return
    r = db.q1("SELECT banned FROM users WHERE user_id=?", (uid,))
    if r is not None:
        db.ex("UPDATE users SET banned=? WHERE user_id=?", (0 if r["banned"] else 1, uid))
    _a_uo(ctx, ev, arg, data)


@_reg
def _a_ua(ctx, ev, arg, data):
    uid = int(arg)
    admin._pack(ctx, ev, "student_%d_answers.csv" % uid, quiz.progress_csv(uid), "📊 إجابات الطالب (ضمن مدة الاحتفاظ)")


@_reg
def _a_uq(ctx, ev, arg, data):
    uid = int(arg)
    rows = db.qa("""SELECT a.*, z.title FROM quiz_attempts a LEFT JOIN quizzes z ON z.id=a.quiz_id
                    WHERE a.user_id=? ORDER BY a.finished_at DESC LIMIT 15""", (uid,))
    lines = ["📝 <b>اختبارات الطالب</b>"]
    for r in rows:
        lines.append("• %s — محاولة %d: %d/%d • %s • %s" % (esc(short(r["title"] or "(اتحذف)", 30)), r["attempt_no"], r["score"],
                                                          r["total"], quiz._fmt_dur(r["duration"]), fmt_ts(r["finished_at"])))
    if not rows:
        lines.append("لسه ماعملش اختبارات.")
    ev.show("\n".join(lines), kb(_bk(ev, "uo:%d" % uid, "↩️ الطالب")), fold=True)


@_reg
def _a_uex(ctx, ev, arg, data):
    import csv as _csv
    import io
    out = io.StringIO()
    w = _csv.writer(out)
    import profile
    pq = profile.questions()
    ans = {(a["user_id"], a["question_id"]): a["value"] for a in db.qa("SELECT * FROM profile_answers")}
    w.writerow(["user_id", "name", "username", "first_seen", "last_seen", "answers", "private_bank", "streak", "banned", "blocked_bot"]
               + [csv_safe(q["label_ar"]) for q in pq])
    for r in db.qa(_STU_SQL + " ORDER BY u.last_seen DESC"):
        w.writerow([csv_safe(x) for x in (r["user_id"], r["first_name"], r["username"], fmt_ts(r["first_seen"]), fmt_ts(r["last_seen"]),
                                          r["n"], r["bank"], r["streak"], r["banned"], r["blocked"])]
                   + [csv_safe(profile.display(q, ans.get((r["user_id"], q["id"])))) for q in pq])
    admin._pack(ctx, ev, "students.csv", out.getvalue().encode("utf-8-sig"), "📤 كل الطلاب")


def _bank_rows(uid):
    return db.qa("SELECT * FROM questions WHERE owner_id=? ORDER BY rowid", (uid,))


@_reg
def _a_ub(ctx, ev, arg, data):
    uid_s, _, pg = arg.partition(":")
    uid, page = int(uid_s), int(pg or 0)
    u = db.q1("SELECT * FROM users WHERE user_id=?", (uid,))
    rows = _bank_rows(uid)
    t = mk_token(ev.user_id)
    lines = ["📁 <b>بنك %s</b> (%d سؤال)" % (esc(u["first_name"] if u else uid), len(rows))]
    btn = []
    for q in rows[page * 8:(page + 1) * 8]:
        btn.append([b("%s %s" % ("🟢" if q["active"] else "⚪️", short(q["prompt"], 45)), "ad", t, "eq:" + q["id"])])
    nav = []
    if page > 0:
        nav.append(b("◀️", "ad", t, "ub:%d:%d" % (uid, page - 1)))
    if (page + 1) * 8 < len(rows):
        nav.append(b("▶️", "ad", t, "ub:%d:%d" % (uid, page + 1)))
    if nav:
        btn.append(nav)
    if rows:
        btn.append([b("📋 انسخ كله للبنك العام", "ad", t, "upm:%d" % uid), b("📤 CSV", "ad", t, "ubx:%d" % uid)])
        btn.append([b("🧰 عمليات جماعية عليه", "ad", t, "bkn:0") if False else b("🗑 امسح بنكه كله", "ad", t, "ubd1:%d" % uid)])
    btn.append(_bk(ev, "uo:%d" % uid, "↩️ الطالب"))
    ev.show("\n".join(lines), kb(*btn), fold=True)


@_reg
def _a_ubx(ctx, ev, arg, data):
    import csv as _csv
    import io
    uid = int(arg)
    out = io.StringIO()
    w = _csv.writer(out)
    w.writerow(importer.COLS)
    for q in _bank_rows(uid):
        raw = importer.to_raw(q)
        w.writerow([csv_safe(raw.get(c, "")) for c in importer.COLS])
    admin._pack(ctx, ev, "bank_%d.csv" % uid, out.getvalue().encode("utf-8-sig"), "📤 بنك الطالب")


@_reg
def _a_ubd1(ctx, ev, arg, data):
    t = mk_token(ev.user_id)
    n = len(_bank_rows(int(arg)))
    ev.show("هتمسح بنك الطالب كله (%d سؤال) ومعاه إجاباته عليه. متأكد؟" % n,
            kb([b("أيوه امسحه", "ad", t, "ubd2:" + arg), b("إلغاء", "ad", t, "ub:%s:0" % arg)]))


@_reg
def _a_ubd2(ctx, ev, arg, data):
    ids = [q["id"] for q in _bank_rows(int(arg))]
    delete_questions(ids)
    ev.show("اتمسح %d سؤال." % len(ids), kb(_bk(ev, "uo:" + arg, "↩️ الطالب")))


@_reg
def _a_upm(ctx, ev, arg, data):
    picker(ctx, ev, 0, "promote", {"uid": int(arg)}, "انسخ بنك الطالب إلى مكان في البنك العام:")


@_reg
def _a_pm(ctx, ev, arg, data):
    picker(ctx, ev, 0, "promote", {"q": arg}, "انسخ السؤال ده إلى مكان في البنك العام:")


def promote(ids, nid, created=None):
    """ينسخ أسئلة طلاب للبنك العام (غير فعّالة للمراجعة). يرجع (اتنسخ، اتخطى)."""
    import secrets
    import shutil as _sh
    path = tree.names(nid)
    m, sc, lec = tree.legacy_cols(path)
    pj = json.dumps(path, ensure_ascii=False)
    copied = skipped = 0
    with db.tx():
        for qid in ids:
            q = quiz.get_question(qid)
            if not q:
                continue
            if db.q1("SELECT 1 FROM questions WHERE owner_id=0 AND dup_key=?", (q["dup_key"],)):
                skipped += 1
                continue
            new = "q_" + secrets.token_hex(6)
            norm = {"prompt": q["prompt"], "explanation": q["explanation"], "tags": json.loads(q["tags"]), "path": path,
                    "choices": json.loads(q["choices"])}
            img = db.q1("SELECT * FROM question_images WHERE question_id=?", (qid,))
            t = now()
            db.ex("""INSERT INTO questions(id,type,prompt,explanation,choices,accepted,tags,needs_image,active,module,section,
                     lecture,lecture_kind,search_text,batch_id,created_at,updated_at,path,node_id,shuffle_ok,dup_key,owner_id)
                     VALUES(?,?,?,?,?,?,?,?,0,?,?,?,?,?,NULL,?,?,?,?,?,?,0)""",
                  (new, q["type"], q["prompt"], q["explanation"], q["choices"], q["accepted"], q["tags"],
                   1 if img else 0, m, sc, lec, q["lecture_kind"], importer._search_text(norm), t, t, pj, nid,
                   q["shuffle_ok"], q["dup_key"]))
            if img and (config.BASE / img["path"]).exists():
                rel = "media/%s/%s" % (new, os.path.basename(img["path"]))
                dst = config.BASE / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                _sh.copyfile(str(config.BASE / img["path"]), str(dst))
                db.ex("INSERT INTO question_images(question_id,path,sha256,file_id,file_unique_id) VALUES(?,?,?,NULL,NULL)",
                      (new, rel, img["sha256"]))
            copied += 1
            if created is not None:
                created.append(new)
    return copied, skipped


# ============================================================ النشاط وجودة الأسئلة
@_reg
def _a_an(ctx, ev, arg, data):
    a = learn.activity_summary()
    bars = "▁▂▃▄▅▆▇█"
    mx = max([v for _d, v in a["spark"]] + [1])
    spark = "".join(bars[min(7, int(v * 7.0 / mx))] if v else "▁" for _d, v in a["spark"])
    open_rep = db.q1("SELECT COUNT(*) FROM reports WHERE status='open'")[0]
    nz = db.q1("SELECT COUNT(*) FROM quizzes WHERE status='open'")[0]
    txt = ("📊 <b>النشاط</b>\n👥 النهاردة: %d طالب | 7 أيام: %d | 30 يوم: %d (من %d)\n🆕 جداد آخر 7 أيام: %d\n"
           "✍️ إجابات: النهاردة %d | 7 أيام %d\n📈 آخر 7 أيام: %s\n🚩 بلاغات مفتوحة: %d   📝 اختبارات مفتوحة: %d"
           % (a["u1"], a["u7"], a["u30"], a["total"], a["new7"], a["a1"], a["a7"], spark, open_rep, nz))
    ev.show(txt, kb(_bk(ev)))


@_reg
def _a_qa(ctx, ev, arg, data):
    sus = learn.suspicious_questions(100)
    never = learn.never_answered_count()
    t = mk_token(ev.user_id)
    rows = [[b("🔴 مشبوهة (%d)" % len(sus), "ad", t, "qas")], [b("🧗 أصعب 10 أسئلة", "ad", t, "qah")],
            [b("🧱 محدش جاوبها (%d)" % never, "ad", t, "bkf:unseen")], _bk(ev)]
    ev.show("📈 <b>جودة الأسئلة</b>\n<i>الإحصائيات من أول محاولة لكل طالب وبتفضل حتى بعد مسح الإجابات.</i>\n"
            "«مشبوهة» = أغلب الطلاب بيختاروا إجابة غير المفتاح (غالباً المفتاح غلط أو السؤال ملتبس).", kb(*rows))


@_reg
def _a_qas(ctx, ev, arg, data):
    sus = learn.suspicious_questions(10)
    t = mk_token(ev.user_id)
    if not sus:
        ev.show("مفيش أسئلة مشبوهة لحد دلوقتي. 👍 (محتاج 8 إجابات على السؤال على الأقل)", kb(_bk(ev, "qa", "↩️ الجودة")))
        return
    rows = []
    for r, key, cnt, tot in sus:
        rows.append([b("%d%% اختاروا غير المفتاح — %s" % (round(100.0 * cnt / tot), short(r["prompt"], 30)), "ad", t, "eq:" + r["id"])])
    rows.append(_bk(ev, "qa", "↩️ الجودة"))
    ev.show("🔴 <b>أسئلة مشبوهة</b> (افتح السؤال وراجع المفتاح):", kb(*rows))


@_reg
def _a_qah(ctx, ev, arg, data):
    hard = learn.hard_questions(10)
    t = mk_token(ev.user_id)
    rows = [[b("%d%% صح (%d) — %s" % (round(100.0 * r["ok"] / r["n"]), r["n"], short(r["prompt"], 30)), "ad", t, "eq:" + r["id"])]
            for r in hard]
    rows.append(_bk(ev, "qa", "↩️ الجودة"))
    ev.show("🧗 <b>أصعب الأسئلة</b>" if hard else "لسه مفيش بيانات كفاية (5 إجابات على السؤال).", kb(*rows))


# ============================================================ نصوص الحالات
def on_state_text(ctx, ev, st, text):
    k = st["k"]
    uid = ev.user_id
    text = text.strip()
    if k == "ad_bq":
        spec = dict(st["spec"])
        spec[st["what"]] = "" if text == "-" else text[:80]
        _bulk_set(ctx, ev, spec)
    elif k == "ad_btag":
        if not text or len(text) > 40 or text == "-":
            ev.send("الوسم فاضي أو أطول من 40 حرف.")
            return
        spec = st["spec"]
        ctx.clear_state(uid)
        ids = bulk_ids(spec)
        ctx.set_state(uid, "ad_bulk", ev.chat_id, spec=spec)
        _confirm(ctx, ev, st["mode"], len(ids), text)
    elif k == "ad_bulk":
        ev.send("استخدم الأزرار فوق، أو /cancel.")
    elif k == "ad_usq":
        res = _find_students(text)
        ctx.clear_state(uid)
        t = mk_token(uid)
        if not res:
            ev.send("ملقيتش حد بالاسم ده.", kb(_bk(ev, "us:a0", "↩️ الطلاب")))
            return
        rows = [[b("%s (%d)" % (short(r["first_name"] or str(r["user_id"]), 25), r["n"]), "ad", t, "uo:%d" % r["user_id"])] for r in res]
        rows.append(_bk(ev, "us:a0", "↩️ الطلاب"))
        ev.send("لقيت %d:" % len(res), kb(*rows))
    elif k == "ad_cfw":
        _run_confirmed(ctx, ev, st, text)
    elif k == "ad_nrename":
        err = tree.rename(st["nid"], text, dry=True)
        if err and err.startswith("فيه عقدة تانية"):
            nd = tree.get(st["nid"])
            new_nm = re.sub(r"\s+", " ", text.strip())
            dst = db.q1("SELECT id FROM nodes WHERE parent_id=? AND name=? AND id<>?", (nd["parent_id"], new_nm, st["nid"])) if nd else None
            plan = tree.merge_plan(st["nid"], dst[0]) if dst else {"error": err}
            if plan.get("error"):
                ev.send("⛔ " + esc(plan["error"]) + "\nابعت اسم تاني أو /cancel.")
                return
            ctx.clear_state(uid)
            ask_typed(ctx, ev, "ادمج", "🔀 <b>الاسم ده موجود: دمج؟</b>",
                      "فيه فرع تاني اسمه «%s» في نفس المكان.\nلو كملت: «%s» هيتدمج جواه (أسئلة: <b>%d</b>، فروع هتتدمج: <b>%d</b>، هتتنقل: <b>%d</b>) والفرع القديم بيتشال.\n<i>تقدر تتراجع بعدها.</i>"
                      % (esc(new_nm), esc(nd["name"]), plan["questions"], plan["merged"], plan["moved"]),
                      "mgn", {"src": st["nid"], "dst": dst[0]}, "tr:%d" % st["nid"], "↩️ التصنيف")
            return
        if err:
            ev.send("⛔ " + esc(err) + "\nابعت اسم تاني أو /cancel.")
            return
        node = tree.get(st["nid"])
        new = re.sub(r"\s+", " ", text.strip())
        ctx.clear_state(uid)
        ask_typed(ctx, ev, "غيّر", "✏️ <b>إعادة تسمية عقدة</b>",
                  "من: <b>%s</b>\nإلى: <b>%s</b>\nمكانها: %s\nمسار <b>%d</b> سؤال هيتحدّث (والروابط العميقة هتفضل شغالة)."
                  % (esc(node["name"]), esc(new), esc(" › ".join(tree.names(node["parent_id"])) or "الجذر"),
                     len(undo.subtree_question_ids(st["nid"]))),
                  "rename", {"nid": st["nid"], "new": new}, "tr:%d" % st["nid"], "↩️ التصنيف")
    elif k in ("ad_setval", "ad_setusers", "ad_setuserval"):
        import settingsui
        settingsui.on_state(ctx, ev, st, text)
    elif k == "ad_nnode":
        path = tree.parse_path(text)
        err = tree.path_ok(path)
        if err:
            ev.send("⛔ " + esc(err) + "\nابعت اسم تاني أو /cancel.")
            return
        parent = st["nid"]
        if parent and not tree.get(parent):
            ctx.clear_state(uid)
            ev.send("⛔ الفرع اللي كنت هتضيف تحته مبقاش موجود.")
            return
        ctx.clear_state(uid)
        try:
            with undo.op(uid, "فرع جديد «%s»" % " › ".join(path)) as o:
                nid, made = tree.create_under(parent, path)
                o.record = made > 0
        except ValueError as e:
            ev.send("⛔ " + esc(str(e)) + "\nمفيش حاجة اتعملت.", kb(_bk(ev, "tr:%d" % parent, "↩️ التصنيف")))
            return
        if not made:
            ev.send("ℹ️ الفرع ده موجود بالفعل: <b>%s</b>. مفيش حاجة اتغيرت." % esc(" › ".join(tree.names(nid))),
                    kb([b("📂 افتحه", "ad", mk_token(uid), "tr:%d" % nid)], _bk(ev, "tr:%d" % parent, "↩️ التصنيف")))
            return
        t = mk_token(uid)
        _result(ev, "✅ اتعمل فرع جديد (%d): <b>%s</b>\nفاضي دلوقتي. انقل له فروع بـ 📦 نقل، أو ارفع له ملف أسئلة." % (made, esc(" › ".join(tree.names(nid)))),
                [b("📂 افتحه", "ad", t, "tr:%d" % nid)], o.info.get("log_id"))
    elif k == "ad_newpath":
        path = tree.parse_path(text)
        err = tree.path_ok(path)
        if err:
            ev.send("⛔ " + esc(err))
            return
        base, rest = _split_new_path(path)
        bn = tree.get(base) if base else None
        if (len(tree.names(base)) if base else 0) + len(rest) > config.MAX_DEPTH:
            ev.send("⛔ المسار ده هيعدّي أقصى عمق (%d مستويات). اكتب مسار أقصر أو /cancel." % config.MAX_DEPTH)
            return
        ctx.clear_state(uid)
        c2 = dict(st["c"] or {})
        c2["mk"] = rest
        if rest:
            ev.send("ℹ️ الفروع الجديدة (%s) مش هتتعمل إلا لما تأكد العملية الجاية." % esc(" › ".join(rest)))
        _picked(ctx, ev, st["p"], c2, base)
    elif k == "ad_ztitle":
        if not text or len(text) > 100:
            ev.send("العنوان فاضي أو أطول من 100 حرف.")
            return
        ctx.set_state(uid, "ad_zw", ev.chat_id, title=text, nid=0, count=0, sq=True, sc=False, fb="end", ask_count=False)
        picker(ctx, ev, 0, "qz", {}, "اختار مكان أسئلة الاختبار:")
    elif k == "ad_zw":
        n = None
        try:
            n = int(text)
        except ValueError:
            pass
        if st.get("ask_count") and n is not None and n > 0:
            st["count"] = n
            st["ask_count"] = False
            _quiz_options(ctx, ev)
        else:
            ev.send("استخدم الأزرار.")
