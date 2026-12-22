# -*- coding: utf-8 -*-
"""ربط بوت الأسئلة الأساسي بالمشغّل المركزي (3.0)."""
import json
import os
import re
from pathlib import Path

from util import esc


def _root():
    r = os.environ.get("BLUEMED_ROOT")
    return Path(r) if r else None


def _read(name):
    r = _root()
    try:
        return json.loads((r / "hub" / name).read_text("utf-8")) if r else None
    except (OSError, ValueError):
        return None


def command(ctx, ev, args):
    token = args.strip()
    root = _root()
    if token:
        ctx.delete(ev.chat_id, ev.msg_id if ev.msg_id else (ev.raw or {}).get("message_id"))
    if root is None:
        ev.send("البوت مش شغال من المشغّل المركزي.")
        return
    if not token:
        hub = _read("hub.json") or {}
        if hub.get("username"):
            ev.send("🎛 البوت المركزي: @%s" % esc(hub["username"]))
        else:
            ev.send("🎛 عشان تشغّل البوت المركزي:\n1. اعمل بوت جديد من @BotFather.\n"
                    "2. ابعت هنا: <code>/hub التوكن</code>\n(هامسح الرسالة على طول)")
        return
    if not re.match(r"^\d{3,}:[A-Za-z0-9_-]{20,}$", token):
        ev.send("⛔ شكل التوكن غلط. انسخه من BotFather زي ما هو.")
        return
    if token == ctx.cfg.get("token"):
        ev.send("⛔ ده توكن البوت ده نفسه. اعمل بوت جديد للمركزي.")
        return
    d = root / "hub"
    d.mkdir(exist_ok=True)
    fd = os.open(str(d / "request.json"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"token": token, "owner": ev.user_id, "chat": ev.chat_id}, f)
    ev.send("⏳ بشغّل البوت المركزي…")


def redirect_video(ev):
    for b in _read("bots.json") or []:
        if b.get("type") == "files" and b.get("username"):
            ev.send("🎬 الفيديوهات والملفات بقت في بوت الملفات: @%s\nحوّله الملف هناك." % esc(b["username"]))
            return True
    return False
