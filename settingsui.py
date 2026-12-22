# -*- coding: utf-8 -*-
"""2.4.3: شاشات الإعدادات الحية (من ⚙️ الإعدادات ← 🧩 كل الإعدادات). بتعدّل القيم العامة واستثناءات الطلاب."""
import re

import adminx
import db
import mybank
import settings
import tzutil
from adminx import _bk, _reg
from ui import b, kb, mk_token
from util import esc, short

PAGE = 8


def _fmt_user(uid, name):
    return "%s (%d)" % (short(name or "—", 18), uid)


def _val_line(key):
    d = settings.REG[key]
    cur = settings.get(key)
    txt = "%s: <b>%s</b>" % (d["label"], esc(settings.label_value(key, cur)))
    if cur != d["default"]:
        txt += " (الافتراضي %s)" % esc(settings.label_value(key, d["default"]))
    n = len(settings.overrides(key)) if d.get("user") else 0
    if n:
        txt += " · 👤 استثناءات: %d" % n
    return txt


@_reg
def _a_sg(ctx, ev, arg, data):
    t = mk_token(ev.user_id)
    rows = [[b(short("%s: %s" % (settings.REG[k]["label"], settings.label_value(k, settings.get(k))), 48), "ad", t, "se:" + k)]
            for k in settings.ORDER]
    rows.append(_bk(ev, "st", "↩️ الإعدادات"))
    ev.show("🧩 <b>كل الإعدادات</b>\nاضغط على أي إعداد تعدّله. التغيير بيشتغل فوراً.\n🕒 " + esc(tzutil.describe()), kb(*rows))


def _edit_screen(ctx, ev, key, note=""):
    d = settings.REG[key]
    t = mk_token(ev.user_id)
    lines = ["🧩 <b>%s</b>" % esc(d["label"]), _val_line(key)]
    if d["kind"] == "int":
        lines.append("المسموح: من %d لـ %d %s" % (d["lo"], d["hi"], d["unit"]))
    if d.get("help"):
        lines.append("<i>%s</i>" % esc(d["help"]))
    if key.startswith("tz_"):
        lines.append("🕒 " + esc(tzutil.describe()))
    if key == "private_limit":
        over = db.q1("""SELECT COUNT(*) FROM (SELECT owner_id, COUNT(*) c FROM questions WHERE owner_id>0 GROUP BY owner_id)
                        WHERE c >= ?""", (settings.get(key),))[0]
        lines.append("طلبة وصلوا للحد الحالي: %d" % over)
    if note:
        lines.append("\n" + note)
    rows = []
    if d["kind"] == "choice":
        rows += [[b(("✅ " if settings.get(key) == v else "") + lbl, "ad", t, "sv:%s:%s" % (key, v))] for v, lbl in d["choices"]]
    else:
        pre = [b(("✅ " if settings.get(key) == v else "") + str(v), "ad", t, "sv:%s:%d" % (key, v)) for v in d["presets"]]
        rows += [pre[i:i + 4] for i in range(0, len(pre), 4)]
        rows.append([b("✍️ رقم تاني", "ad", t, "sw:" + key), b("↩️ الافتراضي", "ad", t, "sv:%s:def" % key)])
    if d.get("user"):
        n = len(settings.overrides(key))
        rows.append([b("👤 استثناء لطالب/طلاب", "ad", t, "su:" + key)])
        if n:
            rows.append([b("📋 الاستثناءات (%d)" % n, "ad", t, "sl:%s:0" % key)])
    rows.append(_bk(ev, "sg", "↩️ كل الإعدادات"))
    ev.show("\n".join(lines), kb(*rows), fold=True)


@_reg
def _a_se(ctx, ev, arg, data):
    if arg in settings.REG:
        ctx.clear_state(ev.user_id)
        _edit_screen(ctx, ev, arg)


def _apply_global(key, raw):
    v, err = settings.parse(key, raw)
    if err:
        return None, err
    settings.set_global(key, v)
    note = "✅ اتغيّر لـ <b>%s</b>." % esc(settings.label_value(key, v))
    if key == "private_limit":
        n = db.q1("""SELECT COUNT(*) FROM (SELECT owner_id, COUNT(*) c FROM questions WHERE owner_id>0 GROUP BY owner_id)
                     WHERE c > ?""", (v,))[0]
        if n:
            note += "\n⚠️ %d طالب عندهم أسئلة أكتر من الحد الجديد: أسئلتهم فضلت زي ما هي، بس مش هيعرفوا يرفعوا لحد ما ينزلوا تحت الحد (إلا لو ليهم استثناء)." % n
    if key == "tz_mode" and v == "custom":
        note += "\nحدّد الفرق من «الفرق اليدوي عن UTC»."
    return v, note


@_reg
def _a_sv(ctx, ev, arg, data):
    key, _, raw = arg.partition(":")
    if key not in settings.REG:
        return
    if raw == "def":
        raw = settings.default(key)
    v, note = _apply_global(key, raw)
    _edit_screen(ctx, ev, key, ("⛔ " + esc(note)) if v is None else note)


@_reg
def _a_sw(ctx, ev, arg, data):
    if arg not in settings.REG:
        return
    d = settings.REG[arg]
    ctx.set_state(ev.user_id, "ad_setval", ev.chat_id, key=arg)
    hint = ("اكتب الرقم (من %d لـ %d)." % (d["lo"], d["hi"])) if d["kind"] == "int" else ""
    if arg == "tz_custom_min":
        hint += " تقدر تكتب ساعات (3 أو 3.5) أو دقايق (180)."
    ev.send("✍️ %s: ابعت القيمة الجديدة. %s /cancel للإلغاء." % (esc(d["label"]), hint))


@_reg
def _a_su(ctx, ev, arg, data):
    if arg not in settings.REG or not settings.REG[arg].get("user"):
        return
    t = mk_token(ev.user_id)
    ctx.set_state(ev.user_id, "ad_setusers", ev.chat_id, key=arg)
    rows = []
    if arg == "private_limit":
        rows.append([b("👥 كل اللي عندهم بنك خاص", "ad", t, "sa:" + arg)])
    rows.append(_bk(ev, "se:" + arg, "❌ إلغاء"))
    ev.show("👤 <b>استثناء: %s</b>\nابعت رقم الطالب (ID) أو أكتر من واحد بمسافة أو فاصلة أو سطر جديد، أو @اسم_المستخدم.\n"
            "تعرف الـ ID من 👥 الطلاب." % esc(settings.REG[arg]["label"]), kb(*rows))


@_reg
def _a_sa(ctx, ev, arg, data):
    if arg != "private_limit":
        return
    ids = [r[0] for r in db.qa("SELECT DISTINCT owner_id FROM questions WHERE owner_id>0 ORDER BY owner_id")]
    if not ids:
        ev.show("مفيش طلاب عندهم بنك خاص.", kb(_bk(ev, "se:" + arg, "↩️ رجوع")))
        return
    _ask_user_value(ctx, ev, arg, ids, [])


def _ask_user_value(ctx, ev, key, ids, unknown):
    d = settings.REG[key]
    ctx.set_state(ev.user_id, "ad_setuserval", ev.chat_id, key=key, ids=ids)
    msg = "👤 هتطبّق على <b>%d</b> طالب." % len(ids)
    if unknown:
        msg += "\n⚠️ تجاهلت (مش موجودين): %s" % esc(" ".join(str(u) for u in unknown[:10]))
    rng = "من %d لـ %d %s" % (d["lo"], d["hi"], d["unit"]) if d["kind"] == "int" else ""
    ev.send("%s\nابعت القيمة الجديدة لـ «%s» (%s).\nأو اكتب <b>افتراضي</b> لمسح الاستثناء. /cancel للإلغاء." % (msg, esc(d["label"]), rng))


def _parse_users(text):
    ids, unknown = [], []
    for tok in re.split(r"[\s,،;]+", text.strip()):
        if not tok:
            continue
        if tok.startswith("@"):
            r = db.q1("SELECT user_id FROM users WHERE LOWER(username)=?", (tok[1:].lower(),))
            uid = r[0] if r else None
        elif tok.lstrip("-").isdigit():
            uid = int(tok)
            if not db.q1("SELECT 1 FROM users WHERE user_id=?", (uid,)):
                uid = None
        else:
            uid = None
        if uid is None:
            unknown.append(tok)
        elif uid not in ids:
            ids.append(uid)
    return ids, unknown


def on_state(ctx, ev, st, text):
    k = st["k"]
    key = st["key"]
    if k == "ad_setval":
        v, note = _apply_global(key, text)
        if v is None:
            ev.send("⛔ " + esc(note) + "\nابعت قيمة تانية أو /cancel.")
            return
        ctx.clear_state(ev.user_id)
        _edit_screen(ctx, ev, key, note)
    elif k == "ad_setusers":
        ids, unknown = _parse_users(text)
        if not ids:
            ev.send("⛔ مفيش طالب صالح في اللي كتبته%s. ابعت ID تاني أو /cancel." % (" (" + esc(" ".join(unknown[:5])) + ")" if unknown else ""))
            return
        _ask_user_value(ctx, ev, key, ids, unknown)
    elif k == "ad_setuserval":
        ids = st["ids"]
        if text.strip() in ("افتراضي", "default"):
            n = sum(settings.clear_user(u, key) for u in ids)
            ctx.clear_state(ev.user_id)
            _edit_screen(ctx, ev, key, "✅ اتمسح الاستثناء لـ %d طالب (بقوا على القيمة العامة)." % n)
            return
        v, err = settings.parse(key, text)
        if err:
            ev.send("⛔ " + esc(err) + "\nابعت قيمة تانية أو /cancel.")
            return
        for u in ids:
            settings.set_user(u, key, v)
        ctx.clear_state(ev.user_id)
        note = "✅ اتحدد <b>%s</b> لـ %d طالب." % (esc(settings.label_value(key, v)), len(ids))
        if key == "private_limit":
            low = [u for u in ids if mybank.count(u) > v]
            if low:
                note += "\n⚠️ %d منهم عندهم أسئلة أكتر من الحد ده؛ أسئلتهم فضلت بس مش هيرفعوا أكتر." % len(low)
        _edit_screen(ctx, ev, key, note)


@_reg
def _a_sl(ctx, ev, arg, data):
    key, _, pg = arg.partition(":")
    if key not in settings.REG:
        return
    page = max(0, int(pg or 0))
    ov = settings.overrides(key)
    t = mk_token(ev.user_id)
    lines = ["📋 <b>استثناءات: %s</b>\nالقيمة العامة: %s" % (esc(settings.REG[key]["label"]), esc(settings.label_value(key, settings.get(key))))]
    rows = []
    if not ov:
        lines.append("مفيش استثناءات.")
    for r in ov[page * PAGE:(page + 1) * PAGE]:
        v, err = settings.parse(key, r["value"])
        flag = ""
        if r["first_name"] is None and not db.q1("SELECT 1 FROM users WHERE user_id=?", (r["user_id"],)):
            flag = " ⚠️غير موجود"
        elif key == "private_limit" and not err and mybank.count(r["user_id"]) > v:
            flag = " ⚠️فوق الحد"
        rows.append([b("🗑 %s = %s%s" % (_fmt_user(r["user_id"], r["first_name"]), r["value"], flag), "ad", t,
                       "sx:%s:%d" % (key, r["user_id"]))])
    nav = []
    if page > 0:
        nav.append(b("◀️", "ad", t, "sl:%s:%d" % (key, page - 1)))
    if (page + 1) * PAGE < len(ov):
        nav.append(b("▶️", "ad", t, "sl:%s:%d" % (key, page + 1)))
    if nav:
        rows.append(nav)
    lines.append("<i>اضغط على طالب لمسح الاستثناء بتاعه.</i>")
    rows.append(_bk(ev, "se:" + key, "↩️ رجوع"))
    ev.show("\n".join(lines), kb(*rows), fold=True)


@_reg
def _a_sx(ctx, ev, arg, data):
    key, _, uid = arg.partition(":")
    if key in settings.REG and uid.lstrip("-").isdigit():
        settings.clear_user(int(uid), key)
    _a_sl(ctx, ev, "%s:0" % key, data)


for _k in ("sg", "se", "sv", "sw", "su", "sa", "sl", "sx"):
    adminx.PERMS[_k] = "admins"
