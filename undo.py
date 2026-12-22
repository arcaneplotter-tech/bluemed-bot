# -*- coding: utf-8 -*-
"""التراجع عن آخر عملية على التصنيف/الأسئلة (لمدة config.UNDO_SECONDS).

الفكرة: قبل أي عملية مؤثرة بناخد لقطة (snapshot) من:
  nodes(id,parent_id,name,ppath,code,owner_id,created_at)  ← كل العقد (صغيرة)
  questions(id,node_id,path,owner_id,module,section,lecture,dup_key,active) ← الأسئلة المتأثرة بس
وبنسجل كمان الأسئلة اللي العملية هتعملها (created) عشان التراجع يمسحها.
العملية واللقطة في معاملة واحدة: لو العملية فشلت ماتتسجلش ومفيش حاجة بتتغير.
التراجع مسموح لآخر عملية (اللي ماتراجعش عنها) بس، عشان الحالة ما تتلخبطش."""
import json
from contextlib import contextmanager

import config
import db
import tree
from util import now

NODE_COLS = ("id", "parent_id", "name", "ppath", "code", "owner_id", "created_at")
Q_COLS = ("id", "node_id", "path", "owner_id", "module", "section", "lecture", "dup_key", "active")


class UndoError(Exception):
    pass


class Op:
    def __init__(self):
        self.created = []       # أسئلة اتعملت جديدة (التراجع يمسحها)
        self.record = True      # False = ماتسجلش (العملية ماغيّرتش حاجة)
        self.info = {}


def _chunks(seq, n=400):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def _snapshot(qids):
    nodes = [dict(zip(NODE_COLS, tuple(r))) for r in db.qa("SELECT %s FROM nodes" % ",".join(NODE_COLS))]
    qs = []
    for ch in _chunks(dict.fromkeys(qids)):
        qs += [dict(zip(Q_COLS, tuple(r))) for r in db.qa(
            "SELECT %s FROM questions WHERE id IN (%s)" % (",".join(Q_COLS), ",".join("?" * len(ch))), ch)]
    return {"nodes": nodes, "questions": qs}


def subtree_question_ids(nid):
    """كل أسئلة عقدة وأحفادها (فعّال وغير فعّال، أي مالك) — للقطة عمليات العقد."""
    n = tree.get(nid)
    if not n:
        return []
    return [r[0] for r in db.qa("""SELECT q.id FROM questions q JOIN nodes n ON n.id=q.node_id
                                    WHERE n.ppath LIKE ?""", (n["ppath"] + "%",))]


@contextmanager
def op(admin_id, label, qids=()):
    """with undo.op(uid, "نقل 20 سؤال", qids) as o:  ...العملية...
    لو حصل exception كل حاجة بترجع زي ما كانت ومفيش تسجيل."""
    with db.tx():
        o = Op()
        snap = _snapshot(qids)
        yield o
        if o.record:
            snap["created"] = list(o.created)
            db.ex("INSERT INTO undo_log(admin_id,label,created_at,snapshot) VALUES(?,?,?,?)",
                  (admin_id, label, now(), json.dumps(snap, ensure_ascii=False)))
            o.info["log_id"] = db.q1("SELECT MAX(id) FROM undo_log")[0]


def latest():
    """آخر عملية ممكن التراجع عنها (أو None)."""
    r = db.q1("SELECT id, label, created_at FROM undo_log WHERE undone=0 ORDER BY id DESC LIMIT 1")
    if r is None or now() - r["created_at"] > config.UNDO_SECONDS:
        return None
    return r


def describe():
    r = latest()
    if r is None:
        return None
    mins = max(0, (config.UNDO_SECONDS - (now() - r["created_at"])) // 60)
    return {"id": r["id"], "label": r["label"], "mins_left": mins}


def undo(log_id):
    """يتراجع عن العملية. يرجع نص نتيجة بالأرقام. UndoError لو مش ممكن."""
    r = latest()
    if r is None or r["id"] != log_id:
        raise UndoError("مفيش عملية تنفع تتراجع (يا إما عدّت %d ساعة، يا إما حصلت عملية بعدها، يا إما اتراجع عنها قبل كده)"
                        % (config.UNDO_SECONDS // 3600))
    row = db.q1("SELECT snapshot FROM undo_log WHERE id=?", (log_id,))
    snap = json.loads(row["snapshot"])
    restored_q = deleted_q = deleted_n = restored_n = 0
    try:
        with db.tx():
            cur = {x["id"]: x for x in db.qa("SELECT id FROM nodes")}
            # 1) العقد اللي كانت موجودة: ارجع الأسماء مؤقتاً عشان ماحصلش تعارض UNIQUE، وبعدين القيم النهائية
            existing = [n for n in snap["nodes"] if n["id"] in cur]
            for n in existing:
                db.ex("UPDATE nodes SET name=? WHERE id=?", ("~undo~%d" % n["id"], n["id"]))
            for n in snap["nodes"]:
                if n["id"] in cur:
                    db.ex("UPDATE nodes SET parent_id=?, name=?, ppath=?, code=?, owner_id=? WHERE id=?",
                          (n["parent_id"], n["name"], n["ppath"], n["code"], n["owner_id"], n["id"]))
                else:
                    db.ex("INSERT INTO nodes(id,parent_id,name,ppath,code,owner_id,created_at) VALUES(?,?,?,?,?,?,?)",
                          (n["id"], n["parent_id"], n["name"], n["ppath"], n["code"], n["owner_id"], n["created_at"]))
                    restored_n += 1
            # 2) الأسئلة المتأثرة ترجع لحالتها
            for q in snap["questions"]:
                cur_q = db.q1("SELECT 1 FROM questions WHERE id=?", (q["id"],))
                if cur_q:
                    db.ex("""UPDATE questions SET node_id=?, path=?, owner_id=?, module=?, section=?, lecture=?,
                             dup_key=?, active=?, updated_at=? WHERE id=?""",
                          (q["node_id"], q["path"], q["owner_id"], q["module"], q["section"], q["lecture"],
                           q["dup_key"], q["active"], now(), q["id"]))
                    restored_q += 1
            # 3) الأسئلة اللي العملية أنشأتها (استيراد/نسخ) تتمسح
            created = [i for i in snap.get("created", []) if db.q1("SELECT 1 FROM questions WHERE id=?", (i,))]
            if created:
                busy = sum(db.q1("SELECT COUNT(*) FROM answers WHERE question_id IN (%s)" % ",".join("?" * len(ch)), ch)[0]
                           for ch in _chunks(created))
                if busy:
                    raise UndoError("مينفعش التراجع: طلبة جاوبوا على %d من الأسئلة اللي اتضافت" % busy)
                tree.delete_questions(created)
                deleted_q = len(created)
            # 4) عقد اتعملت بعد اللقطة وبقت فاضية → تتشال (الأعمق الأول)
            old_ids = {n["id"] for n in snap["nodes"]}
            fresh = [r for r in db.qa("SELECT id, ppath FROM nodes") if r["id"] not in old_ids]
            fresh.sort(key=lambda r: -len(r["ppath"]))
            for r in fresh:
                if not db.q1("SELECT 1 FROM questions WHERE node_id=?", (r["id"],)) and \
                        not db.q1("SELECT 1 FROM nodes WHERE parent_id=?", (r["id"],)):
                    db.ex("DELETE FROM nodes WHERE id=?", (r["id"],))
                    deleted_n += 1
            probs = tree.verify()
            if probs:
                raise UndoError("التراجع هيسيب الشجرة مش سليمة (%s) فاتلغى ومفيش حاجة اتغيرت" % "؛ ".join(probs))
            db.ex("UPDATE undo_log SET undone=1 WHERE id=?", (log_id,))
    except UndoError:
        raise
    except Exception as e:
        raise UndoError("مقدرتش أتراجع (%s). ومفيش حاجة اتغيرت." % str(e)[:120])
    out = ["رجّعت %d سؤال لحالته" % restored_q]
    if restored_n:
        out.append("ورجّعت %d عقدة" % restored_n)
    if deleted_q:
        out.append("ومسحت %d سؤال اتضاف" % deleted_q)
    if deleted_n:
        out.append("وشلت %d عقدة جديدة فاضية" % deleted_n)
    return "، ".join(out) + "."
