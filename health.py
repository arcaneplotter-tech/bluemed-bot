# -*- coding: utf-8 -*-
"""م11: كارت /health للأدمن (قراءة فقط): إصدار، أحجام، مساحة، آخر نسخة، الخيوط، الأمان."""
import shutil

import config
import db
from plugins import registry
from util import esc, fmt_ts


def _dir_mb(path):
    total = 0
    try:
        for f in path.rglob("*"):
            if f.is_file():
                total += f.stat().st_size
    except OSError:
        pass
    return total / 1048576.0


def _sc():
    import selfcheck
    txt, at = selfcheck.last_summary()
    return "%s\n<i>آخر فحص: %s</i>" % (esc(txt), fmt_ts(at)) if txt else "🔎 الفحص الذاتي: لسه ماشتغلش"


def card(ctx):
    db_mb = config.DB_PATH.stat().st_size / 1048576.0 if config.DB_PATH.exists() else 0.0
    media_mb = _dir_mb(config.MEDIA_DIR) if config.MEDIA_DIR.exists() else 0.0
    try:
        free_mb = shutil.disk_usage(str(config.BASE)).free / 1048576.0
    except OSError:
        free_mb = -1
    last = db.get_int("last_backup_at", 0)
    last_full = db.get_int("last_full_backup_at", 0)
    dead = [t.name for t in getattr(ctx, "threads", []) if not t.is_alive()]
    if not ctx.sq.t.is_alive():
        dead.append("sender")
    allowed = ctx.cfg.get("allowed_user_ids") or []
    holders = db.q1("SELECT COUNT(*) FROM admin_perms WHERE perm='admins'")[0]
    admins = db.q1("SELECT COUNT(*) FROM admins")[0]
    empty = db.q1("""SELECT COUNT(*) FROM sessions s WHERE s.status='open'
                     AND NOT EXISTS (SELECT 1 FROM session_items i WHERE i.session_id=s.id)""")[0]
    lines = ["🩺 <b>حالة البوت</b>",
             "الإصدار: <b>%s</b>" % esc(config.VERSION),
             "القاعدة: %.1f MB · الصور: %.1f MB · مساحة فاضية: %s" % (
                 db_mb, media_mb, ("%.0f MB" % free_mb) if free_mb >= 0 else "؟"),
             "آخر نسخة: %s · آخر كاملة: %s" % (fmt_ts(last) if last else "—", fmt_ts(last_full) if last_full else "—"),
             "الخيوط: %s" % ("✅ كلها شغالة (%d)" % len(getattr(ctx, "threads", [])) if not dead
                             else "⚠️ واقفة: " + "، ".join(dead)),
             "طابور الإرسال: %d" % ctx.sq.q.qsize(),
             "الوصول: %s" % ("🔒 مقفول على %d مستخدم" % len(allowed) if allowed else "⚠️ مفتوح للجميع (allowed_user_ids فاضية)"),
             "أدمنز: %d (معاهم صلاحية الأدمنز: %d)%s" % (admins, holders, " ⚠️ أقل من 2، كود الطوارئ بيتطبع في الكونسول" if holders < 2 else ""),
             "جلسات مفتوحة فاضية: %d" % empty,
             "%s" % _sc(),
             "<i>الصور وإرسال النسخ لتليجرام: اختبرهم بنفسك من حساب طالب.</i>"]
    lines += [esc(x) for x in registry.health_lines(ctx)]
    return "\n".join(lines)
