# -*- coding: utf-8 -*-
"""BLUE MED Questions Bot v2 — نقطة الدخول.  التشغيل:  python surgery_bot.py
أول مرة بدون توكن:  python surgery_bot.py --setup   (أو عدّل bot_config.json)"""
import json
import logging
import queue
import secrets
import shutil
import signal
import sys
import threading
import time
from collections import deque
from contextlib import nullcontext

import admin
import adminx
import backup
import commands_menu
import config
import db
import health
import importer
import learn
import profileui  # noqa: F401 (بيسجّل شاشات أسئلة الملف الشخصي)
import quiz
from plugins import registry
import settingsui  # noqa: F401 (بيسجّل شاشات الإعدادات)
import selfcheck
import tree
from tg import Client, Job, SendQueue, TGError
from ui import Ctx, Ev
from ui import b, kb, mk_token
from util import esc, now

log = logging.getLogger("bot")

HELP = ("<b>إزاي تستخدم البوت</b>\n"
        "/menu — القائمة الرئيسية\n/stats — إحصائياتك\n/search كلمة — دوّر على سؤال\n"
        "/cancel — وقّف اللي إنت فيه\n\n"
        "بنكي الخاص: من القائمة تقدر ترفع أسئلتك إنت (لحد 400) ومش بتظهر لباقي الطلبة.")
ALLOWED_UPDATES = ["message", "callback_query", "my_chat_member"]


# ------------------------------------------------------------ الصيانة الدورية
def maintenance_once(ctx_for_hooks=None):
    with db.shared():
        ttl = db.get_int("answer_ttl_days", 7)
        cutoff = now() - ttl * 86400
        n = db.ex("DELETE FROM answers WHERE answered_at<?", (cutoff,)).rowcount
        db.ex("DELETE FROM callback_tokens WHERE expires_at<?", (now(),))
        db.ex("""DELETE FROM session_items WHERE session_id IN
                 (SELECT id FROM sessions WHERE status='closed' AND closed_at<?)""", (cutoff,))
        db.ex("""DELETE FROM pending_choices WHERE session_id IN (SELECT id FROM sessions WHERE status<>'open')""")
        old = [r[0] for r in db.qa("SELECT id FROM import_batches WHERE status='preview' AND created_at<?", (now() - 7 * 86400,))]
        for bid in old:
            db.ex("UPDATE import_batches SET status='expired' WHERE id=?", (bid,))
            db.ex("UPDATE import_rows SET data=NULL WHERE batch_id=?", (bid,))
            shutil.rmtree(str(importer._tmp_dir(bid)), ignore_errors=True)
        for bid in [r[0] for r in db.qa("SELECT id FROM import_batches WHERE status='failed' AND created_at<?", (now() - 7 * 86400,))]:
            shutil.rmtree(str(importer._tmp_dir(bid)), ignore_errors=True)    # م15: صور دفعة فشلت (محتفظ بيها أسبوع)
        db.ex("DELETE FROM daily_stats WHERE day<?", (learn.cairo_day() - 120,))
        quiz.finalize_stale()
        quiz.close_empty_sessions()
        try:
            import pdfbot
            if pdfbot.pdfexport is not None:
                pdfbot.prune()
        except Exception:
            log.exception("pdf cache prune failed")
        try:
            import web
            web.prune()
        except Exception:
            log.exception("web sessions prune failed")
        if ctx_for_hooks:
            registry.hook(ctx_for_hooks, "maintenance", ctx_for_hooks)
        return n


def weekly_once(ctx):
    """تقرير أسبوعي للأدمن (الجمعة بعد 10 صباحاً بتوقيت القاهرة)، مرة كل أسبوع."""
    with db.shared():
        if not db.get_int("weekly_report", 1):
            return False
        if learn.cairo_weekday() != 4 or learn.cairo_hour() < 10:
            return False
        if now() - db.get_int("last_weekly_at", 0) < 5 * 86400:
            return False
        db.set_setting("last_weekly_at", now())
        txt = learn.weekly_text()
        for r in db.qa("SELECT user_id FROM admin_perms WHERE perm='progress'"):
            ctx.send(r[0], txt)
        return True


def reminders_once(ctx):
    """تذكير المراجعة: للطلاب اللي فعّلوه، مرة في اليوم، فقط لو عندهم أسئلة مستحقة (أو سلسلة هتنقطع)."""
    sent = 0
    with db.shared():
        if not db.get_int("reminders_enabled", 1):
            return 0
        day, hour = learn.cairo_day(), learn.cairo_hour()
        rows = db.qa("""SELECT s.user_id FROM user_settings s JOIN users u ON u.user_id=s.user_id
                        WHERE s.remind=1 AND s.remind_hour<=? AND s.remind_hour>=? AND s.last_remind_day<?
                        AND u.blocked=0""", (hour, hour - 2, day))
        for r in rows:
            uid = r[0]
            db.ex("UPDATE user_settings SET last_remind_day=? WHERE user_id=?", (day, uid))
            due = learn.due_count(uid)
            st = db.q1("SELECT streak, last_day FROM user_stats WHERE user_id=?", (uid,))
            at_risk = st is not None and st["streak"] >= 2 and st["last_day"] == day - 1
            if not due and not at_risk:
                continue
            lines = ["⏰ <b>تذكير المراجعة</b>"]
            if due:
                lines.append("عندك %d سؤال محتاجين مراجعة النهاردة." % due)
            if at_risk:
                lines.append("🔥 سلسلتك %d يوم، جاوب سؤال واحد النهاردة عشان ما تنقطعش." % st["streak"])
            lines.append("<i>تقدر توقف التذكير من ⚙️ تفضيلاتي.</i>")
            t = mk_token(uid)
            ctx.send(uid, "\n".join(lines), kb([b("🔁 ابدأ المراجعة", "mn", t, "due")], [b("📋 القائمة", "mn", t, "home")]), prio=1)
            sent += 1
    return sent


def sync_commands(ctx):
    """قايمة الأوامر في تليجرام (للطلبة، ولكل أدمن حسب صلاحياته)."""
    try:
        return commands_menu.sync(ctx.client)
    except Exception:
        log.exception("sync commands failed")
        return 0


def maintenance_loop(ctx):
    while not ctx.stop.is_set():
        try:
            sync_commands(ctx)
            n = maintenance_once(ctx)
            if time.time() - db.get_int("selfcheck_at", 0) > 20 * 3600:
                with db.shared():
                    db.set_setting("selfcheck_at", int(time.time()))
                selfcheck.run_and_record(ctx)
            if n:
                log.info("retention: deleted %d old answers", n)
            weekly_once(ctx)
            cut = time.time() - 3600
            for u in [u for u, st in list(ctx.flood.items()) if st["mute"] < cut and not st["q"]]:
                ctx.flood.pop(u, None)
        except Exception:
            log.exception("maintenance failed")
        ctx.stop.wait(3600)


def reminder_loop(ctx):
    ctx.stop.wait(30)
    while not ctx.stop.is_set():
        try:
            reminders_once(ctx)
        except Exception:
            log.exception("reminders failed")
        ctx.stop.wait(300)


# ------------------------------------------------------------ الحماية من التكرار (Flood)
def flood_blocked(ctx, uid):
    """يرجع (محظور؟، أول مرة نبلّغه؟). الحدود من الإعدادات (الأدمن بيعدّلها). الأدمن مستثنى."""
    if not uid or db.is_admin(uid):
        return False, False
    lim, win, mute = db.get_int("flood_events", 25), db.get_int("flood_window", 10), db.get_int("flood_mute", 30)
    if lim <= 0:
        return False, False
    t = time.time()
    st = ctx.flood.setdefault(uid, {"q": deque(), "mute": 0, "warned": False})
    if st["mute"] > t:
        first = not st["warned"]
        st["warned"] = True
        return True, first
    q = st["q"]
    q.append(t)
    while q and q[0] < t - win:
        q.popleft()
    if len(q) > lim:
        st["mute"] = t + mute
        st["warned"] = True
        q.clear()
        return True, True
    return False, False


# ------------------------------------------------------------ المعالجة
def _allowed(ctx, uid):
    return db.user_allowed(ctx.cfg, uid)


def route_uid(u):
    for k in ("message", "callback_query", "my_chat_member"):
        if k in u and u[k].get("from"):
            return u[k]["from"]["id"]
    return 0


def process(ctx, u):
    uid = route_uid(u)
    blocked, first = flood_blocked(ctx, uid)
    if blocked:
        if "callback_query" in u:
            try:
                ctx.client.call("answerCallbackQuery", {"callback_query_id": u["callback_query"]["id"],
                                                        "text": "استنى شوية وجرّب بعد دقيقة"}, retries=1)
            except TGError:
                pass
        elif first and "message" in u:
            ctx.send(u["message"]["chat"]["id"], "⏳ إنت بتبعت بسرعة أوي. استنى دقيقة وكمّل.")
        return
    with db.shared():
        with (ctx.user_lock(uid) if uid else nullcontext()):
            if "callback_query" in u:
                on_callback(ctx, u["callback_query"])
            elif "message" in u:
                on_message(ctx, u["message"])
            elif "my_chat_member" in u:
                on_member(ctx, u["my_chat_member"])


def on_member(ctx, m):
    if m["chat"].get("type") != "private":
        # 2.6.0: جروب → جروب التخزين الرسمي فقط؛ أي جروب تاني البوت يخرج منه فورًا
        import storage
        return storage.on_member(ctx, m)
    st = (m.get("new_chat_member") or {}).get("status")
    if st in ("kicked", "left"):
        db.ex("UPDATE users SET blocked=1 WHERE user_id=?", (m["from"]["id"],))
    elif st == "member":
        db.ex("UPDATE users SET blocked=0 WHERE user_id=?", (m["from"]["id"],))


def on_callback(ctx, cq):
    user = cq.get("from")
    if user.get("is_bot"):
        return
    msg = cq.get("message") or {}
    chat = msg.get("chat") or {"id": user["id"], "type": "private"}
    if chat.get("type") != "private":
        return          # 2.6.0: البوت ما بيردش على أزرار جوه جروبات
    ev = Ev(ctx, user, chat, msg_id=msg.get("message_id"), cb_id=cq["id"], raw=cq)
    db.touch_user(ev.user_id, user.get("first_name"), user.get("username"))
    if not _allowed(ctx, ev.user_id):
        ev.answer("البوت ده مش متاح ليك دلوقتي")
        return
    parts = (cq.get("data") or "").split("|", 3)
    if len(parts) < 3 or parts[0] != "v2":
        ev.answer("الزرار ده قديم، افتح السؤال تاني")
        return
    action, tok = parts[1], parts[2]
    extra = parts[3] if len(parts) > 3 else ""
    row = db.q1("SELECT * FROM callback_tokens WHERE token=?", (tok,))
    if row is None or row["expires_at"] < now():
        ev.answer("الزرار ده قديم، افتح السؤال تاني")
        return
    if row["user_id"] != ev.user_id:
        ev.answer("الزرار ده مش بتاعك")
        return
    if action in quiz.SESSION_ACTIONS:
        quiz.on_session_action(ctx, ev, action, row, extra)
    elif action == "ad":
        admin.on_action(ctx, ev, row, extra)
    elif action == "tp":
        quiz.on_tag_pick(ctx, ev, row, extra)
    elif action in quiz.NAV_ACTIONS:
        quiz.on_nav(ctx, ev, action, row, extra)
    else:
        ev.answer("الزرار ده قديم، افتح السؤال تاني")


def on_message(ctx, m):
    user = m.get("from")
    if not user or user.get("is_bot"):
        return
    text = m.get("text")
    if m["chat"].get("type") != "private":
        # 2.6.0: أي رسالة بتوصل من جروب مش الرسمي معناها إن البوت لسه عضو فيه → يخرج
        import storage
        return storage.on_group_message(ctx, m)
    ev = Ev(ctx, user, m["chat"], text=text, raw=m)
    # 2.7.0: هل المستخدم كان معروف قبل الرسالة دي؟ (لجمهور روابط المشاركة «طلبة البوت بس»)
    known = db.q1("SELECT 1 FROM users WHERE user_id=?", (ev.user_id,)) is not None
    db.touch_user(ev.user_id, user.get("first_name"), user.get("username"))
    if not _allowed(ctx, ev.user_id):
        if ev.private:
            ev.send("البوت ده مش متاح ليك دلوقتي.")
        return
    if (m.get("document") or m.get("photo") or m.get("audio") or m.get("voice") or m.get("video")
            or m.get("animation")) and db.is_admin(ev.user_id):
        # 3.0: لو فيه بوت ملفات، الفيديوهات مكانها هناك
        if m.get("video") or m.get("animation"):
            import hublink
            if hublink.redirect_video(ev):
                return
        # 2.6.0: رفع ملف للأرشيف (جروب التخزين)
        import storage
        if storage.handle_incoming(ctx, ev, m):
            return
    if not (text and text.startswith("/")) and ev.private and db.is_admin(ev.user_id) \
            and registry.on_file(ctx, ev, m):
        return
    if text and text.startswith("/"):
        return on_command(ctx, ev, text, known=known)
    if m.get("document"):
        st = ctx.get_state(ev.user_id)
        if st and st["k"] == "stu_up" and ev.private:
            import mybank
            return mybank.handle_document(ctx, ev, m["document"])
        if st and st["k"] == "ad_zw" and st.get("await_file") and ev.private and db.is_admin(ev.user_id):
            return adminx.handle_quiz_file(ctx, ev, m["document"])
        if st and st["k"] == "ad_arcidx" and ev.private and db.is_admin(ev.user_id):
            # 2.7.0: استرجاع فهرس الأرشيف من ملف
            import storage
            return storage.import_index(ctx, ev, m)
        return admin.handle_document(ctx, ev, m["document"])
    if m.get("photo"):
        ph = m["photo"][-1]
        return admin.handle_photo(ctx, ev, ph["file_id"], ph.get("file_size") or 0) if ev.private else None
    if (m.get("audio") or m.get("voice")) and ev.private:
        import audio
        a = m.get("audio") or m.get("voice")
        if audio.handle_incoming(ctx, ev, a["file_id"], a.get("file_size") or 0, a.get("mime_type")):
            return
    if not text:
        return
    st = ctx.get_state(ev.user_id)
    if st and st["chat"] == ev.chat_id:
        if st["k"].startswith("ad_"):
            return admin.on_state_text(ctx, ev, st, text)
        return quiz.handle_state_text(ctx, ev, st, text)
    if quiz.handle_written_text(ctx, ev, text):
        return
    if ev.private:
        quiz.search(ctx, ev, text)


def start_probe(ctx, ev):
    """2.7.1: فحص الاستضافة في خيط لوحده (ممكن ياخد دقايق) ومن غير ما يمسك القاعدة."""
    if getattr(ctx, "probing", False):
        ev.send("الفحص شغال بالفعل، استنى نتيجته.")
        return
    ctx.probing = True
    ev.send("🔍 بفحص السيرفر، ممكن ياخد كام دقيقة. البوت شغال عادي.")
    port = ctx.web.port if getattr(ctx, "web", None) else None
    url = str(ctx.cfg.get("web_public_url") or "")

    def fn():
        try:
            import altare_probe
            txt = altare_probe.run(web_port=port, public_url=url, folder=str(config.BASE),
                                   **getattr(ctx, "probe_opts", {}))
        except Exception as e:
            log.exception("probe failed")
            txt = "الفحص فشل: %s" % type(e).__name__
        finally:
            ctx.probing = False
        log.info("probe:\n%s", txt)
        ev.send("<b>نتيجة الفحص</b> (ابعتها زي ما هي)\n<pre>%s</pre>" % esc(txt))
    threading.Thread(target=fn, name="probe", daemon=True).start()


def on_command(ctx, ev, text, known=True):
    head, _, args = text.partition(" ")
    cmd, _, target = head[1:].partition("@")
    if target and ctx.username and target.lower() != ctx.username.lower():
        return
    cmd = cmd.lower()
    args = args.strip()
    if cmd == "start":
        quiz.on_start(ctx, ev, args, known=known)
    elif cmd == "probe":
        if ev.private and db.is_admin(ev.user_id) and db.has_perm(ev.user_id, "admins"):
            start_probe(ctx, ev)
    elif cmd == "hub":
        if ev.private and db.is_admin(ev.user_id) and db.has_perm(ev.user_id, "admins"):
            import hublink
            hublink.command(ctx, ev, args)
    elif cmd == "menu":
        quiz.main_menu(ctx, ev)
    elif cmd == "help":
        ev.send(HELP)
    elif cmd == "stats":
        quiz.stats(ctx, ev)
    elif cmd == "id":
        ev.send("Chat ID: <code>%d</code>\nUser ID: <code>%d</code>" % (ev.chat_id, ev.user_id))
    elif cmd == "cancel":
        ctx.clear_state(ev.user_id)
        ev.send("تمام، وقفت.")
    elif cmd == "search":
        if args:
            quiz.search(ctx, ev, args)
        else:
            ctx.set_state(ev.user_id, "srch", ev.chat_id)
            ev.send("اكتب كلمة البحث بعد الأمر، مثلاً: /search قلب")
    # أوامر الإدارة: في الخاص فقط
    elif not ev.private:
        return
    elif cmd == "admin":
        admin.claim_admin(ctx, ev, args)
    elif cmd == "health":
        if db.is_admin(ev.user_id):
            ev.send(health.card(ctx), fold=True)
    elif cmd == "grant":
        admin.cmd_grant(ctx, ev, args)
    elif cmd == "revoke":
        admin.cmd_revoke(ctx, ev, args)
    elif cmd == "users":
        if admin.need(ctx, ev, "progress"):
            admin._a_us(ctx, ev, "0", {})
    elif cmd == "q":
        if admin.need(ctx, ev, "upload"):
            admin.show_question_admin(ctx, ev, args)


# ------------------------------------------------------------ الاستلام
def _load_offset():
    try:
        return int(json.loads(config.OFFSET_PATH.read_text("utf-8"))["offset"])
    except Exception:
        return 0


def _save_offset(off):
    tmp = config.OFFSET_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps({"offset": off}), "utf-8")
    tmp.replace(config.OFFSET_PATH)


class _Latch(object):
    def __init__(self, n):
        self.n = n
        self.c = threading.Condition()

    def done(self):
        with self.c:
            self.n -= 1
            self.c.notify_all()

    def wait(self, timeout):
        end = time.time() + timeout
        with self.c:
            while self.n > 0 and time.time() < end:
                self.c.wait(0.5)


def _notify_failure(ctx, u):
    """2.4.2: لو معالج فشل بخطأ غير متوقع، الطالب/الأدمن ياخد رد بدل ما الزرار يفضل يلف."""
    try:
        cq = u.get("callback_query")
        if cq and cq.get("id"):
            ctx.client.call("answerCallbackQuery", {"callback_query_id": cq["id"], "text": "حصل خطأ مؤقت، جرّب تاني 🙏",
                                                     "show_alert": False})
        else:
            m = u.get("message") or {}
            if m.get("chat", {}).get("type") == "private" and m.get("chat", {}).get("id"):
                ctx.send(m["chat"]["id"], "حصل خطأ مؤقت، جرّب تاني أو ابعت /menu.")
    except Exception:
        log.exception("notify failure failed")


def worker_loop(ctx, q):
    while True:
        item = q.get()
        if item is None:
            return
        u, latch = item
        try:
            process(ctx, u)
        except Exception:
            log.exception("update %s failed", u.get("update_id"))
            _notify_failure(ctx, u)
        finally:
            latch.done()


LATCH_WAIT = 25   # م2: أقصى انتظار لدفعة تحديثات (الأوفست بيتقدم دايماً)


def poll_once(ctx, queues, offset):
    """دورة استلام واحدة. بترجع الأوفست الجديد. أي استثناء بيتمسك في poll_loop."""
    try:
        ups = ctx.client.call("getUpdates", {"offset": offset, "timeout": 50, "allowed_updates": ALLOWED_UPDATES},
                              timeout=65)
    except TGError as e:
        if e.code == 409:
            log.error("409: البوت شغال في مكان تاني بنفس التوكن! وقّف النسخة التانية.")
            ctx.stop.wait(5)
        else:
            log.warning("getUpdates failed: %s", e)
            ctx.stop.wait(2)
        return offset
    if not ups:
        return offset
    latch = _Latch(len(ups))
    for u in ups:
        queues[route_uid(u) % len(queues)].put((u, latch))
    latch.wait(LATCH_WAIT)
    offset = max(u["update_id"] for u in ups) + 1
    try:
        _save_offset(offset)
    except OSError:
        log.exception("save offset failed")
    return offset


def poll_loop(ctx, queues):
    offset = _load_offset()
    while not ctx.stop.is_set():
        try:
            offset = poll_once(ctx, queues, offset)
        except Exception:
            log.exception("poll loop error (continuing)")
            ctx.stop.wait(2)


# ------------------------------------------------------------ التشغيل
def mark_blocked(chat_id):
    with db.shared():
        db.ex("UPDATE users SET blocked=1 WHERE user_id=?", (chat_id,))


def ensure_admin_code(ctx):
    """م6: لو أقل من 2 معاهم صلاحية admins، بنطبع كود طوارئ في الكونسول كل تشغيل."""
    if db.q1("SELECT COUNT(*) FROM admin_perms WHERE perm='admins'")[0] >= 2:
        return None
    code = secrets.token_urlsafe(20)[:20]
    ctx.admin_code[:] = [code]
    print("=" * 50, flush=True)
    print("ADMIN SETUP — ابعت للبوت في الخاص:", flush=True)
    print("/admin %s" % code, flush=True)
    print("=" * 50, flush=True)
    return code


def start(cfg):
    recovered = None
    try:
        recovered = backup.recover_prev()
    except Exception:
        log.exception("recover_prev failed")
    registry.load(set(adminx.FUNCS) | {n[3:] for n in dir(admin) if n.startswith("_a_")})
    db.init()
    client = Client(cfg["token"], cfg.get("api_base"))
    try:
        me = client.call("getMe")
    except TGError as e:
        raise SystemExit("مقدرتش أتصل بتليجرام (%s). اتأكد من التوكن والإنترنت." % e)
    sq = SendQueue(client, on_blocked=mark_blocked)
    ctx = Ctx(cfg, client, sq)
    ctx.username = me.get("username", "")
    ctx.bot_id = me.get("id")
    try:
        client.call("deleteWebhook", {"drop_pending_updates": False})
    except TGError:
        pass
    sq.start()
    if recovered:
        log.warning(recovered)
        for r in db.qa("SELECT user_id FROM admins"):
            ctx.send(r[0], recovered)
    ensure_admin_code(ctx)
    try:
        selfcheck.run_and_record(ctx)
        with db.shared():
            db.set_setting("selfcheck_at", int(time.time()))
    except Exception:
        log.exception("startup selfcheck failed")
    queues = [queue.Queue() for _ in range(config.WORKERS)]

    def on_backup(p):
        for r in db.qa("SELECT user_id FROM admin_perms WHERE perm='backup'"):
            admin.send_backup_file(ctx, r[0], p)
        try:
            import storage
            storage.post_backup(ctx, p, p.name)
            # 2.7.0: فهرس الأرشيف بيتبعت مع كل نسخة احتياطية (خطة إنقاذ لو القاعدة اتمسحت)
            storage.post_index_part(ctx)
        except Exception:
            log.exception("backup to storage group failed")
    try:
        import storage
        if storage.enabled(ctx):
            sq.put(Job(fn=lambda c: storage.ensure_topics(ctx)))
            sq.put(Job(fn=lambda c: storage.backfill_links(ctx)))   # 2.7.0: روابط t.me للملفات القديمة
    except Exception:
        log.exception("storage group init failed")
    specs = {"w%d" % i: (worker_loop, (ctx, q)) for i, q in enumerate(queues)}
    specs["poll"] = (poll_loop, (ctx, queues))
    specs["maint"] = (maintenance_loop, (ctx,))
    specs["remind"] = (reminder_loop, (ctx,))
    specs["backup"] = (backup.auto_loop, (ctx, on_backup))
    try:
        import pdfbot
    except Exception:
        pdfbot = None
    if pdfbot and pdfbot.pdfexport is not None:
        ctx.pdfq = queue.Queue()
        specs["pdfw"] = (pdfbot.worker_loop, (ctx,))
    specs.update(registry.threads(ctx))
    ctx.thread_specs = specs
    ts = [threading.Thread(target=f, args=a, daemon=True, name=n) for n, (f, a) in specs.items()]
    for t in ts:
        t.start()
    ctx.threads = ts
    try:
        import webserve
        webserve.start(ctx)          # صفحة «تقدمي»: أي فشل بيتسجل والبوت يكمّل
    except Exception:
        log.exception("web server could not start")
    ctx.queues = queues
    log.info("%s v%s started as @%s (long polling)", config.BRAND, config.VERSION, ctx.username)
    print("✅ البوت شغال: @%s — long polling بدأ" % ctx.username, flush=True)
    return ctx


def watchdog_once(ctx):
    """م1: يعيد تشغيل أي خيط مات (غير الإيقاف الطبيعي). بيرجع أسماء اللي اتعاد تشغيلها."""
    if ctx.stop.is_set():
        return []
    revived = []
    for i, t in enumerate(list(ctx.threads)):
        if t.is_alive():
            continue
        spec = ctx.thread_specs.get(t.name)
        if not spec:
            continue
        log.error("thread %s died; restarting", t.name)
        nt = threading.Thread(target=spec[0], args=spec[1], daemon=True, name=t.name)
        nt.start()
        ctx.threads[i] = nt
        revived.append(t.name)
    if not ctx.sq.t.is_alive():
        log.error("sender thread died; restarting")
        ctx.sq.restart()
        revived.append("sender")
    return revived


def shutdown(ctx):
    ctx.stop.set()
    ctx.sq.join(8)
    ctx.sq.stop()
    try:
        import webserve
        webserve.stop(ctx)
    except Exception:
        pass
    for q in ctx.queues:
        q.put(None)


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = config.load_config(force_setup="--setup" in argv)
    if "--setup" in argv:
        print("تم. شغّل: python surgery_bot.py")
        return
    ctx = start(cfg)

    def _stop(*_):
        ctx.stop.set()
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    last = time.time()
    while not ctx.stop.is_set():
        ctx.stop.wait(1)
        if time.time() - last >= 30:
            last = time.time()
            try:
                watchdog_once(ctx)
            except Exception:
                log.exception("watchdog failed")
    shutdown(ctx)


if __name__ == "__main__":
    main()
