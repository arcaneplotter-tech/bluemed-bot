# -*- coding: utf-8 -*-
"""فحص ذاتي: ثوابت البيانات. بيصلّح الآمن تلقائياً، ويبلّغ بالباقي. بيشتغل عند التشغيل ويومياً."""
import json
import logging
import time

import config
import db
import tree

log = logging.getLogger("bluemed.selfcheck")

# (مفتاح، وصف، خطير؟)  خطير = بيتبلّغ للأدمن؛ غير خطير بيظهر في /health بس
DEFS = {
    "orphan_q": "أسئلة مربوطة بعقدة مش موجودة",
    "tree": "مشاكل في الشجرة",
    "orphan_items": "عناصر جلسات لأسئلة محذوفة",
    "orphan_answers": "إجابات لأسئلة محذوفة",
    "orphan_misc": "سجلات (نجوم/SRS/إحصاء/اختيارات) لأسئلة محذوفة",
    "empty_sessions": "جلسات مفتوحة من غير أسئلة",
    "img_missing_row": "سؤال محتاج صورة وفعّال من غير صورة",
    "img_missing_file": "ملف صورة ناقص من القرص",
    "bad_question": "أسئلة بياناتها مكسورة (خيارات/مفتاح)",
    "no_admin_perm": "أقل من اثنين معاهم صلاحية الأدمنز",
    "disk_low": "المساحة الفاضية قليلة",
    "db_big": "حجم القاعدة كبير",
}


def _bad_question(r):
    try:
        ch = json.loads(r["choices"])
        acc = json.loads(r["accepted"])
        t = r["type"]
        if t in ("single", "multi"):
            return (not isinstance(ch, list) or len(ch) < 2 or not isinstance(acc, list) or not acc
                    or any((not isinstance(i, int)) or i < 0 or i >= len(ch) for i in acc)
                    or (t == "single" and len(acc) != 1))
        if t == "written":
            return not isinstance(acc, list) or not acc
        if t == "matching":
            return (not isinstance(ch, list) or len(ch) < 2
                    or any(not isinstance(c, dict) or "left" not in c or "right" not in c for c in ch))
        return True
    except Exception:
        return True


def run(fix=True):
    """يرجع dict: {key: {"found": n, "fixed": n, "ids": [...]}}. fix=False للقراءة بس."""
    out = {}

    def put(k, found, fixed=0, ids=None):
        if found or fixed:
            out[k] = {"found": found, "fixed": fixed, "ids": (ids or [])[:5]}

    with db.shared():
        c = db.conn()
        # شجرة
        try:
            probs = tree.verify(c)
            if probs and fix:
                tree.repair(c)
                after = tree.verify(c)
                put("tree", len(after), len(probs) - len(after), after[:3])
            elif probs:
                put("tree", len(probs), 0, probs[:3])
        except Exception:
            log.exception("selfcheck tree")
        n = db.q1("SELECT COUNT(*) FROM questions q WHERE NOT EXISTS (SELECT 1 FROM nodes n WHERE n.id=q.node_id)")[0]
        put("orphan_q", n)
        # أيتام (حذف آمن: لا قيمة لها من غير السؤال)
        for k, tbl in (("orphan_items", "session_items"), ("orphan_answers", "answers")):
            w = " WHERE question_id NOT IN (SELECT id FROM questions)"
            cnt = db.q1("SELECT COUNT(*) FROM " + tbl + w)[0]
            if cnt and fix:
                db.ex("DELETE FROM " + tbl + w)
                put(k, 0, cnt)
            elif cnt:
                put(k, cnt)
        misc = 0
        for tbl in ("stars", "srs", "qstats", "pending_choices"):
            cnt = db.q1("SELECT COUNT(*) FROM %s WHERE question_id NOT IN (SELECT id FROM questions)" % tbl)[0]
            if cnt and fix:
                db.ex("DELETE FROM %s WHERE question_id NOT IN (SELECT id FROM questions)" % tbl)
            misc += cnt
        put("orphan_misc", 0 if fix else misc, misc if fix else 0)
        n = db.q1("""SELECT COUNT(*) FROM sessions s WHERE s.status='open'
                     AND NOT EXISTS (SELECT 1 FROM session_items i WHERE i.session_id=s.id)""")[0]
        if n and fix:
            db.ex("""UPDATE sessions SET status='closed', closed_at=? WHERE status='open'
                     AND NOT EXISTS (SELECT 1 FROM session_items i WHERE i.session_id=sessions.id)""", (int(time.time()),))
            put("empty_sessions", 0, n)
        elif n:
            put("empty_sessions", n)
        # صور
        rows = db.qa("""SELECT q.id FROM questions q WHERE q.needs_image=1 AND q.active=1
                        AND NOT EXISTS (SELECT 1 FROM question_images i WHERE i.question_id=q.id)""")
        if rows and fix:
            for r in rows:
                db.ex("UPDATE questions SET active=0 WHERE id=?", (r[0],))
            put("img_missing_row", 0, len(rows), [r[0] for r in rows])
        elif rows:
            put("img_missing_row", len(rows), 0, [r[0] for r in rows])
        miss = []
        for r in db.qa("SELECT question_id, path FROM question_images"):
            if not (config.BASE / r[1]).exists():
                miss.append(r[0])
        put("img_missing_file", len(miss), 0, miss)
        # أسئلة مكسورة: نوقف الفعّال منها لو قليلة (≤20) وإلا نبلّغ بس
        bad = [r["id"] for r in db.qa("SELECT id,type,choices,accepted,active FROM questions WHERE active=1")
               if _bad_question(r)]
        if bad and fix and len(bad) <= 20:
            for i in bad:
                db.ex("UPDATE questions SET active=0 WHERE id=?", (i,))
            put("bad_question", 0, len(bad), bad)
        else:
            put("bad_question", len(bad), 0, bad)
        holders = db.q1("SELECT COUNT(*) FROM admin_perms WHERE perm='admins'")[0]
        admins = db.q1("SELECT COUNT(*) FROM admins")[0]
        if admins and holders < 2:
            put("no_admin_perm", 1)
    try:
        import shutil
        free = shutil.disk_usage(str(config.BASE)).free / 1048576.0
        if free < 500:
            put("disk_low", 1, 0, ["%.0f MB" % free])
        if config.DB_PATH.exists() and config.DB_PATH.stat().st_size > 400 * 1048576:
            put("db_big", 1)
    except OSError:
        pass
    return out


CRITICAL = {"orphan_q", "tree", "bad_question", "img_missing_file", "disk_low"}


def summary(res):
    if not res:
        return "✅ الفحص الذاتي: كله سليم"
    lines = []
    for k, v in res.items():
        s = "• %s: " % DEFS.get(k, k)
        if v["fixed"]:
            s += "اتصلّح %d" % v["fixed"]
        if v["found"]:
            s += (" · " if v["fixed"] else "") + "⚠️ باقي %d" % v["found"]
        lines.append(s)
    return "🔎 الفحص الذاتي:\n" + "\n".join(lines)


def run_and_record(ctx=None, fix=True):
    """يشغّل، يحفظ آخر نتيجة، ويبلّغ الأدمنز مرة واحدة عن أي مشكلة حرجة جديدة."""
    res = run(fix)
    crit = {k: v["found"] for k, v in res.items() if k in CRITICAL and v["found"]}
    with db.shared():
        prev = {}
        try:
            prev = json.loads(db.get_setting("selfcheck_crit") or "{}")
        except Exception:
            pass
        db.set_setting("selfcheck_last", json.dumps({"at": int(time.time()), "res": res}, ensure_ascii=False))
        db.set_setting("selfcheck_crit", json.dumps(crit))
    new = {k: n for k, n in crit.items() if n > prev.get(k, 0)}
    if new and ctx is not None:
        txt = summary({k: res[k] for k in new}) + "\n(التفاصيل في /health)"
        for r in db.qa("SELECT user_id FROM admin_perms WHERE perm='admins'"):
            try:
                ctx.send(r[0], txt, fold=True)
            except Exception:
                log.exception("selfcheck notify")
    if res:
        log.warning("selfcheck: %s", json.dumps(res, ensure_ascii=False))
    return res


def last_summary():
    try:
        d = json.loads(db.get_setting("selfcheck_last") or "")
        return summary(d["res"]), d["at"]
    except Exception:
        return None, 0
