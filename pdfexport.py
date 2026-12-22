# -*- coding: utf-8 -*-
"""تصدير الأسئلة PDF بتصميم BLUE MED (عربي RTL، خط مدموج Cairo+Poppins).

مستقل عن البوت: بياخد قائمة items جاهزة ويرجع bytes. لو fpdf2 مش متسطب، استيراد الوحدة بيفشل
والبوت بيكمّل شغال من غير ميزة الـ PDF.

- وضع الإجابات: "hl" = تعليم الإجابة الصح بالأصفر، "key" = مفتاح الإجابات في آخر الملف.
- الصوت: زر نصي «استمع للصوت» لينكه يفتح البوت بمعرف فريد (من غير أي أيقونة مايك).
- النص العربي فيه مصطلحات إنجليزية: خوارزمية الاتجاه (bidi) المدمجة في fpdf2 2.9 هي اللي
  بترتّب، والمصطلح الإنجليزي بيتلون أخضر زي التمبلت."""
import hashlib
import random
import re
from pathlib import Path

import config

from fpdf import FPDF
from fpdf.drawing import DeviceRGB
from fpdf.enums import MethodReturnValue, XPos, YPos

ASSETS = Path(__file__).resolve().parent / "pdf_assets"
TEMPLATE_VER = "bm-pdf-3"
LETTERS = "ABCDEFGHIJKL"

# 2.7.0: مكان الإجابة الفاضي. تتابع شرطات سفلية (____ أو \_\_\_ بعد تهريب الماركداون)
# بيتحوّل لـ ▁ (U+2581) من DejaVuSansMono عن طريق الـ fallback: خط متصل عند القاعدة من غير
# فجوات ولا هامش (حرف "_" في خطوط BM فيه هامش ~10% من كل ناحية فبيطلع متقطع).
_BLANK_RUN = re.compile(r"(?:\\?_){2,}")
_BLANK_RATIO = 733.0 / 1233.0     # عرض "_" في BM ÷ عرض "▁" في DejaVuSansMono (نفس عرض مكان الإجابة)


def blankify(text):
    r"""يحوّل أي تتابع شرطات سفلية (مرتين أو أكتر، ولو مهرّب بـ \) لخط فاضي متصل بنفس العرض."""
    def rep(m):
        n = m.group(0).count("_")
        return "\u2581" * max(1, int(round(n * _BLANK_RATIO)))
    return _BLANK_RUN.sub(rep, text or "")

DARK = (0x0E, 0x5C, 0x63)
TEAL = (0x15, 0x8A, 0x8A)
BAND = (0xEA, 0xF3, 0xF2)
CARD = (0xF6, 0xFB, 0xFB)
CARD_LINE = (0x1F, 0x8F, 0x8F)
ORANGE = (0xC0, 0x57, 0x0F)
ORANGE_L = (0xEC, 0xC3, 0x8D)
BULLET = (0xF2, 0xA3, 0x3A)
ANS_BG = (0xFD, 0xF3, 0xE3)
HL = (0xFF, 0xF1, 0x8F)          # تعليم الإجابة الصح
INK = (0x11, 0x11, 0x11)
WHITE = (255, 255, 255)
PRE_BG = (0xEE, 0xF2, 0xF2)
BADGE_LINE = (0x9C, 0xC7, 0xC4)
BADGE = {"single": "MCQ", "multi": "MULTI", "written": "ESSAY", "matching": "MATCHING"}

PW, L, R = 595.28, 43.2, 552.7
CW = R - L
HEAD_H = 87.2
LIMIT = 774.0
TOP = 156.0
TAB_W = 28.3
LINE = 16.5
EX_LINE = 17.5

_MD_PAIRS = ("**", "~~", "--", "__")


def _md_escape(s):
    r"""تهريب الماركداون لـ fpdf2 2.9: زوج علامات (\ قبل الزوج) = الزوج يظهر حرفياً من غير تنسيق.
    الحروف المفردة (_ و [ و ] و \ و *) بتترندر زي ما هي — تهريبها بيبوّظها ويطلع باك سلاش مرئي."""
    for m in _MD_PAIRS:
        s = s.replace(m, "\\" + m)
    return s


_ARABIC = re.compile(r"[\u0600-\u06FF]")
# مصطلح إنجليزي جوه جملة عربية (كلمة أو أكتر، ورقم، وجزء بين قوسين لو كله لاتيني)
_TERM = re.compile(r"\([^()\u0600-\u06FF<>]*[A-Za-z][^()\u0600-\u06FF<>]*\)"
                   r"|[A-Za-z0-9][A-Za-z0-9 .,;:'’/%+\-×÷=<>≤≥]*[A-Za-z0-9%)]|[A-Za-z0-9]")
_BULLETS = ("- ", "• ", "– ", "* ", "· ")
_CMAP = None


def _rgb(c):
    return DeviceRGB(c[0] / 255, c[1] / 255, c[2] / 255)


def is_rtl(text):
    return bool(_ARABIC.search(text or ""))


def rich(text):
    """يهرب علامات الماركداون ويعمل المصطلحات الإنجليزية بولد (عشان تطلع Poppins-Bold).
    تتابعات الشرطات السفلية بتتحول لمكان إجابة فاضي متصل قبل التهريب."""
    text = blankify(text)
    out, pos = [], 0
    for m in _TERM.finditer(text):
        out.append(_md_escape(text[pos:m.start()]))
        term = m.group(0)
        wrap = bool(re.search(r"[A-Za-z]", term))
        out.append(("**" + _md_escape(term) + "**") if wrap else _md_escape(term))
        pos = m.end()
    out.append(_md_escape(text[pos:]))
    return "".join(out)


def sample(qid, n):
    """ترتيب ثابت لخيارات التوصيل حسب السؤال (ثابت = نفس الملف يتعاد استخدامه)."""
    order = list(range(n))
    random.Random("bm-match:" + str(qid)).shuffle(order)
    return order


def _load_cmaps():
    """الحروف اللي الخطوط تدعمها: أي حرف تاني (إيموجي مثلًا) يتشال بدل ما يضرب التصدير."""
    try:
        from fontTools.ttLib import TTFont
        ok = set()
        for name in ("fonts/BM-Regular.ttf", "fonts/DejaVuSansMono.ttf"):
            for table in TTFont(str(ASSETS / name))["cmap"].tables:
                if table.isUnicode():
                    ok.update(table.cmap)
        return ok
    except Exception:
        return None


def _clean(text):
    """ينضّف النص: سطور موحّدة، ومن غير علامات اتجاه خفية أو حروف مش مدعومة (إيموجي).
    تتابعات الشرطات السفلية بتتحول لمكان إجابة فاضي (للجداول والعناوين وسائر النصوص)."""
    global _CMAP
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = blankify(text)
    text = text.replace("\u200e", "").replace("\u200f", "")
    if _CMAP is None:
        _CMAP = _load_cmaps()
    if _CMAP is not None:
        text = "".join(c for c in text if c in ("\n", "\t") or ord(c) in _CMAP)
    return text


def answer_text(item):
    kind, ch, ans = item["kind"], item.get("choices") or [], item.get("answer") or []
    if kind in ("single", "multi"):
        return "   ".join(LETTERS[i] for i in ans)
    if kind == "written":
        return "\n".join(_clean(a) for a in ans[:5]) + ("\n…" if len(ans) > 5 else "")
    order = sample(item.get("qid") or 0, len(ch))
    pos = {o: LETTERS[d] for d, o in enumerate(order)}
    return "   ".join("%d ← %s" % (i + 1, pos[i]) for i in range(len(ch)))


class _Doc(FPDF):
    tint = False          # لون المصطلحات الإنجليزية بالأخضر (في الفقرات العربية العادية)

    def _join_text_lines(self, text_lines, markdown):
        # بنستخدم dry_run عشان نقطّع السطور ونعرف ارتفاعها قبل الرسم،
        # وبنرجع كائنات السطور نفسها (مش نص متلزق) عشان نرسمها بعدين في مكاننا.
        return text_lines

    def _parse_chars(self, text, markdown, **kw):
        for frag in super()._parse_chars(text, markdown, **kw):
            ch = frag.characters
            if self.tint and ch and not frag.link and any(
                    ("a" <= c <= "z") or ("A" <= c <= "Z") for c in ch):
                frag.graphics_state.text_color = _rgb(DARK)
            yield frag


class Builder(_Doc):
    def __init__(self, items, title, with_answers, style, assets=None, lang="ar"):
        super().__init__(unit="pt", format="A4")
        self.assets = Path(assets) if assets else ASSETS
        self.items = items
        self.title = _clean(title) or "أسئلة"
        self.with_answers = with_answers
        self.style = style
        self.lang = lang if lang in ("ar", "en") else "ar"   # 2.7.0: ملصقات الـ PDF بلغة الطالب
        self.pageno = 0
        self.cy = 0.0
        self.add_font("BM", "", str(self.assets / "fonts" / "BM-Regular.ttf"))
        self.add_font("BM", "B", str(self.assets / "fonts" / "BM-Bold.ttf"))
        self.add_font("BM", "BI", str(self.assets / "fonts" / "BM-BoldItalic.ttf"))
        # fpdf2 بيحمّل كل الأنماط مسبقًا؛ مفيش نص مائل عادي عندنا فبنسجّله على العادي
        self.add_font("BM", "I", str(self.assets / "fonts" / "BM-Regular.ttf"))
        self.add_font("Sym", "", str(self.assets / "fonts" / "DejaVuSansMono.ttf"))
        # exact_match=False: مكان الإجابة الفاضي (▁) موجود في Sym بس، وأي نص ممكن يكون
        # Bold/Italic — من غير ده الحرف بيترمى صمتاً لو مفيش fallback بنفس النمط.
        self.set_fallback_fonts(["Sym"], exact_match=False)
        self.set_auto_page_break(False)
        self.set_text_shaping(use_shaping_engine=True)

    # ------------------------------------------------------------ أدوات رسم
    def _box(self, x, y, w, h, fill=None, line=None, lw=0.75):
        style = "F"
        if fill is not None:
            self.set_fill_color(*fill)
        if line is not None:
            self.set_draw_color(*line)
            self.set_line_width(lw)
            style = "FD" if fill is not None else "D"
        self.rect(x, y, w, h, style=style)

    def _lines(self, text, w, size, bold=False, italic=False, align=None, rtl=None,
               color=INK, tint=False):
        """يقطّع نص لسطور من غير ما يرسم. اللون والتلوين بيتسجلوا وقت التقطيع."""
        self.set_font("BM", ("B" if bold else "") + ("I" if italic else ""), size)
        if rtl is None:
            rtl = is_rtl(text)
        self.set_text_shaping(use_shaping_engine=True, direction="RTL" if rtl else "LTR")
        self.tint = tint
        self.set_text_color(*color)
        al = align or ("R" if rtl else "L")
        sx, sy = self.get_x(), self.get_y()
        lines = self.multi_cell(w, LINE, text, dry_run=True, output=MethodReturnValue.LINES,
                               markdown=True, align=al)
        self.set_font("BM", ("B" if bold else "") + ("I" if italic else ""), size)
        self.set_xy(sx, sy)
        return lines

    def _draw(self, lines, x, y, h, link=None):
        for ln in lines:
            self.set_xy(x, y)
            self._render_styled_text_line(ln, h=h, new_x=XPos.LEFT, new_y=YPos.NEXT, link=link)
            y += h

    def _para(self, text, x, y, w, size, bold=False, italic=False, color=INK, align=None,
              link=None, tint=False):
        lines = self._lines(text, w, size, bold, italic, align, color=color, tint=tint)
        self._draw(lines, x, y, LINE, link)
        return len(lines) * LINE

    def _space(self, h):
        if self.cy + h > LIMIT:
            self._new_page()

    # ------------------------------------------------------------ الصفحة
    def _new_page(self, section=None):
        self.add_page()
        self.pageno += 1
        if config.BRAND == "BLUE MED":
            self.image(str(self.assets / "header.jpg"), x=0, y=0, w=PW, h=HEAD_H)
        else:                   # صورة الراس فيها لوجو BLUE MED؛ البراندات التانية ياخدوا شريط باسمهم
            self._box(0, 0, PW, HEAD_H, fill=DARK)
            self._para(config.BRAND, L, HEAD_H / 2 - 16, CW, 26, bold=True, color=WHITE, align="C")
        if self.pageno == 1:
            self._title_block()
        else:
            self._box(L, 118.1, CW, 24.9, fill=DARK)
            name = section or self.title
            lines = self._lines(_clean(name), CW - 28, 12.3, bold=True, color=WHITE, align="C")
            self._draw(lines, L + 14, 126.3, 16)
        self._footer()
        self.cy = TOP

    def _title_block(self):
        self._box(L, 101.7, CW, 32.8, fill=BAND)
        size = 18.6
        self.set_font("BM", "B", size)
        tw = self.get_string_width(self.title)
        cw = min(CW - 20, tw + 36)
        if tw > CW - 48:
            size = max(12.0, size * (CW - 48) / tw)
            cw = CW - 20
        cx = L + (CW - cw) / 2
        self._box(cx, 103.9, cw, 28.3, fill=DARK)
        self._para(self.title, cx + 6, 106.6, cw - 12, size, bold=True, color=WHITE, align="C")
        import i18n
        _l = self.lang
        sub = i18n.t("pdf.sub_key", _l) if (self.with_answers and self.style == "key") else \
            (i18n.t("pdf.sub_answers", _l) if self.with_answers else i18n.t("pdf.sub_plain", _l))
        sub += "   •   " + i18n.t("pdf.n_q", _l, n=len(self.items))
        self._para(sub, L, 139.5, CW, 11.2, color=INK, align="C")

    def _footer(self):
        self.set_draw_color(*DARK)
        self.set_line_width(1.4)
        self.line(28.3, 799.6, 567.6, 799.6)
        self._box(PW / 2 - 11.75, 788.3, 23.5, 23.5, fill=WHITE, line=BULLET, lw=1.9)
        self._para(str(self.pageno), PW / 2 - 11.75, 792.4, 23.5, 11.9, bold=True, color=DARK, align="C")

    # ------------------------------------------------------------ السؤال
    @staticmethod
    def _stem_parts(item):
        """نص السؤال: أجزاء عادية (t) وجداول بين ``` (p)."""
        out = []
        for i, p in enumerate(str(item.get("stem") or "").split("```")):
            if p.strip():
                out.append(("p" if i % 2 else "t", p.strip("\n")))
        return out

    def _stem_block(self, item, n):
        y = self.cy
        parts = self._stem_parts(item)
        first = parts[0][1] if parts else ""
        rtl = is_rtl(first)
        x0, w = L + 9, CW - TAB_W - 18
        lines = self._lines(rich(first), w, 11.9, bold=True, italic=not rtl, color=DARK)
        h = max(27.5, 5.5 + len(lines) * LINE)
        self._box(L, y, CW - TAB_W, h, fill=BAND)
        self._box(R - TAB_W, y, TAB_W, 27.5, fill=DARK)
        qs = 14.2
        self.set_font("BM", "B", qs)
        qw = self.get_string_width("Q%d" % n)
        if qw > TAB_W - 6:
            qs = max(8.0, qs * (TAB_W - 6) / qw)
        self._para("Q%d" % n, R - TAB_W, y + 4.2 + (14.2 - qs) / 2, TAB_W, qs, bold=True, color=WHITE, align="C")
        self._draw(lines, x0, y + 5.5, LINE)
        y += h + 6
        for kind, text in parts[1:]:
            if kind == "p":
                y += self._pre(text, x0, y, w) + 6
            else:
                y += self._para(rich(text), x0, y, w, 11.9, bold=True, italic=not rtl, color=DARK) + 6
        img = item.get("image")
        if img and Path(img).exists():
            y += self._image(img, y) + 6
        self.cy = y

    def _pre(self, text, x, y, w):
        """جدول/نص ثابت: صندوق رمادي، السطور من الشمال (الجداول غالبًا أرقام وإنجليزي)."""
        rows = _clean(text).split("\n")
        hh = len(rows) * 13.5 + 10
        self._box(x, y, w, hh, fill=PRE_BG)
        lines = self._lines("\n".join(rows), w - 12, 9.5, align="L", rtl=False)
        self._draw(lines, x + 6, y + 5, 13.5)
        return hh

    def _image(self, path, y):
        from PIL import Image
        im = Image.open(path)
        iw, ih = im.size
        im.close()
        w = min(CW - 60, float(iw) * 0.5)
        h = w * ih / iw
        if h > 230:
            h, w = 230.0, 230.0 * iw / ih
        self.image(str(path), x=R - 20 - w, y=y, w=w, h=h)
        return h

    def _audio(self, url):
        w, h = 104.0, 20.0
        x = R - w
        self._box(x, self.cy, w, h, fill=ORANGE)
        self._para("استمع للصوت", x, self.cy + 3.4, w, 10.8, bold=True, color=WHITE, align="C")
        self.link(x, self.cy, w, h, link=url)

    def _choice_rows(self, item, n):
        kind, ch = item["kind"], item.get("choices") or []
        correct = set(item.get("answer") or [])
        rows = []
        if kind in ("single", "multi"):
            rows = [(LETTERS[i] + ")", c, i in correct) for i, c in enumerate(ch)]
        elif kind == "matching":
            order = sample(item.get("qid") or n, len(ch))
            rows = [("%d)" % (i + 1), "%s   ←   ؟" % _clean(p[0]), False) for i, p in enumerate(ch)]
            rows += [(LETTERS[d] + ")", _clean(ch[o][1]), False) for d, o in enumerate(order)]
        return rows

    def _choice_lines(self, item, n):
        w_t = CW - 38.7 - 12
        out = []
        for label, text, ok in self._choice_rows(item, n):
            self.set_font("BM", "B", 11.5)
            lw = self.get_string_width(label)
            out.append((label, lw, self._lines(rich(text), w_t, 11.5), ok))
        return out

    def _choices(self, item, n):
        x_t, w_t = L + 12, CW - 38.7 - 12
        for label, lw, lines, ok in self._choice_lines(item, n):
            rh = len(lines) * LINE + 3.6
            self._space(rh)
            if ok and self.with_answers and self.style == "hl":
                self._box(L, self.cy, CW, rh, fill=HL)
            self._para(label, R - 14.9 - lw - 4, self.cy + 1.8, lw + 8, 11.5, bold=True, color=DARK, align="C")
            self._draw(lines, x_t, self.cy + 1.8, LINE)
            self.cy += rh
        self.cy += 6

    def _answer(self, item):
        w = CW - 24 - 100
        lines = self._lines(rich(answer_text(item)), w, 11.5, bold=True, color=TEAL)
        h = max(23.8, len(lines) * LINE + 7)
        self._space(h)
        self._box(L, self.cy, CW, h, fill=ANS_BG)
        self._box(R - 11.9, self.cy + 5.2, 5.9, h - 10.6, fill=ORANGE_L)
        self._para("الإجابة:", R - 14.9 - 48, self.cy + (h - LINE) / 2, 48, 11.5, bold=True,
                   color=ORANGE, align="L")
        self._draw(lines, L + 12, self.cy + (h - len(lines) * LINE) / 2, LINE)
        self.cy += h + 10

    def _explanation_rows(self, item):
        rows = []
        for i, p in enumerate(_clean(item.get("explanation")).split("\n")):
            if not p.strip():
                continue
            b = p.lstrip()
            bullet = b.startswith(_BULLETS)
            if bullet:
                p = (b[2:] if b[:2] in _BULLETS else b[1:]).lstrip()
            lines = self._lines(rich(p), CW - 8 - 28 - (16 if bullet else 0), 11.2, tint=True)
            rows.append((lines, 6.5 if i else 0.0, bullet))
        return rows

    def _cards(self, rows, title):
        """يرسم نص الكارت على صفحات: كل صفحة كارت، وكارت واحد ما بيتعداش حد الصفحة."""
        x, w, first = L + 4 + 14, CW - 8 - 28, True
        i = 0
        while True:
            cap = LIMIT - (self.cy + 32 + 8)
            take, used = [], 0.0
            while i < len(rows):
                lines, gap, bullet = rows[i]
                hh = gap + len(lines) * EX_LINE
                if take and used + hh > cap:
                    break
                take.append(rows[i])
                used += hh
                i += 1
                if used > cap:
                    break
            h = 32 + used + 8
            self._box(L + 0.4, self.cy, CW - 0.8, h, fill=CARD, line=CARD_LINE)
            self._box(R - 2.6, self.cy + 10.5, 3.0, h - 21, fill=DARK)
            tw = 156.8
            tx = R - 12.3 - tw
            self._box(tx, self.cy, tw, 24.2, fill=DARK, line=WHITE, lw=2.25)
            self._para(title if first else title + " (تابع)", tx, self.cy + 3.6, tw, 10.8, bold=True,
                       color=WHITE, align="C")
            first = False
            yy = self.cy + 32
            for lines, gap, bullet in take:
                yy += gap
                if bullet:
                    self._box(R - 4 - 14 - 7.4, yy + 4.6, 7.4, 7.4, fill=BULLET)
                self._draw(lines, x, yy, EX_LINE)
                yy += len(lines) * EX_LINE
            self.cy += h + 14
            if i >= len(rows):
                break
            self._new_page()

    def _measure(self, item):
        """ارتفاع السؤال من غير الشرح (لقرار نقل الصفحة)."""
        h, w = 0.0, CW - TAB_W - 18
        for i, (kind, text) in enumerate(self._stem_parts(item)):
            if kind == "p":
                h += len(text.split("\n")) * 13.5 + 16
            else:
                n = len(self._lines(rich(text), w, 11.9, bold=True))
                h += (max(27.5, 5.5 + n * LINE) if i == 0 else n * LINE) + 6
        if item.get("image") and Path(item["image"]).exists():
            h += 236
        if item.get("audio"):
            h += 28
        for _, _, lines, _ in self._choice_lines(item, 0):
            h += len(lines) * LINE + 3.6
        h += 10
        if self.with_answers and self.style == "hl" and item["kind"] in ("written", "matching"):
            h += 34
        return h

    def question(self, item, n):
        if self.cy + self._measure(item) > LIMIT:
            self._new_page()
        self._stem_block(item, n)
        if item.get("audio"):
            self._space(28)
            self._audio(item["audio"])
            self.cy += 8
        self._choices(item, n)
        if self.with_answers and self.style == "hl" and item["kind"] in ("written", "matching"):
            self._answer(item)
        else:
            self.cy += 10

    def _key(self):
        import i18n
        self._new_page(i18n.t("pdf.key_title", self.lang))
        for n, item in enumerate(self.items, 1):
            lines = self._lines(rich(answer_text(item)), CW - 46, 11.0, bold=True, color=TEAL)
            h = max(19.0, len(lines) * LINE + 5)
            self._space(h)
            self._box(L, self.cy, 36, h, fill=DARK)
            self._para("Q%d" % n, L, self.cy + (h - LINE) / 2 - 0.6, 36, 10.5, bold=True,
                       color=WHITE, align="C")
            self._draw(lines, L + 46, self.cy + (h - len(lines) * LINE) / 2, LINE)
            self.cy += h

    def build(self):
        self._new_page()
        for n, item in enumerate(self.items, 1):
            self.question(item, n)
            if self.with_answers and str(item.get("explanation") or "").strip():
                self._explanation(item)
            self.cy += 8
        if self.with_answers and self.style == "key":
            self._key()
        return bytes(self.output())

    def _explanation(self, item):
        import i18n
        self._cards(self._explanation_rows(item), i18n.t("pdf.explain", self.lang))


# ---------------------------------------------------------------- واجهة البوت
def from_rows(rows, audio_urls=None, images=None):
    """يحوّل صفوف جدول questions لـ items (بنفس ترتيبها)."""
    import json
    items = []
    for r in rows:
        get = (lambda k: r[k]) if not isinstance(r, dict) else (lambda k: r.get(k))
        try:
            ch = json.loads(get("choices") or "[]")
        except ValueError:
            ch = []
        try:
            acc = json.loads(get("accepted") or "[]")
        except ValueError:
            acc = []
        kind = get("type")
        choices = [[c.get("left", ""), c.get("right", "")] for c in ch] if kind == "matching" \
            else [c if isinstance(c, str) else str(c) for c in ch]
        items.append({"qid": get("id"), "kind": kind, "stem": get("prompt") or "", "choices": choices,
                      "answer": acc, "explanation": get("explanation") or "",
                      "image": (images or {}).get(get("id")),
                      "image_sha": ((images or {}).get(get("id")) or "")[-40:],
                      "audio": (audio_urls or {}).get(get("id"))})
    return items


def fingerprint(item):
    """بصمة السؤال اللي بتدخل في مفتاح الكاش: أي تغيير في السؤال = ملف مختلف."""
    return hashlib.sha1(repr((item.get("kind"), item.get("stem"), item.get("choices"),
                              item.get("answer"), item.get("explanation"), item.get("audio"),
                              item.get("image_sha"))).encode("utf-8")).hexdigest()[:16]


def cache_key(items, mode, style, bot_username, title, lang="ar"):
    """مفتاح الكاش: الأسئلة بترتيبها + الوضع + اسم البوت + العنوان + لغة الملصقات."""
    h = hashlib.sha256()
    h.update(("%s|%s|%s|%s|%s|%s" % (TEMPLATE_VER, mode, style, bot_username, title, lang)).encode("utf-8"))
    for it in items:
        h.update(("|" + fingerprint(it)).encode("utf-8"))
    return h.hexdigest()[:32]


def build(items, title, with_answers=True, style="hl", assets=None, lang="ar"):
    """يرجع bytes لملف PDF. items من from_rows() أو يدوي."""
    return Builder(items, title, with_answers, style, assets, lang).build()
