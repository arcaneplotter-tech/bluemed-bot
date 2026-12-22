# -*- coding: utf-8 -*-
"""عملية Telethon الفرعية: تنزيل ورفع ملفات بس (receive_updates=False).

الأوامر سطر JSON على stdin، والرد سطر JSON على stdout. التوكن وapi_hash بييجوا في أمر init
(مش في argv ولا متغيرات البيئة)، ومفيش أي سر بيتطبع."""
import asyncio
import json
import os
import sys


def out(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


async def handle(state, cmd):
    op = cmd.get("op")
    if op == "init":
        from telethon import TelegramClient
        os.umask(0o077)
        client = TelegramClient(cmd["session"], int(cmd["api_id"]), cmd["api_hash"], receive_updates=False)
        await client.start(bot_token=cmd["token"])
        state["c"] = client
        return {"ok": True}
    client = state["c"]
    if op == "ping":
        me = await client.get_me()
        return {"ok": True, "username": me.username}
    from telethon.tl.types import PeerChannel
    chat = int(cmd["chat_id"])
    peer = PeerChannel(int(str(chat)[4:])) if str(chat).startswith("-100") else chat
    if op == "download":
        # رسايل الخاص أرقامها عامة لحساب البوت، فبتتجاب من غير peer
        msg = await client.get_messages(peer if chat < 0 else None, ids=int(cmd["message_id"]))
        if msg is None or msg.file is None:
            return {"ok": False, "error": "no_file"}
        if (msg.file.size or 0) > cmd["max_bytes"]:
            return {"ok": False, "error": "too_large"}
        await client.download_media(msg, file=cmd["dest"])
        return {"ok": True}
    if op == "upload":
        msg = await client.send_file(peer, cmd["path"], caption=cmd.get("caption") or "", force_document=True,
                                     reply_to=cmd.get("topic") or None,
                                     attributes=_name_attr(cmd["name"]))
        return {"ok": True, "message_id": msg.id}
    return {"ok": False, "error": "unknown_op"}


def _name_attr(name):
    from telethon.tl.types import DocumentAttributeFilename
    return [DocumentAttributeFilename(name)]


async def main():
    state = {}
    loop = asyncio.get_running_loop()
    while True:
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:
            break
        try:
            cmd = json.loads(line)
            if cmd.get("op") == "exit":
                break
            out(await handle(state, cmd))
        except Exception as e:          # noqa: النوع بس، من غير رسالة ممكن فيها سر
            out({"ok": False, "error": type(e).__name__})
    if state.get("c"):
        await state["c"].disconnect()


if __name__ == "__main__":
    asyncio.run(main())
