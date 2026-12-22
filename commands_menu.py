# -*- coding: utf-8 -*-
"""2.4.2: البوت بيسجّل قايمة الأوامر (الزرار / في تليجرام) بنفسه.
الطلبة: قايمة قصيرة. كل أدمن: قايمة أطول حسب صلاحياته (BotCommandScopeChat)."""
import json
import logging

import db
from tg import TGError

log = logging.getLogger("bot")

STUDENT = [
    ("menu", "القائمة الرئيسية"),
    ("start", "ابدأ من الأول"),
    ("stats", "إحصائياتك"),
    ("search", "دوّر على سؤال بكلمة"),
    ("cancel", "وقّف اللي إنت فيه"),
    ("help", "إزاي تستخدم البوت"),
]
# 2.7.0: نفس الأوامر بالإنجليزي — بتتسجّل بـ language_code=en (الافتراضي بيفضل عربي)
STUDENT_EN = [
    ("menu", "Main menu"),
    ("start", "Start over"),
    ("stats", "Your stats"),
    ("search", "Search for a question"),
    ("cancel", "Stop what you're doing"),
    ("help", "How to use the bot"),
]
# (الأمر، الوصف، الصلاحية المطلوبة أو None لأي أدمن)
ADMIN_EXTRA = [
    ("health", "حالة البوت", None),
    ("probe", "فحص السيرفر", "admins"),
    ("users", "الطلبة", "progress"),
    ("q", "فتح سؤال بالرقم", "upload"),
    ("grant", "إدّي صلاحية لأدمن", "admins"),
    ("revoke", "اسحب صلاحية", "admins"),
]


def admin_commands(perms):
    out = list(STUDENT)
    for cmd, desc, perm in ADMIN_EXTRA:
        if perm is None or perm in perms:
            out.append((cmd, desc))
    return out


def _payload(cmds):
    return [{"command": c, "description": d} for c, d in cmds]


def sync(client):
    """يسجّل القوايم. أي فشل بيتسجّل في اللوج ومبيوقفش حاجة. بيرجع عدد الأدمنز اللي اتحدّثوا."""
    try:
        client.call("setMyCommands", {"commands": _payload(STUDENT)})
    except TGError as e:
        log.warning("setMyCommands (default) failed: %s", e)
        return 0
    try:      # 2.7.0: قايمة إنجليزية للطلبة اللي لغتهم en
        client.call("setMyCommands", {"commands": _payload(STUDENT_EN), "language_code": "en"})
    except TGError as e:
        log.warning("setMyCommands (en) failed: %s", e)
    now_admins = {}
    for r in db.qa("SELECT user_id FROM admins"):
        now_admins[r[0]] = {p[0] for p in db.qa("SELECT perm FROM admin_perms WHERE user_id=?", (r[0],))}
    try:
        old = set(json.loads(db.get_setting("cmd_admins", "[]")))
    except ValueError:
        old = set()
    done = 0
    for uid, perms in now_admins.items():
        try:
            client.call("setMyCommands", {"commands": _payload(admin_commands(perms)),
                                          "scope": {"type": "chat", "chat_id": uid}})
            done += 1
        except TGError as e:
            log.warning("setMyCommands for admin failed: %s", e)
    for uid in old - set(now_admins):
        try:
            client.call("deleteMyCommands", {"scope": {"type": "chat", "chat_id": uid}})
        except TGError as e:
            log.warning("deleteMyCommands failed: %s", e)
    db.set_setting("cmd_admins", json.dumps(sorted(now_admins)))
    return done
