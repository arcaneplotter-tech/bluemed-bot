# -*- coding: utf-8 -*-
"""استيراد الأسئلة (xlsx / csv / json): تحليل → معاينة → اعتماد في معاملة واحدة."""
import csv
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import zipfile
from xml.etree import ElementTree as ET

import config
import db
import tree
from util import esc, now, norm_search, parse_bool, short, FOLD_MARK

try:
    import openpyxl
except ImportError:  # البوت يشتغل بدون xlsx
    openpyxl = None

TYPES = ("single", "multi", "written", "matching")
KINDS = ("theory", "practical", "case")
COLS = ["type", "prompt", "choice_1", "choice_2", "choice_3", "choice_4", "choice_5", "choice_6",
        "accepted", "explanation", "tags", "path", "lecture_kind", "shuffle", "needs_image", "active", "image"]
# أعمدة قديمة لسه مقبولة في الملفات: module / section / lecture (بتتحول لمسار)
LEGACY_PATH_COLS = ("module", "section", "lecture")
CORE = ["type", "prompt", "accepted", "choice_1", "choice_2"]
OPTIONAL_WARN = {"active": "كل الأسئلة هتتحفظ غير فعّالة (active=no)",
                 "needs_image": "هيتعامل مع كل الأسئلة إنها مش محتاجة صورة",
                 "lecture_kind": "المحاضرات هتتحفظ theory",
                 "shuffle": "مفيش سؤال هيقبل خلط الاختيارات",
                 "explanation": "مفيش شرح", "tags": "مفيش وسوم"}
IMG_EXT = {"jpg": "jpg", "jpeg": "jpg", "png": "png", "webp": "webp"}


def xlsx_available():
    return openpyxl is not None


def _s(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _split(s):
    return [x.strip() for x in s.replace("،", ",").split(",") if x.strip()]


_LETTERS = {}
for _i, _c in enumerate("ABCDEF"):
    _LETTERS[_c] = _i
for _i, _c in enumerate("ابجده"):
    _LETTERS[_c] = _i
_LETTERS["أ"] = 0


def _acc_index(x):
    """رقم الخيار (1 = أول خيار) أو حرفه (A–F / أ ب ج د ه) -> index يبدأ من 0."""
    sx = str(x).strip()
    if len(sx) == 1 and (sx.upper() in _LETTERS or sx in _LETTERS):
        return _LETTERS.get(sx.upper(), _LETTERS.get(sx))
    return int(float(sx)) - 1


def validate_row(raw, default_path=None):
    """raw: dict بمفاتيح lower. يرجع (norm أو None, [أخطاء بالعربي])."""
    errs = []
    g = lambda k: _s(raw.get(k))
    t = g("type").lower()
    if t not in TYPES:
        errs.append("النوع (type) لازم يكون واحد من: single, multi, written, matching")
        t = None
    prompt = g("prompt")
    if not prompt:
        errs.append("نص السؤال (prompt) فاضي")
    elif len(prompt) > 2000:
        errs.append("نص السؤال (prompt) طوله %d حرف والحد الأقصى 2000 حرف" % len(prompt))
    expl = g("explanation")
    if len(expl) > 1500:
        errs.append("الشرح (explanation) طوله %d حرف والحد الأقصى 1500 حرف" % len(expl))
    raw_path = raw.get("path")
    if isinstance(raw_path, (list, tuple)) or _s(raw_path):
        path = tree.parse_path(raw_path)
    else:
        path = tree.parse_path([g(k) for k in LEGACY_PATH_COLS])
    if isinstance(raw_path, str) and any(x[:1] in ("[", "{") or '","' in x or "','" in x for x in path):
        errs.append("المسار (path) لازم نص بيفصل بين المستويات بـ > مش JSON. مثال: Surgery > Trauma > Lecture 1")
        path = []
    if not path and default_path:
        path = list(default_path)
    perr = tree.path_ok(path)
    if perr:
        errs.append(perr)
    kind = g("lecture_kind").lower() or "theory"
    if kind not in KINDS:
        errs.append("lecture_kind لازم theory أو practical أو case")
        kind = "theory"
    flags = {}
    for k in ("needs_image", "active", "shuffle"):
        try:
            v = raw.get(k) if not isinstance(raw.get(k), (int, float)) else int(raw.get(k))
            b = parse_bool(v)
            # الفاضي = الافتراضي: active وshuffle = yes؛ needs_image = no (زي القالب الرسمي)
            default = 0 if k == "needs_image" else 1
            flags[k] = default if b is None else (1 if b else 0)
        except ValueError:
            errs.append("القيمة في %s لازم yes أو no" % k)
            flags[k] = 0
    tags = []
    for x in _split(g("tags")):
        if x not in tags:
            tags.append(x)
    if len(tags) > 10 or any(len(x) > 40 for x in tags):
        errs.append("الوسوم: فيه %d وسم (الحد 10) وأطول وسم %d حرف (الحد 40)" % (len(tags), max([len(x) for x in tags] or [0])))

    # الخيارات
    ch = [g("choice_%d" % i) for i in range(1, 7)]
    if isinstance(raw.get("choices"), list):
        ch = []
        for c in raw["choices"][:6]:
            ch.append("%s => %s" % (c.get("left", ""), c.get("right", "")) if isinstance(c, dict) else _s(c))
        ch += [""] * (6 - len(ch))
    last = max([i for i, c in enumerate(ch) if c] or [-1])
    gap = [i + 1 for i in range(last) if not ch[i]]
    if gap:
        errs.append("الخيار رقم %d فاضي بين خيارات مليانة" % gap[0])
    choices = ch[: last + 1]
    acc_raw = raw.get("accepted")
    internal = isinstance(acc_raw, (list, tuple))
    accepted = []
    out_choices = []

    if t in ("single", "multi"):
        n = len(choices)
        if n < 2:
            errs.append("لازم خيارين على الأقل")
        for i, c in enumerate(choices, 1):
            if len(c) > 250:
                errs.append("الخيار رقم %d طوله %d حرف والحد الأقصى 250 حرف لكل خيار" % (i, len(c)))
        out_choices = choices
        try:
            if internal:
                idx = [int(x) for x in acc_raw]
                if any(isinstance(x, bool) for x in acc_raw):
                    raise ValueError
            else:
                a = g("accepted")
                if t == "single":
                    idx = [_acc_index(a)]
                else:
                    idx = [_acc_index(x) for x in _split(a)]
        except (ValueError, TypeError):
            idx = None
            errs.append("المفتاح (accepted) لازم أرقام الخيارات (1 = أول خيار)")
        if idx is not None:
            if t == "single" and len(idx) != 1:
                errs.append("single لازم إجابة صحيحة واحدة")
            elif t == "multi" and not idx:
                errs.append("multi لازم إجابة واحدة على الأقل")
            elif len(set(idx)) != len(idx):
                errs.append("المفتاح فيه تكرار")
            elif n and any(i < 0 or i >= n for i in idx):
                errs.append("رقم في المفتاح برا عدد الخيارات")
            else:
                accepted = sorted(idx)
    elif t == "written":
        if choices:
            errs.append("written ما فيهوش خيارات. سيب choice_* فاضية")
        try:
            vals = [str(x).strip() for x in acc_raw] if internal else [x.strip() for x in g("accepted").split("|")]
        except Exception:
            vals = []
        vals = [x for x in vals if x]
        if not vals:
            errs.append("written لازم إجابة واحدة على الأقل في accepted (المرادفات بـ |)")
        for i, x in enumerate(vals, 1):
            if len(x) > 300:
                errs.append("الإجابة المقبولة رقم %d طولها %d حرف والحد الأقصى 300 حرف لكل إجابة على حدة "
                            "(المرادفات بتتفصل بـ | وكل واحدة بتتحسب لوحدها)" % (i, len(x)))
        accepted = vals
    elif t == "matching":
        pairs = []
        for i, c in enumerate(choices):
            if "=>" not in c:
                errs.append("الخيار %d لازم بالشكل: يسار => يمين" % (i + 1))
                continue
            l, r = [x.strip() for x in c.split("=>", 1)]
            if not l or not r:
                errs.append("الخيار %d: الطرفين لازم يتملوا" % (i + 1))
            elif len(l) > 120 or len(r) > 120:
                errs.append("الخيار %d: طول الطرف %d حرف والحد الأقصى 120 حرف لكل طرف" % (i + 1, max(len(l), len(r))))
            pairs.append({"left": l, "right": r})
        if len(pairs) < 2:
            errs.append("matching لازم زوجين على الأقل")
        if len({p["left"] for p in pairs}) != len(pairs) or len({p["right"] for p in pairs}) != len(pairs):
            errs.append("فيه تكرار في أطراف الأزواج")
        if (internal and acc_raw) or (not internal and g("accepted")):
            errs.append("matching: سيب accepted فاضي (المفتاح من ترتيب الأزواج)")
        out_choices = pairs
        accepted = []
    if errs:
        return None, errs
    norm = {"type": t, "prompt": prompt, "explanation": expl, "choices": out_choices,
            "accepted": accepted, "tags": tags, "needs_image": flags["needs_image"],
            "active": flags["active"], "lecture_kind": kind, "path": path,
            "shuffle_ok": flags["shuffle"] if t in ("single", "multi") else 0,
            "accepted_form": "internal" if internal else "file"}
    norm["dup_key"] = dup_key(norm)
    norm["file_path"] = list(path)         # المسار الأصلي من الملف (لو اتحط تحت فرع بعدين)
    return norm, []


def _search_text(n):
    parts = [n["prompt"], n["explanation"], " ".join(n["tags"]), " ".join(n["path"])]
    for c in n["choices"]:
        parts.append(c["left"] + " " + c["right"] if isinstance(c, dict) else c)
    return norm_search(" ".join(parts))


def dup_key(n):
    """بصمة السؤال: نوعه + نص السؤال + الخيارات (بعد التطبيع). نفس البصمة = مكرر."""
    ch = []
    for c in n["choices"]:
        ch.append(norm_search(c["left"] + "=>" + c["right"]) if isinstance(c, dict) else norm_search(c))
    base = "%s|%s|%s" % (n["type"], norm_search(n["prompt"]), "|".join(sorted(ch)))
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:20]


def dup_key_row(q):
    ch = json.loads(q["choices"])
    return dup_key({"type": q["type"], "prompt": q["prompt"], "choices": ch})


def _node_for(norm):
    return tree.ensure_path(norm["path"])


def insert_question(norm, batch_id=None, owner=0, root=None):
    """يكتب سؤال جديد (داخل معاملة قائمة أو لوحده). يرجع id."""
    qid = "q_" + secrets.token_hex(6)
    t = now()
    nid = tree.ensure_path(norm["path"], owner, root)
    m, sct, lec = tree.legacy_cols(norm["path"])
    db.ex("""INSERT INTO questions(id,type,prompt,explanation,choices,accepted,tags,needs_image,active,
             module,section,lecture,lecture_kind,search_text,batch_id,created_at,updated_at,
             path,node_id,shuffle_ok,dup_key,owner_id)
             VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
          (qid, norm["type"], norm["prompt"], norm["explanation"],
           json.dumps(norm["choices"], ensure_ascii=False), json.dumps(norm["accepted"], ensure_ascii=False),
           json.dumps(norm["tags"], ensure_ascii=False), norm["needs_image"],
           0 if norm["needs_image"] else norm["active"], m, sct, lec,
           norm["lecture_kind"], _search_text(norm), batch_id, t, t,
           json.dumps(norm["path"], ensure_ascii=False), nid, norm.get("shuffle_ok", 0), dup_key(norm), owner))
    return qid


def update_question(qid, norm):
    row = db.q1("SELECT owner_id, node_id FROM questions WHERE id=?", (qid,))
    nid = row["node_id"] if row and row["owner_id"] else _node_for(norm)
    m, sct, lec = tree.legacy_cols(norm["path"])
    db.ex("""UPDATE questions SET type=?,prompt=?,explanation=?,choices=?,accepted=?,tags=?,module=?,
             section=?,lecture=?,lecture_kind=?,search_text=?,updated_at=?,path=?,node_id=?,shuffle_ok=?,
             dup_key=? WHERE id=?""",
          (norm["type"], norm["prompt"], norm["explanation"],
           json.dumps(norm["choices"], ensure_ascii=False), json.dumps(norm["accepted"], ensure_ascii=False),
           json.dumps(norm["tags"], ensure_ascii=False), m, sct, lec,
           norm["lecture_kind"], _search_text(norm), now(), json.dumps(norm["path"], ensure_ascii=False), nid,
           norm.get("shuffle_ok", 0), dup_key(norm), qid))


def to_raw(q):
    """صف سؤال من القاعدة → dict بصيغة الملف (للتعديل)."""
    ch = json.loads(q["choices"])
    acc = json.loads(q["accepted"])
    raw = {"type": q["type"], "prompt": q["prompt"], "explanation": q["explanation"],
           "tags": ", ".join(json.loads(q["tags"])), "path": " > ".join(json.loads(q["path"])),
           "lecture_kind": q["lecture_kind"], "shuffle": "yes" if q["shuffle_ok"] else "no",
           "needs_image": "yes" if q["needs_image"] else "no", "active": "yes" if q["active"] else "no"}
    for i in range(6):
        raw["choice_%d" % (i + 1)] = ""
    for i, c in enumerate(ch):
        raw["choice_%d" % (i + 1)] = "%s => %s" % (c["left"], c["right"]) if isinstance(c, dict) else c
    if q["type"] == "single":
        raw["accepted"] = str(acc[0] + 1) if acc else ""
    elif q["type"] == "multi":
        raw["accepted"] = ",".join(str(i + 1) for i in acc)
    elif q["type"] == "written":
        raw["accepted"] = "|".join(acc)
    else:
        raw["accepted"] = ""
    return raw


# ---------------- قراءة الملفات ----------------
class ParseError(Exception):
    pass


def _decode(data):
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1256", "replace")


def magic(data):
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


# ---- صور داخل ملف xlsx (من غير Pillow): نقرأ رسومات الشيت مباشرة من الـ zip ----
_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
       "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
       "xdr": "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing",
       "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
       "rel": "http://schemas.openxmlformats.org/package/2006/relationships"}
_RID = "{%s}id" % _NS["r"]
_EMBED = "{%s}embed" % _NS["r"]


def _resolve(base_dir, target):
    if target.startswith("/"):
        return target.lstrip("/")
    parts = [x for x in base_dir.split("/") if x]
    for seg in target.split("/"):
        if seg == "..":
            if parts:
                parts.pop()
        elif seg and seg != ".":
            parts.append(seg)
    return "/".join(parts)


def _rels(z, part):
    d, _, f = part.rpartition("/")
    rp = "%s/_rels/%s.rels" % (d, f) if d else "_rels/%s.rels" % f
    if rp not in z.namelist():
        return {}
    out = {}
    for r in ET.fromstring(z.read(rp)).findall("rel:Relationship", _NS):
        out[r.get("Id")] = (r.get("Type", ""), _resolve(d, r.get("Target", "")))
    return out


def extract_xlsx_images(data, sheet_name):
    """يرجع {رقم الصف: ('ok', ext, bytes) أو ('err', رسالة)} للصور الطايرة (Insert > Picture) في الشيت."""
    out = {}
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        names = set(z.namelist())
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        wrels = _rels(z, "xl/workbook.xml")
        sheet_part = None
        for sh in wb.findall("m:sheets/m:sheet", _NS):
            if sh.get("name") == sheet_name:
                sheet_part = wrels.get(sh.get(_RID), (None, None))[1]
        if not sheet_part or sheet_part not in names:
            return out
        drawings = [t for ty, t in _rels(z, sheet_part).values() if ty.endswith("/drawing")]
        for dpart in drawings:
            if dpart not in names:
                continue
            drels = _rels(z, dpart)
            found = []
            for anchor in ET.fromstring(z.read(dpart)):
                frm = anchor.find("xdr:from", _NS)
                blip = anchor.find(".//a:blip", _NS)
                if frm is None or blip is None or anchor.find(".//xdr:pic", _NS) is None:
                    continue
                try:
                    row, col = int(frm.find("xdr:row", _NS).text) + 1, int(frm.find("xdr:col", _NS).text)
                except (AttributeError, ValueError):
                    continue
                media = drels.get(blip.get(_EMBED), (None, None))[1]
                if media and media in names:
                    found.append((row, col, media))
            for row, col, media in sorted(found):
                if row in out:
                    continue          # أول صورة في الصف بس
                info = z.getinfo(media)
                if info.file_size > config.MAX_PHOTO_BYTES:
                    out[row] = ("err", "الصورة أكبر من 10 ميجا")
                    continue
                blob = z.read(media)
                ext = magic(blob)
                out[row] = ("ok", ext, blob) if ext else ("err", "صيغة الصورة مش مدعومة (المسموح jpg/png/webp)")
    except (zipfile.BadZipFile, KeyError, ET.ParseError):
        return out
    return out


def parse_file(data, ext):
    """يرجع (headers, rows[(row_no, dict)], too_many, images{row: ...}). ParseError لو الملف نفسه مش مفهوم."""
    ext = ext.lower().lstrip(".")
    rows = []
    too_many = False
    if ext == "json":
        try:
            arr = json.loads(_decode(data))
        except ValueError:
            raise ParseError("ملف JSON مش سليم")
        if not isinstance(arr, list) or not all(isinstance(x, dict) for x in arr):
            raise ParseError("JSON لازم يكون مصفوفة كائنات [ {...}, {...} ]")
        headers = sorted({k.lower() for x in arr for k in x})
        for i, x in enumerate(arr):
            if len(rows) >= config.MAX_BATCH_ROWS:
                too_many = True
                break
            rows.append((i + 1, {str(k).strip().lower(): v for k, v in x.items()}))
        return headers, rows, too_many, {}
    if ext == "csv":
        text = _decode(data)
        first = text.split("\n", 1)[0]
        delim = max([",", ";", "\t"], key=lambda d: first.count(d))
        rd = csv.reader(io.StringIO(text), delimiter=delim)
        table = iter(rd)
        try:
            hdr = next(table)
        except StopIteration:
            raise ParseError("الملف فاضي")
        headers = [h.strip().lower().replace(" ", "_") for h in hdr]
        for i, r in enumerate(table, start=2):
            if not any(c.strip() for c in r):
                continue
            if len(rows) >= config.MAX_BATCH_ROWS:
                too_many = True
                break
            rows.append((i, {headers[j]: r[j] for j in range(min(len(headers), len(r)))}))
        return headers, rows, too_many, {}
    if ext in ("xlsx", "xlsm"):
        if openpyxl is None:
            raise ParseError("مكتبة openpyxl مش متسطبة على السيرفر. استخدم CSV أو JSON، "
                             "أو سطّب openpyxl (pip install openpyxl).")
        try:
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
        except Exception:
            raise ParseError("ملف Excel مش سليم أو تالف")
        chosen = None
        for ws in wb.worksheets:
            for first in ws.iter_rows(min_row=1, max_row=1, values_only=True):
                hs = [_s(c).lower().replace(" ", "_") for c in first]
                if "type" in hs and "prompt" in hs:
                    chosen = (ws, hs)
            if chosen:
                break
        if not chosen:
            raise ParseError("ملقيتش شيت صفه الأول فيه الأعمدة type و prompt")
        ws, headers = chosen
        title = ws.title
        for i, r in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
            vals = [_s(c) for c in r]
            if not any(vals):
                continue
            if len(rows) >= config.MAX_BATCH_ROWS:
                too_many = True
                break
            rows.append((i, {headers[j]: vals[j] for j in range(min(len(headers), len(vals))) if headers[j]}))
        wb.close()
        return headers, rows, too_many, extract_xlsx_images(data, title)
    raise ParseError("الامتداد مش مدعوم")


def _tmp_dir(bid):
    return config.TMP_DIR / ("imp%d" % bid)


def _reject(admin_id, source_name, msg):
    with db.tx():
        bid = db.ex("INSERT INTO import_batches(admin_id,source_name,created_at,status,note) VALUES(?,?,?,?,?)",
                    (admin_id, source_name, now(), "rejected", msg)).lastrowid
    return bid, {"fatal": msg}


def create_preview(admin_id, source_name, data, ext, owner=0, root=None, default_path=None, limit=None):
    """يحلل ويكتب دفعة بحالة preview. يرجع (batch_id, info dict)."""
    try:
        headers, rows, too_many, images = parse_file(data, ext)
    except ParseError as e:
        return _reject(admin_id, source_name, str(e))
    missing = [c for c in CORE if c not in headers]
    if missing:
        return _reject(admin_id, source_name, "الأعمدة الناقصة: " + ", ".join(missing))
    if "path" not in headers and "module" not in headers and not default_path:
        return _reject(admin_id, source_name, "لازم عمود path (المسار، مثلاً: Surgery > Breast > Lecture 1) "
                                              "أو الأعمدة القديمة module/section/lecture")
    if too_many:
        return _reject(admin_id, source_name, "الدفعة فيها أكتر من %d سؤال. اتقسم الملف." % config.MAX_BATCH_ROWS)
    warns = [] if owner else ["عمود %s مش موجود: %s" % (c, OPTIONAL_WARN[c]) for c in OPTIONAL_WARN if c not in headers]
    existing = {r[0]: r[1] for r in db.qa("SELECT dup_key, id FROM questions WHERE dup_key<>'' AND owner_id=?", (owner,))}
    batch_seen = {}
    valid, invalid, dups = [], [], []
    for rn, raw in rows:
        norm, errs = validate_row(raw, default_path)
        if norm is not None and owner:
            norm["active"] = 1            # أسئلة الطالب/الاختبار بتتفعّل على طول
            norm["needs_image"] = 0
        img = images.get(rn)
        if norm is not None and img and img[0] == "err":
            errs = ["صورة الصف: " + img[1]]
            norm = None
        if errs:
            invalid.append((rn, "؛ ".join(errs)))
            continue
        k = norm["dup_key"]
        if k in existing:
            dups.append((rn, "مكرر لسؤال موجود (%s)" % existing[k]))
        elif k in batch_seen:
            dups.append((rn, "مكرر لصف %d في نفس الملف" % batch_seen[k]))
        else:
            batch_seen[k] = rn
            norm["has_image"] = 1 if img else 0
            valid.append((rn, norm, img))
    if limit is not None and len(valid) > limit:
        return _reject(admin_id, source_name, "الملف فيه %d سؤال صالح وانت متبقيلك مكان لـ %d بس." % (len(valid), max(limit, 0)))
    with db.tx() as c:
        bid = c.execute("""INSERT INTO import_batches(admin_id,source_name,created_at,status,total,valid_count,
                           invalid_count,owner_id,root) VALUES(?,?,?,?,?,?,?,?,?)""",
                        (admin_id, source_name, now(), "preview", len(rows), len(valid), len(invalid), owner,
                         (root or "@q") if owner == -1 else None)).lastrowid
        c.execute("UPDATE import_batches SET note=? WHERE id=?",
                  (json.dumps({"warns": warns, "images": sum(1 for _r, _n, i in valid if i and i[0] == "ok"),
                               "orphan": sum(1 for rn, v in images.items() if rn not in {r for r, _n, _i in valid} and v[0] == "ok")},
                              ensure_ascii=False), bid))
    n_img = 0
    out_rows = []
    for rn, norm, img in valid:
        if img and img[0] == "ok":
            d = _tmp_dir(bid)
            d.mkdir(parents=True, exist_ok=True)
            fp = d / ("r%d.%s" % (rn, img[1]))
            fp.write_bytes(img[2])
            norm["image_tmp"] = fp.name
            norm["needs_image"] = 0
            n_img += 1
        out_rows.append((bid, rn, 1, None, json.dumps(norm, ensure_ascii=False)))
    with db.tx() as c:
        c.executemany("INSERT INTO import_rows(batch_id,row_no,valid,error,data) VALUES(?,?,?,?,?)", out_rows)
        c.executemany("INSERT INTO import_rows(batch_id,row_no,valid,error,data) VALUES(?,?,?,?,?)",
                      [(bid, rn, 0, e, None) for rn, e in invalid] + [(bid, rn, 2, e, None) for rn, e in dups])
    extra_imgs = sum(1 for rn, v in images.items() if rn not in {r for r, _n, _i in valid} and v[0] == "ok")
    return bid, {"valid": [(rn, n) for rn, n, _i in valid], "invalid": invalid, "dups": dups, "warns": warns,
                 "total": len(rows), "images": n_img, "orphan_images": extra_imgs}


def _owner_label(owner):
    return {0: "البنك العام (الطلبة هيشوفوها لو اتفعّلت)", -1: "أسئلة اختبار فقط (مش هتظهر في التصفح)"}.get(
        owner, "بنك طالب خاص ⚠️ الأسئلة دي <b>مش هتظهر</b> لباقي الطلبة")


def _would_create(paths, owner, root):
    """عدد العقد اللي هتتعمل لو اتعتمدت المسارات دي (قراءة بس، من غير كتابة)."""
    seen = set()
    for pth in paths:
        full = ([root or "@%d" % owner] + list(pth)) if owner else list(pth)
        parent, exists = 0, True
        for i, name in enumerate(full):
            if exists:
                r = db.q1("SELECT id FROM nodes WHERE parent_id=? AND name=? AND owner_id=?", (parent, name, owner))
                if r:
                    parent = r["id"]
                    continue
                exists = False
            seen.add(tuple(full[:i + 1]))
    return len(seen)


def plan_text(bid, owner=0, root=None):
    """ملخص «هيحصل إيه لو اعتمدت»: أول 5 مسارات ناتجة، عدد العقد الجديدة، عدد المكرر، وفين هتروح."""
    rows = db.qa("SELECT data FROM import_rows WHERE batch_id=? AND valid=1 ORDER BY row_no", (bid,))
    ndup = db.q1("SELECT COUNT(*) FROM import_rows WHERE batch_id=? AND valid=2", (bid,))[0]
    paths = []
    for r in rows:
        p = tuple(json.loads(r["data"])["path"])
        if p not in paths:
            paths.append(p)
    new_nodes = _would_create(paths, owner, root) if paths else 0
    lines = ["\n📌 <b>هيحصل إيه لو اعتمدت:</b>",
             "• الوجهة: %s" % _owner_label(owner),
             "• أسئلة هتتكتب: %d   |   ♻️ مكرر هيتخطّى: %d" % (len(rows), ndup),
             "• عقد (فروع) جديدة هتتعمل: %d   |   أماكن مختلفة: %d" % (new_nodes, len(paths))]
    if paths:
        lines.append("• أول %d مسارات ناتجة:" % min(5, len(paths)))
        for p in paths[:5]:
            lines.append("   ◦ " + esc(" › ".join(p)))
    return "\n".join(lines)


def reroot_batch(bid, prefix):
    """يحط المسار اللي في الملف تحت فرع موجود (prefix = قايمة أسماء) أو يرجّعه زي الملف (prefix=[]).
    يرجع (ok, رسالة). مابيغيّرش حاجة لو أي صف هيعدّي أقصى عمق."""
    r = db.q1("SELECT status FROM import_batches WHERE id=?", (bid,))
    if not r or r["status"] != "preview":
        return False, "الدفعة اتعالجت قبل كده"
    rows = db.qa("SELECT row_no, data FROM import_rows WHERE batch_id=? AND valid=1", (bid,))
    out, worst = [], (0, 0)
    for row in rows:
        norm = json.loads(row["data"])
        base = norm.get("file_path", norm["path"])
        newp = list(prefix) + list(base)
        if len(newp) > config.MAX_DEPTH and len(newp) > worst[1]:
            worst = (row["row_no"], len(newp))
        out.append((row["row_no"], norm, base, newp))
    if worst[1]:
        return False, ("مينفعش: صف %d هيبقى مساره %d مستويات (الحد الأقصى %d). اختار فرع أعلى أو قلّل مستويات الملف."
                       % (worst[0], worst[1], config.MAX_DEPTH))
    with db.tx():
        for rn, norm, base, newp in out:
            norm["file_path"] = base
            norm["path"] = newp
            db.ex("UPDATE import_rows SET data=? WHERE batch_id=? AND row_no=?",
                  (json.dumps(norm, ensure_ascii=False), bid, rn))
    return True, "اتظبط"


def load_info(bid):
    """يبني معلومات المعاينة من القاعدة (عشان نعيد عرضها بعد تغيير المسار)."""
    b0 = db.q1("SELECT * FROM import_batches WHERE id=?", (bid,))
    valid = [(r["row_no"], json.loads(r["data"])) for r in
             db.qa("SELECT row_no, data FROM import_rows WHERE batch_id=? AND valid=1 ORDER BY row_no", (bid,))]
    invalid = [(r["row_no"], r["error"]) for r in
               db.qa("SELECT row_no, error FROM import_rows WHERE batch_id=? AND valid=0 ORDER BY row_no", (bid,))]
    dups = [(r["row_no"], r["error"]) for r in
            db.qa("SELECT row_no, error FROM import_rows WHERE batch_id=? AND valid=2 ORDER BY row_no", (bid,))]
    extra = {}
    try:
        extra = json.loads(b0["note"] or "{}")
        if not isinstance(extra, dict):
            extra = {}
    except ValueError:
        extra = {}
    return {"valid": valid, "invalid": invalid, "dups": dups, "warns": extra.get("warns", []),
            "total": b0["total"], "images": extra.get("images", 0), "orphan_images": extra.get("orphan", 0)}


def preview_texts(bid, info, ext, student=False):
    """رسالتين: ملخص + أول 20 سؤال صالح."""
    valid, invalid, dups = info["valid"], info["invalid"], info.get("dups", [])
    n_inact = sum(1 for _, n in valid if not n["active"] and not n["needs_image"])
    n_need = sum(1 for _, n in valid if n["needs_image"])
    n_internal = sum(1 for _, n in valid if n["accepted_form"] == "internal")
    paths = {}
    for _, n in valid:
        paths[" › ".join(n["path"])] = paths.get(" › ".join(n["path"]), 0) + 1
    if student:
        lines = ["قريت الملف %s:" % esc(ext), "✅ سليم: %d   ❌ فيه مشكلة: %d   ♻️ مكرر: %d" % (len(valid), len(invalid), len(dups))]
        if dups:
            lines.append("المكرر (نفس السؤال والاختيارات) هيتخطّى.")
        if info.get("images"):
            lines.append("🖼 %d سؤال معاه صورة." % info["images"])
        if invalid:
            lines.append("\nالصفوف اللي فيها مشكلة:")
            for rn, e in invalid[:15]:
                lines.append("• صف %d: %s" % (rn, esc(e)))
            if len(invalid) > 15:
                lines.append("… و %d كمان" % (len(invalid) - 15))
        return "\n".join(lines)[:3900], None
    lines = ["📦 <b>معاينة الدفعة رقم %d</b>" % bid, "الملف: %s" % esc(ext),
             "الإجمالي: %d  |  ✅ صالح: %d  |  ❌ باطل: %d  |  ♻️ مكرر: %d"
             % (info["total"], len(valid), len(invalid), len(dups))]
    if dups:
        lines.append("♻️ <b>%d سؤال مكرر هيتخطّى</b> (بنفس النص والخيارات).")
        lines[-1] = lines[-1] % len(dups)
    if info.get("images"):
        lines.append("🖼 %d سؤال معاه صورة من الملف وهتتحفظ تلقائياً." % info["images"])
    if info.get("orphan_images"):
        lines.append("⚠️ فيه %d صورة في صفوف باطلة أو مكررة اتتجاهلت." % info["orphan_images"])
    if n_inact:
        lines.append("⚠️ <b>%d سؤال active=no</b> مش هيظهروا للطلاب لحد ما تفعّلهم." % n_inact)
    if n_need:
        lines.append("🖼 %d سؤال محتاج صورة: هيتحفظوا غير فعّالين وتبدأ جولة رفع الصور بعد الاعتماد." % n_need)
    if n_internal:
        lines.append("ℹ️ JSON: فهمت المفتاح بالصيغة الداخلية (فهرس من صفر) في %d سؤال، وبصيغة الملف في %d."
                     % (n_internal, len(valid) - n_internal))
    for w in info["warns"]:
        lines.append("⚠️ " + esc(w))
    ow = db.q1("SELECT owner_id FROM import_batches WHERE id=?", (bid,))
    lines.append(plan_text(bid, ow["owner_id"] if ow else 0))
    if paths or invalid:
        lines.append(FOLD_MARK)
    if paths:
        lines.append("\n<b>التصنيف (%d مكان):</b>" % len(paths))
        for pth, c in list(paths.items())[:8]:
            lines.append("• %s (%d)" % (esc(pth), c))
        if len(paths) > 8:
            lines.append("… و %d مكان كمان" % (len(paths) - 8))
    if invalid:
        lines.append("\n<b>الصفوف الباطلة:</b>")
        for rn, e in invalid[:25]:
            lines.append("• صف %d: %s" % (rn, esc(e)))
        if len(invalid) > 25:
            lines.append("… و %d صف باطل كمان" % (len(invalid) - 25))
    head = "\n".join(lines)
    sample = ["<b>أول %d سؤال صالح:</b>" % min(20, len(valid))]
    for rn, n in valid[:20]:
        flag = "🖼" if (n["needs_image"] or n.get("image_tmp")) else ("🟢" if n["active"] else "⚪️")
        sample.append("%s صف %d [%s] %s — %s" % (
            flag, rn, n["type"], esc(short(n["prompt"], 70)), esc(" › ".join(n["path"]))))
    body = "\n".join(sample)
    return head, (body if valid else None)


def attach_image(qid, fp):
    """ينقل صورة من مجلد الاستيراد المؤقت لمكانها الدايم ويسجلها. يرجع المسار النسبي."""
    data = fp.read_bytes()
    ext = magic(data)
    sha = hashlib.sha256(data).hexdigest()
    rel = "media/%s/%s.%s" % (qid, sha, ext)
    dst = config.BASE / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(data)
    db.ex("INSERT OR REPLACE INTO question_images(question_id,path,sha256,file_id,file_unique_id) VALUES(?,?,?,NULL,NULL)",
          (qid, rel, sha))
    db.ex("UPDATE questions SET needs_image=1 WHERE id=?", (qid,))
    return rel


def commit_batch(batch_id):
    """معاملة واحدة. يرجع dict أو None لو الدفعة مش في حالة preview."""
    made, lost = [], []
    try:
        with db.tx() as c:
            r = c.execute("SELECT status, owner_id, root FROM import_batches WHERE id=?", (batch_id,)).fetchone()
            if not r or r["status"] != "preview":
                return None
            owner = r["owner_id"]
            root = ("@q%d" % batch_id) if owner == -1 else None
            rows = c.execute("SELECT data FROM import_rows WHERE batch_id=? AND valid=1 ORDER BY row_no",
                             (batch_id,)).fetchall()
            ids = []
            for row in rows:
                norm = json.loads(row["data"])
                qid = insert_question(norm, batch_id, owner, root)
                ids.append(qid)
                if norm.get("image_tmp"):
                    fp = _tmp_dir(batch_id) / norm["image_tmp"]
                    if fp.exists():
                        made.append(qid)
                        attach_image(qid, fp)
                    else:          # م15: الصورة ضاعت، السؤال يتكتب مقفول ومحتاج صورة
                        lost.append(qid)
                        c.execute("UPDATE questions SET needs_image=1, active=0 WHERE id=?", (qid,))
            c.execute("UPDATE import_batches SET status='committed', committed_at=?, written=? WHERE id=?",
                      (now(), len(ids), batch_id))
            c.execute("UPDATE import_rows SET data=NULL WHERE batch_id=?", (batch_id,))
    except Exception as e:
        for qid in made:
            shutil.rmtree(str(config.MEDIA_DIR / qid), ignore_errors=True)
        db.ex("UPDATE import_batches SET status='failed', note=? WHERE id=?", (str(e)[:300], batch_id))
        raise
    shutil.rmtree(str(_tmp_dir(batch_id)), ignore_errors=True)    # م15: بعد النجاح بس
    need_img = [i for i in ids if db.q1("""SELECT 1 FROM questions q WHERE q.id=? AND q.needs_image=1
                AND NOT EXISTS (SELECT 1 FROM question_images i WHERE i.question_id=q.id)""", (i,))]
    return {"written": len(ids), "need_image": need_img, "with_image": len(made), "lost_images": len(lost), "ids": ids}


def set_status(batch_id, status):
    cur = db.ex("UPDATE import_batches SET status=? WHERE id=? AND status='preview'", (status, batch_id))
    if cur.rowcount:
        db.ex("UPDATE import_rows SET data=NULL WHERE batch_id=?", (batch_id,))
        shutil.rmtree(str(_tmp_dir(batch_id)), ignore_errors=True)
    return cur.rowcount == 1


# ---------------- القوالب ----------------
EXAMPLES = [
    {"type": "single", "prompt": "مثال: أكثر عضو يصاب في الإصابات البطنية الكليلة؟", "choice_1": "الطحال",
     "choice_2": "الكبد", "choice_3": "الكلية", "choice_4": "المعدة", "accepted": "1", "explanation": "",
     "tags": "طوارئ", "path": "Surgery > Trauma > Lecture 1", "lecture_kind": "theory", "shuffle": "yes",
     "needs_image": "no", "active": "no"},
    {"type": "multi", "prompt": "مثال: اختار كل المسببات الصحيحة", "choice_1": "أ", "choice_2": "ب",
     "choice_3": "ج", "choice_4": "د", "accepted": "1,3", "explanation": "", "tags": "",
     "path": "Surgery > Trauma > Lecture 1", "lecture_kind": "theory", "shuffle": "no",
     "needs_image": "no", "active": "no"},
    {"type": "written", "prompt": "مثال: اسم الجراحة المستخدمة لاستئصال المرارة؟", "accepted":
     "Cholecystectomy|استئصال المرارة", "explanation": "", "tags": "", "path": "Surgery > Biliary > Lecture 2",
     "lecture_kind": "practical", "shuffle": "no", "needs_image": "no", "active": "no"},
    {"type": "matching", "prompt": "مثال: وصّل كل عضو بوظيفته", "choice_1": "الكبد => تصنيع الصفراء",
     "choice_2": "الطحال => تنقية الدم", "accepted": "", "explanation": "", "tags": "",
     "path": "Clinical > Lecture 5", "lecture_kind": "case", "shuffle": "no",
     "needs_image": "no", "active": "no"},
]

INSTRUCTIONS = [
    "الصف الأول = أسماء الأعمدة (إنجليزي، متغيرش فيها). الأعمدة (17 بالترتيب): " + ", ".join(COLS),
    "إلزامي (لو ناقص الملف كله بيترفض): type, prompt, accepted, choice_1, choice_2, وpath (أو module/section/lecture القديمة).",
    "اختياري (لو ناقص البوت بيقبل الملف ويديك تحذير بالقيم الافتراضية): explanation, tags, lecture_kind (theory), shuffle (no), needs_image (no), active (no), image.",
    "أي عمود زيادة مش في القايمة بيتجاهل بصمت.",
    "type: single | multi | written | matching",
    "single: خيارين على الأقل، accepted = رقم الخيار الصح (1 = choice_1). multi: خيارين على الأقل، accepted أرقام بفاصلة مثل 1,3.",
    "written: سيب الخيارات فاضية، و accepted = الإجابات المقبولة مفصولة بـ |",
    "  الإجابة بتتقارن بالحرف (المسافات وحالة الحرف الإنجليزي بس مش بتفرق، ومفيش تطبيع عربي). خلّيها قصيرة (كلمة لتلات كلمات). لو محتاج تعريف طويل حوّله single.",
    "matching: كل choice بالشكل  يسار => يمين ، accepted فاضي، زوجين على الأقل، ممنوع تكرار في أي طرف.",
    "الحدود: prompt 2000 | الخيار 250 | الشرح 1500 | إجابة written 300 | طرف matching 120 | الوسوم 10 × 40 حرف | اسم المسار 80 حرف | الملف 5000 صف و20 ميجا | الصورة 10 ميجا.",
    "path = مكان السؤال في الشجرة، المستويات مفصولة بـ >  (من 1 لـ 8 مستويات). ممنوع يبدأ اسم بـ @. ممنوع تحط JSON.",
    "  صح: Surgery > Trauma > Lecture 1   |   غلط: [\"Surgery\",\"Trauma\"] (بيترفض برسالة واضحة).",
    "  (لو ملفاتك القديمة فيها module/section/lecture لسه بتشتغل وبتتحول لمسار.)",
    "shuffle: yes لو السؤال يقبل خلط ترتيب الاختيارات، no لو الاختيارات مترتبة (زي: كل ما سبق / A و B).",
    "needs_image و active: yes أو no. الفاضي = no. (سؤال محتاج صورة بيتحفظ غير فعّال لحد ما ترفع صورته)",
    "صورة السؤال: xlsx بس. Insert > Picture، صورة طايرة فوق صف السؤال، واحدة لكل صف، jpg/png/webp لحد 10 ميجا. «Place in Cell» مش مدعومة.",
    "  لو الصف معاه صورة جوه الملف، البوت بيربطها وقت الاعتماد. (لو الصورة ضاعت وقت الاعتماد السؤال بيتكتب مقفول ومستني صورة.)",
    "lecture_kind: theory | practical | case. tags مفصولة بفاصلة. Team وLecture Question مش أعمدة: حطهم وسوم عادية في tags (مثلاً team:Cardio).",
    "الجدول جوه prompt: حطه بين ``` و ``` وهيتعرض بخط ثابت.",
    "المكرر: النوع + نص السؤال + الخيارات (بعد التطبيع) لنفس المالك. الإجابة الصح مش داخلة. المكرر بيتخطّى ويتحسب في المعاينة. مفيش علامة «استورد المكرر».",
    "الأمثلة غير فعّالة (active=no). امسحها أو غيّرها قبل الرفع.",
]


def template_csv():
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=COLS)
    w.writeheader()
    for r in EXAMPLES:
        w.writerow(r)
    return out.getvalue().encode("utf-8-sig")


def template_json():
    arr = [{k: r.get(k, "") for k in COLS if k != "image"} for r in EXAMPLES]
    return json.dumps(arr, ensure_ascii=False, indent=2).encode("utf-8")


def template_xlsx():
    if openpyxl is None:
        return None
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "questions"
    ws.append(COLS)
    for r in EXAMPLES:
        ws.append([r.get(k, "") for k in COLS])
    ws2 = wb.create_sheet("تعليمات")
    for line in INSTRUCTIONS:
        ws2.append([line])
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()
