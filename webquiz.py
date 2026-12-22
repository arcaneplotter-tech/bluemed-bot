# -*- coding: utf-8 -*-
"""2.7.0 (البند D): منطق حل الأسئلة من الويب — بنفس أرقام البوت بالظبط.

القواعد:
  - التصحيح دايماً على السيرفر (is_correct) والإجابة الصح والشرح ما يتبعتوش
    للمتصفح غير بعد ما الطالب يجاوب (instant) أو بعد ما الجولة تقفل (end).
  - كل الكتابة على القاعدة بتعدّي على نفس دوال البوت: record-like في answer()
    (answers + learn.apply_learning + qstats) وfinalize_session (محاولة الاختبار
    + الإحصائيات) — من غير أي ازدواج أو منطق تاني.
  - الجلسة نفسها (جدول sessions) بتاعة البوت: اللي يبدأ من الويب يكمّل من البوت والعكس.
  - كل استعلام بيفلتر owner_id (بنك عام أو الطالب نفسه)."""
import json
import secrets

import db
import learn
import profile
import quizzes
import tree
from util import now

import quiz as _q          # دوال البوت نفسها


class WebError(Exception):
    """خطأ برسالة ودية تطلع للمتصفح مباشرة (status, message)."""

    def __init__(self, status, message, reason=None):
        Exception.__init__(self, message)
        self.status, self.message, self.reason = status, message, reason


def _err(status, msg):
    raise WebError(status, msg)


def _need_profile(uid, session=None, include_optional=False):
    if profile.gate(uid, session, include_optional):
        raise WebError(428, "محتاجين منك معلومة قبل ما تكمّل.", "profile_required")


def profile_data(uid):
    qs = []
    for q in profile.questions():
        a = profile.answer_row(uid, q["id"])
        qs.append({"id": q["id"], "label": q["label_ar"], "kind": q["kind"], "lo": q["lo"], "hi": q["hi"],
                   "required": bool(q["required"]),
                   "options": [{"id": o["id"], "label": o["ar"]} for o in profile.options(q)],
                   "value": a["value"] if a else None})
    nxt = profile.gate(uid, include_optional=True)
    return {"questions": qs, "next": nxt["id"] if nxt else None}


def profile_save(uid, qid, value, skip=False):
    q = profile.get(qid) if isinstance(qid, int) else None
    if not q or not q["active"]:
        _err(404, "السؤال ده مش متاح.")
    if skip:
        profile.skip(uid, qid)
    else:
        if not isinstance(value, (str, int)) or len(str(value)) > 200:
            _err(400, "البيانات المرسلة مش سليمة")
        v, err = profile.parse_answer(q, value)
        if err:
            _err(400, err)
        profile.save(uid, qid, v)
    return profile_data(uid)


# ------------------------------------------------------------ الشجرة والوسوم والبحث
def tree_data(uid, nid):
    """فروع القسم للطالب (بنفس فلاتر البوت: الفروع الفاضية مش ظاهرة للطالب)."""
    is_adm = db.is_admin(uid)
    kids = [k for k in tree.children(nid) if k["cnt"] > 0 or is_adm]
    own = db.q1("SELECT COUNT(*) FROM questions WHERE active=1 AND node_id=?", (nid,))[0] if nid else 0
    nd = tree.get(nid) if nid else None
    if nid and not nd:
        _err(404, "القسم ده مش موجود.")
    if nid and nd["owner_id"] not in (0, uid):
        _err(403, "القسم ده مش متاح ليك.")
    mine = 0
    if not nid:
        mine = db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=? AND active=1", (uid,))[0]
    out = []
    for k in kids:
        if k["cnt"] or is_adm:
            out.append({"id": k["id"], "name": k["name"], "cnt": k["cnt"],
                        "empty": (k["cnt"] == 0), "kind": k["kind"]})
    return {"node": nid, "path": tree.display_names(nid) if nid else [],
            "name": nd["name"] if nd else None, "kids": out, "own": own, "mine": mine}


def tags_data():
    tags = {}
    for r in db.qa("SELECT tags FROM questions WHERE active=1 AND owner_id=0"):
        for t in json.loads(r["tags"]):
            tags[t] = tags.get(t, 0) + 1
    return [{"tag": t, "n": tags[t]} for t in sorted(tags)[:60]]


def search_ids(uid, kw):
    """نفس منطق بحث البوت: كلمات AND في search_text (بنك عام أو الخاص بالطالب)."""
    words = [w for w in _q.norm_search(kw or "").split(" ") if w]
    if not words:
        return []
    sql, args = "SELECT id FROM questions WHERE active=1 AND owner_id IN (0, ?)", [uid]
    for w in words[:5]:
        sql += " AND search_text LIKE ? ESCAPE '\\'"
        args.append("%" + _q._like_esc(w) + "%")
    return [r[0] for r in db.qa(sql + " ORDER BY rowid LIMIT 20", args)]


# ------------------------------------------------------------ الاختبارات
def quizzes_data():
    out = []
    for z in quizzes.open_quizzes(50):
        out.append({"id": z["id"], "title": z["title"], "n": len(json.loads(z["qids"])),
                    "feedback": z["feedback"]})
    return out


def quiz_intro(uid, zid):
    z = quizzes.get(zid)
    if not z:
        _err(404, "الاختبار ده مش موجود.")
    mine = quizzes.attempts_of(z["id"], uid)
    d = {"id": z["id"], "title": z["title"], "n": len(json.loads(z["qids"])),
         "feedback": z["feedback"], "status": z["status"], "attempts": len(mine)}
    if mine:
        r, tot, _p = quizzes.rank_of(z["id"], uid)
        d["first"] = {"score": mine[0]["score"], "total": mine[0]["total"], "rank": r, "of": tot}
    return d


def quiz_board(uid, zid):
    z = quizzes.get(zid)
    if not z:
        _err(404, "الاختبار ده مش موجود.")
    top, n = quizzes.leaderboard(z["id"], 10)
    rows = [{"name": _name_for(r, uid), "score": r["score"], "total": r["total"], "me": r["user_id"] == uid}
            for r in top]
    me = None
    if not any(r["me"] for r in rows):
        r, tot, _p = quizzes.rank_of(z["id"], uid)
        me = {"rank": r, "of": tot} if r else None
    return {"title": z["title"], "rows": rows, "me": me}


def _name_for(r, me):
    if r["user_id"] == me:
        return "أنت"
    return learn.display_name(r["first_name"], r["show_name"])


# ------------------------------------------------------------ صلاحية رؤية سؤال
def _can_see(uid, qid, owner_id):
    """البنك العام، أو الخاص بالطالب، أو «سؤال اختبار فقط» (-1) لو هو جزء من اختبار الطالب دخله."""
    if owner_id in (0, uid):
        return True
    if owner_id != -1:
        return False
    return db.q1("""SELECT 1 FROM session_items si JOIN sessions s ON s.id=si.session_id
                    WHERE s.user_id=? AND s.quiz_id IS NOT NULL AND si.question_id=?""", (uid, qid)) is not None


def _visible(uid, qid):
    r = db.q1("SELECT owner_id FROM questions WHERE id=? AND active=1", (qid,))
    return bool(r) and _can_see(uid, qid, r["owner_id"])


# ------------------------------------------------------------ الجلسات
def start_session(uid, scope, mode="o", n=None, quiz_id=None):
    """نفس بداية جلسة البوت بالظبط (نفس الجداول ونفس الترتيب والخلط) — من غير رسائل تليجرام.
    بتقفل أي جولة مفتوحة قبلها (زي البوت). نطاق إضافي للويب بس: {"k": "bank"} = بنك الطالب الخاص كله."""
    _need_profile(uid, include_optional=True)
    quiz = None
    feedback, shuffle_c = "instant", 0
    if quiz_id:
        quiz = quizzes.get(quiz_id)
        if not quiz:
            _err(404, "الاختبار ده مش موجود.")
        if quiz["status"] != "open":
            _err(403, "الاختبار ده مقفول.")
        ids = quizzes.question_ids(quiz)
        feedback, shuffle_c, scope = quiz["feedback"], quiz["shuffle_c"], {"k": "quiz", "z": quiz["id"]}
    elif scope.get("k") == "bank":
        # للويب: كل أسئلة الطالب الخاصة (زي بنكي الخاص في البوت)
        ids = [r[0] for r in db.qa("SELECT id FROM questions WHERE active=1 AND owner_id=? ORDER BY rowid", (uid,))]
    else:
        if mode in ("a", "a2") and not _q.solve_all_allowed(uid):
            _err(403, "وضع «حل الكل» مقفول.")
        if scope.get("k") == "ids":
            got = scope.get("ids")
            if not isinstance(got, list) or len(got) > _q._maxq() or not all(isinstance(i, str) for i in got):
                _err(400, "البيانات المرسلة مش سليمة")
        ids = _q.scope_ids(scope, uid)
        if mode == "a":
            done = {r[0] for r in db.qa("SELECT DISTINCT question_id FROM answers WHERE user_id=?", (uid,))}
            ids = [i for i in ids if i not in done]
        import random
        if mode in ("a2", "r", "n"):
            random.shuffle(ids)
            if mode == "r":
                ids = ids[:_q._maxq()]
            elif mode == "n":
                try:
                    cnt = max(1, min(int(n or 1), _q._maxq()))
                except (TypeError, ValueError):
                    cnt = 1
                ids = ids[:cnt]
    if not ids:
        _err(400, "مفيش أسئلة في الاختيار ده.")
    perms = _q._make_perms(ids) if shuffle_c else {}
    sid = secrets.token_hex(6)
    for old in db.qa("SELECT id FROM sessions WHERE user_id=? AND status='open'", (uid,)):
        _q.finalize_session(old["id"])      # نفس إقفال البوت (بيسجل محاولة الاختبار كمان)
    with db.tx() as c:
        c.execute("""INSERT INTO sessions(id,user_id,chat_id,scope,mode,total,pos,status,tag,created_at,updated_at,
                 quiz_id,feedback) VALUES(?,?,0,?,?,?,0,'open',?,?,?,?,?)""",
                  (sid, uid, json.dumps(scope, ensure_ascii=False), mode, len(ids),
                   scope.get("t") if scope.get("k") == "tag" else None, now(), now(),
                   quiz["id"] if quiz else None, feedback))
        c.executemany("INSERT INTO session_items(session_id,position,question_id,perm) VALUES(?,?,?,?)",
                      [(sid, i, q, json.dumps(perms[q]) if q in perms else None) for i, q in enumerate(ids)])
    return {"sid": sid, "total": len(ids)}


def _own_session(uid, sid):
    s = db.q1("SELECT * FROM sessions WHERE id=?", (sid,))
    if not s or s["user_id"] != uid:
        _err(403, "الجولة دي مش بتاعتك.")
    return s


def current_session(uid):
    s = _q.open_session(uid)
    if not s:
        return None
    return {"sid": s["id"], "total": s["total"], "quiz_id": s["quiz_id"], "feedback": s["feedback"]}


def _safe_question(uid, s, row, reveal):
    """بيبني بيانات السؤال للمتصفح. reveal = إظهار الإجابة الصح والشرح (بعد الإجابة الفورية أو بعد القفل).
    مفيش أي معلومة عن الإجابة الصح بتتبعت غير ساعتها — الاختيارات بترتب بالخلط بس."""
    q = _q.get_question(row["question_id"])
    if not q or not q["active"]:
        return None
    if not _can_see(uid, q["id"], q["owner_id"]):
        return None
    perm = json.loads(row["perm"]) if row["perm"] else None
    ch = json.loads(q["choices"])
    t = q["type"]
    sid = s["id"]
    ans = db.q1("SELECT payload FROM answers WHERE session_id=? AND question_id=?", (sid, q["id"]))
    payload = json.loads(ans["payload"]) if ans else None
    pos = row["position"]
    d = {"qid": q["id"], "pos": pos, "total": s["total"], "type": t,
         "path": _q.qpath(q),
         "prompt": q["prompt"], "answered": ans is not None,
         "has_image": _q._has_image(q["id"]),
         "starred": db.q1("SELECT 1 FROM stars WHERE user_id=? AND question_id=?", (uid, q["id"])) is not None}
    if t in ("single", "multi"):
        order = perm or list(range(len(ch)))
        d["choices"] = [ch[o] for o in order]        # بالترتيب المعروض بس — بدون أي دلالة على الصح
    elif t == "matching":
        # نفس خلط البوت: pending_choices بيخزن ترتيب عرض اليمين لكل (جلسة، سؤال)
        pend = _q.ensure_pending(sid, q)
        order = pend["order"]
        d["left"] = [c["left"] for c in ch]
        d["right"] = [ch[order[p]]["right"] for p in range(len(ch))]
    if payload is not None:
        d["your"] = _q.payload_text(q, payload, perm)
    if reveal and payload is not None:
        ok = _q.is_correct(q, payload)
        d["ok"] = ok
        d["correct"] = _q.correct_text(q, perm)
        if q["explanation"]:
            d["explanation"] = q["explanation"]
    return d


def question_at(uid, sid, pos=None, at_hint=None):
    """سؤال في موضع معين (أو الحالي). الوضع الفوري بيكشف الإجابة بس للي اتجاوب."""
    s = _own_session(uid, sid)
    if s["status"] != "open":
        _err(400, "الجولة دي مقفولة خلاص.")
    if pos is None:
        pos = s["pos"]
    row = db.q1("SELECT * FROM session_items WHERE session_id=? AND position=?", (sid, pos))
    if not row:
        _err(404, "السؤال ده مش في الجولة.")
    instant = s["feedback"] == "instant"
    d = _safe_question(uid, s, row, reveal=instant)
    if d is None:
        _err(404, "السؤال ده مش متاح.")
    if pos != s["pos"]:
        db.ex("UPDATE sessions SET pos=?, updated_at=? WHERE id=?", (pos, now(), sid))
    d["feedback"] = s["feedback"]
    d["quiz_id"] = s["quiz_id"]
    return d


def _to_payload(q, perm, sid, body):
    """بيحوّل إجابة المتصفح (مواضع العرض) لـ payload البوت نفسه على السيرفر.
    المتصفح عمره ما يبعت الـ payload الأصلي — ده شغل السيرفر (ومصدر الحقانة فيه)."""
    t = q["type"]
    ch = json.loads(q["choices"])
    if t == "single":
        d = body.get("choice")
        order = perm or list(range(len(ch)))
        if not isinstance(d, int) or not 0 <= d < len(ch):
            _err(400, "اختيار مش سليم.")
        return order[d]
    if t == "multi":
        sel = body.get("choices")
        order = perm or list(range(len(ch)))
        if not isinstance(sel, list) or not sel or len(sel) > len(ch) or \
                not all(isinstance(x, int) and 0 <= x < len(ch) for x in sel):
            _err(400, "اختيارات مش سليمة.")
        return sorted({order[x] for x in sel})
    if t == "written":
        txt = body.get("text")
        if not isinstance(txt, str) or not txt.strip() or len(txt) > 4096:
            _err(400, "اكتب إجابة من 1 لـ 4096 حرف.")
        return txt.strip()
    if t == "matching":
        pairs = body.get("pairs")
        if not isinstance(pairs, list) or len(pairs) != len(ch) or \
                not all(isinstance(p, list) and len(p) == 2 and isinstance(p[0], int) and isinstance(p[1], int)
                       for p in pairs):
            _err(400, "التوصيلات مش سليمة.")
        pend = _q.ensure_pending(sid, q)
        # التحقق إن كل عنصر شمال اتوصّل مرة واحدة بس بمواضع عرض صحيحة
        lefts = [p[0] for p in pairs]
        if sorted(lefts) != list(range(len(ch))) or any(not 0 <= p[1] < len(ch) for p in pairs):
            _err(400, "التوصيلات مش سليمة.")
        return {"pairs": pairs, "order": pend["order"]}
    _err(400, "نوع سؤال مش معروف.")


def answer(uid, sid, qid, body):
    """تسجيل إجابة — نفس منطق البوت بالحرف: answers + apply_learning + qstats
    (والاختبار بيتسجل في finalize). الوضع الفوري بيرجّع الحكم والإجابة الصح والشرح بعد التسجيل."""
    s = _own_session(uid, sid)
    if s["status"] != "open":
        _err(400, "الجولة دي مقفولة خلاص.")
    _need_profile(uid, s)
    row = db.q1("SELECT * FROM session_items WHERE session_id=? AND question_id=?", (sid, qid))
    if not row:
        _err(404, "السؤال ده مش في الجولة.")
    q = _q.get_question(qid)
    if not q or not q["active"] or not _can_see(uid, qid, q["owner_id"]):
        _err(404, "السؤال ده مش متاح.")
    instant = s["feedback"] == "instant"
    existing = db.q1("SELECT payload FROM answers WHERE session_id=? AND question_id=?", (sid, qid))
    if existing is not None and instant:
        # زي البوت: في الفوري مفيش إعادة إجابة على نفس السؤال
        d = question_at(uid, sid, row["position"])
        d["already"] = True
        return d
    perm = json.loads(row["perm"]) if row["perm"] else None
    payload = _to_payload(q, perm, sid, body)
    ok = _q.is_correct(q, payload)
    with db.tx():
        if existing is not None:
            db.ex("UPDATE answers SET payload=?, answered_at=? WHERE session_id=? AND question_id=?",
                  (json.dumps(payload, ensure_ascii=False), now(), sid, qid))
        else:
            db.ex("INSERT INTO answers(user_id,question_id,session_id,payload,answered_at) VALUES(?,?,?,?,?)",
                  (uid, qid, sid, json.dumps(payload, ensure_ascii=False), now()))
            learn.touch_activity(uid)
        if instant:
            learn.apply_learning(uid, q, ok, payload)
    return question_at(uid, sid, row["position"])


def finish(uid, sid):
    """يقفل الجولة (نفس finalize_session بتاعة البوت — بتسجل محاولة الاختبار والإحصائيات)
    ويرجّع الملخص + مراجعة كاملة (الإجابات بقت مكشوفة دلوقتي بالقفل)."""
    s = _own_session(uid, sid)
    was_open = s["status"] == "open"
    if was_open:
        _q.finalize_session(sid)
    s = db.q1("SELECT * FROM sessions WHERE id=?", (sid,))
    d = _q.summary_data(s)
    out = {"sid": sid, "quiz_id": s["quiz_id"], "total": s["total"],
           "answered": d["answered"], "ok": d["ok"], "wrong": d["wrong"], "skipped": d["skipped"],
           "pct": int(round(100.0 * d["ok"] / s["total"])) if s["total"] else 0,
           "duration": int((s["closed_at"] or now()) - (s["created_at"] or now()))}
    if s["quiz_id"]:
        z = quizzes.get(s["quiz_id"])
        att = db.q1("SELECT * FROM quiz_attempts WHERE session_id=?", (sid,))
        out["quiz_title"] = z["title"] if z else None
        if att:
            r, n, p = quizzes.rank_of(s["quiz_id"], uid)
            out["rank"] = {"rank": r, "of": n, "pct": p, "attempt_no": att["attempt_no"]}
    out["items"] = review_items(uid, sid)
    return out


def review_items(uid, sid):
    """مراجعة جولة مقفولة: كل سؤال مع إجابتك والصح والشرح (مسموح بعد القفل بس)."""
    s = _own_session(uid, sid)
    if s["status"] == "open":
        _err(403, "المراجعة متاحة بعد ما الجولة تقفل.")
    out = []
    rows = db.qa("""SELECT si.position, si.perm, a.payload, q.* FROM session_items si
                   JOIN questions q ON q.id=si.question_id
                   LEFT JOIN answers a ON a.session_id=si.session_id AND a.question_id=q.id
                   WHERE si.session_id=? ORDER BY si.position""", (sid,))
    for r in rows:
        if not _can_see(uid, r["id"], r["owner_id"]):
            continue
        perm = json.loads(r["perm"]) if r["perm"] else None
        payload = json.loads(r["payload"]) if r["payload"] is not None else None
        item = {"pos": r["position"], "qid": r["id"], "type": r["type"], "prompt": r["prompt"],
                "has_image": _q._has_image(r["id"]),
                "starred": db.q1("SELECT 1 FROM stars WHERE user_id=? AND question_id=?", (uid, r["id"])) is not None}
        if payload is not None:
            ok = _q.is_correct(r, payload)
            item["ok"] = ok
            item["your"] = _q.payload_text(r, payload, perm)
            item["correct"] = _q.correct_text(r, perm)
            if r["explanation"]:
                item["explanation"] = r["explanation"]
        else:
            item["ok"] = None
            item["correct"] = _q.correct_text(r, perm)
            if r["explanation"]:
                item["explanation"] = r["explanation"]
        out.append(item)
    return out


def last_closed(uid):
    """آخر جولة مقفولة (زر «راجع آخر جولة»)."""
    r = db.q1("""SELECT id FROM sessions WHERE user_id=? AND status='closed' AND finalized=1
                 AND EXISTS (SELECT 1 FROM answers a WHERE a.session_id=sessions.id)
                 ORDER BY closed_at DESC LIMIT 1""", (uid,))
    return r["id"] if r else None


# ------------------------------------------------------------ نجمة وتقرير
def star_toggle(uid, qid):
    if not isinstance(qid, str) or not _visible(uid, qid):
        _err(404, "السؤال ده مش متاح.")
    with db.tx():
        if db.q1("SELECT 1 FROM stars WHERE user_id=? AND question_id=?", (uid, qid)):
            db.ex("DELETE FROM stars WHERE user_id=? AND question_id=?", (uid, qid))
            return {"starred": False}
        db.ex("INSERT OR IGNORE INTO stars(user_id,question_id,created_at) VALUES(?,?,?)", (uid, qid, now()))
        return {"starred": True}


def report(uid, qid, note):
    if not isinstance(qid, str) or not _visible(uid, qid):
        _err(404, "السؤال ده مش متاح.")
    note = (note or "").strip()
    if not note or len(note) > 500:
        _err(400, "اكتب ملاحظة من 1 لـ 500 حرف.")
    if db.q1("SELECT 1 FROM reports WHERE user_id=? AND question_id=? AND status='open'", (uid, qid)):
        _err(400, "إنت مبلّغ عن السؤال ده قبل كده والتقرير لسه مفتوح.")
    db.ex("INSERT INTO reports(user_id,question_id,note,created_at,status) VALUES(?,?,?,?,'open')",
          (uid, qid, note, now()))
    return {"ok": True}


def image_row(uid, qid):
    """صورة سؤال — بس لسؤال متاح للطالب (owner_id) وموجود فعلاً."""
    if not _visible(uid, qid):
        _err(404, "مفيش صورة.")
    img = db.q1("SELECT * FROM question_images WHERE question_id=?", (qid,))
    return img or None
