# -*- coding: utf-8 -*-
"""الحاجات اللي محتاجة ديسك السيرفر: لينك التحميل من برّه، النسخ المؤقتة، ضغط PDF، ملفات أكبر من 20 ميجا."""
import hashlib
import json
import logging
import os
import queue
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

from botkit import MAX_FILE_BYTES, TGError, b, esc, kb, size_text, urlb

log = logging.getLogger("outside")
HERE = Path(__file__).resolve().parent
SEND_LIMIT = 50 * 1024 * 1024          # أقصى ملف البوت يرفعه بنفسه
TELETHON_LIMIT = 2000 * 1024 * 1024
HOURS = ((1, "ساعة"), (24, "يوم"), (168, "أسبوع"))
INLINE = ("video/mp4", "video/webm", "audio/mpeg", "audio/mp4", "audio/ogg", "application/pdf", "image/jpeg", "image/png")


class Fail(Exception):
    pass


def is_pdf(f):
    return f["kind"] == "document" and (f["mime"] == "application/pdf" or f["name"].lower().endswith(".pdf"))


def mime_of(f):
    m = f["mime"] or {"video": "video/mp4", "audio": "audio/mpeg", "photo": "image/jpeg", "voice": "audio/ogg",
                      "animation": "video/mp4", "video_note": "video/mp4"}.get(f["kind"], "")
    if not m and f["name"].lower().endswith(".pdf"):
        m = "application/pdf"
    return m if m in INLINE else "application/octet-stream"


def download_name(f):
    name = re.sub(r"[\x00-\x1f\"<>:|?*/\\]", "_", f["name"]).strip(". ")[:100] or "file"
    if "." not in name:
        name += {"video/mp4": ".mp4", "audio/mpeg": ".mp3", "audio/ogg": ".ogg", "application/pdf": ".pdf",
                 "image/jpeg": ".jpg"}.get(mime_of(f), "")
    return name


def parse_range(header, size):
    """(start, end) شامل، None لو مفيش Range، أو False لو غلط."""
    if not header:
        return None
    m = re.match(r"^bytes=(\d*)-(\d*)$", header.strip())
    if not m or not (m.group(1) or m.group(2)):
        return False
    if m.group(1):
        a = int(m.group(1))
        z = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
    else:
        if not int(m.group(2)):
            return False
        a, z = max(0, size - int(m.group(2))), size - 1
    return (a, z) if a <= z and a < size else False


class Outside(object):
    def __init__(self, bot):
        self.bot = bot
        self.temp = bot.home / "temp"
        self.temp.mkdir(exist_ok=True)
        self.vendor = bot.cfg.get("vendor_dir") or str(bot.home / "vendor")
        if os.path.isdir(self.vendor) and self.vendor not in sys.path:
            sys.path.append(self.vendor)
        self.jobs = queue.Queue()
        self.pending = set()
        self.tl = None
        self.httpd = None
        threading.Thread(target=self._loop, name="jobs", daemon=True).start()

    # ------------------------------------------------ المكتبات
    def have(self, mod):
        return os.path.isdir(os.path.join(self.vendor, mod)) or bool(__import__("importlib.util").util.find_spec(mod))

    def env(self):
        e = dict(os.environ)
        e["PYTHONPATH"] = self.vendor
        return e

    def install(self, chat, packages):
        self.bot.chat.send(chat, "📦 بثبّت، ممكن ياخد كام دقيقة.")

        def fn():
            try:
                r = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
                                    "--no-cache-dir", "--upgrade", "--target", self.vendor] + packages,
                                   capture_output=True, text=True, timeout=600)
                ok, tail = r.returncode == 0, (r.stdout + r.stderr)[-600:]
            except (OSError, subprocess.SubprocessError) as ex:
                ok, tail = False, type(ex).__name__
            if ok and self.vendor not in sys.path:
                sys.path.append(self.vendor)
            __import__("importlib").invalidate_caches()
            self.bot.chat.send(chat, "✅ اتثبتت." if ok else "⛔ التثبيت فشل:\n<pre>%s</pre>" % esc(tail))
        threading.Thread(target=fn, name="pip", daemon=True).start()

    # ------------------------------------------------ النسخ المؤقتة
    def quota(self):
        return self.bot.db.get_int("quota_mb", 2048) * 1048576

    def used(self):
        return self.bot.db.one("SELECT COALESCE(SUM(size),0) s FROM temp")["s"]

    def cached(self, fid):
        r = self.bot.db.one("SELECT * FROM temp WHERE file=?", (fid,))
        return r["path"] if r and os.path.isfile(r["path"]) else None

    def forget(self, fid, links=True):
        r = self.bot.db.one("SELECT * FROM temp WHERE file=?", (fid,))
        if r:
            try:
                os.unlink(r["path"])
            except OSError:
                pass
            self.bot.db.run("DELETE FROM temp WHERE file=?", (fid,))
        if links:
            self.bot.db.run("DELETE FROM links WHERE file=?", (fid,))

    def clear(self):
        for r in self.bot.db.all("SELECT file FROM temp"):
            self.forget(r["file"], links=False)

    def make_room(self, need):
        if need > self.quota():
            raise Fail("الملف أكبر من مساحة المؤقت (%s). كبّرها من 📊 المساحة." % size_text(self.quota()))
        for r in self.bot.db.all("SELECT file FROM temp ORDER BY used_at"):
            if self.used() + need <= self.quota():
                break
            self.forget(r["file"], links=False)
        if shutil.disk_usage(str(self.temp)).free < need + 200 * 1048576:
            raise Fail("ديسك السيرفر مفيهوش مكان كفاية.")

    def fetch(self, f):
        """ينزّل الملف على السيرفر ويرجّع مساره (أو يرجّع النسخة الموجودة)."""
        path = self.cached(f["id"])
        if path:
            self.bot.db.run("UPDATE temp SET used_at=? WHERE file=?", (int(time.time()), f["id"]))
            return path
        size = f["size"] or 0
        self.make_room(size or MAX_FILE_BYTES)
        dest = self.temp / ("%d-%s.bin" % (f["id"], secrets.token_hex(4)))
        part = str(dest) + ".part"
        try:
            if size <= MAX_FILE_BYTES:
                try:
                    info = self.bot.client.call("getFile", {"file_id": f["file_id"]})
                    with open(part, "wb") as out:
                        self.bot.client.download_to(info["file_path"], out, MAX_FILE_BYTES)
                except TGError as e:
                    raise Fail("تليجرام ماقدرش ينزّل الملف (%s)." % e.code)
            else:
                self.telethon({"op": "download", "chat_id": f["chat_id"], "message_id": f["msg_id"], "dest": part,
                               "max_bytes": min(TELETHON_LIMIT, self.quota())})
            if not os.path.isfile(part) or (size and os.path.getsize(part) != size):
                raise Fail("الملف نزل ناقص، جرّب تاني.")
            os.replace(part, str(dest))
        finally:
            if os.path.exists(part):
                os.unlink(part)
        self.bot.db.run("INSERT OR REPLACE INTO temp(file,path,size,used_at) VALUES(?,?,?,?)",
                        (f["id"], str(dest), os.path.getsize(str(dest)), int(time.time())))
        return str(dest)

    # ------------------------------------------------ Telethon (أكبر من 20 ميجا)
    def big_problem(self):
        if not (self.bot.cfg.get("api_id") and self.bot.cfg.get("api_hash")):
            return "الملفات الأكبر من 20 ميجا محتاجة api_id و api_hash (من البوت المركزي)."
        if not self.have("telethon"):
            return "الملفات الأكبر من 20 ميجا محتاجة مكتبة Telethon (زرارها في 📊 المساحة)."
        return ""

    def telethon(self, cmd):
        import tl_worker
        why = self.big_problem()
        if why:
            raise Fail(why)
        try:
            if self.tl is None or not self.tl.alive():
                self.tl = tl_worker.Proc([sys.executable, str(HERE / "tl_child.py")], self.env())
                self.tl.send({"op": "init", "session": str(self.bot.home / "mtproto.session"),
                              "api_id": int(self.bot.cfg["api_id"]), "api_hash": str(self.bot.cfg["api_hash"]),
                              "token": self.bot.cfg["token"]})
                res = self.tl.recv(90)
                if not res.get("ok"):
                    raise Fail("Telethon ماعرفش يدخل (%s)." % res.get("error"))
            self.tl.send(cmd)
            res = self.tl.recv(1800, 600)
        except tl_worker.WorkerError as e:
            raise Fail(str(e))
        if not res.get("ok"):
            raise Fail("Telethon: %s" % res.get("error"))

    # ------------------------------------------------ طابور الشغل التقيل
    def submit(self, key, chat, fn):
        if key in self.pending:
            return False
        self.pending.add(key)
        self.jobs.put((key, chat, fn))
        return True

    def _loop(self):
        while True:
            key, chat, fn = self.jobs.get()
            try:
                fn()
            except Fail as e:
                if chat:
                    self.bot.chat.send(chat, "⛔ " + esc(str(e)))
            except Exception:
                log.exception("job failed")
                if chat:
                    self.bot.chat.send(chat, "⛔ حصل خطأ، جرّب تاني.")
            finally:
                self.pending.discard(key)

    # ------------------------------------------------ اللينكات
    def base_url(self):
        u = str(self.bot.cfg.get("web_public_url") or "").rstrip("/")
        return u if u.startswith(("https://", "http://")) else ""

    def make_link(self, f, mode, hours):
        tok = secrets.token_urlsafe(24)
        self.bot.db.run("INSERT INTO links(token_hash,file,mode,expires_at) VALUES(?,?,?,?)",
                        (hashlib.sha256(tok.encode()).hexdigest(), f["id"], mode, int(time.time()) + hours * 3600))
        return "%s/files/d/%s/%s" % (self.base_url(), tok, quote(download_name(f)))

    def lookup(self, tok):
        r = self.bot.db.one("SELECT * FROM links WHERE token_hash=?", (hashlib.sha256(tok.encode()).hexdigest(),))
        if not r or r["expires_at"] <= time.time():
            return None, None
        return r, self.bot.db.file(r["file"])

    def link_job(self, chat, f, mode, hours, label):
        def fn():
            self.fetch(f)
            url = self.make_link(f, mode, hours)
            text = "🌐 <b>%s</b>\nأي حد معاه اللينك يقدر %s لمدة %s.\n<code>%s</code>" % (
                esc(f["name"]), "يشاهد" if mode == "watch" else "يحمّل", label, esc(url))
            markup = [[urlb("افتح", url)]] if url.startswith("https://") else []
            self.bot.chat.send(chat, text, kb(*markup, [b("⛔ الغي لينكات الملف", "xr:%d" % f["id"])]))
        return fn

    # ------------------------------------------------ ضغط PDF
    def zip_job(self, uid, chat, f, level):
        def fn():
            if (f["size"] or 0) > 500 * 1024 * 1024:
                raise Fail("الملف أكبر من إن السيرفر يضغطه.")
            src = self.fetch(f)
            dst = str(self.temp / ("z-%s.pdf" % secrets.token_hex(4)))
            try:
                r = subprocess.run([sys.executable, str(HERE / "compress.py"), src, dst, level], capture_output=True,
                                   text=True, timeout=600, env=self.env())
                res = json.loads(r.stdout.strip().splitlines()[-1])
            except (OSError, subprocess.SubprocessError, ValueError, IndexError):
                res = {"ok": False, "error": "crash"}
            try:
                if not res.get("ok"):
                    why = {"no_gain": "الملف مضغوط أصلاً ومفيش توفير.", "password": "الملف عليه باسورد.",
                           "signed": "الملف متوقّع إلكترونياً فمش بنلمسه.", "broken": "الملف تالف."}
                    raise Fail(why.get(res.get("error"), "الضغط فشل (%s)." % res.get("error")))
                if res["after"] > SEND_LIMIT:
                    raise Fail("حتى بعد الضغط الملف أكبر من 50 ميجا.")
                name = re.sub(r"\.pdf$", "", f["name"], flags=re.I) + " (مضغوط).pdf"
                with open(dst, "rb") as fh:
                    data = fh.read()
                msg = self.bot.client.call("sendDocument", {"chat_id": chat, "caption": "%s\n%s ← %s" % (
                    name[:200], size_text(res["after"]), size_text(res["before"]))},
                    files={"document": (name, data, "application/pdf")}, timeout=300, retries=1)
                doc = msg["document"]
                nid = self.bot.db.add_file(f["folder"], uid, dict(
                    name=name, kind="document", file_id=doc["file_id"], unique=doc.get("file_unique_id", ""),
                    size=doc.get("file_size") or res["after"], mime="application/pdf", chat_id=chat,
                    msg_id=msg["message_id"]))
                self.bot.chat.send(chat, "✅ النسخة المضغوطة اتحفظت جنب الأصل. راجع الصور بعينك.",
                                   kb([b("⚙️ خيارات", "f:%d" % nid)]))
            except TGError as e:
                raise Fail("تليجرام رفض الملف (%s)." % e.code)
            finally:
                if os.path.exists(dst):
                    os.unlink(dst)
        return fn

    # ------------------------------------------------ الأزرار
    def space_screen(self, chat, msg):
        db = self.bot.db
        s = db.one("SELECT COUNT(*) n, COALESCE(SUM(size),0) s FROM files")
        links = db.one("SELECT COUNT(*) n FROM links WHERE expires_at>?", (int(time.time()),))["n"]
        big = db.all("SELECT * FROM files ORDER BY size DESC LIMIT 3")
        text = ("📊 <b>المساحة</b>\n\n📚 المكتبة: %d ملف (%s)\nمتخزنين على تليجرام، مش واخدين من السيرفر.\n\n"
                "💽 المؤقت على السيرفر: %s من %s\n🌐 لينكات شغالة: %d") % (
                    s["n"], size_text(s["s"]), size_text(self.used()), size_text(self.quota()), links)
        rows = [[b("%s %d ج" % ("✅" if self.bot.db.get_int("quota_mb", 2048) == g * 1024 else "", g),
                   "sq:%d" % (g * 1024)) for g in (1, 2, 5, 8)],
                [b("🧹 فضّي المؤقت", "sc"), b("⛔ الغي كل اللينكات", "sx")]]
        if self.bot.cfg.get("api_id") and not self.have("telethon"):
            rows.append([b("📦 ثبّت Telethon (ملفات كبيرة)", "it")])
        if not (self.have("pikepdf") and self.have("PIL")):
            rows.append([b("📦 ثبّت ضغط PDF", "ip")])
        rows += [[b("🔝 %s · %s" % (size_text(f["size"]), f["name"][:30]), "f:%d" % f["id"])] for f in big]
        rows.append([b("🏠", "hm")])
        self.bot.chat.show(chat, msg, text, kb(*rows))

    def on_button(self, uid, chat, msg, act, n):
        """أزرار الأدمن الخاصة بالملف ده (الصلاحية اتفحصت قبلها)."""
        db = self.bot.db
        if act == "sp":
            return self.space_screen(chat, msg)
        if act == "sq" and n[0] in (1024, 2048, 5120, 8192):
            db.set("quota_mb", n[0])
        elif act == "sc":
            self.clear()
        elif act == "sx":
            db.run("DELETE FROM links")
        elif act == "it":
            return self.install(chat, ["telethon==1.46.0", "cryptg==0.6.1"])
        elif act == "ip":
            return self.install(chat, ["pikepdf==10.18.5", "Pillow"])
        else:
            f = db.file(n[0]) if n else None
            if not f:
                return
            if act == "x":
                if not self.base_url():
                    return self.bot.chat.send(chat, "⛔ مفيش عنوان ويب للسيرفر (web_public_url).")
                if (f["size"] or 0) > MAX_FILE_BYTES and self.big_problem():
                    return self.bot.chat.send(chat, "⛔ " + esc(self.big_problem()))
                return self.bot.chat.show(chat, msg, "🌐 <b>%s</b>\nعاوز اللي معاه اللينك يعمل إيه؟" % esc(f["name"]),
                                          kb([b("⬇️ يحمّل", "xm:%d:0" % f["id"]), b("▶️ يشاهد", "xm:%d:1" % f["id"])],
                                             [b("⛔ الغي لينكاته", "xr:%d" % f["id"]), b("⬅️ رجوع", "f:%d" % f["id"])]))
            if act == "xm":
                return self.bot.chat.show(chat, msg, "لمدة قد إيه؟", kb(
                    [b(label, "xg:%d:%d:%d" % (f["id"], n[1], h)) for h, label in HOURS], [b("⬅️ رجوع", "x:%d" % f["id"])]))
            if act == "xg" and n[2] in dict(HOURS):
                mode = "watch" if n[1] else "download"
                self.submit(("link", f["id"], mode, n[2]), chat, self.link_job(chat, f, mode, n[2], dict(HOURS)[n[2]]))
                return self.bot.chat.show(chat, msg, "⏳ بجهّز اللينك…")
            if act == "xr":
                db.run("DELETE FROM links WHERE file=?", (f["id"],))
                return self.bot.chat.send(chat, "⛔ لينكات «%s» اتلغت." % esc(f["name"]))
            if act == "zp" and is_pdf(f):
                if not (self.have("pikepdf") and self.have("PIL")):
                    return self.bot.chat.send(chat, "ثبّت ضغط PDF الأول من 📊 المساحة.")
                return self.bot.chat.show(chat, msg, "🗜 <b>%s</b>\nمستوى الضغط؟ الأصل مش بيتغير." % esc(f["name"]), kb(
                    [b("متوازن", "zl:%d:0" % f["id"]), b("قوي", "zl:%d:1" % f["id"])], [b("⬅️ رجوع", "f:%d" % f["id"])]))
            if act == "zl":
                self.submit(("zip", f["id"]), chat, self.zip_job(uid, chat, f, "strong" if n[1] else "balanced"))
                return self.bot.chat.show(chat, msg, "⏳ بضغط الملف…")
            return
        return self.space_screen(chat, msg)

    # ------------------------------------------------ سيرفر التحميل
    def start_web(self):
        port = self.bot.cfg.get("web_port") or os.environ.get("BLUEMED_WEB_PORT")
        if not port:
            return
        try:
            self.httpd = ThreadingHTTPServer((self.bot.cfg.get("web_host") or "127.0.0.1", int(port)), _handler(self))
        except OSError:
            log.exception("web server could not start")
            return
        threading.Thread(target=self.httpd.serve_forever, name="web", daemon=True).start()


def _handler(out):
    slots = threading.BoundedSemaphore(8)

    class H(BaseHTTPRequestHandler):
        server_version = "FILES"
        timeout = 60

        def log_message(self, *a):
            pass

        def _plain(self, code, text="", headers=()):
            body = text.encode("utf-8")
            self.send_response(code)
            for k, v in headers:
                self.send_header(k, v)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            parts = self.path.split("?")[0].split("/")
            if len(parts) < 4 or parts[1] != "files" or parts[2] != "d":
                return self._plain(404, "مش موجود")
            if not slots.acquire(False):
                return self._plain(503, "السيرفر مشغول، جرّب بعد شوية", [("Retry-After", "10")])
            try:
                self._send(parts[3])
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass
            except Exception:
                log.exception("download failed")
            finally:
                slots.release()

        def _send(self, tok):
            link, f = out.lookup(tok)
            if not f:
                return self._plain(410, "اللينك ده خلص أو اتلغى.")
            path = out.cached(f["id"])
            if not path:
                out.submit(("cache", f["id"]), None, lambda: out.fetch(f))
                return self._plain(503, "الملف بيتجهز، حدّث الصفحة بعد دقيقة.", [("Retry-After", "30")])
            with open(path, "rb") as fh:
                size = os.fstat(fh.fileno()).st_size
                r = parse_range(self.headers.get("Range"), size)
                if r is False:
                    return self._plain(416, "", [("Content-Range", "bytes */%d" % size)])
                a, z = r if r else (0, size - 1)
                mime = mime_of(f)
                disp = "inline" if link["mode"] == "watch" and mime in INLINE else "attachment"
                self.send_response(206 if r else 200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(z - a + 1))
                if r:
                    self.send_header("Content-Range", "bytes %d-%d/%d" % (a, z, size))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Disposition", "%s; filename*=UTF-8''%s" % (disp, quote(download_name(f))))
                self.send_header("Cache-Control", "private, no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                if self.command == "HEAD":
                    return
                fh.seek(a)
                left = z - a + 1
                while left > 0:
                    chunk = fh.read(min(262144, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)

    return H
