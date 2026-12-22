# -*- coding: utf-8 -*-
"""2.8.0: أسئلة الملف الشخصي (زي «إنت في فرقة كام؟») — منطق من غير تليجرام.

- كل سؤال: اختيارات (بـ id ثابت) أو رقم أو نص، وإجباري أو اختياري.
- البوابة: الطالب ما يسجلش إجابة سؤال طبي قبل ما يرد على الإجباري (لو `profile_gate` مفتوح).
- `profile_scope`: الطلاب القدامى يتسألوا إمتى: next (الجولة الجاية) / now (فوراً) / new (الجدد بس).
- «اسأل الكل تاني» (reask_at): أي إجابة أقدم منه تعتبر ناقصة."""
import json
import logging

import db
import settings
from util import now

log = logging.getLogger("profile")
KINDS = {"choice": "اختيارات", "number": "رقم", "text": "نص قصير"}
MAX_TEXT = 100
MAX_OPTIONS = 20


# ---------------------------------------------------------------- الأسئلة
def get(qid):
    return db.q1("SELECT * FROM profile_questions WHERE id=?", (qid,))


def questions(active_only=True):
    return db.qa("SELECT * FROM profile_questions %s ORDER BY pos, id" % ("WHERE active=1" if active_only else ""))


def options(q, active_only=True):
    return [o for o in json.loads(q["options"]) if o.get("active", True) or not active_only]


def _clean_options(labels):
    out = []
    for x in labels:
        x = " ".join(str(x).split())[:40]
        if x and x not in out:
            out.append(x)
    return out[:MAX_OPTIONS]


def add(label, kind, opts=(), lo=None, hi=None, required=1):
    """يرجع id السؤال، أو ValueError برسالة للأدمن."""
    label = " ".join(label.split())[:200]
    if not label:
        raise ValueError("اكتب نص السؤال.")
    if kind not in KINDS:
        raise ValueError("نوع غير معروف.")
    items = []
    if kind == "choice":
        items = [{"id": i + 1, "ar": x, "active": True} for i, x in enumerate(_clean_options(opts))]
        if len(items) < 2:
            raise ValueError("محتاج اختيارين على الأقل، كل واحد في سطر.")
    if kind == "number" and (lo is None or hi is None or lo >= hi):
        raise ValueError("اكتب الحدين كده: 1-6")
    return db.ex("""INSERT INTO profile_questions(label_ar,kind,options,lo,hi,required,active,pos,created_at)
                    VALUES(?,?,?,?,?,?,1,0,?)""",
                 (label, kind, json.dumps(items, ensure_ascii=False), lo, hi, 1 if required else 0, now())).lastrowid


def set_options(qid, labels):
    """قايمة اختيارات جديدة: الاسم الموجود بيحتفظ بـ id بتاعه، والمشطوب بيتقفل (مايتمسحش)."""
    q = get(qid)
    labels = _clean_options(labels)
    if len(labels) < 2:
        raise ValueError("محتاج اختيارين على الأقل، كل واحد في سطر.")
    old = json.loads(q["options"])
    by_name = {o["ar"]: o for o in old}
    nxt = max([o["id"] for o in old] or [0])
    new = []
    for x in labels:
        o = by_name.get(x)
        if not o:
            nxt += 1
            o = {"id": nxt, "ar": x}
        new.append(dict(o, active=True))
    new += [dict(o, active=False) for o in old if o["ar"] not in labels]
    db.ex("UPDATE profile_questions SET options=? WHERE id=?", (json.dumps(new, ensure_ascii=False), qid))


def rename(qid, label):
    label = " ".join(label.split())[:200]
    if not label:
        raise ValueError("اكتب نص السؤال.")
    db.ex("UPDATE profile_questions SET label_ar=? WHERE id=?", (label, qid))


def toggle(qid, field):
    assert field in ("required", "active")
    db.ex("UPDATE profile_questions SET %s=1-%s WHERE id=?" % (field, field), (qid,))


def reask(qid):
    db.ex("UPDATE profile_questions SET reask_at=? WHERE id=?", (now(), qid))


# ---------------------------------------------------------------- الإجابات
def answer_row(uid, qid):
    return db.q1("SELECT * FROM profile_answers WHERE user_id=? AND question_id=?", (uid, qid))


def parse_answer(q, raw):
    """(value, error). للاختيارات raw = id الاختيار."""
    raw = str(raw).strip()
    if q["kind"] == "choice":
        if any(str(o["id"]) == raw for o in options(q)):
            return raw, None
        return None, "اختار من الأزرار."
    if q["kind"] == "number":
        try:
            n = int(raw)          # int() بيقبل الأرقام العربي كمان
        except ValueError:
            return None, "اكتب رقم من %d لـ %d." % (q["lo"], q["hi"])
        if not q["lo"] <= n <= q["hi"]:
            return None, "اكتب رقم من %d لـ %d." % (q["lo"], q["hi"])
        return str(n), None
    if not raw or len(raw) > MAX_TEXT:
        return None, "اكتب من 1 لـ %d حرف." % MAX_TEXT
    return raw, None


def display(q, value):
    if value is None:
        return "—"
    if q["kind"] == "choice":
        for o in options(q, active_only=False):
            if str(o["id"]) == str(value):
                return o["ar"]
    return str(value)


def save(uid, qid, value):
    db.ex("INSERT OR REPLACE INTO profile_answers(user_id,question_id,value,skipped,updated_at) VALUES(?,?,?,0,?)",
          (uid, qid, value, now()))


def skip(uid, qid):
    """للاختياري بس."""
    q = get(qid)
    if q and not q["required"] and not answer_row(uid, qid):
        db.ex("INSERT INTO profile_answers(user_id,question_id,value,skipped,updated_at) VALUES(?,?,NULL,1,?)",
              (uid, qid, now()))


def _needs(uid, q):
    a = answer_row(uid, q["id"])
    if a is None or a["updated_at"] < (q["reask_at"] or 0):
        return True
    if not q["required"]:
        return False              # اتسأل قبل كده (جاوب أو تخطّى)
    if a["skipped"]:
        return True
    return parse_answer(q, a["value"])[1] is not None and q["kind"] == "choice"


def pending(uid, include_optional=True):
    return [q for q in questions() if (q["required"] or include_optional) and _needs(uid, q)]


# ---------------------------------------------------------------- البوابة
def gate(uid, session=None, include_optional=False):
    """أول سؤال لازم يتسأل قبل ما الطالب يكمّل، أو None. أي خطأ هنا ما يوقفش الحل."""
    try:
        if settings.get("profile_gate") != 1 or db.is_admin(uid):
            return None
        scope = settings.get("profile_scope")
        for q in pending(uid, include_optional):
            since = max(q["created_at"] or 0, q["reask_at"] or 0)
            if scope == "next" and session is not None and (session["created_at"] or 0) < since:
                continue
            if scope == "new":
                u = db.q1("SELECT first_seen FROM users WHERE user_id=?", (uid,))
                if u and (u["first_seen"] or 0) < (q["created_at"] or 0):
                    continue
            return q
    except Exception:
        log.exception("profile gate failed")
    return None


def audience(qid, opts=None, none=False):
    """أرقام الطلاب للبث: اللي اختاروا opts، أو (none) اللي ما جاوبوش."""
    base = "SELECT u.user_id FROM users u LEFT JOIN profile_answers a ON a.user_id=u.user_id AND a.question_id=? " \
           "WHERE u.blocked=0 AND u.banned=0 "
    if none:
        return [r[0] for r in db.qa(base + "AND (a.user_id IS NULL OR a.skipped=1) "
                                    "AND u.user_id NOT IN (SELECT user_id FROM admins)", (qid,))]
    vals = [str(o) for o in (opts or [])]
    if not vals:
        return []
    return [r[0] for r in db.qa(base + "AND a.skipped=0 AND a.value IN (%s)" % ",".join("?" * len(vals)),
                                [qid] + vals)]
