# -*- coding: utf-8 -*-
"""بوت الملفات (للأدمنز بس): ابعت ملف → ارفع على طول أو اختار فولدر.

الملفات نفسها متخزنة على تليجرام (file_id)، فمابتاخدش مساحة من السيرفر. المساحة الوحيدة على السيرفر
هي النسخ المؤقتة للينكات «التحميل من برّه» وليها حد."""
import json
import logging
import os
import secrets
import signal
import sqlite3
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "hubapp"))

from botkit import Chat, Client, TGError, b, esc, kb, poll, read_json, size_text, urlb  # noqa: E402
import store  # noqa: E402
import outside  # noqa: E402

log = logging.getLogger("files")
PAGE = 8
ALBUM_WAIT = 1.5
ICON = {"document": "📄", "video": "🎬", "audio": "🎧", "voice": "🎙", "photo": "🖼", "animation": "🎞",
        "video_note": "⏺"}
SEND = {"document": "sendDocument", "video": "sendVideo", "audio": "sendAudio", "voice": "sendVoice",
        "photo": "sendPhoto", "animation": "sendAnimation", "video_note": "sendVideoNote"}


def media_of(m):
    """(kind, obj) للملف اللي في الرسالة، أو None."""
    for kind in ("animation", "document", "video", "audio", "voice", "video_note"):
        if m.get(kind):
            return kind, m[kind]
    if m.get("photo"):
        return "photo", m["photo"][-1]
    return None


class FilesBot(object):
    def __init__(self, home, cfg, client):
        self.home = Path(home)
        self.cfg = cfg
        self.chat = Chat(client)
        self.client = client
        self.db = store.Store(self.home / "files.db")
        self.out = outside.Outside(self)
        self.states = {}          # uid -> dict (مستني اسم / بحث)
        self.batches = {}         # bid -> dict(uid, chat, files, timer)
        self.open_batch = {}      # uid -> bid لسه بيتجمّع
        self.last_folder = {}     # uid -> folder id
        self._bid = 0
        self.lock = threading.RLock()
        self.username = ""
        self.stop = threading.Event()

    # ------------------------------------------------ الصلاحيات
    def is_admin(self, uid):
        """المالك + أي أدمن في بوت الأسئلة الأساسي (بتتقرا من قاعدته، فالتغيير بيظهر على طول)."""
        if uid in self.cfg.get("owner_ids", []):
            return True
        main_db = self.cfg.get("main_db")
        if not main_db or not os.path.exists(main_db):
            return False
        try:
            c = sqlite3.connect("file:%s?mode=ro" % main_db, uri=True, timeout=5)
            try:
                return c.execute("SELECT 1 FROM admins WHERE user_id=?", (uid,)).fetchone() is not None
            finally:
                c.close()
        except sqlite3.Error:
            log.exception("admin check failed")
            return False

    def team(self):
        return self.cfg.get("team_name") or "مكتبة الملفات"

    # ------------------------------------------------ الاستقبال
    def on_update(self, u):
        with self.lock:
            if "callback_query" in u:
                self.on_button(u["callback_query"])
            elif "message" in u:
                self.on_message(u["message"])

    def on_message(self, m):
        user = m.get("from") or {}
        uid = user.get("id")
        if not uid or user.get("is_bot") or m["chat"].get("type") != "private":
            return
        chat = m["chat"]["id"]
        text = (m.get("text") or "").strip()
        if text == "/id":
            return self.chat.send(chat, "الـ ID بتاعك: <code>%d</code>" % uid)
        if not self.is_admin(uid):
            return self.chat.send(chat, "البوت ده للأدمنز بس.")
        self.db.touch(uid, user.get("first_name", ""))
        got = media_of(m)
        if got:
            return self.on_file(uid, chat, m, *got)
        if not text:
            return
        if text.startswith("/"):
            self.states.pop(uid, None)
            cmd, _, arg = text.partition(" ")
            cmd = cmd.split("@")[0]
            return self.home_screen(uid, chat)
        st = self.states.pop(uid, None)
        if st:
            return self.on_text(uid, chat, st, text)
        return self.search(uid, chat, text)

    # ------------------------------------------------ الشاشة الرئيسية
    def home_kb(self, uid):
        return kb([b("📂 الملفات", "br:0:0"), b("🔎 بحث", "sr")], [b("➕ فولدر جديد", "nf:0"), b("📊 المساحة", "sp")])

    def home_screen(self, uid, chat, msg=None):
        self.chat.show(chat, msg, "📚 <b>%s</b>\nابعت أو حوّل أي ملف أو فيديو وأنا أحفظه." % esc(self.team()),
                       self.home_kb(uid))

    # ------------------------------------------------ الرفع
    def on_file(self, uid, chat, m, kind, obj):
        name = obj.get("file_name") or (m.get("caption") or "").strip().split("\n")[0][:80] \
            or "%s %s" % ({"video": "فيديو", "photo": "صورة", "voice": "تسجيل"}.get(kind, "ملف"),
                          time.strftime("%Y-%m-%d %H.%M"))
        item = dict(name=name, kind=kind, file_id=obj["file_id"], unique=obj.get("file_unique_id", ""),
                    size=obj.get("file_size") or 0, mime=obj.get("mime_type", ""), chat_id=chat,
                    msg_id=m.get("message_id"))
        bid = self.open_batch.get(uid)
        batch = self.batches.get(bid)
        if not batch:
            self._bid += 1
            bid = self._bid
            batch = self.batches[bid] = dict(uid=uid, chat=chat, files=[], timer=None)
            self.open_batch[uid] = bid
        batch["files"].append(item)
        if batch["timer"]:
            batch["timer"].cancel()
        batch["timer"] = threading.Timer(ALBUM_WAIT, self.ask_where, (bid,))
        batch["timer"].daemon = True
        batch["timer"].start()

    def ask_where(self, bid):
        with self.lock:
            batch = self.batches.get(bid)
            if not batch or self.open_batch.get(batch["uid"]) != bid:
                return
            del self.open_batch[batch["uid"]]
            files = batch["files"]
            head = "📥 <b>%s</b>" % esc(files[0]["name"]) if len(files) == 1 else "📥 <b>%d ملفات</b>" % len(files)
            rows = [[b("⬆️ ارفع على طول", "up:%d:0" % bid)], [b("📁 في فولدر", "pk:%d:0" % bid)]]
            last = self.db.folder(self.last_folder.get(batch["uid"], 0))
            if last:
                rows.insert(1, [b("⭐ %s" % last["name"][:40], "up:%d:%d" % (bid, last["id"]))])
            rows.append([b("✖️ إلغاء", "cx:%d" % bid)])
            self.chat.send(batch["chat"], "%s\n%s\nأحطه فين؟" % (head, size_text(sum(f["size"] for f in files))),
                           kb(*rows))

    def upload(self, uid, chat, msg, bid, folder):
        batch = self.batches.get(bid)
        if not batch or batch["uid"] != uid:
            return self.chat.show(chat, msg, "الرفع ده قديم، ابعت الملف تاني.")
        if folder and not self.db.folder(folder):
            folder = 0
        self.batches.pop(bid)
        added, dup, ids = 0, 0, []
        for f in batch["files"]:
            if f["unique"] and self.db.one("SELECT 1 FROM files WHERE folder=? AND unique_id=?", (folder, f["unique"])):
                dup += 1
                continue
            ids.append(self.db.add_file(folder, uid, f))
            added += 1
        if folder:
            self.last_folder[uid] = folder
        text = "✅ اترفع %s في <b>%s</b>" % ("الملف" if added == 1 else "%d ملفات" % added, esc(self.db.path(folder)))
        if dup:
            text += "\n(%d موجود قبل كده فماتكررش)" % dup
        rows = [[b("📂 افتح الفولدر", "br:%d:0" % folder)]]
        if len(ids) == 1:
            rows.append([b("✏️ غيّر الاسم", "rf:%d" % ids[0]), b("⚙️ خيارات", "f:%d" % ids[0])])
        self.chat.show(chat, msg, text, kb(*rows))

    def pick(self, uid, chat, msg, bid, folder):
        if bid not in self.batches:
            return self.chat.show(chat, msg, "الرفع ده قديم، ابعت الملف تاني.")
        rows = [[b("✅ ارفع هنا", "up:%d:%d" % (bid, folder))]]
        rows += [[b("📁 " + d["name"][:50], "pk:%d:%d" % (bid, d["id"]))] for d in self.db.children(folder)[:60]]
        rows.append([b("➕ فولدر جديد هنا", "pn:%d:%d" % (bid, folder))])
        if folder:
            rows.append([b("⬅️ رجوع", "pk:%d:%d" % (bid, self.db.folder(folder)["parent"]))])
        rows.append([b("✖️ إلغاء", "cx:%d" % bid)])
        self.chat.show(chat, msg, "📁 اختار المكان\nإنت في: <b>%s</b>" % esc(self.db.path(folder)), kb(*rows))

    # ------------------------------------------------ التصفح
    def folder_screen(self, uid, chat, msg, folder, page=0):
        if folder and not self.db.folder(folder):
            folder = 0
        items = [("d", d) for d in self.db.children(folder)] + [("f", f) for f in self.db.files(folder)]
        pages = max(1, (len(items) + PAGE - 1) // PAGE)
        page = min(max(page, 0), pages - 1)
        rows = []
        for kind, x in items[page * PAGE:(page + 1) * PAGE]:
            if kind == "d":
                rows.append([b("📁 " + x["name"][:50], "br:%d:0" % x["id"])])
            else:
                rows.append([b("%s %s" % (ICON[x["kind"]], x["name"][:50]), "f:%d" % x["id"])])
        if pages > 1:
            rows.append([b("◀️", "br:%d:%d" % (folder, (page - 1) % pages)), b("%d/%d" % (page + 1, pages), "no"),
                         b("▶️", "br:%d:%d" % (folder, (page + 1) % pages))])
        rows.append([b("➕ فولدر", "nf:%d" % folder)] + ([b("⚙️ الفولدر", "fo:%d" % folder)] if folder else []))
        back = [b("⬅️ رجوع", "br:%d:0" % self.db.folder(folder)["parent"])] if folder else []
        rows.append(back + [b("🏠", "hm")])
        text = "📂 <b>%s</b>" % esc(self.db.path(folder))
        if not items:
            text += "\nفاضي لسه. ابعت ملف واختار المكان ده."
        self.chat.show(chat, msg, text, kb(*rows))

    def folder_options(self, uid, chat, msg, folder):
        d = self.db.folder(folder)
        if not d:
            return self.folder_screen(uid, chat, msg, 0)
        self.chat.show(chat, msg, "⚙️ <b>%s</b>" % esc(self.db.path(folder)),
                       kb([b("✏️ اسم", "rd:%d" % folder), b("📦 انقل", "md:%d:0" % folder)],
                          [b("🗑 امسح", "dd:%d" % folder)], [b("⬅️ رجوع", "br:%d:0" % folder)]))

    def file_screen(self, uid, chat, msg, f):
        rows = [[b("⬇️ هات الملف", "gt:%d" % f["id"])], [b("✏️ اسم", "rf:%d" % f["id"]), b("📦 انقل", "mf:%d:0" % f["id"])],
                [b("🌐 لينك تحميل من برّه", "x:%d" % f["id"])]]
        if outside.is_pdf(f):
            rows.append([b("🗜 اضغط PDF", "zp:%d" % f["id"])])
        rows.append([b("🗑 امسح", "df:%d" % f["id"]), b("⬅️ رجوع", "br:%d:0" % f["folder"])])
        self.chat.show(chat, msg, "%s <b>%s</b>\n📁 %s\n%s" % (
            ICON[f["kind"]], esc(f["name"]), esc(self.db.path(f["folder"])), size_text(f["size"])), kb(*rows))

    def deliver(self, chat, f):
        field = f["kind"]
        p = {"chat_id": chat, field: f["file_id"]}
        if field != "video_note":
            p["caption"] = f["name"][:1000]
        if self.chat.call(SEND[field], p) is None:
            return self.chat.send(chat, "⛔ تليجرام ماقدرش يبعت الملف.")

    def search(self, uid, chat, text):
        like = "%" + text.replace("\\", "").replace("%", "").replace("_", "") + "%"
        hits = self.db.all("SELECT * FROM files WHERE name LIKE ? ORDER BY id DESC LIMIT 20", (like,))
        rows = [[b("%s %s" % (ICON[f["kind"]], f["name"][:50]), "f:%d" % f["id"])] for f in hits]
        rows.append([b("🏠", "hm")])
        self.chat.send(chat, "🔎 %s" % ("نتايج «%s»" % esc(text[:40]) if hits else "مفيش ملف بالاسم ده."), kb(*rows))

    # ------------------------------------------------ النقل
    def move_screen(self, uid, chat, msg, what, item, at):
        """what: 'f' ملف أو 'd' فولدر. at: المكان اللي بنتصفحه."""
        banned = self.db.subtree(item) if what == "d" else set()
        rows = [[b("✅ انقل هنا", "go%s:%d:%d" % (what, item, at))]]
        rows += [[b("📁 " + d["name"][:50], "m%s:%d:%d" % (what, item, d["id"]))]
                 for d in self.db.children(at)[:60] if d["id"] not in banned]
        if at:
            rows.append([b("⬅️ رجوع", "m%s:%d:%d" % (what, item, self.db.folder(at)["parent"]))])
        rows.append([b("✖️ إلغاء", "f:%d" % item if what == "f" else "fo:%d" % item)])
        self.chat.show(chat, msg, "📦 انقل لفين؟\nإنت في: <b>%s</b>" % esc(self.db.path(at)), kb(*rows))

    # ------------------------------------------------ النصوص المطلوبة
    def ask(self, uid, chat, msg, question, **state):
        self.states[uid] = state
        self.chat.show(chat, msg, question + "\n<i>للإلغاء ابعت /menu</i>")

    def on_text(self, uid, chat, st, text):
        k = st["k"]
        if k == "search":
            return self.search(uid, chat, text)
        name = " ".join(text.split())[:80]
        if k in ("newf", "newp"):
            parent = st["parent"] if not st["parent"] or self.db.folder(st["parent"]) else 0
            fid = self.db.add_folder(parent, name)
            if k == "newp":
                return self.pick(uid, chat, None, st["bid"], fid)
            return self.folder_screen(uid, chat, None, fid)
        if k == "rnf":
            self.db.run("UPDATE files SET name=? WHERE id=?", (name, st["id"]))
            f = self.db.file(st["id"])
            return self.file_screen(uid, chat, None, f) if f else None
        if k == "rnd":
            self.db.run("UPDATE folders SET name=? WHERE id=?", (name, st["id"]))
            return self.folder_options(uid, chat, None, st["id"])

    # ------------------------------------------------ الأزرار
    def on_button(self, cq):
        uid = cq["from"]["id"]
        msg = cq.get("message") or {}
        chat = (msg.get("chat") or {}).get("id", uid)
        mid = msg.get("message_id")
        self.chat.answer(cq["id"])
        if (msg.get("chat") or {}).get("type", "private") != "private" or not self.is_admin(uid):
            return
        parts = (cq.get("data") or "").split(":")
        act = parts[0]
        try:
            n = [int(x) for x in parts[1:]]
        except ValueError:
            return
        self.states.pop(uid, None)
        if act == "hm":
            return self.home_screen(uid, chat, mid)
        if act == "br":
            return self.folder_screen(uid, chat, mid, n[0], n[1])
        if act == "sr":
            return self.ask(uid, chat, mid, "🔎 اكتب اسم الملف:", k="search")
        if act in ("f", "gt"):
            f = self.db.file(n[0])
            if not f:
                return self.chat.send(chat, "الملف ده مش موجود.", self.home_kb(uid))
            return self.deliver(chat, f) if act == "gt" else self.file_screen(uid, chat, mid, f)
        if act == "up":
            return self.upload(uid, chat, mid, n[0], n[1])
        if act == "pk":
            return self.pick(uid, chat, mid, n[0], n[1])
        if act == "pn":
            return self.ask(uid, chat, mid, "➕ اكتب اسم الفولدر الجديد:", k="newp", bid=n[0], parent=n[1])
        if act == "cx":
            self.batches.pop(n[0], None)
            return self.chat.show(chat, mid, "تمام، لغيت.")
        if act == "nf":
            return self.ask(uid, chat, mid, "➕ اكتب اسم الفولدر الجديد:", k="newf", parent=n[0])
        if act == "rf":
            return self.ask(uid, chat, mid, "✏️ اكتب الاسم الجديد للملف:", k="rnf", id=n[0])
        if act == "rd":
            return self.ask(uid, chat, mid, "✏️ اكتب الاسم الجديد للفولدر:", k="rnd", id=n[0])
        if act == "fo":
            return self.folder_options(uid, chat, mid, n[0])
        if act in ("mf", "md"):
            exists = self.db.file(n[0]) if act == "mf" else self.db.folder(n[0])
            if not exists or (n[1] and not self.db.folder(n[1])):
                return self.folder_screen(uid, chat, mid, 0)
            return self.move_screen(uid, chat, mid, act[1], n[0], n[1])
        if act == "gof":
            if self.db.file(n[0]) and (not n[1] or self.db.folder(n[1])):
                self.db.run("UPDATE files SET folder=? WHERE id=?", (n[1], n[0]))
                return self.folder_screen(uid, chat, mid, n[1])
            return
        if act == "god":
            if self.db.folder(n[0]) and (not n[1] or self.db.folder(n[1])) and n[1] not in self.db.subtree(n[0]):
                self.db.run("UPDATE folders SET parent=? WHERE id=?", (n[1], n[0]))
                return self.folder_screen(uid, chat, mid, n[0])
            return
        if act == "df":
            f = self.db.file(n[0])
            if not f:
                return
            return self.chat.show(chat, mid, "🗑 تمسح <b>%s</b>؟" % esc(f["name"]),
                                  kb([b("أيوه امسح", "Df:%d" % f["id"]), b("لأ", "f:%d" % f["id"])]))
        if act == "Df":
            f = self.db.file(n[0])
            if f:
                self.out.forget(f["id"])
                self.db.run("DELETE FROM files WHERE id=?", (f["id"],))
                return self.folder_screen(uid, chat, mid, f["folder"])
            return
        if act == "dd":
            d = self.db.folder(n[0])
            if not d:
                return
            tree = self.db.subtree(n[0])
            count = sum(len(self.db.files(x)) for x in tree)
            return self.chat.show(chat, mid, "🗑 تمسح <b>%s</b>؟\nهيتمسح معاه %d ملف و%d فولدر جواه. مفيش تراجع." % (
                esc(d["name"]), count, len(tree) - 1),
                kb([b("أيوه امسح الكل", "Dd:%d" % n[0]), b("لأ", "fo:%d" % n[0])]))
        if act == "Dd":
            d = self.db.folder(n[0])
            if not d:
                return
            for x in self.db.subtree(n[0]):
                for f in self.db.files(x):
                    self.out.forget(f["id"])
                self.db.run("DELETE FROM files WHERE folder=?", (x,))
                self.db.run("DELETE FROM folders WHERE id=?", (x,))
            return self.folder_screen(uid, chat, mid, d["parent"])
        return self.out.on_button(uid, chat, mid, act, n)


def main():
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(levelname)s %(name)s: %(message)s")
    home = Path(os.environ["BLUEMED_HOME"])
    cfg = read_json(home / "bot_config.json")
    if not cfg or not cfg.get("token"):
        raise SystemExit("مفيش bot_config.json في " + str(home))
    client = Client(cfg["token"], cfg.get("api_base") or "https://api.telegram.org")
    me = client.call("getMe")
    bot = FilesBot(home, cfg, client)
    bot.username = me.get("username", "")
    client.call("deleteWebhook", {"drop_pending_updates": False})
    try:
        client.call("setMyCommands", {"commands": [{"command": "menu", "description": "القايمة"}]})
    except TGError:
        pass
    bot.out.start_web()
    signal.signal(signal.SIGTERM, lambda *_: (bot.stop.set(), os._exit(0)))
    print("✅ بوت الملفات شغال: @%s" % bot.username, flush=True)
    poll(client, bot.on_update, bot.stop)


if __name__ == "__main__":
    main()
