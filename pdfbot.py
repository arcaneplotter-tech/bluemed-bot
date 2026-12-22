# -*- coding: utf-8 -*-
"""2.6.0: ملفات PDF للطالب — تجهيز، كاش، طابور، حماية للسيرفر.

التدفق:
  1) الطالب يختار «PDF بالإجابات» أو «PDF أسئلة بس» وكم سؤال.
  2) بنحسب مفتاح الملف من محتوى الأسئلة نفسها (بصنة لكل سؤال بترتيبه) + الوضع + شكل الإجابة.
  3) لو الملف ده اتعمل قبل كده → بيتبعت على طول بمعرّف الملف عند تليجرام (من غير إعادة توليد).
  4) لو لأ → الطلب يحط في طابور بعامل واحد؛ الطلبات المتطابقة وقت التجهيز بتتجمع على ملف واحد.
حدود قابلة للتعديل من إعدادات الأدمن: تشغيل الميزة، أقصى عدد أسئلة، طول الطابور،
الفاصل الزمني بين طلبات نفس الطالب، عدد الملفات المحفوظة ومدة الاحتفاظ."""
import hashlib
import logging
import random
import re
import threading
import time

import config
import db
from ui import b, kb, mk_token
from util import esc
import settings
from tg import Job

log = logging.getLogger("pdf")

try:
    import pdfexport
except Exception:               # المكتبة مش متسطبة: البوت يكمّل من غير الميزة
    pdfexport = None

DIR = config.BASE / "pdfcache"
_lock = threading.Lock()
_pending = {}                  # key → {"waiters": [(chat_id, reply_to)], "job": {...}}
_last_gen = {}                 # uid → وقت آخر توليد (الفاصل الزمني)
BAD = re.compile(r"[\\/:*?\"<>|\x00-\x1f]")
COUNTS = (10, 25, 50)


def available():
    return pdfexport is not None and settings.get("pdf_enabled") == 1


def enabled_reason():
    if pdfexport is None:
        return "مكتبة تصدير الـ PDF مش متسطبة على السيرفر (fpdf2)."
    return "ميزة ملفات الـ PDF مقفولة من الأدمن دلوقتي."


def title_for(scope):
    k = scope.get("k", "node")
    if k == "node":
        if not scope.get("n"):
            return "كل الأسئلة"
        import tree
        nd = tree.get(scope["n"])
        return (nd["name"] if nd else "أسئلة") + (" (المباشرة فقط)" if scope.get("own") else "")
    return {"tag": "وسم «%s»" % scope.get("t", ""), "stars": "أسئلتي المنجّمة", "wrong": "أخطائي",
            "due": "مراجعة اليوم", "ids": "نتائج البحث"}.get(k, "أسئلة")


def filename(title):
    t = BAD.sub("", title).strip()[:50].strip() or "questions"
    return "%s - %s.pdf" % (config.BRAND, t)


def prepare(uid, scope, count, username=""):
    """يجيب أسئلة الملف جاهزة. يرجّع (items, title, n, capped)."""
    import quiz
    import learn
    with db.shared():
        ids = quiz.scope_ids(scope, uid)
        if not ids:
            return [], "", 0, False
        n_max = settings.get("pdf_max_q")
        n = len(ids) if not count else min(count, len(ids))
        capped = n > n_max
        n = min(n, n_max)
        if count and n < len(ids):
            # عينة ثابتة لليوم: نفس الطلب من أي طالب في نفس اليوم = نفس الملف = كاش
            seed = "%s|%d|%s" % (",".join(map(str, ids)), count, learn.cairo_day())
            pick = set(random.Random(hashlib.sha1(seed.encode()).hexdigest()).sample(ids, n))
            ids = [i for i in ids if i in pick]
        else:
            ids = ids[:n]
        order = {q: i for i, q in enumerate(ids)}
        rows = db.qa("SELECT id, type, prompt, choices, accepted, explanation FROM questions "
                     "WHERE active=1 AND owner_id IN (0, ?) AND id IN (%s)" % ",".join("?" * len(ids)),
                     [uid] + ids)
        rows.sort(key=lambda r: order.get(r["id"], 0))
        audio, images = {}, {}
        for r in rows:
            a = db.q1("SELECT link_code FROM question_audio WHERE question_id=?", (r["id"],))
            if a:
                audio[r["id"]] = "https://t.me/%s?start=au%s" % (username, a["link_code"])
            im = db.q1("SELECT path FROM question_images WHERE question_id=?", (r["id"],))
            if im:
                images[r["id"]] = str(config.BASE / im["path"])
        title = title_for(scope)
        if count and len(rows) < len(quiz.scope_ids(scope, uid)):
            title = "%s — %d عشوائي" % (title, len(rows))
    return pdfexport.from_rows(rows, audio, images), title, len(rows), capped


def cache_lookup(key):
    with db.shared():
        r = db.q1("SELECT * FROM pdf_cache WHERE key=?", (key,))
        if r and r["file_id"]:
            db.ex("UPDATE pdf_cache SET last_used=? WHERE key=?", (int(time.time()), key))
    return r


def count_screen(ctx, ev, scope, with_answers):
    """شاشة «كم سؤال؟»: الكل بالترتيب أو عينة عشوائية ثابتة لليوم."""
    import quiz
    total = len(quiz.scope_ids(scope, ev.user_id))
    if not total:
        ev.show("مفيش أسئلة متاحة في %s." % quiz.scope_desc(scope), kb(quiz._back_row(ev)))
        return
    tk = mk_token(ev.user_id, {"scope": scope, "pdf": "a" if with_answers else "q"})
    rows = [[b("📚 الكل بالترتيب (%d)" % total, "pn", tk, "0")]]
    opts = [c for c in COUNTS if c < total]
    if opts:
        rows.append([b("🎲 %d عشوائي" % c, "pn", tk, str(c)) for c in opts[:3]])
    st = settings.get("pdf_style", ev.user_id)
    txt = "📄 <b>%s</b> — %s\nاختار كم سؤال تريد في الملف.\n<i>نوع الإجابة في الملف: %s (تغيّرها من ⚙️ تفضيلاتي)</i>" % (
        esc(quiz.scope_desc(scope)), "بالإجابات والشرح" if with_answers else "أسئلة بس",
        "تعليم الإجابة الصح بالأصفر" if st == "hl" else "مفتاح الإجابات في آخر الملف")
    rows.append([b("↩️ رجوع", "md", mk_token(ev.user_id, {"scope": scope}), "pdfback"), b("📋 القائمة", "mn", tk, "home")])
    ev.show(txt, kb(*rows))


def request(ctx, ev, scope, with_answers, count):
    """طلب ملف PDF. الكاش يضرب فورًا؛ وإلا الطلب يدخل طابور التجهيز."""
    if not available():
        ev.show("⚠️ %s" % enabled_reason())
        return
    try:
        items, title, n, capped = prepare(ev.user_id, scope, count, ctx.username)
    except Exception:
        log.exception("pdf prepare failed")
        ev.show("حصل خطأ وأنا بجهّز الملف. جرّب تاني بعد شوية 🙏")
        return
    if not n:
        ev.show("مفيش أسئلة متاحة في النطاق ده.")
        return
    mode = "a" if with_answers else "q"
    style = settings.get("pdf_style", ev.user_id)
    import i18n
    lang = i18n.lang_of(ev.user_id)
    key = pdfexport.cache_key(items, mode, style, ctx.username, title, lang)
    row = cache_lookup(key)
    note = "\n<i>اتجهز من نسخة محفوظة قبل كده — نفس الأسئلة بالظبط.</i>" if row and row["file_id"] else ""
    if capped:
        note += "\n<i>الحد الأقصى لملف واحد %d سؤال، فاخدت أول %d.</i>" % (n, n)
    if row and row["file_id"]:
        _send_cached(ctx, ev.chat_id, row, ev.msg_id)
        ev.show("📄 <b>%s</b> — %d سؤال\n<b>جاهز، بتبعتلك الملف.</b>%s" % (title, n, note))
        return
    # حماية السيرفر: فاصل زمني لكل طالب + سقف للطابور
    cd = settings.get("pdf_cooldown")
    t = time.time()
    with _lock:
        last = _last_gen.get(ev.user_id, 0)
        if cd and t - last < cd:
            ev.show("⏳ جهّزتلك ملف من شوية. استنى %d ثانية واطلب اللي بعده." % int(cd - (t - last) + 1))
            return
        if len(_pending) >= settings.get("pdf_queue_max"):
            ev.show("⏳ في طلبات كتير دلوقتي. الملف اللي طلبته هيتعمل، جرّب تاني بعد دقيقة.")
            return
        _last_gen[ev.user_id] = t
        ent = _pending.get(key)
        if ent is None:
            ent = _pending[key] = {"waiters": [], "job": {"key": key, "items": items, "title": title,
                                                          "with_answers": with_answers, "style": style,
                                                          "lang": lang}}
            ctx.pdfq.put(key)
        ent["waiters"].append((ev.chat_id, ev.msg_id))
    ev.show("📄 <b>%s</b> — %d سؤال\n⏳ <b>أول مرة يتعمل فيها الملف ده</b>، هيوصلك في ثواني.%s" % (title, n, note))


def caption(title, n, with_answers):
    return "📄 %s — %d سؤال\n%s" % (title, n, "بإجابات مشروحة" if with_answers else "أسئلة بس")


def _send_cached(ctx, chat_id, row, reply_to):
    """يبعت ملف محفوظ بمعرّف تليجرام (سريع ومن غير رفع)، ومعه خطة بديلة لو المعرّف باظ."""
    def fn(client):
        p = {"chat_id": chat_id}
        if reply_to:
            p["reply_to_message_id"] = reply_to
        try:
            return client.call("sendDocument", dict(p, document=row["file_id"]))
        except Exception as e:
            if getattr(e, "code", None) == 400 and reply_to:
                p.pop("reply_to_message_id", None)
                try:
                    return client.call("sendDocument", dict(p, document=row["file_id"]))
                except Exception:
                    pass
            raise
    ctx.sq.put(Job(fn=fn, chat_id=chat_id))


def worker_loop(ctx):
    """عامل واحد: يبني ملف واحد في المرة (ما يضربش السيرفر في يوم الامتحان)."""
    while True:
        key = ctx.pdfq.get()
        if key is None:
            return
        with _lock:
            ent = _pending.pop(key, None)
        if not ent:
            continue
        job, waiters = ent["job"], ent["waiters"]
        try:
            _generate_and_send(ctx, job, waiters)
        except Exception:
            log.exception("pdf job %s failed", key)
            for chat, _ in waiters:
                try:
                    ctx.send(chat, "⚠️ حصل خطأ وأنا بجهّز ملف الـ PDF. جرّب تاني بعد شوية 🙏")
                except Exception:
                    pass


def _generate_and_send(ctx, job, waiters):
    data = pdfexport.build(job["items"], job["title"], job["with_answers"], job["style"],
                           lang=job.get("lang", "ar"))
    name = filename(job["title"])
    cap = caption(job["title"], len(job["items"]), job["with_answers"])
    DIR.mkdir(parents=True, exist_ok=True)
    path = DIR / (job["key"] + ".pdf")
    tmp = DIR / (job["key"] + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    fid = None

    def fn(client):
        nonlocal fid
        for chat, rto in waiters:
            p = {"chat_id": chat, "caption": cap}
            if rto:
                p["reply_to_message_id"] = rto
            for attempt in range(3):
                try:
                    if fid:
                        client.call("sendDocument", dict(p, document=fid))
                    else:
                        res = client.call("sendDocument", p, files={"document": (name, data, "application/pdf")})
                        fid = res["document"]["file_id"]
                    break
                except Exception as e:
                    code = getattr(e, "code", None)
                    if code == 400 and "reply" in (getattr(e, "desc", "") or "").lower():
                        p.pop("reply_to_message_id", None)
                        continue
                    if attempt < 2 and (code is None or code >= 500 or code == 429):
                        time.sleep(1.5 * (attempt + 1))
                        continue
                    log.warning("pdf send to %s failed: %s", chat, e)
                    break
        if fid:
            with db.shared():
                db.ex("INSERT OR REPLACE INTO pdf_cache(key,file_id,n,size,created_at,last_used,title) "
                      "VALUES(?,?,?,?,?,?,?)", (job["key"], fid, len(job["items"]), len(data),
                                               int(time.time()), int(time.time()), job["title"]))
    ctx.sq.put(Job(fn=fn, chat_id=waiters[0][0] if waiters else None))


def prune():
    """بيشيل الملفات القديمة من السيرفر (معرّف تليجرام بيفضل شغال فالملف نفسه لسه يتبعت)."""
    keep, days = settings.get("pdf_cache_files"), settings.get("pdf_cache_days")
    with db.shared():
        rows = db.qa("SELECT key, created_at FROM pdf_cache ORDER BY last_used DESC")
    old = [r["key"] for r in rows[keep:]] + [r["key"] for r in rows if r["created_at"] < time.time() - days * 86400]
    for k in old:
        try:
            (DIR / (k + ".pdf")).unlink()
        except OSError:
            pass
        with db.shared():
            db.ex("DELETE FROM pdf_cache WHERE key=?", (k,))
    return len(old)


def stats():
    with db.shared():
        r = db.q1("SELECT COUNT(*), COALESCE(SUM(size),0) FROM pdf_cache")
    return r[0], r[1]

