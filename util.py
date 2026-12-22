# -*- coding: utf-8 -*-
import html
import re
import time
import unicodedata

LETTERS = "ABCDEF"


def now():
    return int(time.time())


def esc(s):
    return html.escape("" if s is None else str(s), quote=False)


_CSV_BAD = ("=", "+", "-", "@", "\t", "\r")


def csv_safe(v):
    """يمنع حقن الصيغ: الخلية اللي تبدأ بـ = + - @ تاب أو CR تُسبق بعلامة '"""
    s = "" if v is None else str(v)
    if s and s[0] in _CSV_BAD:
        return "'" + s
    return s


_ws = re.compile(r"\s+", re.U)


_wn = {"t": 0.0, "v": 1}


def _arabic_norm_on():
    if time.time() - _wn["t"] > 30:
        try:
            import settings
            _wn["v"] = settings.get("written_arabic_norm")
        except Exception:
            _wn["v"] = 1
        _wn["t"] = time.time()
    return _wn["v"]


def norm_written(s):
    """قص الأطراف + توحيد المسافات + حالة الأحرف الإنجليزية. (2.4.3) + تطبيع عربي (ا/أ/إ، ة/ه، ي/ى، تشكيل)
    لو الإعداد written_arabic_norm شغال (الافتراضي)."""
    t = _ws.sub(" ", str(s)).strip().lower()
    if _arabic_norm_on():
        t = _ws.sub(" ", _AR_DIAC.sub("", unicodedata.normalize("NFKC", t)).translate(_TR)).strip()
    return t


_AR_DIAC = re.compile("[ً-ٰٟـ]")
_TR = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه",
                     "ؤ": "و", "ئ": "ي"})


def norm_search(s):
    s = unicodedata.normalize("NFKC", str(s))
    s = _AR_DIAC.sub("", s).translate(_TR).lower()
    return _ws.sub(" ", s).strip()


def parse_bool(v):
    s = ("" if v is None else str(v)).strip().lower()
    if s == "":
        return None
    if s in ("yes", "y", "1", "true", "نعم", "اه", "أه", "أيوه", "ايوه"):
        return True
    if s in ("no", "n", "0", "false", "لا", "لأ"):
        return False
    raise ValueError(s)


def short(s, n=80):
    s = _ws.sub(" ", str(s or "")).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def render_rich(raw):
    """نص السؤال: ما بين ``` يتحول لبلوك <pre> (للجداول). كله مهرّب."""
    parts = str(raw).split("```")
    out = []
    for i, p in enumerate(parts):
        out.append("<pre>" + esc(p.strip("\n")) + "</pre>" if i % 2 == 1 else esc(p))
    return "".join(out)


_TAG = re.compile(r"<[^>]+>")


def plain_len(htm):
    return len(html.unescape(_TAG.sub("", htm)))


def fits(htm, limit=4000):
    return plain_len(htm) <= limit


def fmt_ts(ts):
    if not ts:
        return "-"
    import tzutil
    return tzutil.local_dt(ts).strftime("%Y-%m-%d %H:%M")


# ---------------------------------------------------------------------------
# 2.4.4: طي الرسائل الإدارية الطويلة في اقتباس مطوي (Telegram expandable blockquote)
# ---------------------------------------------------------------------------
FOLD_MARK = "\x1e"           # سطر لوحده: اللي قبله يفضل ظاهر واللي بعده يتطوي
FOLD_MIN = 1000              # أقل طول (نص ظاهر) للجزء القابل للطي عشان يتطوي
FOLD_MAX = 3600              # أقصى طول للرسالة الواحدة (الحد الحقيقي 4096 نص ظاهر)
_TAG = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9-]*)([^<>]*)>")
_BQ = "<blockquote expandable>"
_ALLOWED = {"b", "strong", "i", "em", "u", "ins", "s", "strike", "del", "code", "pre", "a",
            "blockquote", "tg-spoiler", "span", "tg-emoji"}


def plain(s):
    """HTML مبسّط → نص عادي (للرجوع لو تليجرام رفض الـ entities)."""
    return html.unescape(_TAG.sub("", s or ""))


def visible_len(s):
    return len(plain(s))


def html_balanced(s):
    """True لو كل التاجات متوازنة ومسموحة (عشان ما نبعتش HTML تليجرام هيرفضه)."""
    stack = []
    for m in _TAG.finditer(s or ""):
        close, name = m.group(1), m.group(2).lower()
        if name not in _ALLOWED:
            return False
        if close:
            if not stack or stack.pop() != name:
                return False
        else:
            stack.append(name)
    if stack:
        return False
    # < مش مهرّبة برا التاجات بتخلي تليجرام يرفض (">" لوحدها بيقبلها)
    rest = _TAG.sub("", s or "")
    return "<" not in rest


def _safe_line(line, limit):
    """سطر بيعدّي الحد: نقصّه كنص عادي ونهرّبه (عشان ما نقطعش تاج في النص)."""
    if visible_len(line) <= limit and html_balanced(line):
        return line
    t = plain(line)
    if len(t) > limit:
        t = t[:limit - 1] + "…"
    return esc(t)


def _wrap(body):
    return _BQ + body + "</blockquote>"


def fold_pages(text, head_lines=1, min_fold=FOLD_MIN, limit=FOLD_MAX):
    """يقسّم نص HTML إداري لرسايل (كل واحدة ≤ limit) ويطوي الجزء الطويل في expandable blockquote.
    - الراس (قبل FOLD_MARK، أو أول head_lines سطر) يفضل ظاهر في أول رسالة.
    - لو الجزء الطويل أقصر من min_fold: بيفضل نص عادي (من غير طي) ويتقسّم لو لزم.
    - كل رسالة بتتحقق إنها متوازنة التاجات؛ لو لأ بترجع نص عادي مهرّب.
    يرجع قائمة نصوص HTML (غير فاضية)."""
    text = text or ""
    lines = text.split("\n")
    if FOLD_MARK in text:
        idx = next((i for i, l in enumerate(lines) if FOLD_MARK in l), 0)
        head = lines[:idx]
        body = [l.replace(FOLD_MARK, "") for l in lines[idx:]]
        if body and not body[0].strip():
            body = body[1:]
    else:
        head, body = lines[:head_lines], lines[head_lines:]
    head_txt = "\n".join(head)
    if visible_len(head_txt) > limit // 2 or not html_balanced(head_txt):
        head_txt = _safe_line(head_txt, limit // 2)
    body = [_safe_line(l, limit - 200) for l in body]
    body_txt = "\n".join(body)
    foldable = (visible_len(body_txt) >= min_fold and "<blockquote" not in body_txt
                and "<pre" not in body_txt)
    wrap = _wrap if foldable else (lambda s: s)
    over = (len(_BQ) + 13) if foldable else 0
    pages, cur, cur_len = [], [], 0
    budget_first = limit - len(head_txt) - 1 - over
    budget = limit - over
    cap = budget_first
    for l in body:
        add = len(l) + 1
        if cur and cur_len + add > cap:
            pages.append(cur)
            cur, cur_len, cap = [], 0, budget
        cur.append(l)
        cur_len += add
    if cur or not pages:
        pages.append(cur)
    out = []
    for i, ls in enumerate(pages):
        piece = wrap("\n".join(ls)) if ls and "\n".join(ls).strip() else "\n".join(ls)
        if i == 0:
            piece = (head_txt + "\n" + piece) if piece.strip() and head_txt else (head_txt or piece)
        if not html_balanced(piece):
            piece = esc(plain(piece))
        out.append(piece[:4000] if piece.strip() else "…")
    return out
