# -*- coding: utf-8 -*-
"""2.4.3: التوقيت المحلي. الافتراضي تلقائي (توقيت القاهرة بالصيفي والشتوي).
الإعداد tz_mode: auto | winter (+2 ثابت) | summer (+3 ثابت) | custom (دقايق من UTC في tz_custom_min).
لو مفيش tzdata على السيرفر بنحسب قاعدة مصر الحالية (آخر جمعة في أبريل → آخر خميس في أكتوبر) بنفسنا."""
import time
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    _CAIRO = ZoneInfo("Africa/Cairo")
except Exception:       # مفيش tzdata
    _CAIRO = None

MODES = ("auto", "winter", "summer", "custom")
_cache = {"t": 0.0, "mode": "auto", "custom": 120}


def _last_weekday(year, month, weekday):
    """آخر يوم بنفس weekday (0=الاثنين) في الشهر."""
    d = datetime(year, month + 1, 1) - timedelta(days=1) if month < 12 else datetime(year, 12, 31)
    while d.weekday() != weekday:
        d -= timedelta(days=1)
    return d


def egypt_rule_offset(ts):
    """بدون tzdata: +3 من آخر جمعة أبريل (00:00 محلي) لحد آخر خميس أكتوبر (24:00 محلي)، غير كده +2."""
    y = datetime.fromtimestamp(ts, timezone.utc).year
    start = _last_weekday(y, 4, 4).replace(tzinfo=timezone.utc) - timedelta(hours=2)      # الجمعة 00:00 بتوقيت +2
    end = _last_weekday(y, 10, 3).replace(tzinfo=timezone.utc) + timedelta(days=1) - timedelta(hours=3)  # الخميس 24:00 بتوقيت +3
    return 3 * 3600 if start.timestamp() <= ts < end.timestamp() else 2 * 3600


def _settings():
    if time.time() - _cache["t"] > 30:
        try:
            import db
            m = db.get_setting("tz_mode", "auto")
            _cache["mode"] = m if m in MODES else "auto"
            _cache["custom"] = db.get_int("tz_custom_min", 120)
        except Exception:
            pass
        _cache["t"] = time.time()
    return _cache["mode"], _cache["custom"]


def reset_cache():
    _cache["t"] = 0.0


def offset_seconds(ts, mode=None, custom=None):
    if mode is None:
        mode, custom = _settings()
    if mode == "winter":
        return 2 * 3600
    if mode == "summer":
        return 3 * 3600
    if mode == "custom":
        return max(-12 * 60, min(14 * 60, int(custom))) * 60
    if _CAIRO is not None:
        return int(datetime.fromtimestamp(ts, _CAIRO).utcoffset().total_seconds())
    return egypt_rule_offset(ts)


def local_dt(ts=None, mode=None, custom=None):
    ts = time.time() if ts is None else ts
    return datetime.fromtimestamp(ts, timezone(timedelta(seconds=offset_seconds(ts, mode, custom))))


def describe(mode=None, custom=None):
    """نص للعرض: «تلقائي (دلوقتي +03:00)»."""
    if mode is None:
        mode, custom = _settings()
    off = offset_seconds(time.time(), mode, custom)
    sign = "+" if off >= 0 else "-"
    hh, mm = divmod(abs(off) // 60, 60)
    names = {"auto": "تلقائي (صيفي/شتوي)", "winter": "شتوي ثابت", "summer": "صيفي ثابت", "custom": "يدوي"}
    return "%s — دلوقتي UTC%s%02d:%02d" % (names.get(mode, mode), sign, hh, mm)
