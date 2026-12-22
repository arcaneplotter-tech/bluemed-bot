# -*- coding: utf-8 -*-
"""الاختبارات اللي الأدمن بيعملها: مجموعة أسئلة ثابتة، محاولات، ترتيب (أول محاولة بس)، متصدرين، إحصائيات."""
import json
import random
import secrets

import config
import db
import tree
from util import now


def _code():
    for _ in range(20):
        c = secrets.token_urlsafe(5).replace("-", "x").replace("_", "y")[:7]
        if not db.q1("SELECT 1 FROM quizzes WHERE code=?", (c,)):
            return c
    return secrets.token_hex(6)


def create(admin_id, title, qids, shuffle_q, shuffle_c, feedback, scope_desc):
    with db.tx():
        qid = db.ex("""INSERT INTO quizzes(code,title,admin_id,qids,shuffle_q,shuffle_c,feedback,status,scope_desc,created_at)
                       VALUES(?,?,?,?,?,?,?,'open',?,?)""",
                    (_code(), title[:100], admin_id, json.dumps(qids), 1 if shuffle_q else 0,
                     1 if shuffle_c else 0, feedback, scope_desc, now())).lastrowid
    return get(qid)


def get(qid):
    return db.q1("SELECT * FROM quizzes WHERE id=?", (qid,))


def by_code(code):
    return db.q1("SELECT * FROM quizzes WHERE code=?", (code,))


def question_ids(quiz):
    """الأسئلة الفعّالة حالياً من المجموعة المثبتة (الترتيب حسب إعداد الخلط)."""
    ids = json.loads(quiz["qids"])
    if not ids:
        return []
    alive = set()
    for i in range(0, len(ids), 400):
        ch = ids[i:i + 400]
        alive.update(r[0] for r in db.qa("SELECT id FROM questions WHERE active=1 AND id IN (%s)" % ",".join("?" * len(ch)), ch))
    out = [i for i in ids if i in alive]
    if quiz["shuffle_q"]:
        random.shuffle(out)
    return out


def open_quizzes(limit=15):
    return db.qa("SELECT * FROM quizzes WHERE status='open' ORDER BY id DESC LIMIT ?", (limit,))


def attempts_of(quiz_id, uid):
    return db.qa("SELECT * FROM quiz_attempts WHERE quiz_id=? AND user_id=? ORDER BY attempt_no", (quiz_id, uid))


def record_attempt(quiz_id, uid, sid, score, answered, total, duration, results):
    """results: [(question_id, ok)]. يرجع (attempt_id, attempt_no)."""
    n = db.q1("SELECT COALESCE(MAX(attempt_no),0) FROM quiz_attempts WHERE quiz_id=? AND user_id=?", (quiz_id, uid))[0] + 1
    aid = db.ex("""INSERT INTO quiz_attempts(quiz_id,user_id,attempt_no,session_id,score,answered,total,duration,finished_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""", (quiz_id, uid, n, sid, score, answered, total, duration, now())).lastrowid
    for qid, ok in results:
        db.ex("INSERT OR REPLACE INTO quiz_results(attempt_id,question_id,ok) VALUES(?,?,?)", (aid, qid, 1 if ok else 0))
    return aid, n


def _better(a, b):
    """هل a أحسن من b؟ (درجة أعلى، ولو تساوت زمن أقل)."""
    return a["score"] > b["score"] or (a["score"] == b["score"] and a["duration"] < b["duration"])


def firsts(quiz_id):
    return db.qa("SELECT * FROM quiz_attempts WHERE quiz_id=? AND attempt_no=1", (quiz_id,))


def rank_of(quiz_id, uid):
    """(الترتيب الرسمي من أول محاولة، عدد المشاركين، النسبة 'أعلى من X%' أو None)."""
    rows = firsts(quiz_id)
    me = next((r for r in rows if r["user_id"] == uid), None)
    if me is None:
        return None, len(rows), None
    better = sum(1 for r in rows if r["user_id"] != uid and _better(r, me))
    worse = sum(1 for r in rows if r["user_id"] != uid and _better(me, r))
    pct = None
    if len(rows) >= db.get_int("min_rank_pct", 5):
        pct = int(100.0 * worse / (len(rows) - 1)) if len(rows) > 1 else None
    return better + 1, len(rows), pct


def leaderboard(quiz_id, limit=10):
    rows = db.qa("""SELECT a.*, u.first_name, st.show_name FROM quiz_attempts a
                    LEFT JOIN users u ON u.user_id=a.user_id LEFT JOIN user_settings st ON st.user_id=a.user_id
                    WHERE a.quiz_id=? AND a.attempt_no=1""", (quiz_id,))
    rows = sorted(rows, key=lambda r: (-r["score"], r["duration"]))
    return rows[:limit], len(rows)


def stats(quiz_id):
    rows = firsts(quiz_id)
    n = len(rows)
    allatt = db.q1("SELECT COUNT(*) FROM quiz_attempts WHERE quiz_id=?", (quiz_id,))[0]
    out = {"participants": n, "attempts": allatt, "avg_pct": 0, "avg_time": 0, "best": 0, "hard": []}
    if n:
        tot = [r["total"] or 1 for r in rows]
        out["avg_pct"] = int(round(sum(100.0 * r["score"] / t for r, t in zip(rows, tot)) / n))
        out["avg_time"] = int(sum(r["duration"] for r in rows) / n)
        out["best"] = max(r["score"] for r in rows)
        out["hard"] = db.qa("""SELECT qr.question_id, q.prompt, COUNT(*) n, SUM(qr.ok) ok FROM quiz_results qr
                               JOIN quiz_attempts a ON a.id=qr.attempt_id AND a.attempt_no=1
                               LEFT JOIN questions q ON q.id=qr.question_id
                               WHERE a.quiz_id=? GROUP BY qr.question_id HAVING n>=1
                               ORDER BY (1.0*ok/n) ASC, n DESC LIMIT 5""", (quiz_id,))
    return out


def delete(quiz_id):
    with db.tx():
        db.ex("DELETE FROM quiz_results WHERE attempt_id IN (SELECT id FROM quiz_attempts WHERE quiz_id=?)", (quiz_id,))
        db.ex("DELETE FROM quiz_attempts WHERE quiz_id=?", (quiz_id,))
        db.ex("DELETE FROM quizzes WHERE id=?", (quiz_id,))


def results_csv(quiz_id):
    import csv
    import io
    from util import csv_safe, fmt_ts
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["rank", "user_id", "name", "username", "score", "total", "answered", "seconds", "finished_at"])
    rows = db.qa("""SELECT a.*, u.first_name, u.username FROM quiz_attempts a LEFT JOIN users u ON u.user_id=a.user_id
                    WHERE a.quiz_id=? AND a.attempt_no=1""", (quiz_id,))
    for i, r in enumerate(sorted(rows, key=lambda r: (-r["score"], r["duration"])), 1):
        w.writerow([i] + [csv_safe(x) for x in (r["user_id"], r["first_name"], r["username"], r["score"], r["total"],
                                                r["answered"], r["duration"], fmt_ts(r["finished_at"]))])
    return out.getvalue().encode("utf-8-sig")
