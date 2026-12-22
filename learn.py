# -*- coding: utf-8 -*-
"""المراجعة المتباعدة، إحصائيات الأسئلة (دايمة)، السلسلة اليومية، النشاط اليومي، الإتقان.
مهم: مفيش هنا نص إجابات الطلاب. الجداول دي بتعيش بعد حذف الإجابات التلقائي (answer_ttl_days)."""
import json
from datetime import datetime, timedelta, timezone

import config
import db
from util import now

import tzutil


def _local(ts=None):
    return tzutil.local_dt(now() if ts is None else ts)


def cairo_day(ts=None):
    return _local(ts).toordinal()


def cairo_hour(ts=None):
    return _local(ts).hour


def cairo_weekday(ts=None):
    return _local(ts).weekday()   # 0=الاثنين ... 4=الجمعة


def day_label(day):
    return datetime.fromordinal(day).strftime("%Y-%m-%d")


def intervals():
    return config.SRS_INTERVALS


# ------------------------------------------------------------ تسجيل إجابة
def touch_activity(uid):
    """يزود نشاط اليوم ويحدّث السلسلة (يتنادى عند أي إجابة)."""
    day = cairo_day()
    db.ex("""INSERT INTO daily_stats(day,user_id,answers) VALUES(?,?,1)
             ON CONFLICT(day,user_id) DO UPDATE SET answers=answers+1""", (day, uid))
    r = db.q1("SELECT * FROM user_stats WHERE user_id=?", (uid,))
    if r is None:
        db.ex("INSERT INTO user_stats(user_id,streak,best,last_day) VALUES(?,?,?,?)", (uid, 1, 1, day))
        return
    if r["last_day"] == day:
        return
    streak = r["streak"] + 1 if r["last_day"] == day - 1 else 1
    db.ex("UPDATE user_stats SET streak=?, best=?, last_day=? WHERE user_id=?",
          (streak, max(streak, r["best"]), day, uid))


def _answer_key(q, payload):
    t = q["type"]
    if t == "single" and isinstance(payload, int):
        return str(payload)
    if t == "multi" and isinstance(payload, list):
        return ",".join(str(i) for i in sorted(payload))
    return None


def apply_learning(uid, q, ok, payload):
    """يحدّث الصندوق (SRS) وإحصائيات السؤال (أول محاولة لكل طالب بس). داخل معاملة المنادي."""
    day = cairo_day()
    row = db.q1("SELECT box FROM srs WHERE user_id=? AND question_id=?", (uid, q["id"]))
    iv = intervals()
    if row is None:
        box = 1 if ok else 0
        db.ex("INSERT INTO srs(user_id,question_id,box,due_day,last_ok,seen_at) VALUES(?,?,?,?,?,?)",
              (uid, q["id"], box, day + iv[box], 1 if ok else 0, now()))
        if q["owner_id"] > 0:       # أسئلة الطالب الخاصة ما بتدخلش إحصائيات البنك
            return
        st = db.q1("SELECT dist FROM qstats WHERE question_id=?", (q["id"],))
        dist = json.loads(st["dist"]) if st else {}
        k = _answer_key(q, payload)
        if k is not None:
            dist[k] = dist.get(k, 0) + 1
        db.ex("""INSERT INTO qstats(question_id,n,ok,dist) VALUES(?,1,?,?)
                 ON CONFLICT(question_id) DO UPDATE SET n=n+1, ok=ok+?, dist=?""",
              (q["id"], 1 if ok else 0, json.dumps(dist), 1 if ok else 0, json.dumps(dist)))
        return
    box = min(row["box"] + 1, len(iv) - 1) if ok else 0
    db.ex("UPDATE srs SET box=?, due_day=?, last_ok=?, seen_at=? WHERE user_id=? AND question_id=?",
          (box, day + iv[box], 1 if ok else 0, now(), uid, q["id"]))


# ------------------------------------------------------------ الاستعلامات
def due_ids(uid, limit=200):
    day = cairo_day()
    return [r[0] for r in db.qa("""SELECT s.question_id FROM srs s JOIN questions q ON q.id=s.question_id
                                   WHERE s.user_id=? AND s.due_day<=? AND q.active=1 AND q.owner_id IN (0, ?)
                                   ORDER BY s.due_day, s.box LIMIT ?""", (uid, day, uid, limit))]


def due_count(uid):
    return db.q1("""SELECT COUNT(*) FROM srs s JOIN questions q ON q.id=s.question_id
                    WHERE s.user_id=? AND s.due_day<=? AND q.active=1 AND q.owner_id IN (0, ?)""",
                    (uid, cairo_day(), uid))[0]


def user_streak(uid):
    """(streak الحالي لو لسه حي، أفضل سلسلة)."""
    r = db.q1("SELECT * FROM user_stats WHERE user_id=?", (uid,))
    if not r:
        return 0, 0
    alive = r["last_day"] >= cairo_day() - 1
    return (r["streak"] if alive else 0), r["best"]


def mastery(uid, nid, total=None):
    """(متقن، شافه، الإجمالي) لأسئلة العقدة. متقن = صندوق >= 3 وآخر إجابة صح."""
    import tree
    ids = tree.subtree_qids(nid)
    tot = len(ids) if total is None else total
    if not ids:
        return 0, 0, 0
    seen = mast = 0
    for i in range(0, len(ids), 400):
        ch = ids[i:i + 400]
        r = db.q1("""SELECT COUNT(*) c, SUM(CASE WHEN box>=3 AND last_ok=1 THEN 1 ELSE 0 END) m
                     FROM srs WHERE user_id=? AND question_id IN (%s)""" % ",".join("?" * len(ch)), [uid] + ch)
        seen += r["c"] or 0
        mast += r["m"] or 0
    return mast, seen, tot


def streak_board(limit=10):
    day = cairo_day()
    return db.qa("""SELECT s.user_id, s.streak, s.best, u.first_name, st.show_name FROM user_stats s
                    LEFT JOIN users u ON u.user_id=s.user_id LEFT JOIN user_settings st ON st.user_id=s.user_id
                    WHERE s.last_day>=? ORDER BY s.streak DESC, s.best DESC LIMIT ?""", (day - 1, limit))


def streak_rank(uid):
    me = db.q1("SELECT streak, last_day FROM user_stats WHERE user_id=?", (uid,))
    day = cairo_day()
    if not me or me["last_day"] < day - 1:
        return None
    return 1 + db.q1("SELECT COUNT(*) FROM user_stats WHERE last_day>=? AND streak>?", (day - 1, me["streak"]))[0]


# ------------------------------------------------------------ تفضيلات الطالب
def get_prefs(uid):
    r = db.q1("SELECT * FROM user_settings WHERE user_id=?", (uid,))
    if r is None:
        return {"show_name": None, "remind": 0, "remind_hour": 20}
    return {"show_name": r["show_name"], "remind": r["remind"], "remind_hour": r["remind_hour"]}


def set_pref(uid, key, val):
    assert key in ("show_name", "remind", "remind_hour")
    db.ex("INSERT OR IGNORE INTO user_settings(user_id) VALUES(?)", (uid,))
    db.ex("UPDATE user_settings SET %s=? WHERE user_id=?" % key, (val, uid))


def display_name(row_name, show):
    return (row_name or "طالب") if show == 1 else "طالب مجهول"


# ------------------------------------------------------------ لوحة النشاط (للأدمن)
def activity_summary():
    day = cairo_day()
    u1 = db.q1("SELECT COUNT(DISTINCT user_id) FROM daily_stats WHERE day=?", (day,))[0]
    u7 = db.q1("SELECT COUNT(DISTINCT user_id) FROM daily_stats WHERE day>?", (day - 7,))[0]
    u30 = db.q1("SELECT COUNT(DISTINCT user_id) FROM daily_stats WHERE day>?", (day - 30,))[0]
    a1 = db.q1("SELECT COALESCE(SUM(answers),0) FROM daily_stats WHERE day=?", (day,))[0]
    a7 = db.q1("SELECT COALESCE(SUM(answers),0) FROM daily_stats WHERE day>?", (day - 7,))[0]
    new7 = db.q1("SELECT COUNT(*) FROM users WHERE first_seen>?", (now() - 7 * 86400,))[0]
    total = db.q1("SELECT COUNT(*) FROM users")[0]
    spark = []
    for d in range(day - 6, day + 1):
        spark.append((d, db.q1("SELECT COALESCE(SUM(answers),0) FROM daily_stats WHERE day=?", (d,))[0]))
    return {"u1": u1, "u7": u7, "u30": u30, "a1": a1, "a7": a7, "new7": new7, "total": total, "spark": spark}


def hard_questions(limit=10, min_n=5):
    return db.qa("""SELECT q.id, q.prompt, q.path, s.n, s.ok FROM qstats s JOIN questions q ON q.id=s.question_id
                    WHERE s.n>=? ORDER BY (1.0*s.ok/s.n) ASC, s.n DESC LIMIT ?""", (min_n, limit))


def suspicious_questions(limit=15, min_n=8, share=0.6):
    """أغلبية الطلبة اختارت إجابة مش هي المفتاح → غالباً المفتاح غلط أو السؤال ملتبس."""
    out = []
    for r in db.qa("""SELECT q.id, q.prompt, q.path, q.type, q.accepted, s.n, s.ok, s.dist
                      FROM qstats s JOIN questions q ON q.id=s.question_id
                      WHERE s.n>=? AND q.type IN ('single','multi') ORDER BY s.n DESC""", (min_n,)):
        dist = json.loads(r["dist"] or "{}")
        tot = sum(dist.values())
        if not tot:
            continue
        acc = json.loads(r["accepted"])
        key = str(acc[0]) if r["type"] == "single" and acc else ",".join(str(i) for i in sorted(acc))
        top = max(dist.items(), key=lambda kv: kv[1])
        if top[0] != key and top[1] / float(tot) >= share:
            out.append((r, top[0], top[1], tot))
    out.sort(key=lambda x: -x[2] / float(x[3]))
    return out[:limit]


def never_answered_count():
    return db.q1("""SELECT COUNT(*) FROM questions q WHERE q.active=1 AND q.owner_id=0
                    AND NOT EXISTS (SELECT 1 FROM qstats s WHERE s.question_id=q.id)""")[0]


def weekly_text():
    a = activity_summary()
    sus = len(suspicious_questions())
    hard = hard_questions(3)
    lines = ["📈 <b>تقرير الأسبوع</b>",
             "👥 طلاب ذاكروا الأسبوع ده: %d من %d" % (a["u7"], a["total"]),
             "🆕 طلاب جداد: %d" % a["new7"],
             "✍️ إجابات الأسبوع ده: %d" % a["a7"],
             "⚠️ أسئلة مشكوك فيها (راجع الإجابة الصح فيها): %d" % sus,
             "🧱 أسئلة لسه محدش جاوب عليها: %d" % never_answered_count()]
    if hard:
        lines.append("\n<b>أصعب الأسئلة:</b>")
        from util import esc, short
        for r in hard:
            lines.append("• %d%% صح (%d) — %s" % (round(100.0 * r["ok"] / r["n"]), r["n"], esc(short(r["prompt"], 60))))
    return "\n".join(lines)
