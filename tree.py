# -*- coding: utf-8 -*-
"""التصنيف المرن: شجرة عقد (موديول > مادة > قسم > محاضرة ...) بأي عمق من 1 لـ 8.
كل سؤال بيشاور على عقدة واحدة (node_id) وفيه نسخة JSON من المسار (questions.path).
الأعمدة القديمة module/section/lecture بتتملي تلقائياً للتوافق مع التصدير القديم."""
import json
import re
import secrets

import config
import db
from util import now, norm_search

_SEP = re.compile(r"\s*(?:>|›|»|\||\\)\s*")


def parse_path(v):
    """نص أو قايمة → قايمة أسماء نضيفة. ممكن يرجع قايمة فاضية."""
    if isinstance(v, (list, tuple)):
        parts = [str(x).strip() for x in v]
    else:
        parts = _SEP.split(str(v or "").strip())
    return [re.sub(r"\s+", " ", p) for p in parts if p and p.strip()]


def path_ok(path):
    """يرجع رسالة خطأ أو None."""
    if not path:
        return "المسار (path) فاضي"
    if len(path) > config.MAX_DEPTH:
        return "المسار فيه %d مستويات والحد الأقصى %d" % (len(path), config.MAX_DEPTH)
    for i, p in enumerate(path, 1):
        if len(p) > 80:
            return "الاسم «%s…» في المستوى %d طوله %d حرف والحد الأقصى 80 حرف للاسم الواحد" % (p[:20], i, len(p))
        if p.startswith("@"):
            return "الاسم «%s» في المستوى %d مينفعش يبدأ بـ @ (محجوز للبنك الخاص)" % (p[:20], i)
    return None


def legacy_cols(path):
    """module / section / lecture من المسار (للتوافق)."""
    if not path:
        return "-", "-", "-"
    if len(path) == 1:
        return path[0], "-", "-"
    if len(path) == 2:
        return path[0], "-", path[1]
    return path[0], " › ".join(path[1:-1]), path[-1]


def path_text(path_json_or_list):
    p = path_json_or_list
    if isinstance(p, str):
        try:
            p = json.loads(p)
        except ValueError:
            p = []
    return " › ".join(p)


def _new_code(c=None):
    c = c or db.conn()
    for _ in range(20):
        code = secrets.token_urlsafe(5).replace("-", "x").replace("_", "y")[:7]
        if not c.execute("SELECT 1 FROM nodes WHERE code=?", (code,)).fetchone():
            return code
    return secrets.token_hex(6)


def ensure_path(path, owner=0, root=None, c=None):
    """ينشئ أي عقد ناقصة ويرجع id آخر عقدة. (لازم يتنادى داخل معاملة لو بيكتب).
    owner != 0: المسار بيتحط تحت عقدة جذر مخفية (@رقم) عشان البنك الخاص ما يظهرش لحد تاني.
    البحث بيتم بـ (الأب، الاسم، المالك) فعقدة عامة ما تتخلطش مع عقدة خاصة."""
    c = c or db.conn()
    parent, pp = 0, "/"
    if owner:
        path = [root or "@%d" % owner] + list(path)
    for name in path:
        r = c.execute("SELECT id, ppath FROM nodes WHERE parent_id=? AND name=? AND owner_id=?",
                      (parent, name, owner)).fetchone()
        if r is None:
            if c.execute("SELECT 1 FROM nodes WHERE parent_id=? AND name=?", (parent, name)).fetchone():
                raise ValueError("الاسم «%s» محجوز لعقدة تانية في نفس المكان" % name)
            code = _new_code(c)
            nid = c.execute("INSERT INTO nodes(parent_id,name,ppath,code,created_at,owner_id) VALUES(?,?,?,?,?,?)",
                            (parent, name, "", code, now(), owner)).lastrowid
            pp = "%s%d/" % (pp, nid)
            c.execute("UPDATE nodes SET ppath=? WHERE id=?", (pp, nid))
            parent = nid
        else:
            parent, pp = r["id"], r["ppath"]
    return parent


def get(nid):
    return db.q1("SELECT * FROM nodes WHERE id=?", (nid,))


def owner_root(owner):
    """جذر البنك الخاص للطالب (أو None لو لسه ما رفعش حاجة)."""
    r = db.q1("SELECT id FROM nodes WHERE parent_id=0 AND name=? AND owner_id=?", ("@%d" % owner, owner))
    return r[0] if r else None


def display_names(nid):
    """الأسماء للعرض: بنشيل الجذر المخفي بتاع البنك الخاص."""
    n = get(nid)
    p = names(nid)
    return p[1:] if n and n["owner_id"] and p else p


def by_code(code):
    return db.q1("SELECT * FROM nodes WHERE code=?", (code,))


def names(nid):
    """قايمة أسماء من الجذر للعقدة."""
    out = []
    seen = 0
    while nid and seen < 20:
        n = get(nid)
        if not n:
            break
        out.append(n["name"])
        nid = n["parent_id"]
        seen += 1
    return list(reversed(out))


def children(parent_id, active_only=True):
    """أبناء عقدة مع عدد الأسئلة (الفعّالة) في شجرتهم وعدد الأسئلة المباشرة."""
    cond = "q.active=1" if active_only else "1=1"
    own_cond = "c.owner_id=0 AND" if not parent_id else ""
    return db.qa("""SELECT c.id, c.name, c.code, c.ppath,
        (SELECT COUNT(*) FROM questions q JOIN nodes n ON n.id=q.node_id
          WHERE %s AND n.ppath LIKE c.ppath || '%%') AS cnt,
        (SELECT COUNT(*) FROM questions q WHERE %s AND q.node_id=c.id) AS own,
        (SELECT MIN(q.lecture_kind) FROM questions q WHERE q.node_id=c.id) AS kind
        FROM nodes c WHERE %s c.parent_id=? ORDER BY c.id""" % (cond, cond, own_cond), (parent_id,))


def subtree_qids(nid, active_only=True):
    """أسئلة العقدة وكل أحفادها. nid=0 = كل البنك."""
    cond = " AND q.active=1" if active_only else ""
    if not nid:
        return [r[0] for r in db.qa("SELECT q.id FROM questions q WHERE q.owner_id=0%s ORDER BY q.rowid" % cond)]
    n = get(nid)
    if not n:
        return []
    return [r[0] for r in db.qa("""SELECT q.id FROM questions q JOIN nodes n ON n.id=q.node_id
                                   WHERE n.ppath LIKE ?%s ORDER BY q.rowid""" % cond, (n["ppath"] + "%",))]


def count_subtree(nid, active_only=True):
    return len(subtree_qids(nid, active_only))


def refresh_questions(nid):
    """بعد إعادة تسمية/نقل: يعيد حساب path والأعمدة القديمة لكل أسئلة الشجرة."""
    n = get(nid)
    if not n:
        return 0
    rows = db.qa("""SELECT q.id, q.node_id FROM questions q JOIN nodes n ON n.id=q.node_id
                    WHERE n.ppath LIKE ?""", (n["ppath"] + "%",))
    cache = {}
    for r in rows:
        if r["node_id"] not in cache:
            cache[r["node_id"]] = names(r["node_id"])
        p = cache[r["node_id"]]
        m, s, l = legacy_cols(p)
        db.ex("UPDATE questions SET path=?, module=?, section=?, lecture=?, updated_at=? WHERE id=?",
              (json.dumps(p, ensure_ascii=False), m, s, l, now(), r["id"]))
    return len(rows)


def _depth(ppath):
    return len([x for x in ppath.split("/") if x])


def rename(nid, new, dry=False):
    new = re.sub(r"\s+", " ", (new or "").strip())
    n = get(nid)
    if not n:
        return "العقدة مش موجودة"
    if n["owner_id"] and not n["parent_id"]:
        return "ده جذر بنك خاص (مخفي) ومينفعش يتغير اسمه"
    if not new:
        return "الاسم فاضي"
    if len(new) > 80:
        return "الاسم الجديد طوله %d حرف والحد الأقصى 80 حرف" % len(new)
    if _SEP.search(new):
        return "الاسم مينفعش يحتوي على الرموز  >  ›  »  |  \\  (دي فواصل المستويات)"
    if new.startswith("@"):
        return "الاسم مينفعش يبدأ بـ @ (محجوز للبنك الخاص)"
    if db.q1("SELECT 1 FROM nodes WHERE parent_id=? AND name=? AND id<>?", (n["parent_id"], new, nid)):
        return "فيه عقدة تانية اسمها «%s» في نفس المكان" % new
    if dry:
        return None
    with db.tx():
        db.ex("UPDATE nodes SET name=? WHERE id=?", (new, nid))
        refresh_questions(nid)
    return None


def move(nid, new_parent, dry=False):
    """ينقل عقدة (بكل ما تحتها) تحت أب جديد. يرجع رسالة خطأ أو None."""
    n = get(nid)
    if not n:
        return "العقدة مش موجودة"
    if n["owner_id"] and not n["parent_id"]:
        return "ده جذر بنك خاص ومينفعش يتنقل"
    if new_parent == n["parent_id"]:
        return "هي أصلاً في المكان ده"
    if new_parent == nid:
        return "مينفعش تنقل عقدة جوه نفسها"
    if new_parent:
        t = get(new_parent)
        if not t:
            return "المكان الجديد مش موجود"
        if t["ppath"].startswith(n["ppath"]):
            return "مينفعش تنقل عقدة تحت واحدة من أبنائها"
        if t["owner_id"] != n["owner_id"]:
            return ("مينفعش تنقل عقدة من البنك العام لجوه بنك خاص (أو العكس)، عشان أسئلة الطلبة ما تتخلطش بالعامة")
        newpp = t["ppath"]
        depth_parent = _depth(t["ppath"])
    else:
        if n["owner_id"]:
            return "عقدة البنك الخاص مينفعش تتنقل للجذر العام"
        newpp, depth_parent = "/", 0
    sub_depth = max([_depth(r[0]) for r in db.qa("SELECT ppath FROM nodes WHERE ppath LIKE ?", (n["ppath"] + "%",))])
    base = _depth(n["ppath"])
    extra = 1 if n["owner_id"] else 0           # الجذر المخفي مش بيتحسب
    new_depth = depth_parent + (sub_depth - base + 1) - extra
    if new_depth > config.MAX_DEPTH:
        return "النقل هيخلي الشجرة %d مستويات والحد الأقصى %d" % (new_depth, config.MAX_DEPTH)
    if db.q1("SELECT 1 FROM nodes WHERE parent_id=? AND name=?", (new_parent, n["name"])):
        return "المكان الجديد فيه عقدة اسمها «%s» بالفعل. غيّر اسم واحدة منهم الأول" % n["name"]
    if dry:
        return None
    old_prefix = n["ppath"]
    new_prefix = "%s%d/" % (newpp, nid)
    with db.tx():
        db.ex("UPDATE nodes SET parent_id=? WHERE id=?", (new_parent, nid))
        for r in db.qa("SELECT id, ppath FROM nodes WHERE ppath LIKE ?", (old_prefix + "%",)):
            db.ex("UPDATE nodes SET ppath=? WHERE id=?", (new_prefix + r["ppath"][len(old_prefix):], r["id"]))
        refresh_questions(nid)
    return None


SKIP_WHY = {"private": "في بنك طالب خاص", "quiz": "أسئلة اختبار فقط", "missing": "مش موجودة", "same": "أصلاً في المكان ده"}


def move_questions(qids, nid, dry=False):
    """ينقل أسئلة البنك العام لعقدة عامة. يرجع (عدد اللي اتنقل، {سبب: عدد اللي اتجاهل}).
    بيرفع ValueError لو المكان مش موجود أو جوه بنك خاص."""
    tgt = get(nid)
    if not tgt:
        raise ValueError("المكان مش موجود")
    if tgt["owner_id"] != 0:
        raise ValueError("المكان ده جوه بنك خاص. اختار مكان في البنك العام")
    p = names(nid)
    m, s_, l = legacy_cols(p)
    pj = json.dumps(p, ensure_ascii=False)
    uniq = list(dict.fromkeys(qids))
    info = {}
    for i in range(0, len(uniq), 400):
        chunk = uniq[i:i + 400]
        for r in db.qa("SELECT id, owner_id, node_id FROM questions WHERE id IN (%s)" % ",".join("?" * len(chunk)), chunk):
            info[r["id"]] = r
    skipped = {"private": 0, "quiz": 0, "missing": 0, "same": 0}
    movable = []
    for q in uniq:
        r = info.get(q)
        if r is None:
            skipped["missing"] += 1
        elif r["owner_id"] > 0:
            skipped["private"] += 1
        elif r["owner_id"] < 0:
            skipped["quiz"] += 1
        elif r["node_id"] == nid:
            skipped["same"] += 1
        else:
            movable.append(q)
    if not dry:
        with db.tx():
            for i in range(0, len(movable), 400):
                chunk = movable[i:i + 400]
                db.ex("UPDATE questions SET node_id=?, path=?, module=?, section=?, lecture=?, updated_at=? "
                      "WHERE owner_id=0 AND id IN (%s)" % ",".join("?" * len(chunk)), [nid, pj, m, s_, l, now()] + chunk)
    return len(movable), {k: v for k, v in skipped.items() if v}


def move_report(moved, skipped, dest=""):
    lines = ["اتنقل <b>%d</b> سؤال%s." % (moved, (" إلى «%s»" % dest) if dest else "")]
    if skipped:
        lines.append("اتجاهلت <b>%d</b> سؤال:" % sum(skipped.values()))
        for k, v in skipped.items():
            lines.append("• %d %s" % (v, SKIP_WHY.get(k, k)))
    return "\n".join(lines)


def adopt(qids, nid):
    """ينقل أسئلة من بنك خاص/اختبارات للبنك العام (owner_id=0) تحت عقدة عامة.
    بتتعمل غير فعّالة. المكرر (نفس dup_key في العام) بيتخطّى. يرجع (adopted, {سبب: عدد})."""
    tgt = get(nid)
    if not tgt or tgt["owner_id"] != 0 or not nid:
        raise ValueError("لازم تختار مكان محدد في البنك العام")
    p = names(nid)
    m, s_, l = legacy_cols(p)
    pj = json.dumps(p, ensure_ascii=False)
    skipped = {"public": 0, "dup": 0, "missing": 0}
    seen = {r[0] for r in db.qa("SELECT dup_key FROM questions WHERE owner_id=? AND dup_key<>''", (0,))}
    ok = []
    import importer
    with db.tx():
        for qid in dict.fromkeys(qids):
            q = db.q1("SELECT * FROM questions WHERE id=?", (qid,))
            if q is None:
                skipped["missing"] += 1
                continue
            if q["owner_id"] == 0:
                skipped["public"] += 1
                continue
            k = importer.dup_key_row(q)
            if k in seen:
                skipped["dup"] += 1
                continue
            seen.add(k)
            db.ex("UPDATE questions SET owner_id=0, node_id=?, path=?, module=?, section=?, lecture=?, dup_key=?, "
                  "active=0, updated_at=? WHERE id=?", (nid, pj, m, s_, l, k, now(), qid))
            ok.append(qid)
    return len(ok), {k: v for k, v in skipped.items() if v}


ADOPT_WHY = {"public": "أصلاً في البنك العام", "dup": "مكررة (موجودة في العام)", "missing": "مش موجودة"}


def adopt_report(n, skipped, dest=""):
    lines = ["اتنقل <b>%d</b> سؤال للبنك العام%s (غير فعّالين لحد ما تراجعهم)." % (n, (" تحت «%s»" % dest) if dest else "")]
    if skipped:
        lines.append("اتجاهلت <b>%d</b>:" % sum(skipped.values()))
        for k, v in skipped.items():
            lines.append("• %d %s" % (v, ADOPT_WHY.get(k, k)))
    return "\n".join(lines)


# ------------------------------------------------------------ العقد الفاضية (يدوي بس)
def empty_nodes(min_age_days=None):
    """العقد اللي تتمسح بأمان: مفيهاش أسئلة، وكل أبنائها كده، وأقدم من min_age_days يوم.
    يرجع (قايمة dict, عدد الفاضي المحمي لأنه جديد)."""
    days = config.PRUNE_MIN_AGE_DAYS if min_age_days is None else min_age_days
    cutoff = now() - days * 86400
    rows = db.qa("SELECT id, parent_id, name, ppath, created_at, owner_id FROM nodes")
    has_q = {r[0] for r in db.qa("SELECT DISTINCT node_id FROM questions")}
    kids = {}
    for r in rows:
        kids.setdefault(r["parent_id"], []).append(r["id"])
    by_id = {r["id"]: r for r in rows}
    memo = {}

    def removable(i):
        # يتمسح بس لو مفيهوش أسئلة، وأقدم من الحد، وكل أبنائه هيتمسحوا كمان (عشان ما نسيبش ابن يتيم)
        if i in memo:
            return memo[i]
        memo[i] = False                      # حماية من أي دورة
        r = by_id[i]
        ok = (i not in has_q and (r["created_at"] or 0) <= cutoff and all(removable(k) for k in kids.get(i, [])))
        memo[i] = ok
        return ok

    def struct_empty(i, seen=()):
        return i not in has_q and all(struct_empty(k) for k in kids.get(i, []))

    out, protected = [], 0
    for r in rows:
        if not struct_empty(r["id"]):
            continue
        if not removable(r["id"]):
            if (r["created_at"] or 0) > cutoff:
                protected += 1
            continue
        out.append({"id": r["id"], "name": r["name"], "depth": _depth(r["ppath"]),
                    "path": " › ".join(names(r["id"])[1:] if r["owner_id"] else names(r["id"]))})
    return out, protected


def prune_empty(min_age_days=None):
    """مسح يدوي صريح للعقد الفاضية القديمة بس. يرجع عدد اللي اتمسح.
    ماتتنادش تلقائياً من أي مكان (الفرع الجديد لازم يفضل موجود)."""
    lst, _p = empty_nodes(min_age_days)
    lst.sort(key=lambda x: -x["depth"])
    with db.tx():
        for x in lst:
            db.ex("DELETE FROM nodes WHERE id=?", (x["id"],))
    return len(lst)


def prune_hidden():
    """بينضّف العقد الفاضية بتاعة البنوك الخاصة وأسئلة الاختبارات بس (جذور مخفية @..).
    العقد العامة ماتتلمسش أبداً هنا. يرجع العدد."""
    total = 0
    while True:
        rows = db.qa("""SELECT id FROM nodes n WHERE n.owner_id<>0
                        AND NOT EXISTS (SELECT 1 FROM questions q WHERE q.node_id=n.id)
                        AND NOT EXISTS (SELECT 1 FROM nodes c WHERE c.parent_id=n.id)""")
        if not rows:
            return total
        for r in rows:
            db.ex("DELETE FROM nodes WHERE id=?", (r[0],))
        total += len(rows)


def delete_questions(ids):
    """حذف جماعي بالكامل (أسئلة + كل المرتبط بيها + ملفات الصور). مابيمسحش عقد."""
    import os
    import shutil
    files = []
    with db.tx():
        for i in range(0, len(ids), 400):
            ch = ids[i:i + 400]
            ph = ",".join("?" * len(ch))
            files += [r[0] for r in db.qa("SELECT path FROM question_images WHERE question_id IN (%s)" % ph, ch)]
            for tbl in ("answers", "stars", "reports", "srs", "qstats", "pending_choices", "question_images", "quiz_results"):
                db.ex("DELETE FROM %s WHERE question_id IN (%s)" % (tbl, ph), ch)
            db.ex("DELETE FROM session_items WHERE question_id IN (%s)" % ph, ch)
            db.ex("DELETE FROM questions WHERE id IN (%s)" % ph, ch)
        prune_hidden()
    for rel in files:
        try:
            os.unlink(str(config.BASE / rel))
        except OSError:
            pass
        shutil.rmtree(str((config.BASE / rel).parent), ignore_errors=True)


# ------------------------------------------------------------ صيانة وتحقق (بعد/قبل أي استعادة)
def _cols(c, table):
    return {r[1] for r in c.execute("PRAGMA table_info(%s)" % table).fetchall()}


def repair(c=None, links=True):
    """يصلّح داتا الشجرة: code فاضي، ppath، أب مفقود/دورة، أسئلة node_id بتاعها مش موجود.
    آمن للتكرار. يرجع dict بالأرقام. (c: اتصال sqlite، الافتراضي اتصال القاعدة الحالية)."""
    c = c or db.conn()
    rep = {"codes": 0, "ppath": 0, "reattached": 0, "relinked": 0}
    if "nodes" not in {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
        return rep
    ncols = _cols(c, "nodes")
    if not {"code", "ppath", "owner_id"} <= ncols:
        return rep
    started = not c.in_transaction
    if started:
        c.execute("BEGIN IMMEDIATE")
    try:
        # (أ) code فاضي
        for r in c.execute("SELECT id FROM nodes WHERE code IS NULL OR code=''").fetchall():
            c.execute("UPDATE nodes SET code=? WHERE id=?", (_new_code(c), r[0]))
            rep["codes"] += 1
        # (ب) أب مفقود أو دورة، وإعادة حساب ppath من الجذر
        rows = {r["id"]: dict(r) for r in c.execute("SELECT id, parent_id, name, ppath, owner_id FROM nodes").fetchall()}
        for i, r in rows.items():
            seen, cur, bad = set(), i, False
            while cur:
                if cur in seen or cur not in rows:
                    bad = True
                    break
                seen.add(cur)
                cur = rows[cur]["parent_id"]
            if bad:
                name = r["name"]
                k = 1
                while any(o["parent_id"] == 0 and o["name"] == name for o in rows.values() if o["id"] != i):
                    k += 1
                    name = "%s (مستعاد %d)" % (r["name"], k)
                c.execute("UPDATE nodes SET parent_id=0, name=? WHERE id=?", (name, i))
                r["parent_id"], r["name"] = 0, name
                rep["reattached"] += 1
        kids = {}
        for r in rows.values():
            kids.setdefault(r["parent_id"], []).append(r["id"])
        stack = [(k, "/") for k in kids.get(0, [])]
        while stack:
            i, base = stack.pop()
            want = "%s%d/" % (base, i)
            if rows[i]["ppath"] != want:
                c.execute("UPDATE nodes SET ppath=? WHERE id=?", (want, i))
                rep["ppath"] += 1
            for k in kids.get(i, []):
                stack.append((k, want))
        # (ج) أسئلة من غير عقدة سليمة
        qcols = _cols(c, "questions")
        if links and {"node_id", "owner_id", "path"} <= qcols:
            ids = {r[0] for r in c.execute("SELECT id FROM nodes").fetchall()}
            nowner = {r[0]: r[1] for r in c.execute("SELECT id, owner_id FROM nodes").fetchall()}
            for q in c.execute("SELECT id, node_id, owner_id, path, batch_id FROM questions WHERE node_id<>0").fetchall():
                if q["node_id"] in ids and nowner[q["node_id"]] == q["owner_id"]:
                    continue
                try:
                    p = json.loads(q["path"] or "[]")
                except ValueError:
                    p = []
                if not isinstance(p, list):
                    p = []
                if q["owner_id"] > 0:
                    p, root = p or ["بنكي"], "@%d" % q["owner_id"]
                elif q["owner_id"] < 0:
                    p, root = p or ["أسئلة اختبار"], "@q%s" % (q["batch_id"] or 0)
                else:
                    p, root = p or ["عام"], None
                nid = ensure_path(p, q["owner_id"], root, c)
                m, s_, l = legacy_cols(p)
                c.execute("UPDATE questions SET node_id=?, path=?, module=?, section=?, lecture=? WHERE id=?",
                          (nid, json.dumps(p, ensure_ascii=False), m, s_, l, q["id"]))
                rep["relinked"] += 1
        if started:
            c.execute("COMMIT")
    except BaseException:
        if started:
            try:
                c.execute("ROLLBACK")
            except Exception:
                pass
        raise
    return rep


def verify(c=None):
    """فحص سلامة الشجرة. يرجع قايمة مشاكل بالعربي (فاضية = سليمة)."""
    c = c or db.conn()
    probs = []
    tbls = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "nodes" not in tbls or "questions" not in tbls:
        return probs
    ncols, qcols = _cols(c, "nodes"), _cols(c, "questions")
    if not {"code", "ppath", "owner_id"} <= ncols or not {"node_id", "owner_id"} <= qcols:
        return ["القاعدة قديمة ومحتاجة ترقية قبل الفحص"]
    n = c.execute("SELECT COUNT(*) FROM nodes WHERE code IS NULL OR code=''").fetchone()[0]
    if n:
        probs.append("%d عقدة من غير code (الروابط العميقة هتبوظ)" % n)
    n = c.execute("""SELECT COUNT(*) FROM questions q WHERE q.node_id=0 OR
                     NOT EXISTS (SELECT 1 FROM nodes n WHERE n.id=q.node_id)""").fetchone()[0]
    if n:
        probs.append("%d سؤال مرتبط بعقدة مش موجودة" % n)
    rows = {r["id"]: r for r in c.execute("SELECT id, parent_id, ppath, owner_id FROM nodes").fetchall()}
    bad_pp = deep = orphan = 0
    for i, r in rows.items():
        chain, cur, seen = [], i, set()
        while cur:
            if cur in seen or cur not in rows:
                orphan += 1
                chain = None
                break
            seen.add(cur)
            chain.append(cur)
            cur = rows[cur]["parent_id"]
        if chain is None:
            continue
        want = "/" + "/".join(str(x) for x in reversed(chain)) + "/"
        if r["ppath"] != want:
            bad_pp += 1
        if len(chain) - (1 if r["owner_id"] else 0) > config.MAX_DEPTH:
            deep += 1
    if orphan:
        probs.append("%d عقدة أبوها مفقود أو في دورة" % orphan)
    if bad_pp:
        probs.append("%d عقدة مسارها الداخلي (ppath) غلط" % bad_pp)
    if deep:
        probs.append("%d عقدة أعمق من %d مستويات" % (deep, config.MAX_DEPTH))
    return probs


def backfill():
    """تحويل أي أسئلة قديمة (module/section/lecture) أو من غير dup_key لنظام الشجرة."""
    rows = db.qa("SELECT * FROM questions WHERE node_id=0 OR dup_key='' ORDER BY rowid")
    if not rows:
        return 0
    import importer
    with db.tx():
        for q in rows:
            try:
                p = json.loads(q["path"])
            except ValueError:
                p = []
            if not p:
                p = [x for x in (q["module"], q["section"], q["lecture"]) if x and x != "-"] or ["عام"]
            nid = ensure_path(p)
            m, s, l = legacy_cols(p)
            db.ex("UPDATE questions SET node_id=?, path=?, module=?, section=?, lecture=?, dup_key=? WHERE id=?",
                  (nid, json.dumps(p, ensure_ascii=False), m, s, l,
                   importer.dup_key_row(q), q["id"]))
    return len(rows)


# ------------------------------------------------------------ 2.4.2: إنشاء فرع، ودمج فرعين بنفس الاسم
def create_under(parent_id, path):
    """ينشئ مسار (اسم واحد أو أكتر) تحت عقدة عامة (أو الجذر لو parent_id=0). يرجع (id آخر عقدة، عدد الجديد).
    ValueError برسالة عربي لو مش مسموح. بيتنادى داخل معاملة. الموجود قبل كده بيتعدّي من غير تكرار."""
    path = parse_path(path)
    err = path_ok(path)
    if err:
        raise ValueError(err)
    parent, pp, owner = 0, "/", 0
    if parent_id:
        n = get(parent_id)
        if not n:
            raise ValueError("الفرع اللي عايز تضيف تحته مبقاش موجود")
        if n["owner_id"]:
            raise ValueError("مينفعش تضيف فرع جوه بنك خاص بطالب")
        parent, pp = n["id"], n["ppath"]
    if _depth(pp) + len(path) > config.MAX_DEPTH:
        raise ValueError("ده هيخلي الشجرة %d مستويات والحد الأقصى %d" % (_depth(pp) + len(path), config.MAX_DEPTH))
    made = 0
    c = db.conn()
    for name in path:
        r = c.execute("SELECT id, ppath FROM nodes WHERE parent_id=? AND name=? AND owner_id=0", (parent, name)).fetchone()
        if r is None:
            if c.execute("SELECT 1 FROM nodes WHERE parent_id=? AND name=?", (parent, name)).fetchone():
                raise ValueError("الاسم «%s» محجوز في نفس المكان" % name)
            nid = c.execute("INSERT INTO nodes(parent_id,name,ppath,code,created_at,owner_id) VALUES(?,?,?,?,?,0)",
                            (parent, name, "", _new_code(c), now())).lastrowid
            pp = "%s%d/" % (pp, nid)
            c.execute("UPDATE nodes SET ppath=? WHERE id=?", (pp, nid))
            parent = nid
            made += 1
        else:
            parent, pp = r["id"], r["ppath"]
    return parent, made


def clash_target(nid, new_parent):
    """لو فيه عقدة بنفس اسم nid تحت new_parent (غير nid نفسها) يرجع id بتاعتها، وإلا None."""
    n = get(nid)
    if not n:
        return None
    r = db.q1("SELECT id FROM nodes WHERE parent_id=? AND name=? AND id<>?", (new_parent, n["name"], nid))
    return r[0] if r else None


def _kids_map():
    m = {}
    for r in db.qa("SELECT id, parent_id, name FROM nodes"):
        m.setdefault(r["parent_id"], {})[r["id"]] = r["name"]
    return m


def merge_plan(src, dst):
    """معاينة الدمج من غير تغيير: dict فيه الأسئلة المنقولة، العقد المدموجة/المنقولة، وأقصى عمق، أو error."""
    a, b = get(src), get(dst)
    if not a or not b:
        return {"error": "العقدة مش موجودة"}
    if src == dst:
        return {"error": "مينفعش تدمج عقدة في نفسها"}
    if b["ppath"].startswith(a["ppath"]):
        return {"error": "مينفعش تدمج عقدة جوه واحدة من أبنائها"}
    if a["owner_id"] != b["owner_id"]:
        return {"error": "مينفعش تدمج بنك عام مع بنك خاص"}
    km = _kids_map()
    qn = {r[0]: r[1] for r in db.qa("SELECT node_id, COUNT(*) FROM questions GROUP BY node_id")}
    st = {"questions": 0, "merged": 0, "moved": 0, "depth": 0}

    def walk(x, y, depth):
        st["questions"] += qn.get(x, 0)
        st["merged"] += 1
        st["depth"] = max(st["depth"], depth)
        ykids = {nm: i for i, nm in km.get(y, {}).items()}
        for cid, nm in km.get(x, {}).items():
            if nm in ykids:
                walk(cid, ykids[nm], depth + 1)
            else:
                st["moved"] += 1
                sub_depth(cid, depth + 1)

    def sub_depth(x, depth):
        st["questions"] += qn.get(x, 0)
        st["depth"] = max(st["depth"], depth)
        for cid in km.get(x, {}):
            sub_depth(cid, depth + 1)
    walk(src, dst, _depth(b["ppath"]))
    st["depth"] = max(st["depth"], _depth(b["ppath"]))
    if st["depth"] > config.MAX_DEPTH:
        st["error"] = "الدمج هيخلي الشجرة %d مستويات والحد الأقصى %d" % (st["depth"], config.MAX_DEPTH)
    return st


def _fix_ppaths(nid):
    n = get(nid)
    for r in db.qa("SELECT id FROM nodes WHERE parent_id=?", (nid,)):
        db.ex("UPDATE nodes SET ppath=? WHERE id=?", ("%s%d/" % (n["ppath"], r["id"]), r["id"]))
        _fix_ppaths(r["id"])


def merge(src, dst):
    """يدمج src جوه dst (نفس الاسم): الأسئلة والأبناء بتروح لـ dst، والأبناء المتطابقين بيتدمجوا، وsrc بيتشال.
    يرجع dict الإحصائيات. ValueError لو مش مسموح. لازم يتنادى جوه معاملة (undo.op)."""
    plan = merge_plan(src, dst)
    if plan.get("error"):
        raise ValueError(plan["error"])

    def go(x, y):
        db.ex("UPDATE questions SET node_id=? WHERE node_id=?", (y, x))
        ykids = {r["name"]: r["id"] for r in db.qa("SELECT id, name FROM nodes WHERE parent_id=?", (y,))}
        for r in db.qa("SELECT id, name FROM nodes WHERE parent_id=?", (x,)):
            if r["name"] in ykids:
                go(r["id"], ykids[r["name"]])
            else:
                db.ex("UPDATE nodes SET parent_id=? WHERE id=?", (y, r["id"]))
        db.ex("DELETE FROM nodes WHERE id=?", (x,))
    go(src, dst)
    _fix_ppaths(dst)
    refresh_questions(dst)
    return plan


# ------------------------------------------------------------ 2.4.3: مسح العقد الفاضية
def empty_roots(min_age_days=0):
    """أعلى الفروع الفاضية (اللي مفيهاش ولا سؤال، فعّال أو غير فعّال، هي ولا أحفادها) في البنك العام بس.
    بيرجع (قايمة dict بـ id,path,nodes,age_protected، عدد العقد الفاضية الكلي).
    min_age_days=0 = حتى الجديدة. القائمة مرتبة بالمسار."""
    lst, _p = empty_nodes(min_age_days)
    ids = {x["id"] for x in lst}
    pub = {r["id"]: r for r in db.qa("SELECT id, parent_id, owner_id, created_at FROM nodes")}
    tops = []
    for x in lst:
        r = pub[x["id"]]
        if r["owner_id"]:
            continue
        if r["parent_id"] in ids:
            continue
        tops.append(x)
    out = []
    for t in tops:
        n = get(t["id"])
        k = db.q1("SELECT COUNT(*) FROM nodes WHERE ppath LIKE ?", (n["ppath"] + "%",))[0]
        out.append({"id": t["id"], "path": t["path"], "nodes": k})
    out.sort(key=lambda x: x["path"])
    return out, len([x for x in lst if not pub[x["id"]]["owner_id"]])


def delete_empty_subtree(nid):
    """يمسح فرع عام فاضي بالكامل (هو وأبناؤه). ValueError لو فيه أي سؤال أو لو بنك خاص. بيرجع عدد العقد."""
    n = get(nid)
    if not n:
        raise ValueError("الفرع مبقاش موجود")
    if n["owner_id"]:
        raise ValueError("ده جزء من بنك خاص بطالب")
    qn = db.q1("""SELECT COUNT(*) FROM questions q JOIN nodes x ON x.id=q.node_id WHERE x.ppath LIKE ?""", (n["ppath"] + "%",))[0]
    if qn:
        raise ValueError("الفرع ده فيه %d سؤال (فعّال أو غير فعّال)، فمش فاضي ومينفعش يتمسح" % qn)
    rows = db.qa("SELECT id, ppath FROM nodes WHERE ppath LIKE ?", (n["ppath"] + "%",))
    for r in sorted(rows, key=lambda r: -len(r["ppath"])):
        db.ex("DELETE FROM nodes WHERE id=?", (r["id"],))
    return len(rows)
