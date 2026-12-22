# -*- coding: utf-8 -*-
"""2.6.0: خدمة «تقدم الطالب» — منطق مشترك بين البوت والويب (من غير أي تليجرام).

بتقرا من نفس قاعدة البوت بأكواد الحساب اللي البوت بيستخدمها فعلاً
(quiz.user_answer_rows / learn.user_streak / learn.due_count ...) عشان ما يبقاش
في حساب تاني للتقدم. القراءة بس: الميزة دي ما بتكتبش أي حاجة."""
import json
from datetime import datetime

import db
import learn
import quiz
import tree
from util import now

MODES = {"o": "بالترتيب", "r": "عشوائي", "n": "عدد معين", "a": "اللي ماحلتهوش", "a2": "اللي ماحلتهوش",
         "due": "مراجعة اليوم"}


def _pct(a, b):
    return int(round(100.0 * a / b)) if b else 0


def student_progress(uid):
    """كل أرقام تقدم الطالب في dict جاهز للـ JSON. uid = رقم تليجرام (متأكد منه المنادي)."""
    import tzutil
    with db.shared():
        u = db.q1("SELECT first_name, username, first_seen FROM users WHERE user_id=?", (uid,))
        rows = quiz.user_answer_rows(uid)
        n = len(rows)
        ok = sum(1 for _r, _p, c in rows if c)
        total_bank = db.q1("SELECT COUNT(*) FROM questions WHERE active=1 AND owner_id IN (0, ?)", (uid,))[0]
        streak, best = learn.user_streak(uid)
        stars = db.q1("SELECT COUNT(*) FROM stars WHERE user_id=?", (uid,))[0]
        # الأسبوع: آخر 7 أيام (بتوقيت القاهرة زي ما البوت بيحسبه)
        today = learn.cairo_day()
        week = {}
        for r in db.qa("SELECT day, answers FROM daily_stats WHERE user_id=? AND day>=?", (uid, today - 6)):
            week[r["day"]] = r["answers"]
        days = []
        for d in range(today - 6, today + 1):
            # اليوم من الأسبوع (الاثنين = 0) بتوقيت القاهرة نفسها اللي البوت بيحسب بيه السلسلة
            days.append({"label": learn.day_label(d), "dow": datetime.fromordinal(d).weekday(),
                         "count": week.get(d, 0), "today": d == today})
        # الأقسام: من إجابات الطالب نفسها (شامل أسئلة بنكه الخاص)
        br = {}
        for r, _p, c in rows:
            try:
                top = json.loads(r["path"])[0]
            except (ValueError, IndexError, TypeError):
                top = "بدون تصنيف"
            x = br.setdefault(top, {"name": top, "answered": 0, "correct": 0, "total": 0})
            x["answered"] += 1
            x["correct"] += 1 if c else 0
        for k in tree.children(0):
            x = br.setdefault(k["name"], {"name": k["name"], "answered": 0, "correct": 0, "total": 0})
            x["total"] = k["cnt"]
        for x in br.values():
            if not x["total"]:
                x["total"] = db.q1("SELECT COUNT(*) FROM questions q JOIN nodes n ON n.id=q.node_id "
                                   "WHERE q.active=1 AND n.name=? AND q.owner_id IN (0, ?)", (x["name"], uid))[0]
            x["accuracy"] = _pct(x["correct"], x["answered"])
        branches = sorted(br.values(), key=lambda x: (-x["answered"], -x["total"]))
        # آخر الجولات
        sessions = []
        for s in db.qa("SELECT id, scope, mode, total, pos, status, created_at, closed_at FROM sessions "
                       "WHERE user_id=? ORDER BY created_at DESC LIMIT 8", (uid,)):
            try:
                title = quiz.scope_desc(json.loads(s["scope"]))
            except ValueError:
                title = "جولة"
            a = db.q1("SELECT COUNT(*) c FROM answers WHERE session_id=?", (s["id"],))
            sessions.append({"title": title, "mode": MODES.get(s["mode"], s["mode"]), "total": s["total"],
                             "pos": s["pos"], "open": s["status"] == "open", "at": s["closed_at"] or s["created_at"],
                             "answered": a["c"] if a else 0})
        for x in sessions:
            x["pct"] = _pct(x["pos"], x["total"])
        # الاختبارات
        quizzes = []
        for a in db.qa("SELECT a.score, a.answered, a.total, a.finished_at, q.title FROM quiz_attempts a "
                       "JOIN quizzes q ON q.id=a.quiz_id WHERE a.user_id=? ORDER BY a.finished_at DESC LIMIT 5", (uid,)):
            quizzes.append({"title": a["title"], "score": a["score"], "answered": a["answered"],
                            "total": a["total"], "pct": _pct(a["score"], a["total"]), "at": a["finished_at"]})
        res = {
            "name": (u["first_name"] if u else None) or "طالب",
            "since": u["first_seen"] if u else None,
            "window_days": quiz.retention_days(),
            "answered": n, "correct": ok, "wrong": n - ok, "accuracy": _pct(ok, n),
            "bank_total": total_bank, "coverage": _pct(n, total_bank),
            "streak": streak, "best_streak": best, "due": learn.due_count(uid), "stars": stars,
            "today": week.get(today, 0), "week": days, "branches": branches, "sessions": sessions, "quizzes": quizzes,
            "updated": now(),
        }
    return res


def text_summary(uid):
    """نفس الأرقام كنص قصير (للبوت)."""
    d = student_progress(uid)
    return ("📊 <b>تقدمك</b>\nاتجاوبت %d سؤال (صح %d — %d%%)\n🔥 سلسلة %d يوم — محتاج مراجعة النهاردة: %d"
            % (d["answered"], d["correct"], d["accuracy"], d["streak"], d["due"]))
