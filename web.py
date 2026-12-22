# -*- coding: utf-8 -*-
"""2.6.0: منطق الويب — جلسات الويب، لينك المتصفح لمرة واحدة، التحقق من initData.

مفيش هنا أي HTTP (ده في webserve.py) عشان يسهل اختبار المنطق لوحده:
- الجلسة: توكن عشوائي بيتخزن في القاعدة كـ hash بس، صالح 30 يوم.
- لينك المتصفح: كود عشوائي من زر «🌐 تقدمي على الويب» في البوت، لمرة واحدة و10 دقايق،
  مربوط بصاحبه (ما ينفعش حد يفتح تقدم حد تاني بيه).
- Mini App: توقيع Telegram initData بيتأكد منه على السيرفر بمفتاح مشتق من توكن البوت
  (التوكن نفسه عمره ما بيتبعت للمتصفح)."""
import hashlib
import hmac
import json
import logging
import secrets
from urllib.parse import unquote_plus

import db
from util import now

log = logging.getLogger("web")
SESSION_DAYS = 30
LINK_TTL = 600                 # لينك المتصفح صالح 10 دقايق ولمرة واحدة
INIT_MAX_AGE = 86400           # أقصى عمر لـ initData (تليجرام بيحدثه كل مرة بيفتح الـ Mini App)


# ---------------------------------------------------------------- التحقق من initData
def verify_init_data(raw, token, max_age=INIT_MAX_AGE, at=None):
    """بتأكد من توقيع Telegram لـ initData وترجع رقم المستخدم، أو None.
    الطريقة الرسمية (core.telegram.org/bots/webapps): secret = HMAC_SHA256(token, "WebAppData")،
    وبعدها HMAC_SHA256(secret, data_check_string) ويتقارن بـ hash. initDataUnsafe مش موثوق."""
    if not raw or not token or len(raw) > 8192:
        return None
    vals, got = {}, None
    for part in raw.split("&"):
        k, sep, v = part.partition("=")
        if not sep or not k:
            return None
        if k == "hash":
            got = v
        else:
            vals[k] = unquote_plus(v)
    if not got or "user" not in vals or "auth_date" not in vals:
        return None
    data = "\n".join("%s=%s" % (k, vals[k]) for k in sorted(vals))
    secret = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
    calc = hmac.new(secret, data.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, got):
        return None
    try:
        ts = int(vals["auth_date"])
        uid = int(json.loads(vals["user"])["id"])
    except (ValueError, KeyError, TypeError):
        return None
    if abs((at or now()) - ts) > max_age:
        return None
    return uid or None


# ---------------------------------------------------------------- الجلسات ولينك المتصفح
def _h(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def new_session(uid):
    """يعمل جلسة ويب ليه ويرجع (token, expires). في القاعدة بيتخزن hash التوكن بس."""
    tok = "bmw_" + secrets.token_urlsafe(48)
    t = now()
    with db.tx():
        old = db.qa("SELECT token_hash FROM web_sessions WHERE user_id=? ORDER BY last_used DESC LIMIT -1 OFFSET 10", (uid,))
        for r in old:
            db.ex("DELETE FROM web_sessions WHERE token_hash=?", (r["token_hash"],))
        db.ex("DELETE FROM web_sessions WHERE expires_at<=?", (t,))
        db.ex("INSERT INTO web_sessions(token_hash,user_id,created_at,last_used,expires_at) VALUES(?,?,?,?,?)",
              (_h(tok), uid, t, t, t + SESSION_DAYS * 86400))
    return tok, t + SESSION_DAYS * 86400


def uid_of_token(tok):
    """رقم صاحب الجلسة أو None (توكن غلط/منتهي). بيعمل تحديث آخر استخدام بس."""
    if not tok or not tok.startswith("bmw_") or len(tok) > 128:
        return None
    t, h = now(), _h(tok)
    with db.tx():
        r = db.q1("SELECT user_id, expires_at FROM web_sessions WHERE token_hash=?", (h,))
        if not r or r["expires_at"] <= t:
            return None
        db.ex("UPDATE web_sessions SET last_used=? WHERE token_hash=?", (t, h))
        return r["user_id"]


def logout(tok):
    with db.tx():
        db.ex("DELETE FROM web_sessions WHERE token_hash=?", (_h(tok),))


def make_link(ctx, uid):
    """لينك لمرة واحدة (10 دقايق) لصفحة تقدم صاحبه. بيرجع الرابط أو None."""
    base = public_url(ctx)
    if not base:
        return None
    code = secrets.token_urlsafe(24)
    t = now()
    with db.tx():
        db.ex("DELETE FROM web_link_codes WHERE user_id=? OR expires_at<=?", (uid, t))
        db.ex("INSERT INTO web_link_codes(code_hash,user_id,created_at,expires_at) VALUES(?,?,?,?)", (_h(code), uid, t, t + LINK_TTL))
    return "%s/?c=%s" % (base.rstrip("/"), code)


def exchange(code):
    """يستبدل كود اللينك بجلسة ويرجع (token, expires)، أو None لو غلط/قديم/اتستخدم. الكود بيبطل بعد أول استخدام."""
    if not code or len(code) > 128:
        return None
    h = _h(code)
    with db.tx():
        r = db.q1("SELECT user_id, expires_at FROM web_link_codes WHERE code_hash=?", (h,))
        db.ex("DELETE FROM web_link_codes WHERE code_hash=?", (h,))
    if not r or r["expires_at"] <= now():
        return None
    return new_session(r["user_id"])


def prune():
    """بيشيل الجلسات المنتهية وأكواد اللينك القديمة (من الصيانة الدورية للبوت)."""
    with db.tx():
        db.ex("DELETE FROM web_sessions WHERE expires_at<=?", (now(),))
        db.ex("DELETE FROM web_link_codes WHERE expires_at<=?", (now(),))


def public_url(ctx):
    u = (ctx.cfg.get("web_public_url") or "").strip()
    return u if u.startswith(("http://", "https://")) else ""


def enabled(ctx):
    return bool(ctx.cfg.get("web_enabled", True))


def available(ctx):
    """الويب شغال وفيه عنوان عام (زرار البوت بيظهر بس ساعتها)."""
    return bool(getattr(ctx, "web", None)) and bool(public_url(ctx))


def send_link(ctx, ev):
    """زر «🌐 تقدمي على الويب»: بيبعت لينك لمرة واحدة بدل ما يفتح صفحة بيانات من غير تأمين."""
    import i18n
    L = i18n.lang_of(ev.user_id)
    url = make_link(ctx, ev.user_id)
    if not url:
        ev.send(i18n.t("web.not_ready", L))
        return
    from ui import b, kb, mk_token, urlb
    ev.show(i18n.t("web.link", L), kb([urlb(i18n.t("web.open", L), url),
                                       b(i18n.t("menu.back", L), "mn", mk_token(ev.user_id), "home")]))
