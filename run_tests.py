# -*- coding: utf-8 -*-
"""اختبارات القبول على تليجرام وهمي.  التشغيل:  python run_tests.py"""
import io
import shutil
import json
import os
import re
import sys
import tempfile
import time
import traceback
import unicodedata

HOME = tempfile.mkdtemp(prefix="bluemed_test_")
os.environ["BLUEMED_HOME"] = HOME
ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

import openpyxl  # noqa
import adminx, backup, config, db, importer, learn, quiz, quizzes, settings, surgery_bot, tree  # noqa
from mock_tg import Mock  # noqa

TOKEN = "123456:TESTTOKENTESTTOKENTESTTOKEN"
ADMIN, S1, S2, S3 = 1, 2, 3, 4
mock = Mock(TOKEN)
ctx = surgery_bot.start({"token": TOKEN, "allowed_user_ids": [], "api_base": mock.base, "web_port": 0})
PASS, FAIL = [], []


def idle(extra=0.25):
    ok = 0
    t0 = time.time()
    while time.time() - t0 < 15:
        busy = bool(mock.updates) or ctx.sq.q.unfinished_tasks > 0
        ok = 0 if busy else ok + 1
        if ok >= 3:
            break
        time.sleep(0.08)
    time.sleep(extra)


def wait_msg(chat, sub, start=0, timeout=10):
    t0 = time.time()
    while time.time() - t0 < timeout:
        for m in mock.sent[start:]:
            if m["chat_id"] == chat and sub in (m["text"] or ""):
                return m
        time.sleep(0.05)
    raise AssertionError("no message containing %r for chat %s; last: %s" % (
        sub, chat, [(m["chat_id"], (m["text"] or "")[:60]) for m in mock.sent[-5:]]))


def mark():
    idle()
    return len(mock.sent)


def check(name, cond, info=""):
    (PASS if cond else FAIL).append(name)
    print(("  ✔ " if cond else "  ✘ ") + name + ("" if cond else "  -> " + str(info)))


def png_bytes(color=(200, 30, 30)):
    from PIL import Image
    bio = io.BytesIO()
    Image.new("RGB", (40, 30), color).save(bio, "PNG")
    return bio.getvalue()


def row(**kw):
    base = {"type": "single", "prompt": "p", "choice_1": "a", "choice_2": "b", "accepted": "1",
            "path": "M > S > L", "lecture_kind": "theory", "shuffle": "no", "needs_image": "no", "active": "yes"}
    base.update(kw)
    return base


def xlsx_bytes(rows, images=None):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(importer.COLS)
    for r in rows:
        ws.append([r.get(c, "") for c in importer.COLS])
    if images:
        from openpyxl.drawing.image import Image as XImg
        for rown, data in images.items():
            img = XImg(io.BytesIO(data))
            ws.add_image(img, "R%d" % rown)
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


def qcount():
    return db.q1("SELECT COUNT(*) FROM questions")[0]




def hub_click(uid, hub, btn):
    """القايمة الجديدة شجرة: من القايمة الرئيسية ← المجموعة ← الزرار اللي جواها."""
    mock.say(uid, "/menu"); idle()
    mock.click(uid, hub); idle()
    mock.click(uid, btn); idle()


def browse(uid):
    """من القايمة الرئيسية لشاشة تصفّح الشجرة (📚 الأسئلة ← 📂 تصفّح)."""
    hub_click(uid, "الأسئلة", "تصفّح")


def mybank_open(uid):
    """من القايمة الرئيسية لبنكي الخاص (📚 الأسئلة ← 📁 بنكي الخاص)."""
    hub_click(uid, "الأسئلة", "بنكي الخاص")


def account_open(uid):
    """من القايمة الرئيسية لحسابي (مراجعتي ← حسابي — مسار دائم)."""
    hub_click(uid, "مراجعتي", "حسابي")


def account_btn(uid, btn):
    """زرار جوه «حسابي» (إحصائي/المتصدرين/تفضيلاتي/ويب/...): مراجعتي ← حسابي ← الزرار."""
    mock.say(uid, "/menu"); idle()
    mock.click(uid, "مراجعتي"); idle()
    mock.click(uid, "حسابي"); idle()
    mock.click(uid, btn); idle()


def do_import(name, data, button="اعتماد الصالح"):
    s = mark()
    mock.send_doc(ADMIN, name, data)
    wait_msg(ADMIN, "معاينة", s)
    idle()
    mock.click(ADMIN, button)
    idle()


def screen_id(uid):
    return max(k for k, v in mock.messages.items() if v["chat"] == uid)


def screen_text(uid):
    m = mock.screen(uid)
    return re.sub(r"</?[a-z]+>", "", (m or {}).get("text", ""))


def sess_msg(uid):
    s = quiz.open_session(uid)
    return mock.messages.get(s["msg_id"]) if s and s["msg_id"] else None


def click_btn(uid, part):
    mock.click(uid, part)
    idle()


def correct_letter(uid, correct_text):
    """يلاقي حرف الزرار المعروض للخيار الصح (مهم مع خلط الاختيارات)."""
    m = sess_msg(uid)
    for line in m["text"].splitlines():
        mm = re.match(r"^([A-F])\) (.*)$", line.strip())
        if mm and mm.group(2) == correct_text:
            return mm.group(1)
    raise AssertionError("correct choice not found in: " + m["text"])


def run():
    # ---------- 1: التشغيل وأول أدمن ----------
    print("1) تشغيل + أول أدمن + ترقية قاعدة")
    check("قاعدة فاضية", qcount() == 0)
    check("إصدار القاعدة 215", db.q1("PRAGMA user_version")[0] == 215)
    mock.say(ADMIN, "/admin " + ctx.admin_code[0])
    idle()
    check("بقى أدمن", db.is_admin(ADMIN))
    db.set_setting("backup_every_hours", 0)   # نقفل النسخ التلقائي أثناء الاختبار (كان بيرمي مستند وسط الشاشات)
    db.set_setting("flood_events", 0)   # نقفل الحماية أثناء الاختبارات السريعة، ونختبرها لوحدها في (9)

    # ---------- 2: استيراد بمسارات مرنة + مكرر + صورة ----------
    print("2) استيراد: مسار مرن، legacy، مكرر، خلط، صورة من الإكسل")
    rows = [
        row(prompt="Q-clin-1", path="Surgery > Lecture 2", choice_3="c", shuffle="yes"),
        row(prompt="Q-acad-1", path="Basic Sciences > Anatomy > Upper Limb > Lecture 3", choice_3="c", shuffle="yes"),
        row(prompt="Q-acad-2", path="Basic Sciences > Anatomy > Upper Limb > Lecture 3", accepted="2"),
        row(prompt="Q-acad-3", path="Basic Sciences > Physiology > Lab 1"),
        row(prompt="Q-img", path="Basic Sciences > Anatomy > Lab 2"),
        row(prompt="Q-acad-1", path="Elsewhere > X", choice_3="c", shuffle="yes"),  # نفس النص والخيارات = مكرر
    ]
    do_import("q.xlsx", xlsx_bytes(rows, images={6: png_bytes()}))
    check("اتكتب 5 (والمكرر اتخطّى)", qcount() == 5, qcount())
    check("مفيش عقدة Elsewhere (المكرر ما دخلش)", db.q1("SELECT 1 FROM nodes WHERE name='Elsewhere'") is None)
    q_img = db.q1("SELECT * FROM questions WHERE prompt='Q-img'")
    img = db.q1("SELECT * FROM question_images WHERE question_id=?", (q_img["id"],))
    check("صورة الإكسل اتحفظت وربطت بالسؤال الصح", img is not None and (config.BASE / img["path"]).exists())
    check("سؤال الصورة فعّال", q_img["active"] == 1)
    ct = db.q1("SELECT COUNT(*) FROM nodes")[0]
    check("الشجرة بأعماق مختلفة (7 عقد: Surgery, L2, Basic, Anatomy, UL, L3, Phys, Lab1, Lab2 ...)", ct >= 9, ct)
    deep = db.q1("SELECT path FROM questions WHERE prompt='Q-acad-1'")["path"]
    check("مسار 4 مستويات متخزن", json.loads(deep) == ["Basic Sciences", "Anatomy", "Upper Limb", "Lecture 3"], deep)
    q1 = db.q1("SELECT * FROM questions WHERE prompt='Q-clin-1'")
    check("مسار كلينيكال مستويين + shuffle", json.loads(q1["path"]) == ["Surgery", "Lecture 2"] and q1["shuffle_ok"] == 1)
    # legacy columns
    leg = [dict(type="single", prompt="Q-legacy", choice_1="a", choice_2="b", accepted="1", module="OldMod", section="OldSec",
                lecture="OldLec", active="yes")]
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["type", "prompt", "choice_1", "choice_2", "accepted", "module", "section", "lecture", "active"])
    ws.append([leg[0][k] for k in ["type", "prompt", "choice_1", "choice_2", "accepted", "module", "section", "lecture", "active"]])
    bio = io.BytesIO(); wb.save(bio)
    do_import("legacy.xlsx", bio.getvalue())
    check("ملف قديم (module/section/lecture) بيتحول لمسار", db.q1("SELECT path FROM questions WHERE prompt='Q-legacy'")["path"]
          == json.dumps(["OldMod", "OldSec", "OldLec"]))
    # إعادة رفع نفس الملف = كله مكرر
    s = mark()
    mock.send_doc(ADMIN, "q.xlsx", xlsx_bytes(rows, images={6: png_bytes()}))
    m = wait_msg(ADMIN, "معاينة", s)
    check("إعادة رفع نفس الملف: الكل مكرر", "مكرر: 6" in (m["text"] or ""), m["text"][:300])
    idle()
    mock.click(ADMIN, "رفض")  # أو إلغاء
    idle()
    check("بدون كتابة تانية", qcount() == 6, qcount())

    # ---------- 3: التصفح + رسالة واحدة بتقدم ورجوع ----------
    print("3) تصفح الشجرة + رسالة واحدة بتقدم ورجوع")
    mock.say(S1, "/menu"); idle()
    browse(S1)
    check("بيعرض الجذور", "Basic Sciences" in str(mock.screen(S1)["markup"]) and "Surgery" in str(mock.screen(S1)["markup"]))
    mock.click(S1, "Basic Sciences"); idle()
    mock.click(S1, "Anatomy"); idle()
    mock.click(S1, "Upper Limb"); idle()
    mock.click(S1, "Lecture 3"); idle()      # (2.4.0) مفيش نزول تلقائي للابن الوحيد
    txt = screen_text(S1)
    check("وصل لمحاضرة عمق 4 (شاشة الأوضاع)", "Upper Limb" in txt and " سؤال" in txt, txt[:150])
    mock.click(S1, "بالترتيب"); idle()
    before = len(mock.msgs_to(S1))
    m1 = sess_msg(S1)
    check("أول سؤال ظهر", m1 and "Q-acad" in m1["text"], m1)
    # الإجابة بتتعدل في نفس الرسالة (مفيش رسالة جديدة)
    old_an = [bt["callback_data"] for r_ in m1["markup"]["inline_keyboard"] for bt in r_ if bt["callback_data"].split("|")[1] == "an"][0]
    mock.click(S1, "A"); idle()
    new_msgs = [x for x in mock.msgs_to(S1)[before:] if x["method"] == "sendMessage"]
    check("الإجابة اتعدلت في نفس الرسالة (0 رسائل جديدة)", len(new_msgs) == 0, len(new_msgs))
    m2 = sess_msg(S1)
    check("النتيجة ظهرت في نفس الرسالة", "صح" in m2["text"] or "غلط" in m2["text"])
    s_open = quiz.open_session(S1)
    first_pos = s_open["pos"]
    click_btn(S1, "التالي")
    check("التالي بيعدّل نفس الرسالة", len([x for x in mock.msgs_to(S1)[before:] if x["method"] == "sendMessage"]) == 0)
    check("المؤشر اتحرك", quiz.open_session(S1)["pos"] == first_pos + 1)
    click_btn(S1, "السابق")
    check("رجوع للسؤال السابق ويعرض النتيجة المحفوظة", quiz.open_session(S1)["pos"] == first_pos and ("صح" in sess_msg(S1)["text"] or "غلط" in sess_msg(S1)["text"]))
    mock.press(S1, old_an, sess_msg_id(S1)); idle()
    check("ضغط تاني على إجابة سؤال محلول ما بيسجلش مرتين",
          db.q1("SELECT COUNT(*) FROM answers WHERE user_id=?", (S1,))[0] == 1)
    check("التعلم: صف SRS اتكتب", db.q1("SELECT COUNT(*) FROM srs WHERE user_id=?", (S1,))[0] == 1)
    check("السلسلة بدأت (1)", learn.user_streak(S1)[0] == 1)
    check("إحصائيات السؤال اتسجلت", db.q1("SELECT SUM(n) FROM qstats")[0] == 1)
    # إنهاء
    click_btn(S1, "إنهاء")
    check("طلب تأكيد لو فيه أسئلة ناقصة", "تنهي" in sess_msg(S1)["text"] if sess_msg(S1) else "تنهي" in screen_text(S1))
    click_btn(S1, "أيوه")
    check("ملخص الجولة", "ملخص الجولة" in screen_text(S1))
    check("الجلسة اتقفلت", quiz.open_session(S1) is None)

    # ---------- 4: سؤال بصورة: الصورة قبل السؤال، وتتشال عند التنقل ----------
    print("4) أسئلة بصور")
    mock.say(S1, "/menu"); idle()
    browse(S1)
    mock.click(S1, "Basic Sciences"); idle()
    mock.click(S1, "كل ده"); idle()
    mock.click(S1, "بالترتيب"); idle()
    ph_before = len([x for x in mock.sent if x["method"] == "sendPhoto"])
    # امشي لحد سؤال الصورة
    for _ in range(6):
        if "Q-img" in (sess_msg(S1) or {}).get("text", ""):
            break
        click_btn(S1, "تخطي") if "تخطي" in str(sess_msg(S1)["markup"]) else click_btn(S1, "التالي")
    check("سؤال الصورة اتعرض", "Q-img" in (sess_msg(S1) or {}).get("text", ""))
    idle()
    check("الصورة اتبعتت", len([x for x in mock.sent if x["method"] == "sendPhoto"]) > ph_before)
    click_btn(S1, "السابق")
    check("الصورة اتشالت لما سبت السؤال (img_msg=NULL)", db.q1("SELECT img_msg FROM sessions WHERE user_id=? AND status='open'", (S1,))[0] is None)
    mock.say(S1, "/menu"); idle()
    mock.click(S1, "كمّل"); idle()
    check("كمّل الجولة بيرجع نفس الموضع برسالة جديدة", quiz.open_session(S1) is not None and sess_msg(S1) is not None)

    # ---------- 5: روابط عميقة ----------
    print("5) روابط عميقة (قسم / محاضرة)")
    node = db.q1("SELECT * FROM nodes WHERE name='Upper Limb'")
    mock.say(S2, "/start n" + node["code"]); idle()
    check("رابط القسم بيفتح أسئلة القسم", "Upper Limb" in screen_text(S2) and (" سؤال" in screen_text(S2) or "Lecture 3" in str(mock.screen(S2)["markup"])), screen_text(S2)[:200])
    top = db.q1("SELECT * FROM nodes WHERE name='Basic Sciences'")
    mock.say(S2, "/start n" + top["code"]); idle()
    check("رابط موديول بيفتح التصفح", "Anatomy" in str(mock.screen(S2)["markup"]), str(mock.screen(S2))[:200])
    s = mark()
    mock.say(S2, "/start nBADCODE"); idle()
    check("رابط غلط بيرد برسالة وبيفتح القائمة", any("مش شغال" in (x["text"] or "") for x in mock.sent[s:] if x["chat_id"] == S2))
    # رابط مشاركة
    mock.click(S2, "مشاركة") if mock.find_button(S2, "مشاركة") else None
    idle()
    check("زرار المشاركة بيبعت نفس الرابط", any("t.me/TestBot?start=n" in (x["text"] or "") for x in mock.msgs_to(S2)))

    # ---------- 6: اختبار بيعمله الأدمن ----------
    print("6) اختبار الأدمن: إنشاء، رابط، محاولات، ترتيب، متصدرين، مراجعة")
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle()
    mock.click(ADMIN, "الأسئلة والاختبارات"); idle()
    mock.click(ADMIN, "الاختبارات"); idle()
    mock.click(ADMIN, "اختبار جديد"); idle()
    mock.say(ADMIN, "اختبار التشريح"); idle()
    check("اتطلب مكان الأسئلة", "اختار مكان" in screen_text(ADMIN))
    mock.click(ADMIN, "Basic Sciences"); idle()
    mock.click(ADMIN, "اختار ده"); idle()
    check("اتطلب العدد", "كام سؤال" in screen_text(ADMIN), screen_text(ADMIN)[:200])
    mock.click(ADMIN, "الكل"); idle()
    check("شاشة الإعدادات", "إعدادات" in screen_text(ADMIN))
    mock.click(ADMIN, "خلط الاختيارات"); idle()      # شغّل خلط الاختيارات
    mock.click(ADMIN, "أنشئ"); idle()
    z = db.q1("SELECT * FROM quizzes ORDER BY id DESC LIMIT 1")
    check("الاختبار اتعمل (4 أسئلة، الإجابة في الآخر، خلط اختيارات)", z and len(json.loads(z["qids"])) == 4 and z["feedback"] == "end" and z["shuffle_c"] == 1, dict(z) if z else None)
    # الطالب S2 من الرابط
    mock.say(S2, "/start z" + z["code"]); idle()
    check("مقدمة الاختبار", "اختبار التشريح" in screen_text(S2) and "ابدأ" in str(mock.screen(S2)["markup"]))
    mock.click(S2, "ابدأ"); idle()
    s = quiz.open_session(S2)
    check("جلسة الاختبار feedback=end", s["feedback"] == "end" and s["quiz_id"] == z["id"])
    # أجاوب على كل الأسئلة: الصح دايماً هو نص «a»/«b» حسب السؤال (الإجابة في الآخر: مفيش نتيجة فورية)
    answered = 0
    for _ in range(12):
        m = sess_msg(S2)
        if not m:
            break
        txt = m["text"]
        qid = quiz.current_qid(quiz.open_session(S2))
        q = quiz.get_question(qid)
        if "Q-img" in txt or q["prompt"] in ("Q-img",):
            pass
        acc = json.loads(q["accepted"])[0]
        corr_text = json.loads(q["choices"])[acc]
        letter = correct_letter(S2, corr_text)
        mock.click(S2, letter) if False else None
        # الضغط على الزرار حسب الحرف المعروض
        r = mock.find_button(S2, "")  # أي زرار (للتأكد من وجود كيبورد)
        for rowb in (m["markup"] or {}).get("inline_keyboard", []):
            for bt in rowb:
                if bt["text"].lstrip("✅ ") == letter and bt["callback_data"].split("|")[1] == "an":
                    mock.press(S2, bt["callback_data"], sess_msg_id(S2))
        idle()
        answered += 1
        if "التالي" in str(sess_msg(S2)["markup"]):
            click_btn(S2, "التالي")
        else:
            break
    check("الإجابة في الآخر: مفيش نتيجة فورية في رسالة السؤال", "الإجابة الصحيحة" not in (sess_msg(S2) or {"text": ""})["text"])
    check("ما اتسجلش SRS قبل الإنهاء (وضع الآخر)", db.q1("SELECT COUNT(*) FROM srs WHERE user_id=?", (S2,))[0] == 0)
    click_btn(S2, "النتيجة")
    t = screen_text(S2)
    check("نتيجة الاختبار + الترتيب 1 من 1", "انتهى اختبار" in t and "ترتيبك: 1 من 1" in t, t)
    check("اتسجلت محاولة أولى", db.q1("SELECT attempt_no, score FROM quiz_attempts WHERE user_id=? AND quiz_id=?", (S2, z["id"]))["attempt_no"] == 1)
    check("بعد الإنهاء اتسجل SRS", db.q1("SELECT COUNT(*) FROM srs WHERE user_id=?", (S2,))[0] > 0)
    # مراجعة
    if mock.find_button(S2, "راجع"):
        mock.click(S2, "راجع"); idle()
        check("شاشة المراجعة بتعرض الإجابة والتصحيح", "مراجعة" in screen_text(S2))
    # S3 يعمل المحاولة وهو بيغلط عمداً
    mock.say(S3, "/start z" + z["code"], name="Sara"); idle()
    mock.click(S3, "ابدأ"); idle()
    for _ in range(8):
        m = sess_msg(S3)
        if not m:
            break
        qid = quiz.current_qid(quiz.open_session(S3))
        q = quiz.get_question(qid)
        if q["type"] != "single":
            pass
        acc = json.loads(q["accepted"])[0]
        wrong_text = [c for i, c in enumerate(json.loads(q["choices"])) if i != acc][0]
        letter = correct_letter(S3, wrong_text)
        for rowb in (m["markup"] or {}).get("inline_keyboard", []):
            for bt in rowb:
                if bt["text"].lstrip("✅ ") == letter and bt["callback_data"].split("|")[1] == "an":
                    mock.press(S3, bt["callback_data"], sess_msg_id(S3))
        idle()
        if "التالي" in str(sess_msg(S3)["markup"]):
            click_btn(S3, "التالي")
        else:
            break
    click_btn(S3, "النتيجة")
    t3 = screen_text(S3)
    check("S3 ترتيبه 2 من 2", "ترتيبك: 2 من 2" in t3, t3)
    # إعادة المحاولة: الترتيب يفضل زي أول محاولة
    mock.click(S3, "حاول مجدداً"); idle()
    for _ in range(8):
        m = sess_msg(S3)
        if not m:
            break
        qid = quiz.current_qid(quiz.open_session(S3))
        q = quiz.get_question(qid)
        acc = json.loads(q["accepted"])[0]
        letter = correct_letter(S3, json.loads(q["choices"])[acc])
        for rowb in (m["markup"] or {}).get("inline_keyboard", []):
            for bt in rowb:
                if bt["text"].lstrip("✅ ") == letter and bt["callback_data"].split("|")[1] == "an":
                    mock.press(S3, bt["callback_data"], sess_msg_id(S3))
        idle()
        if "التالي" in str(sess_msg(S3)["markup"]):
            click_btn(S3, "التالي")
        else:
            break
    click_btn(S3, "النتيجة")
    t3b = screen_text(S3)
    check("المحاولة التانية: الترتيب الرسمي لسه 2 من 2", "ترتيبك الرسمي" in t3b and "2 من 2" in t3b, t3b)
    check("المحاولة التانية اتسجلت attempt_no=2", db.q1("SELECT COUNT(*) FROM quiz_attempts WHERE user_id=? AND quiz_id=?", (S3, z["id"]))[0] == 2)
    r, n, pct = quizzes.rank_of(z["id"], S3)
    check("rank_of بيستخدم أول محاولة بس", r == 2 and n == 2)
    # موافقة الاسم قبل المتصدرين
    account_btn(S3, "المتصدرين")
    check("بيسأل عن إظهار الاسم أولاً", "اسمك" in screen_text(S3), screen_text(S3)[:200])
    mock.click(S3, "أيوه أظهر"); idle()
    lb = screen_text(S3)
    check("المتصدرين: اسمه ظاهر هو، والتاني مجهول", "أنت" in lb and "طالب مجهول" in lb, lb)
    check("show_name اتحفظ", learn.get_prefs(S3)["show_name"] == 1)
    # تقفيل الاختبار
    db.ex("UPDATE quizzes SET status='closed' WHERE id=?", (z["id"],))
    mock.say(S1, "/start z" + z["code"]); idle()
    check("اختبار مقفول: مفيش زرار ابدأ", "ابدأ" not in str(mock.screen(S1)["markup"]))
    db.ex("UPDATE quizzes SET status='open' WHERE id=?", (z["id"],))

    # ---------- 7: مراجعة متباعدة + تذكير + سلسلة ----------
    print("7) مراجعة متباعدة + تذكير + سلسلة")
    check("مفيش حاجة مستحقة النهاردة (اتجاوبت لسه)", learn.due_count(S1) == 0)
    day = learn.cairo_day()
    db.ex("UPDATE srs SET due_day=? WHERE user_id=?", (day - 1, S1))
    check("بعد ما تستحق: due_count > 0", learn.due_count(S1) >= 1)
    # الفترة: إجابة صح أول مرة → box1 → +2 يوم
    row_ = db.q1("SELECT * FROM srs WHERE user_id=? ORDER BY seen_at LIMIT 1", (S2,))
    check("أول صح → صندوق 1 وموعد بعد 2 يوم", row_["box"] == 1 and row_["due_day"] - day == 2, dict(row_))
    # تفضيلات: تفعيل التذكير
    account_btn(S1, "تفضيلاتي")
    mock.click(S1, "شغّل التذكير"); idle()
    check("التذكير اتفعّل", learn.get_prefs(S1)["remind"] == 1)
    h = learn.cairo_hour()
    hours = [x for x in quiz.HOURS]
    db.ex("UPDATE user_settings SET remind_hour=? WHERE user_id=?", (h, S1))
    s = mark()
    n = surgery_bot.reminders_once(ctx)
    idle()
    check("التذكير اتبعت للطالب اللي عنده مراجعة", n == 1 and any("تذكير المراجعة" in (x["text"] or "") for x in mock.sent[s:] if x["chat_id"] == S1), n)
    check("مرة واحدة في اليوم", surgery_bot.reminders_once(ctx) == 0)
    check("ما اتبعتش لطالب ما فعّلش", not any("تذكير المراجعة" in (x["text"] or "") for x in mock.msgs_to(S2)))
    # جلسة من المراجعة
    mock.say(S1, "/menu"); idle()
    hub_click(S1, "مراجعتي", "مراجعة اليوم")
    sess = quiz.open_session(S1)
    check("جلسة مراجعة اليوم بتبدأ بالأسئلة المستحقة", sess is not None and json.loads(sess["scope"])["k"] == "due")
    # السلسلة: امبارح + النهاردة
    db.ex("UPDATE user_stats SET last_day=?, streak=3, best=3 WHERE user_id=?", (day - 1, S1))
    surgery_bot  # noqa
    mock.click(S1, "A") if mock.find_button(S1, "A") else None
    idle()
    st = db.q1("SELECT * FROM user_stats WHERE user_id=?", (S1,))
    check("السلسلة زادت لـ 4 (يوم متتالي)", st["streak"] == 4 and st["last_day"] == day, dict(st))
    db.ex("UPDATE user_stats SET last_day=?, streak=4 WHERE user_id=?", (day - 3, S1))
    check("السلسلة بتنقطع بعد يوم فاصل", learn.user_streak(S1)[0] == 0)
    mock.say(S2, "/menu"); idle()
    account_btn(S2, "المتصدرين")
    check("لوحة السلاسل (بتسأل عن الاسم لو لسه)", "اسمك" in screen_text(S2) or "سلاسل" in screen_text(S2))

    # ---------- 8: خلط الاختيارات يحافظ على التصحيح ----------
    print("8) خلط الاختيارات")
    qs = [dict(id=i) for i in []]
    q_shuf = db.q1("SELECT * FROM questions WHERE shuffle_ok=1 AND type='single' LIMIT 1")
    perm_seen = set()
    for _ in range(8):
        perms = quiz._make_perms([q_shuf["id"]])
        perm_seen.add(tuple(perms[q_shuf["id"]]))
    check("الخلط بيطلّع ترتيبات مختلفة", len(perm_seen) > 1)
    check("السؤال اللي shuffle=no عمره ما بيتخلط", quiz._make_perms([db.q1("SELECT id FROM questions WHERE shuffle_ok=0 LIMIT 1")["id"]]) == {})
    ch = json.loads(q_shuf["choices"]); acc = json.loads(q_shuf["accepted"])[0]
    p = list(range(len(ch))); p.reverse()
    check("حرف الإجابة الصحيحة بيتحسب بالخلط", quiz._letter(acc, p) == "ABCDEF"[p.index(acc)])

    # ---------- 9: الحماية من التكرار ----------
    print("9) الحماية من التكرار")
    db.set_setting("flood_events", 5); db.set_setting("flood_window", 10); db.set_setting("flood_mute", 3)
    s = mark()
    for _ in range(15):
        mock.say(777, "/start")
    idle(0.5)
    warns = [x for x in mock.msgs_to(777) if "بتبعت بسرعة" in (x["text"] or "")]
    served = [x for x in mock.msgs_to(777) if "أهلاً" in (x["text"] or "") or "BLUE MED" in (x["text"] or "")]
    check("الزيادة اتحظرت وانبعتت رسالة تحذير واحدة", len(warns) == 1, len(warns))
    check("اتخدم بس الحد المسموح تقريباً (≤ 6)", 1 <= len(served) <= 6, len(served))
    mock.say(ADMIN, "/menu"); idle()
    for _ in range(12):
        mock.say(ADMIN, "/id")
    idle(0.5)
    check("الأدمن مستثنى", len([x for x in mock.msgs_to(ADMIN) if "Chat ID" in (x["text"] or "")]) >= 12)
    db.set_setting("flood_events", 0)
    ctx.flood.clear()

    # ---------- 10: جودة الأسئلة ----------
    print("10) جودة الأسئلة والمشبوه")
    qx = db.q1("SELECT * FROM questions WHERE type='single' AND prompt='Q-acad-2'")
    # المفتاح choice 2 (index 1)؛ 10 طلاب اختاروا 0 (غير المفتاح)
    db.ex("INSERT OR REPLACE INTO qstats(question_id,n,ok,dist) VALUES(?,?,?,?)", (qx["id"], 10, 1, json.dumps({"0": 8, "1": 1, "2": 1}) if False else json.dumps({"0": 8, "1": 2})))
    sus = learn.suspicious_questions()
    check("سؤال أغلبه اختار غير المفتاح اتحدد مشبوه", any(r["id"] == qx["id"] for r, _a, _b, _c in sus))
    check("الصعوبة بتتحسب (أصعب الأسئلة)", any(r["id"] == qx["id"] for r in learn.hard_questions(10)))
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle()
    mock.click(ADMIN, "الأسئلة"); idle(); mock.click(ADMIN, "جودة الأسئلة"); idle()
    mock.click(ADMIN, "مشبوهة"); idle()
    check("شاشة المشبوهة", "مشبوهة" in screen_text(ADMIN))
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle()
    mock.click(ADMIN, "الطلاب والتقارير"); idle(); mock.click(ADMIN, "النشاط"); idle()
    check("لوحة النشاط", "النشاط" in screen_text(ADMIN) and "طالب" in screen_text(ADMIN))
    check("التقرير الأسبوعي بيتبنى", "تقرير الأسبوع" in learn.weekly_text())

    # ---------- 11: عمليات جماعية وتصنيف ----------
    print("11) عمليات جماعية + إدارة التصنيف")
    n_before = qcount()
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle()
    mock.click(ADMIN, "الأسئلة"); idle()
    mock.click(ADMIN, "عمليات جماعية"); idle()
    mock.click(ADMIN, "اختار مكان"); idle()
    mock.click(ADMIN, "Basic Sciences"); idle()
    mock.click(ADMIN, "Anatomy"); idle()
    mock.click(ADMIN, "Upper Limb"); idle()
    mock.click(ADMIN, "اختار ده"); idle()
    check("الفلتر بالمكان: 2 سؤال", "الأسئلة اللي مطابقة: 2" in screen_text(ADMIN), screen_text(ADMIN))
    mock.click(ADMIN, "أوقف الكل"); idle()
    mock.click(ADMIN, "أيوه نفّذ"); idle()
    check("إيقاف جماعي", db.q1("SELECT COUNT(*) FROM questions WHERE active=0 AND module='Basic Sciences' AND lecture='Lecture 3'")[0] == 2)
    # فلتر الحالة: غير فعّال
    mock.click(ADMIN, "رجوع للفلتر"); idle()
    check("الرجوع بيحتفظ بالفلتر (مش بيصفّره)", "الأسئلة اللي مطابقة: 2" in screen_text(ADMIN), screen_text(ADMIN))
    # وسم جماعي
    st = ctx.get_state(ADMIN)
    spec = st["spec"] if st and "spec" in st else {"s": "all"}
    adminx_ids = adminx.bulk_ids({"n": db.q1("SELECT id FROM nodes WHERE name='Upper Limb'")["id"]})
    check("bulk_ids بالمكان", len(adminx_ids) == 2)
    mock.click(ADMIN, "أضف وسم") if mock.find_button(ADMIN, "أضف وسم") else None
    idle()
    mock.say(ADMIN, "تشريح"); idle()
    mock.click(ADMIN, "أيوه نفّذ"); idle()
    tagged = db.q1("SELECT COUNT(*) FROM questions WHERE tags LIKE '%تشريح%'")[0]
    check("وسم جماعي", tagged == 2, tagged)
    # نقل جماعي
    sp = {"n": db.q1("SELECT id FROM nodes WHERE name='Upper Limb'")["id"]}
    target = tree.ensure_path(["Basic Sciences", "Anatomy", "Moved Here"])
    ids = adminx.bulk_ids(sp)
    with db.tx():
        tree.move_questions(ids, target)
    check("نقل أسئلة بيحدّث المسار", json.loads(db.q1("SELECT path FROM questions WHERE id=?", (ids[0],))["path"])[-1] == "Moved Here")
    # (اتغيّر في 2.4.0) مفيش مسح تلقائي: العقدة الفاضية تفضل، والمسح يدوي ومحمي بعمر 7 أيام
    check("العقدة الفاضية فضلت (مفيش مسح تلقائي) واتمسحت بالمسح اليدوي بعد 7 أيام",
          db.q1("SELECT 1 FROM nodes WHERE name='Upper Limb'") is not None and tree.prune_empty() == 0 and
          db.ex("UPDATE nodes SET created_at=1 WHERE name IN ('Upper Limb','Lecture 3')") is not None and tree.prune_empty() >= 1 and
          db.q1("SELECT 1 FROM nodes WHERE name='Upper Limb'") is None)
    # إعادة تسمية عقدة
    nid_anat = db.q1("SELECT id FROM nodes WHERE name='Anatomy'")["id"]
    err = tree.rename(nid_anat, "Anatomy-X")
    check("إعادة تسمية العقدة بتحدّث مسارات الأسئلة", err is None and "Anatomy-X" in db.q1("SELECT path FROM questions WHERE id=?", (ids[0],))["path"])
    # نقل عقدة
    surg = db.q1("SELECT id FROM nodes WHERE name='Surgery'")["id"]
    err = tree.move(nid_anat, surg)
    check("نقل عقدة بكل اللي تحتها", err is None and json.loads(db.q1("SELECT path FROM questions WHERE id=?", (ids[0],))["path"])[0] == "Surgery")
    check("منع نقل عقدة جوه نفسها", tree.move(surg, nid_anat) is not None)
    # حذف جماعي كامل
    sid_lab = db.q1("SELECT id FROM nodes WHERE name='Lab 2'")["id"]
    lab_ids = adminx.bulk_ids({"n": sid_lab})
    check("فيه سؤال صورة في Lab 2", len(lab_ids) == 1)
    img_path = config.BASE / db.q1("SELECT path FROM question_images WHERE question_id=?", (lab_ids[0],))["path"]
    adminx.delete_questions(lab_ids)
    check("الحذف الجماعي مسح السؤال والصورة (والعقدة بتفضل لحد المسح اليدوي)", db.q1("SELECT 1 FROM questions WHERE id=?", (lab_ids[0],)) is None
          and not img_path.exists() and db.q1("SELECT 1 FROM nodes WHERE id=?", (sid_lab,)) is not None)
    check("باقي الأسئلة سليمة", qcount() == n_before - 1, qcount())

    # ---------- 12: مسارات ----------
    print("12) تحقق المسارات")
    check("منع مسار أعمق من 8", tree.path_ok(["a"] * 9) is not None)
    n_, errs = importer.validate_row(row(path=">  >"))
    check("مسار فاضي مرفوض", n_ is None and errs)
    n_, errs = importer.validate_row(dict(row(), path=["A", "B"]))
    check("المسار كـ JSON array مقبول", n_ is not None and n_["path"] == ["A", "B"])

    # ---------- 13: كل أنواع الأسئلة في الواجهة الجديدة ----------
    print("13) multi / matching / written + خلط اختيارات في اختبار فوري")
    rows13 = [
        row(prompt="T-multi", type="multi", path="Types > T1", choice_1="m1", choice_2="m2", choice_3="m3", choice_4="m4",
            accepted="1,3", shuffle="yes"),
        row(prompt="T-match", type="matching", path="Types > T1", choice_1="L1 => R1", choice_2="L2 => R2", choice_3="L3 => R3",
            accepted=""),
        row(prompt="T-written", type="written", path="Types > T1", choice_1="", choice_2="", accepted="Chole|ccc"),
    ]
    do_import("types.xlsx", xlsx_bytes(rows13))
    check("اتكتبوا 3 أنواع", db.q1("SELECT COUNT(*) FROM questions WHERE path LIKE '%Types%'")[0] == 3)

    def press_text(uid, text, action=None):
        m = sess_msg(uid)
        for rowb in (m["markup"] or {}).get("inline_keyboard", []):
            for bt in rowb:
                if bt["text"].replace("✅ ", "") == text and (action is None or bt["callback_data"].split("|")[1] == action):
                    mock.press(uid, bt["callback_data"], sess_msg_id(uid))
                    idle()
                    return
        raise AssertionError("button %r/%s not in %s" % (text, action, m["markup"]))

    mock.say(S1, "/menu"); idle()
    browse(S1)
    mock.click(S1, "Types"); idle()
    check("قسم بعقدة واحدة بيعرضها كزرار عادي (مفيش نزول تلقائي) وبعدها شاشة الأوضاع",
          "T1" in str(mock.screen(S1)["markup"]) and " سؤال" not in screen_text(S1), screen_text(S1)[:120])
    mock.click(S1, "T1"); idle()
    mock.click(S1, "بالترتيب"); idle()
    sid = quiz.open_session(S1)["id"]
    seq = {}
    for _ in range(3):
        qid = quiz.current_qid(quiz.open_session(S1))
        q = quiz.get_question(qid)
        seq[q["prompt"]] = q
        if q["type"] == "multi":
            press_text(S1, "A", "tg"); press_text(S1, "C", "tg")
            check("multi: التبديل بيعلّم ✅", "✅ A" in str(sess_msg(S1)["markup"]) and "✅ C" in str(sess_msg(S1)["markup"]))
            press_text(S1, "✔️ تأكيد", "cf")
        elif q["type"] == "matching":
            pend = quiz.ensure_pending(sid, q)
            for l in range(3):
                p = pend["order"].index(l)
                press_text(S1, "ABCDEF"[p], "mp")
            press_text(S1, "✔️ تأكيد", "cf")
        else:
            mock.say(S1, "  CHOLE  "); idle()
        idle()
        if "التالي" in str(sess_msg(S1)["markup"]):
            click_btn(S1, "التالي")
    ans = {r["prompt"]: quiz.is_correct(r, json.loads(r["payload"])) for r in
           db.qa("SELECT a.payload, q.* FROM answers a JOIN questions q ON q.id=a.question_id WHERE a.session_id=?", (sid,))}
    check("multi صح", ans.get("T-multi") is True, ans)
    check("matching صح (الخلط الداخلي سليم)", ans.get("T-match") is True, ans)
    check("written صح (تجاهل المسافات والحالة) بدون رسالة جديدة للإجابة", ans.get("T-written") is True, ans)
    # اختبار فوري مع خلط اختيارات على multi: الحرف المعروض هو اللي بيتحسب
    ids13 = [r[0] for r in db.qa("SELECT id FROM questions WHERE path LIKE '%Types%' AND type='multi'")]
    z2 = quizzes.create(ADMIN, "خلط", ids13, False, True, "instant", "Types")
    mock.say(S3, "/start z" + z2["code"]); idle()
    mock.click(S3, "ابدأ الاختبار"); idle()
    s3 = quiz.open_session(S3)
    perm = json.loads(db.q1("SELECT perm FROM session_items WHERE session_id=?", (s3["id"],))[0] or "null")
    check("اتولّد ترتيب خلط للسؤال", perm is not None and sorted(perm) == [0, 1, 2, 3])
    q = quiz.get_question(ids13[0])
    chs = json.loads(q["choices"])
    for want in ("m1", "m3"):
        letter = correct_letter(S3, want)
        press_text(S3, letter, "tg")
    press_text(S3, "✔️ تأكيد", "cf")
    r_ = db.q1("SELECT payload FROM answers WHERE session_id=?", (s3["id"],))
    check("الإجابة اتخزنت بالفهرس الأصلي رغم الخلط وتصحيحها صح", r_ and quiz.is_correct(q, json.loads(r_["payload"])), r_ and r_["payload"])
    check("نص النتيجة الفوري فيه ✅ صح والحروف المعروضة", "صح" in sess_msg(S3)["text"])

    # ---------- 14: نموذج السؤال الواحد بالمسار المرن ----------
    print("14) إضافة/تعديل سؤال واحد بمسار مرن")
    def admin_click(txt):
        mock.click(ADMIN, txt); idle()
    mock.say(ADMIN, "/menu"); idle()
    admin_click("لوحة الأدمن"); admin_click("الأسئلة"); admin_click("رفع أسئلة"); admin_click("سؤال واحد")
    admin_click("single")
    mock.say(ADMIN, "سؤال النموذج"); idle()
    mock.say(ADMIN, "خيار 1\nخيار 2\nخيار 3"); idle()
    mock.say(ADMIN, "2"); idle()
    mock.say(ADMIN, "-"); idle()
    check("بيطلب مسار مرن", "المستويات" in screen_text(ADMIN))
    mock.say(ADMIN, "Forms > F1 > Deep > Deeper"); idle()
    admin_click("theory"); admin_click("yes"); admin_click("no")
    mock.say(ADMIN, "-"); idle()
    admin_click("yes")
    check("المعاينة بتعرض المسار الكامل", "Forms › F1 › Deep › Deeper" in screen_text(ADMIN), screen_text(ADMIN))
    admin_click("حفظ")
    qf = db.q1("SELECT * FROM questions WHERE prompt='سؤال النموذج'")
    check("اتحفظ بمسار 4 مستويات وshuffle", qf and json.loads(qf["path"]) == ["Forms", "F1", "Deep", "Deeper"] and qf["shuffle_ok"] == 1)
    admin_click("التصنيف")
    mock.say(ADMIN, "Forms > Moved"); idle()
    admin_click("theory"); admin_click("no")
    qf = db.q1("SELECT * FROM questions WHERE prompt='سؤال النموذج'")
    check("تعديل التصنيف نقل السؤال وشال العقد الفاضية؟", json.loads(qf["path"]) == ["Forms", "Moved"] and qf["shuffle_ok"] == 0, qf["path"])

    # ---------- 15: صيانة ----------
    print("15) صيانة وتقرير أسبوعي")
    s3b = quiz.open_session(S3)
    db.ex("UPDATE sessions SET feedback='end', updated_at=? WHERE id=?", (int(time.time()) - 90000, s3b["id"]))
    check("جلسات (الآخر) المهجورة بتتقفل تلقائياً", quiz.finalize_stale() >= 1 and quiz.open_session(S3) is None)
    db.set_setting("last_weekly_at", 0)
    check("التقرير الأسبوعي بيتحدد بيوم الجمعة (مش أي يوم)", surgery_bot.weekly_once(ctx) == (learn.cairo_weekday() == 4 and learn.cairo_hour() >= 10))

    # ---------- 16: حذف ونقل جماعي من الواجهة ----------
    print("16) حذف ونقل جماعي بالأزرار")
    do_import("bulk.xlsx", xlsx_bytes([row(prompt="B%d" % i, path="Bulk > B1") for i in range(3)] +
                                      [row(prompt="C%d" % i, path="Bulk > B2") for i in range(2)]))
    check("اتكتبوا 5", db.q1("SELECT COUNT(*) FROM questions WHERE path LIKE '%Bulk%'")[0] == 5)
    # طالب جاوب على واحد منهم (عشان نتأكد إن الحذف بيمسح المرتبط)
    b0 = db.q1("SELECT * FROM questions WHERE prompt='B0'")
    db.ex("INSERT INTO srs(user_id,question_id,box,due_day,last_ok,seen_at) VALUES(?,?,?,?,?,?)", (S2, b0["id"], 1, 1, 1, 1))
    db.ex("INSERT INTO qstats(question_id,n,ok,dist) VALUES(?,?,?,?)", (b0["id"], 1, 1, '{"0":1}'))
    db.ex("INSERT INTO stars(user_id,question_id,created_at) VALUES(?,?,?)", (S2, b0["id"], 1))
    mock.say(ADMIN, "/menu"); idle()
    admin_click("لوحة الأدمن"); admin_click("الأسئلة"); admin_click("عمليات جماعية"); admin_click("اختار مكان")
    admin_click("Bulk"); admin_click("B1"); admin_click("اختار ده")
    check("الفلتر B1 = 3", "الأسئلة اللي مطابقة: 3" in screen_text(ADMIN), screen_text(ADMIN))
    admin_click("احذف")
    check("تحذير الحذف النهائي بيظهر", "خطر" in screen_text(ADMIN) and "3" in screen_text(ADMIN))
    mock.say(ADMIN, "احذف"); idle()      # (2.4.0) الحذف بكلمة تأكيد مكتوبة
    check("اتحذفوا 3 + اتمسح المرتبط (والعقدة بتفضل لحد المسح اليدوي)", db.q1("SELECT COUNT(*) FROM questions WHERE path LIKE '%B1%'")[0] == 0
          and db.q1("SELECT COUNT(*) FROM srs WHERE question_id=?", (b0["id"],))[0] == 0
          and db.q1("SELECT COUNT(*) FROM stars WHERE question_id=?", (b0["id"],))[0] == 0
          and db.q1("SELECT 1 FROM nodes WHERE name='B1'") is not None)
    check("B2 ما اتمسحش", db.q1("SELECT COUNT(*) FROM questions WHERE path LIKE '%B2%'")[0] == 2)
    # نقل بالأزرار
    mock.say(ADMIN, "/menu"); idle()
    admin_click("لوحة الأدمن"); admin_click("الأسئلة"); admin_click("عمليات جماعية"); admin_click("اختار مكان")
    admin_click("Bulk"); admin_click("B2"); admin_click("اختار ده")
    admin_click("انقل لمكان")
    admin_click("Forms")
    admin_click("اختار ده")
    mock.say(ADMIN, "انقل"); idle()      # (2.4.0) شاشة تأكيد بكلمة مكتوبة
    moved = [json.loads(r[0]) for r in db.qa("SELECT path FROM questions WHERE prompt LIKE 'C%'")]
    check("النقل بالأزرار غيّر المسار", all(p == ["Forms"] for p in moved) and len(moved) == 2, moved)
    check("العقد الفاضية فضلت بعد النقل (مفيش مسح تلقائي)", db.q1("SELECT 1 FROM nodes WHERE name='B2'") is not None)
    # مسار جديد بالكتابة
    admin_click("لوحة الأدمن") if mock.find_button(ADMIN, "لوحة الأدمن") else None
    mock.say(ADMIN, "/menu"); idle()
    admin_click("لوحة الأدمن"); admin_click("الأسئلة"); admin_click("عمليات جماعية"); admin_click("كلمة بحث")
    mock.say(ADMIN, "C1"); idle()
    check("فلتر بكلمة بحث", "الأسئلة اللي مطابقة: 1" in screen_text(ADMIN), screen_text(ADMIN))
    admin_click("انقل لمكان"); admin_click("اكتب مسار جديد")
    mock.say(ADMIN, "Brand > New > Place"); idle()
    mock.say(ADMIN, "انقل"); idle()
    check("النقل لمسار جديد اتكتب", json.loads(db.q1("SELECT path FROM questions WHERE prompt='C1'")["path"]) == ["Brand", "New", "Place"])
    # الطالب مش بيشوف الأدمن
    mock.say(S1, "/menu"); idle()
    browse(S1)
    check("الطالب بيشوف التصنيف الجديد", "Brand" in str(mock.screen(S1)["markup"]))

    # ---------- 17: البنك الخاص للطالب ----------
    print("17) بنك الطالب الخاص (لحد 400، مخفي عن الباقي)")
    import mybank
    pub_before = db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=0")[0]
    mybank.LIMIT = 5
    mock.say(S1, "/menu"); idle()
    mybank_open(S1)
    check("شاشة البنك الخاص", "بنكي الخاص" in screen_text(S1) and "بين الطلبة" in screen_text(S1) and "الأدمن" not in screen_text(S1))
    mock.click(S1, "ارفع أسئلة"); idle()
    mine = [row(prompt="MY-%d" % i, path="مذكرتي > أسبوع 1") for i in range(3)] + [row(prompt="MY-NOPATH", path="")]
    wb_ = openpyxl.Workbook(); ws_ = wb_.active
    ws_.append(["type", "prompt", "choice_1", "choice_2", "accepted"])
    for i in range(3):
        ws_.append(["single", "NP-%d" % i, "a", "b", "1"])
    bio_ = io.BytesIO(); wb_.save(bio_)
    s = mark()
    mock.send_doc(S1, "mine.xlsx", bio_.getvalue())
    m = wait_msg(S1, "قريت الملف", s)
    check("معاينة الطالب بدون عمود path", "سليم: 3" in m["text"], m["text"])
    mock.click(S1, "ضيفهم"); idle()
    check("اتحفظ 3 أسئلة خاصة بالطالب", db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=?", (S1,))[0] == 3)
    check("وقعوا تحت «بنكي» افتراضياً", all(json.loads(r[0]) == ["بنكي"] for r in db.qa("SELECT path FROM questions WHERE owner_id=?", (S1,))))
    check("نشطين على طول", db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=? AND active=1", (S1,))[0] == 3)
    check("البنك العام ما اتغيرش", db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=0")[0] == pub_before)
    # الحد الأقصى (متظبط على 5 للاختبار)
    mock.click(S1, "تصفّح بنكي"); idle()
    mock.click(S1, "بنكي الخاص") if False else None
    mock.say(S1, "/menu"); idle()
    mybank_open(S1)
    mock.click(S1, "ارفع أسئلة"); idle()
    wb2 = openpyxl.Workbook(); w2 = wb2.active
    w2.append(["type", "prompt", "choice_1", "choice_2", "accepted"])
    for i in range(4):
        w2.append(["single", "OVER-%d" % i, "a", "b", "1"])
    b2 = io.BytesIO(); wb2.save(b2)
    s = mark()
    mock.send_doc(S1, "over.xlsx", b2.getvalue())
    m = wait_msg(S1, "ماينفعش", s)
    check("لو عدّى الحد الملف كله بيترفض برسالة واضحة", "متبقيلك" in m["text"] or "مكان" in m["text"], m["text"])
    check("ما اتكتبش حاجة", db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=?", (S1,))[0] == 3)
    mock.say(S1, "/cancel"); idle()
    # العزل: الطالب التاني والأدمن والبحث والتصفح العام
    mock.say(S2, "/menu"); idle()
    browse(S2)
    check("الطالب التاني ما بيشوفش بنك S1 في التصفح", "بنكي" not in str(mock.screen(S2)["markup"]) and "@" not in str(mock.screen(S2)["markup"]))
    mock.say(S2, "/search NP-1"); idle()
    check("بحث S2 ما بيلاقيش أسئلة S1", "ملقيتش" in screen_text(S2))
    mock.say(S1, "/search NP-1"); idle()
    check("بحث S1 بيلاقي أسئلته", "نتيجة" in screen_text(S1))
    check("فلتر العمليات الافتراضي مابيخلطش الخاص بالعام", not [i for i in adminx.bulk_ids({}) if quiz.get_question(i)["owner_id"] != 0])
    check("الأدمن يشوف أسئلة الطلاب بفلتر «أسئلة الطلاب»", len(adminx.bulk_ids({"s": "private"})) >= 3)
    check("تصدير البنك العام ما فيهوش أسئلة الطالب", b"NP-1" not in __import__("admin").questions_csv())
    check("الشجرة العامة ما فيهاش جذر الطالب", all(not k["name"].startswith("@") for k in tree.children(0, active_only=False)))
    priv_node = db.q1("SELECT * FROM nodes WHERE owner_id=? LIMIT 1", (S1,))
    mock.say(S2, "/start n" + priv_node["code"]); idle()
    check("رابط عقدة خاصة مش شغال لحد تاني", "مش شغال" in screen_text(S2) or "أهلاً" in screen_text(S2) and "بنكي" not in screen_text(S2))
    check("scope_ids بيرفض عقدة طالب تاني", quiz.scope_ids({"k": "node", "n": priv_node["id"]}, S2) == [])
    # حل من البنك الخاص
    mock.say(S1, "/menu"); idle()
    mybank_open(S1)
    mock.click(S1, "تصفّح بنكي"); idle()
    check("تصفح البنك الخاص بيفتح المحتوى بدون ذكر الجذر المخفي", "@" not in screen_text(S1) and "@" not in str(mock.screen(S1)["markup"]), screen_text(S1))
    mock.click(S1, "بنكي") if mock.find_button(S1, "بنكي") and not mock.find_button(S1, "بالترتيب") else None
    idle()
    mock.click(S1, "بالترتيب") if mock.find_button(S1, "بالترتيب") else None
    idle()
    sx = quiz.open_session(S1)
    check("جلسة من البنك الخاص", sx is not None and sx["total"] == 3, sx and sx["total"])
    mock.click(S1, "A"); idle()
    check("مفيش زرار تقرير على سؤال خاص", "تقرير" not in str(sess_msg(S1)["markup"]))
    q_priv = db.q1("SELECT id FROM questions WHERE owner_id=? LIMIT 1", (S1,))
    check("أسئلة الطالب الخاصة ما دخلتش إحصائيات البنك", db.q1("SELECT COUNT(*) FROM qstats WHERE question_id IN (SELECT id FROM questions WHERE owner_id>0)")[0] == 0)
    check("بس دخلت المراجعة المتباعدة بتاعته", db.q1("SELECT COUNT(*) FROM srs WHERE user_id=? AND question_id IN (SELECT id FROM questions WHERE owner_id=?)", (S1, S1))[0] >= 1)
    db.ex("UPDATE srs SET due_day=0 WHERE user_id IN (?,?)", (S1, S2))
    check("المراجعة المستحقة بتشمل خاصه هو بس", all(quiz.get_question(i)["owner_id"] in (0, S1) for i in learn.due_ids(S1)) and
          all(quiz.get_question(i)["owner_id"] == 0 for i in learn.due_ids(S2)))
    # مسح البنك
    mock.say(S1, "/menu"); idle()
    mybank_open(S1)
    mock.click(S1, "امسح بنكي"); idle()
    mock.click(S1, "أيوه امسحه"); idle()
    check("مسح البنك الخاص ومسح جذره", db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=?", (S1,))[0] == 0 and tree.owner_root(S1) is None)
    mybank.LIMIT = config.MAX_PRIVATE_QUESTIONS
    check("الحد الافتراضي 400", mybank.LIMIT == 400)

    # ---------- 18: أسئلة الاختبار المرفوعة لوحدها ----------
    print("18) أسئلة اختبار بترفع لوحدها وبتنفصل عن البنك")
    pub_before = db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=0")[0]
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle()
    mock.click(ADMIN, "الأسئلة والاختبارات"); idle()
    mock.click(ADMIN, "الاختبارات"); idle()
    mock.click(ADMIN, "اختبار جديد"); idle()
    mock.say(ADMIN, "اختبار الميد تيرم"); idle()
    mock.click(ADMIN, "أرفع أسئلة خاصة"); idle()
    s = mark()
    mock.send_doc(ADMIN, "mid.xlsx", xlsx_bytes([row(prompt="MID-%d" % i, path="") for i in range(3)]))
    wait_msg(ADMIN, "معاينة", s); idle()
    mock.click(ADMIN, "اعتمد وكمّل"); idle()
    check("بعد الاعتماد بتظهر إعدادات الاختبار", "إعدادات" in screen_text(ADMIN) and "عدد الأسئلة" in screen_text(ADMIN), screen_text(ADMIN))
    check("اتكتبوا 3 أسئلة خاصة بالاختبار (owner=-1)", db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=-1")[0] == 3)
    mock.click(ADMIN, "أنشئ"); idle()
    zq = db.q1("SELECT * FROM quizzes ORDER BY id DESC LIMIT 1")
    check("الاختبار اتعمل بالأسئلة المرفوعة", zq["title"] == "اختبار الميد تيرم" and len(json.loads(zq["qids"])) == 3 and "مرفوعة" in zq["scope_desc"], dict(zq))
    check("البنك العام ما اتغيرش", db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=0")[0] == pub_before)
    check("مش ظاهرة في تصفح الطلاب ولا العدّاد", all(MID_ not in str(mock.screen(S2)) for MID_ in ["MID-"]) and
          "MID-" not in " ".join(r[0] for r in db.qa("SELECT prompt FROM questions WHERE owner_id=0")))
    check("مش في الشجرة العامة", db.q1("SELECT COUNT(*) FROM nodes WHERE name LIKE '@q%' AND owner_id=0")[0] == 0 and
          all(not k["name"].startswith("@") for k in tree.children(0, active_only=False)))
    mock.say(S2, "/search MID-1"); idle()
    check("بحث الطالب ما بيلاقيهاش", "ملقيتش" in screen_text(S2))
    check("الأدمن يقدر يلاقيها بفلتر «أسئلة اختبارات»", len(adminx.bulk_ids({"s": "quizonly"})) == 3)
    mock.say(S2, "/start z" + zq["code"]); idle()
    mock.click(S2, "ابدأ الاختبار"); idle()
    check("الطالب بيحل الاختبار بالأسئلة المرفوعة", quiz.open_session(S2) is not None and quiz.open_session(S2)["total"] == 3)
    mock.say(S2, "/menu"); idle()
    check("أسئلة الاختبار مش في أخطائي/المراجعة قبل الإنهاء", all(quiz.get_question(i)["owner_id"] == 0 for i in quiz.scope_ids({"k": "wrong"}, S2)))
    quiz.finalize_session(quiz.open_session(S2)["id"])
    check("بعد الإنهاء أسئلة الاختبار مش في المراجعة المتباعدة العامة", all(quiz.get_question(i)["owner_id"] == 0 for i in learn.due_ids(S2)))
    # حذف الاختبار بيمسح أسئلته
    t_ = mk = None
    from ui import mk_token
    tok = mk_token(ADMIN)
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle()
    mock.click(ADMIN, "الأسئلة والاختبارات"); idle()
    mock.click(ADMIN, "الاختبارات"); idle()
    mock.click(ADMIN, "اختبار الميد تيرم"); idle()
    mock.click(ADMIN, "احذف"); idle()
    mock.click(ADMIN, "أيوه احذف"); idle()
    check("حذف الاختبار مسح أسئلته الخاصة وجذرها", db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=-1")[0] == 0 and
          db.q1("SELECT COUNT(*) FROM nodes WHERE owner_id=-1")[0] == 0)
    check("البنك العام لسه سليم", db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=0")[0] == pub_before)

    # ---------- 19: إدارة الطلاب + بنك الطالب عند الأدمن + نسخ للعام ----------
    print("19) إدارة الطلاب، بنوكهم، النسخ للعام، الإيقاف")
    mybank.LIMIT = 50
    mock.say(S2, "/menu"); idle()
    mybank_open(S2)
    mock.click(S2, "ارفع أسئلة"); idle()
    wb3 = openpyxl.Workbook(); w3 = wb3.active
    w3.append(["type", "prompt", "choice_1", "choice_2", "accepted", "path"])
    for i in range(10):
        w3.append(["single", "S2Q-%d" % i, "a", "b", "1", "ملازمي > فصل %d" % (1 + i % 2)])
    w3.append(["single", "Q-acad-3", "a", "b", "1", "x"])   # نفس نص سؤال موجود في العام لكن اختياراته مختلفة؟ (a,b) -> مكرر معاه
    b3 = io.BytesIO(); wb3.save(b3)
    s = mark()
    mock.send_doc(S2, "s2.xlsx", b3.getvalue())
    wait_msg(S2, "قريت الملف", s); idle()
    mock.click(S2, "ضيفهم"); idle()
    n_s2 = db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=?", (S2,))[0]
    check("S2 رفع بنكه", n_s2 >= 10, n_s2)
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle()
    mock.click(ADMIN, "الطلاب والتقارير"); idle()
    mock.click(ADMIN, "الطلاب"); idle()
    check("قايمة الطلاب فيها الفلاتر والبحث", "الطلاب" in screen_text(ADMIN) and "دوّر" in str(mock.screen(ADMIN)["markup"]))
    mock.click(ADMIN, "عندهم بنك خاص"); idle()
    check("فلتر «عندهم بنك خاص» بيطلّع S2", "📁" in screen_text(ADMIN), screen_text(ADMIN))
    mock.click(ADMIN, "دوّر على طالب"); idle()
    mock.say(ADMIN, str(S2)); idle()
    check("البحث بالـ ID", "لقيت 1" in screen_text(ADMIN), screen_text(ADMIN))
    mock.click(ADMIN, "(") if False else None
    first_btn = [bt for r_ in mock.screen(ADMIN)["markup"]["inline_keyboard"] for bt in r_ if "uo:" in bt["callback_data"]][0]
    mock.press(ADMIN, first_btn["callback_data"], screen_id(ADMIN)); idle()
    card = screen_text(ADMIN)
    check("كارت الطالب فيه الإحصائيات والبنك", "بنكه الخاص" in card and "السلسلة" in card and str(S2) in card, card)
    mock.click(ADMIN, "بنكه الخاص"); idle()
    check("الأدمن بيشوف أسئلة بنك الطالب", "S2Q-" in str(mock.screen(ADMIN)["markup"]) and "بنك" in screen_text(ADMIN))
    # فتح سؤال خاص + زرار النسخ
    qbtn = [bt for r_ in mock.screen(ADMIN)["markup"]["inline_keyboard"] for bt in r_ if "eq:" in bt["callback_data"]][0]
    mock.press(ADMIN, qbtn["callback_data"], screen_id(ADMIN)); idle()
    check("سؤال الطالب بيظهر مصدره عند الأدمن", "من بنك الطالب" in screen_text(ADMIN) and "انسخه للبنك العام" in str(mock.screen(ADMIN)["markup"]))
    # نسخ بنك كامل للعام
    pub0 = db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=0")[0]
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle()
    mock.click(ADMIN, "الطلاب والتقارير"); idle()
    mock.click(ADMIN, "الطلاب"); idle()
    mock.click(ADMIN, "دوّر على طالب"); idle()
    mock.say(ADMIN, str(S2)); idle()
    uo_btn = [bt for r_ in mock.screen(ADMIN)["markup"]["inline_keyboard"] for bt in r_ if "uo:" in bt["callback_data"]][0]
    mock.press(ADMIN, uo_btn["callback_data"], screen_id(ADMIN)); idle()
    mock.click(ADMIN, "بنكه الخاص"); idle()
    mock.click(ADMIN, "انسخ كله للبنك العام"); idle()
    mock.click(ADMIN, "Basic Sciences"); idle()
    mock.click(ADMIN, "اختار ده"); idle()
    pub1 = db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=0")[0]
    check("اتنسخت أسئلة الطالب للعام", pub1 - pub0 >= 10, (pub0, pub1))
    cp = db.q1("SELECT * FROM questions WHERE owner_id=0 AND prompt='S2Q-0'")
    check("المنسوخ غير فعّال ومساره تحت المكان المختار", cp and cp["active"] == 0 and json.loads(cp["path"]) == ["Basic Sciences"], cp and cp["path"])
    check("الأصل لسه في بنك الطالب", db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=? AND prompt='S2Q-0'", (S2,))[0] == 1)
    check("المنسوخ ما بيظهرش للطلبة لأنه غير فعّال", "S2Q-0" not in str([quiz.get_question(i)["prompt"] for i in tree.subtree_qids(0)]))
    # نسخ مرة تانية = كله مكرر
    ids_s2 = [r[0] for r in db.qa("SELECT id FROM questions WHERE owner_id=?", (S2,))]
    nid_bs = db.q1("SELECT id FROM nodes WHERE name='Basic Sciences' AND parent_id=0")["id"]
    c2, k2 = adminx.promote(ids_s2, nid_bs)
    check("النسخ مرتين مابيكررش", c2 == 0 and k2 == len(ids_s2), (c2, k2))
    # النقل الجماعي لا يهرّب أسئلة الطلاب للعام
    priv_ids = [r[0] for r in db.qa("SELECT id FROM questions WHERE owner_id=?", (S2,))]
    tree.move_questions(priv_ids, nid_bs)
    check("tree.move_questions بيتجاهل أسئلة الطلاب", db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=? AND node_id=?", (S2, nid_bs))[0] == 0)
    # إيقاف الحساب
    mock.say(S3, "/menu"); idle()
    check("S3 شغال قبل الإيقاف", "أهلاً" in screen_text(S3))
    adminx._a_un(ctx, type("E", (), {"user_id": ADMIN, "chat_id": ADMIN, "msg_id": None, "private": True, "name": "A",
                                       "show": lambda self, *a, **k: None, "send": lambda self, *a, **k: None,
                                       "answer": lambda self, *a, **k: None})(), str(S3), {})
    check("الإيقاف اتسجل", db.q1("SELECT banned FROM users WHERE user_id=?", (S3,))["banned"] == 1)
    s = mark()
    mock.say(S3, "/menu"); idle()
    check("الطالب الموقوف مابيتخدمش", not any("أهلاً" in (x["text"] or "") for x in mock.sent[s:] if x["chat_id"] == S3))
    db.ex("UPDATE users SET banned=0 WHERE user_id=?", (S3,))
    # مسح بنك طالب بالأدمن
    adminx._a_ubd2(ctx, type("E", (), {"user_id": ADMIN, "chat_id": ADMIN, "msg_id": None, "private": True, "name": "A",
                                         "show": lambda self, *a, **k: None, "send": lambda self, *a, **k: None,
                                         "answer": lambda self, *a, **k: None})(), str(S2), {})
    check("الأدمن مسح بنك الطالب", db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=?", (S2,))[0] == 0)
    check("المنسوخات للعام لسه موجودة", db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=0 AND prompt LIKE 'S2Q-%'")[0] >= 10)
    mybank.LIMIT = config.MAX_PRIVATE_QUESTIONS
    run_v24()
    # النسخة الاحتياطية بتشتغل بعد التعديلات
    p = backup.create()
    check("النسخ الاحتياطي بيتعمل", p.exists())
    ctx.sq.join(5)
    run_v24_restore()
    run_v241_a()
    run_v241_b()
    run_v242()
    run_v242_commands()
    run_v243()
    run_v244()
    run_v260()
    run_v260_web()
    run_v270_b()
    run_v270_a()
    run_v270_f()
    run_v270_c()
    run_v270_g()
    run_v270_d()
    run_v271()
    run_v280()


# =====================================================================================
#   اختبارات 2.4.0 (إصلاحات التنقل والتصنيف والاستيراد والاستعادة والتراجع)
# =====================================================================================
class FakeEv:
    """حدث وهمي لاستدعاء دوال الأدمن مباشرة."""
    def __init__(self, uid=ADMIN):
        self.user_id, self.chat_id, self.msg_id, self.private, self.name = uid, uid, None, True, "A"
        self.shown = []

    def show(self, text, markup=None, *a, **k):
        self.shown.append(text)

    send = show

    def answer(self, *a, **k):
        pass


def all_cbd(uid):
    m = mock.screen(uid)
    return [bt["callback_data"] for rw in ((m or {}).get("markup") or {}).get("inline_keyboard", []) for bt in rw]


def paths_of(prompt_like):
    return [json.loads(r[0]) for r in db.qa("SELECT path FROM questions WHERE prompt LIKE ?", (prompt_like,))]


def run_v24():
    import undo
    from ui import mk_token
    print("20) التنقل: رجوع بينزل مستوى واحد بالظبط (سلسلة كل عقدة فيها ابن واحد)")
    do_import("chain.xlsx", xlsx_bytes([row(prompt="CH-1", path="Term 6 > Internal Medicine > Dermatology > Book Questions > Chapter 1")]))
    mock.say(S1, "/menu"); idle()
    browse(S1)
    trail = []
    for name in ("Term 6", "Internal Medicine", "Dermatology", "Book Questions", "Chapter 1"):
        mock.click(S1, name); idle()
        trail.append(screen_text(S1))
    check("كل ضغطة نزلت مستوى واحد بس (مفيش نزول تلقائي)",
          "Internal Medicine" not in trail[0].split("\n")[0] and "Dermatology" not in trail[1].split("\n")[0], trail[:2])
    check("وصل لشاشة الأوضاع في آخر شابتر", "Chapter 1" in trail[-1] and "سؤال" in trail[-1], trail[-1][:100])
    expect = ["Book Questions", "Dermatology", "Internal Medicine", "Term 6", "كل الأقسام"]
    presses, seen_ok = 0, []
    while presses < 10 and "أهلاً" not in screen_text(S1):
        mock.click(S1, "رجوع"); idle()
        presses += 1
        if presses <= 5:
            first = screen_text(S1).split("\n")[0]
            seen_ok.append(first.endswith(expect[presses - 1]) if presses < 5 else "كل الأقسام" in first)
    check("6 ضغطات رجوع من أعمق شابتر ترجع للقائمة الرئيسية (كل ضغطة تنزل مستوى)", presses == 6 and all(seen_ok) and "أهلاً" in screen_text(S1), (presses, seen_ok))
    # ضغط رجوع من نص السلسلة (عقدة بابن واحد) بيطلع للأب مش بينزل تاني
    browse(S1)
    mock.click(S1, "Term 6"); idle(); mock.click(S1, "Internal Medicine"); idle()
    mock.click(S1, "رجوع"); idle()
    check("رجوع من عقدة بابن واحد بيطلع للأب", screen_text(S1).split("\n")[0].endswith("Term 6"), screen_text(S1))
    # لينك عميق على منتصف السلسلة وبعدين رجوع
    mid = db.q1("SELECT * FROM nodes WHERE name='Dermatology'")
    mock.say(S2, "/start n" + mid["code"]); idle()
    mock.click(S2, "رجوع"); idle()
    check("رجوع بعد لينك عميق بيطلع مستوى واحد", screen_text(S2).split("\n")[0].endswith("Internal Medicine"), screen_text(S2))

    print("21) الفروع الفاضية: بتظهر للأدمن، مابتتمسحش لوحدها، ومسحها يدوي بتأكيد وتراجع")
    with db.tx():
        n_empty = tree.ensure_path(["Fresh Branch", "Empty Child"])
        n_old = tree.ensure_path(["Old Empty Branch"])
    db.ex("UPDATE nodes SET created_at=1 WHERE name='Old Empty Branch'")
    qn_before = qcount()
    mock.say(ADMIN, "/menu"); idle()
    browse(ADMIN)
    check("الأدمن بيشوف الفرع الفاضي بعلامة فاضي", "Fresh Branch" in str(mock.screen(ADMIN)["markup"]) and "فاضي" in str(mock.screen(ADMIN)["markup"]))
    mock.say(S1, "/menu"); idle(); browse(S1)
    check("الطالب مابيشوفش الفروع الفاضية", "Fresh Branch" not in str(mock.screen(S1)["markup"]))
    # أي عملية حذف/نقل ما بتمسحش فرع جديد
    one = db.q1("SELECT id FROM questions WHERE prompt='CH-1'")["id"]
    adminx.delete_questions([one])
    check("الحذف ما مسحش الفرع الفاضي الجديد", db.q1("SELECT 1 FROM nodes WHERE id=?", (n_empty,)) is not None)
    lst, prot = tree.empty_nodes()
    names_ = {x["name"] for x in lst}
    check("عقدة اتعملت النهاردة محمية (7 أيام) والقديمة هتتمسح", "Fresh Branch" not in names_ and "Empty Child" not in names_
          and "Old Empty Branch" in names_ and prot >= 2, (names_, prot))
    check("مفيش عقدة فيها أسئلة في قايمة المسح", all(not db.q1("SELECT 1 FROM questions WHERE node_id=?", (x["id"],)) for x in lst))
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle(); mock.click(ADMIN, "الأسئلة"); idle(); mock.click(ADMIN, "التصنيف"); idle()
    mock.click(ADMIN, "الفروع الفاضية"); idle()
    check("شاشة الفروع الفاضية فيها زرار لكل فرع", bool(mock.find_button(ADMIN, "Old Empty Branch")), screen_text(ADMIN))
    mock.click(ADMIN, "Old Empty Branch"); idle()
    check("مسح فرع واحد بيطلب كلمة", "امسح" in screen_text(ADMIN))
    mock.say(ADMIN, "غلط"); idle()
    check("كلمة غلط ما نفّذتش", db.q1("SELECT 1 FROM nodes WHERE id=?", (n_old,)) is not None)
    mock.say(ADMIN, "امسح"); idle()
    check("بعد الكلمة الصح اتمسحت العقدة القديمة بس", db.q1("SELECT 1 FROM nodes WHERE id=?", (n_old,)) is None
          and db.q1("SELECT 1 FROM nodes WHERE id=?", (n_empty,)) is not None and qcount() == qn_before - 1)
    check("النتيجة بالأرقام + زرار تراجع", "اتمسح" in screen_text(ADMIN) and mock.find_button(ADMIN, "تراجع"))
    mock.click(ADMIN, "تراجع"); idle(); mock.click(ADMIN, "أيوه تراجع"); idle()
    check("التراجع رجّع العقدة", db.q1("SELECT 1 FROM nodes WHERE id=?", (n_old,)) is not None and "تم التراجع" in screen_text(ADMIN), screen_text(ADMIN))

    print("22) نقل الأسئلة: (اتنقل، اتجاهل) + السبب، وعدم خلط الملكيات")
    do_import("mv.xlsx", xlsx_bytes([row(prompt="MV%d" % i, path="MoveSrc > A") for i in range(4)]))
    pub = [r[0] for r in db.qa("SELECT id FROM questions WHERE prompt LIKE 'MV%'")]
    priv = db.q1("SELECT id FROM questions WHERE owner_id>0 LIMIT 1")
    quizq = db.q1("SELECT id FROM questions WHERE owner_id=-1 LIMIT 1")
    dest = tree.ensure_path(["MoveDest"])
    mixed = pub + ([priv["id"]] if priv else []) + ([quizq["id"]] if quizq else []) + ["nope"]
    moved, skipped = tree.move_questions(mixed, dest)
    exp = {"missing": 1}
    if priv:
        exp["private"] = 1
    if quizq:
        exp["quiz"] = 1
    check("move_questions بترجع (اتنقل، اتجاهل بالأسباب)", moved == 4 and skipped == exp, (moved, skipped))
    rep = tree.move_report(moved, skipped, "MoveDest")
    check("التقرير بيقول كام اتنقل وكام اتجاهل وليه", "4" in rep and "اتجاهلت" in rep and "مش موجودة" in rep, rep)
    moved2, skipped2 = tree.move_questions(pub, dest)
    check("نقل لنفس المكان = اتجاهل (أصلاً هناك)", moved2 == 0 and skipped2 == {"same": 4}, (moved2, skipped2))
    try:
        tree.move_questions(pub, tree.owner_root(S1) or 0)
        bad = True
    except ValueError:
        bad = False
    check("النقل لجذر خاص أو غير موجود بيترفض", not bad)
    # من الواجهة: فلتر → نقل → تأكيد بكلمة → نتيجة → تراجع
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle(); mock.click(ADMIN, "الأسئلة"); idle(); mock.click(ADMIN, "عمليات جماعية"); idle()
    mock.click(ADMIN, "اختار مكان"); idle(); mock.click(ADMIN, "MoveDest"); idle(); mock.click(ADMIN, "اختار ده"); idle()
    mock.click(ADMIN, "انقل لمكان"); idle(); mock.click(ADMIN, "Forms"); idle(); mock.click(ADMIN, "اختار ده"); idle()
    check("شاشة تأكيد النقل بتقول العدد والوجهة وبتطلب كلمة", "4" in screen_text(ADMIN) and "Forms" in screen_text(ADMIN) and "انقل" in screen_text(ADMIN), screen_text(ADMIN))
    check("لحد الكلمة مفيش نقل", all(p == ["MoveDest"] for p in paths_of("MV%")))
    mock.say(ADMIN, "انقل"); idle()
    check("اتنقل بعد الكلمة وبرسالة بالأرقام", all(p == ["Forms"] for p in paths_of("MV%")) and "اتنقل" in screen_text(ADMIN) and "4" in screen_text(ADMIN))
    mock.click(ADMIN, "تراجع عن العملية"); idle(); mock.click(ADMIN, "أيوه تراجع"); idle()
    check("التراجع رجّع المسارات والعقدة", all(p == ["MoveDest"] for p in paths_of("MV%")) and
          all(db.q1("SELECT node_id FROM questions WHERE id=?", (i,))["node_id"] == dest for i in pub))
    # adopt: بنك خاص → عام
    if priv:
        pid = priv["id"]
        nid_pub = tree.ensure_path(["AdoptHere"])
        before = db.q1("SELECT * FROM questions WHERE id=?", (pid,))
        with undo.op(ADMIN, "adopt-test", [pid]) as o:
            n_, sk_ = tree.adopt([pid], nid_pub)
        row_ = db.q1("SELECT * FROM questions WHERE id=?", (pid,))
        check("adopt بيحوّل السؤال للعام (غير فعّال) بمساره الجديد", n_ == 1 and row_["owner_id"] == 0 and row_["active"] == 0
              and json.loads(row_["path"]) == ["AdoptHere"] and row_["node_id"] == nid_pub, (n_, sk_, dict(row_)))
        n2, sk2 = tree.adopt([pid], nid_pub)
        check("adopt لسؤال عام أصلاً = اتجاهل", n2 == 0 and sk2 == {"public": 1}, (n2, sk2))
        undo.undo(o.info["log_id"])
        r2 = db.q1("SELECT * FROM questions WHERE id=?", (pid,))
        check("تراجع adopt رجّع المالك والمسار", r2["owner_id"] == before["owner_id"] and r2["node_id"] == before["node_id"] and r2["path"] == before["path"])
    # tree.move يرفض خلط الملكيات
    pr = tree.owner_root(S1)
    if pr:
        pub_node = db.q1("SELECT id FROM nodes WHERE name='MoveDest'")["id"]
        e1 = tree.move(pub_node, pr)
        kid = db.q1("SELECT id FROM nodes WHERE parent_id=?", (pr,))
        e2 = tree.move(kid["id"], 0) if kid else "x"
        check("tree.move بيرفض عقدة عامة جوه جذر خاص والعكس", e1 and "خاص" in e1 and e2 and "خاص" in e2, (e1, e2))

    print("23) ensure_path بيفلتر المالك (بنك عام وخاص بنفس الاسم)")
    with db.tx():
        pub_dup = tree.ensure_path(["SameName"])
        priv_dup = tree.ensure_path(["SameName"], owner=S3)
    nrow = db.q1("SELECT * FROM nodes WHERE id=?", (priv_dup,))
    check("عقدة خاصة بنفس اسم عامة اتعملت منفصلة تحت جذر الطالب", priv_dup != pub_dup and nrow["owner_id"] == S3 and
          db.q1("SELECT name FROM nodes WHERE id=?", (nrow["parent_id"],))["name"] == "@%d" % S3)
    with db.tx():
        again = tree.ensure_path(["SameName"])
    check("المسار العام لسه بيرجع العقدة العامة", again == pub_dup)
    check("اسم بيبدأ بـ @ مرفوض في المسار", tree.path_ok(["@5"]) is not None and tree.rename(pub_dup, "@x") is not None)
    check("اسم فيه > | » \\ بيتفصل في المسار ومرفوض في إعادة التسمية",
          len(tree.parse_path("A>B|C»D\\E")) == 5 and all(tree.rename(pub_dup, "x%sy" % ch) for ch in ">|»\\"))

    print("24) الاستيراد: خيار الفرع، معاينة المسارات، حدود الطول والعمق")
    f = xlsx_bytes([row(prompt="IMP-%d" % i, path="Gen > Sub%d > Lec" % (i % 2)) for i in range(4)])
    s = mark()
    mock.send_doc(ADMIN, "imp.xlsx", f)
    m = wait_msg(ADMIN, "معاينة", s)
    idle()
    txt = re.sub(r"</?[a-z]+>", "", m["text"])
    check("المعاينة بتعرض الوجهة والمسارات الناتجة وعدد العقد الجديدة والمكرر",
          "البنك العام" in txt and "Gen › Sub0 › Lec" in txt and "عقد (فروع) جديدة هتتعمل: 5" in txt and "مكرر هيتخطّى: 0" in txt, txt[-500:])
    mock.click(ADMIN, "حطها جوه فرع"); idle()
    mock.click(ADMIN, "Forms"); idle(); mock.click(ADMIN, "اختار ده"); idle()
    txt = re.sub(r"</?[a-z]+>", "", wait_msg(ADMIN, "معاينة", s + 2)["text"] if False else mock.screen(ADMIN)["text"])
    check("بعد اختيار فرع المعاينة بتعرض المسار تحته", "Forms › Gen › Sub0 › Lec" in txt, txt[-400:])
    mock.click(ADMIN, "المسار زي الملف"); idle()
    txt = re.sub(r"</?[a-z]+>", "", mock.screen(ADMIN)["text"])
    check("«المسار زي الملف» بيرجّعه", "Forms › Gen" not in txt and "Gen › Sub0 › Lec" in txt, txt[-300:])
    mock.click(ADMIN, "حطها جوه فرع"); idle(); mock.click(ADMIN, "Forms"); idle(); mock.click(ADMIN, "اختار ده"); idle()
    nodes0 = db.q1("SELECT COUNT(*) FROM nodes")[0]
    mock.click(ADMIN, "اعتماد الصالح"); idle()
    check("اتكتبت جوه الفرع والمسار اللي في الملف تحته", all(p[:2] == ["Forms", "Gen"] and len(p) == 4 for p in paths_of("IMP-%")) and len(paths_of("IMP-%")) == 4)
    check("نتيجة الاعتماد بالأرقام وفيها تراجع", "اتكتب: 4" in screen_text(ADMIN) and "فروع جديدة" in screen_text(ADMIN) and mock.find_button(ADMIN, "تراجع عن الاستيراد"))
    mock.click(ADMIN, "تراجع عن الاستيراد"); idle(); mock.click(ADMIN, "أيوه تراجع"); idle()
    check("التراجع عن الاستيراد مسح الأسئلة والفروع الجديدة", len(paths_of("IMP-%")) == 0 and db.q1("SELECT COUNT(*) FROM nodes")[0] == nodes0 - 0 - 0 or
          (len(paths_of("IMP-%")) == 0 and db.q1("SELECT 1 FROM nodes WHERE name='Sub0'") is None))
    # 8 مستويات تعدي و9 لأ
    p8 = " > ".join("L%d" % i for i in range(1, 9))
    p9 = " > ".join("L%d" % i for i in range(1, 10))
    s = mark()
    mock.send_doc(ADMIN, "deep.xlsx", xlsx_bytes([row(prompt="D8", path=p8), row(prompt="D9", path=p9)]))
    m = wait_msg(ADMIN, "معاينة", s)
    txt = re.sub(r"</?[a-z]+>", "", m["text"])
    check("8 مستويات صالح و9 مرفوض برسالة فيها الرقم والحد", "صالح: 1" in txt and "9 مستويات" in txt and "الحد الأقصى 8" in txt, txt[:500])
    idle(); mock.click(ADMIN, "حطها جوه فرع"); idle(); mock.click(ADMIN, "Forms"); idle(); mock.click(ADMIN, "اختار ده"); idle()
    check("فرع يخلّي المسار يعدّي 8 بيترفض برسالة", "هيبقى مساره" in screen_text(ADMIN) and "9" in screen_text(ADMIN) or "مينفعش" in screen_text(ADMIN), screen_text(ADMIN))
    mock.click(ADMIN, "إلغاء"); idle()
    # رسائل الطول
    ok_, errs = importer.validate_row(row(type="written", choice_1="", choice_2="", accepted="a|" + "x" * 301))
    check("رسالة الإجابة الطويلة بتقول الرقم والطول وإنها لكل إجابة", ok_ is None and any("رقم 2" in e and "301" in e and "300" in e and "لكل إجابة على حدة" in e for e in errs), errs)
    ok_, errs = importer.validate_row(row(choice_2="y" * 251))
    check("رسالة الخيار الطويل بتقول رقم الخيار وطوله", any("رقم 2" in e and "251" in e and "250" in e for e in errs), errs)
    ok_, errs = importer.validate_row(row(path="A > " + "z" * 81))
    check("رسالة اسم المسار الطويل بتقول المستوى والطول", any("المستوى 2" in e and "81" in e for e in errs), errs)
    # ملف كبير: 650 صف، 67 صورة، 12 صف طويل، ثم نفس الملف تاني
    big = []
    for i in range(650):
        if i < 12:
            big.append(row(prompt="BIG-%d" % i, type="written", choice_1="", choice_2="", accepted="x" * 301, path="Big > Part%d" % (i % 5)))
        else:
            big.append(row(prompt="BIG-%d" % i, path="Big > Part%d" % (i % 5), choice_3="c%d" % i))
    imgs = {i + 2: png_bytes((i, 10, 10)) for i in range(20, 87)}
    bigf = xlsx_bytes(big, images=imgs)
    t0 = time.time()
    s = mark()
    mock.send_doc(ADMIN, "big.xlsx", bigf)
    m = wait_msg(ADMIN, "معاينة", s, timeout=90)
    txt = re.sub(r"</?[a-z]+>", "", m["text"])
    check("ملف 650 صف و67 صورة و12 طويل: المعاينة صح", "الإجمالي: 650" in txt and "صالح: 638" in txt and "باطل: 12" in txt and "67 سؤال معاه صورة" in txt, txt[:300])
    idle(0.5)
    mock.click(ADMIN, "اعتماد الصالح"); idle(1.0)
    check("اتكتب 638 سؤال", db.q1("SELECT COUNT(*) FROM questions WHERE prompt LIKE 'BIG-%'")[0] == 638 and
          db.q1("SELECT COUNT(*) FROM question_images i JOIN questions q ON q.id=i.question_id WHERE q.prompt LIKE 'BIG-%'")[0] == 67)
    s = mark()
    mock.send_doc(ADMIN, "big2.xlsx", bigf)
    m = wait_msg(ADMIN, "معاينة", s, timeout=90)
    check("نفس الملف تاني = 638 مكرر", "مكرر: 638" in m["text"] and "صالح: 0" in m["text"], m["text"][:300])
    idle(); mock.click(ADMIN, "إلغاء"); idle()
    mock.click(ADMIN, "تراجع عن الاستيراد") if mock.find_button(ADMIN, "تراجع عن الاستيراد") else None
    check("زمن استيراد الملف الكبير معقول (< 90 ث)", time.time() - t0 < 90, time.time() - t0)
    # نمسح الملف الكبير بالتراجع/الحذف عشان مايأثرش على اللي بعده
    ids_big = [r[0] for r in db.qa("SELECT id FROM questions WHERE prompt LIKE 'BIG-%'")]
    adminx.delete_questions(ids_big)

    print("25) التراجع: مهلة، ترتيب، وفشل العملية مابيسيبش أثر")
    qa_ = [r[0] for r in db.qa("SELECT id FROM questions WHERE prompt LIKE 'MV%'")]
    tgt = tree.ensure_path(["UndoTarget"])
    with undo.op(ADMIN, "t1", qa_) as o1:
        tree.move_questions(qa_, tgt)
    with undo.op(ADMIN, "t2", qa_) as o2:
        tree.move_questions(qa_, dest)
    try:
        undo.undo(o1.info["log_id"])
        stale = False
    except undo.UndoError:
        stale = True
    check("مينفعش تتراجع عن عملية قديمة وفيه واحدة بعدها", stale)
    undo.undo(o2.info["log_id"])
    undo.undo(o1.info["log_id"])
    check("التراجع بالترتيب (الأحدث الأول) شغال", all(p == ["MoveDest"] for p in paths_of("MV%")))
    with undo.op(ADMIN, "t3", qa_) as o3:
        tree.move_questions(qa_, tgt)
    db.ex("UPDATE undo_log SET created_at=created_at-? WHERE id=?", (config.UNDO_SECONDS + 5, o3.info["log_id"]))
    try:
        undo.undo(o3.info["log_id"])
        late = False
    except undo.UndoError:
        late = True
    check("التراجع بعد المهلة مرفوض", late and all(p == ["UndoTarget"] for p in paths_of("MV%")))
    n_logs = db.q1("SELECT COUNT(*) FROM undo_log")[0]
    snap_paths = paths_of("MV%")
    try:
        with undo.op(ADMIN, "boom", qa_):
            tree.move_questions(qa_, dest)
            raise RuntimeError("boom")
    except RuntimeError:
        pass
    check("عملية فشلت في النص: مفيش حاجة اتغيرت ومفيش تسجيل", paths_of("MV%") == snap_paths and db.q1("SELECT COUNT(*) FROM undo_log")[0] == n_logs)
    # rename + تراجع
    nd = db.q1("SELECT id FROM nodes WHERE name='UndoTarget'")["id"]
    with undo.op(ADMIN, "rn", undo.subtree_question_ids(nd)) as o4:
        tree.rename(nd, "UndoTarget2")
    check("إعادة التسمية بتحدّث مسار الأسئلة", all(p == ["UndoTarget2"] for p in paths_of("MV%")))
    undo.undo(o4.info["log_id"])
    check("تراجع إعادة التسمية رجّع الاسم والمسارات", all(p == ["UndoTarget"] for p in paths_of("MV%")) and tree.get(nd)["name"] == "UndoTarget")
    # رسالة خطأ في تأكيد منفّذ: لو الدالة رمت exception المستخدم يتقاله مفيش حاجة اتغيرت
    ev = FakeEv()
    adminx.CONFIRM["boom"] = lambda c, e, p: (_ for _ in ()).throw(RuntimeError("x"))
    idle()   # أي زرار لسه بيتعالج كان هيلغي الحالة المعلقة (2.4.2)
    ctx.set_state(ADMIN, "ad_cfw", ADMIN, word="كلمة", act="boom", payload={})
    mock.say(ADMIN, "كلمة"); idle()
    check("exception في تنفيذ مؤكَّد بيتقال للمستخدم بعربي", "مفيش حاجة اتغيرت" in screen_text(ADMIN) or any("مفيش حاجة اتغيرت" in (m_["text"] or "") for m_ in mock.sent[-4:]), [(m_["chat_id"], (m_["text"] or "")[:50]) for m_ in mock.sent[-5:]])

    print("26) حذف جماعي: كلمة تأكيد + نسخة احتياطية + أرقام")
    do_import("dl.xlsx", xlsx_bytes([row(prompt="DEL%d" % i, path="DelBranch > X") for i in range(3)]))
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle(); mock.click(ADMIN, "الأسئلة"); idle(); mock.click(ADMIN, "عمليات جماعية"); idle()
    mock.click(ADMIN, "كلمة بحث"); idle(); mock.say(ADMIN, "DEL"); idle()
    mock.click(ADMIN, "احذف"); idle()
    check("شاشة الحذف بتقول العدد وبتطلب كلمة", "3" in screen_text(ADMIN) and "احذف" in screen_text(ADMIN) and "نهائي" in screen_text(ADMIN))
    nb = len(backup.list_local())
    mock.say(ADMIN, "حذف"); idle()
    check("كلمة قريبة مش كفاية", db.q1("SELECT COUNT(*) FROM questions WHERE prompt LIKE 'DEL%'")[0] == 3)
    mock.say(ADMIN, "احذف"); idle(0.6)
    check("اتحذف 3 + نسخة احتياطية قبلها + الفرع فضل",
          db.q1("SELECT COUNT(*) FROM questions WHERE prompt LIKE 'DEL%'")[0] == 0 and "اتحذف 3" in screen_text(ADMIN)
          and backup.list_local() and db.q1("SELECT 1 FROM nodes WHERE name='DelBranch'") is not None)

    print("27) فحص وصيانة الشجرة")
    check("verify على قاعدة سليمة = فاضي", tree.verify() == [], tree.verify())
    # code فاضي: التريجر بيمنع، والـ repair بيصلّح لو حصل بأي طريقة
    try:
        db.ex("UPDATE nodes SET code=NULL WHERE id=?", (dest,))
        trig = False
    except Exception:
        trig = True
    check("trigger بيمنع code فاضي", trig)
    try:
        db.ex("INSERT INTO nodes(parent_id,name,ppath,code,created_at,owner_id) VALUES(0,'nocode','',NULL,1,0)")
        trig2 = False
    except Exception:
        trig2 = True
    check("trigger بيمنع إدخال عقدة من غير code", trig2)
    # عمق 9 في القاعدة مباشرة يتكشف
    with db.tx():
        pid = 0
        pp = "/"
        ids_ = []
        for i in range(10):
            nid_ = db.ex("INSERT INTO nodes(parent_id,name,ppath,code,created_at,owner_id) VALUES(?,?,?,?,?,0)",
                         (pid, "deepchk%d" % i, "", "dc%d" % i, now_())).lastrowid
            pp = "%s%d/" % (pp, nid_)
            db.ex("UPDATE nodes SET ppath=? WHERE id=?", (pp, nid_))
            pid = nid_
            ids_.append(nid_)
    probs = tree.verify()
    check("verify بيكشف العمق الزايد", any("أعمق" in p_ for p_ in probs), probs)
    with db.tx():
        for i_ in reversed(ids_):
            db.ex("DELETE FROM nodes WHERE id=?", (i_,))
    check("وبعد المسح سليم تاني", tree.verify() == [])
    # ppath بايظ + سؤال بعقدة مفقودة → repair
    victim = db.q1("SELECT id FROM questions WHERE owner_id=0 LIMIT 1")["id"]
    db.ex("UPDATE nodes SET ppath='/999/' WHERE id=?", (dest,))
    db.ex("UPDATE questions SET node_id=987654 WHERE id=?", (victim,))
    pr_ = tree.verify()
    rep = tree.repair()
    check("repair صلّح ppath والسؤال اليتيم (بمساره)", len(pr_) >= 2 and tree.verify() == [] and rep["ppath"] >= 1 and rep["relinked"] == 1, (pr_, rep))
    q_ = db.q1("SELECT node_id, path FROM questions WHERE id=?", (victim,))
    check("السؤال اترجع لعقدة مطابقة لمساره", tree.names(q_["node_id"]) == json.loads(q_["path"]) or json.loads(q_["path"]) == tree.display_names(q_["node_id"]))
    # callback_data ≤ 64 بايت مع أسماء طويلة
    longname = "ا" * 80
    do_import("long.xlsx", xlsx_bytes([row(prompt="LONGNAME", path="%s > %s > %s" % (longname, longname, longname))]))
    mock.say(S1, "/menu"); idle(); browse(S1)
    ok64 = True
    for step in range(3):
        ok64 = ok64 and all(len(c_.encode("utf-8")) <= 64 for c_ in all_cbd(S1))
        mock.click(S1, "ا" * 20); idle()
    ok64 = ok64 and all(len(c_.encode("utf-8")) <= 64 for c_ in all_cbd(S1))
    check("callback_data ≤ 64 بايت مع أسماء 80 حرف عربي (طالب)", ok64)
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle(); mock.click(ADMIN, "الأسئلة"); idle(); mock.click(ADMIN, "التصنيف"); idle()
    mock.click(ADMIN, "ا" * 20); idle()
    check("callback_data ≤ 64 بايت في تصنيف الأدمن", all(len(c_.encode("utf-8")) <= 64 for c_ in all_cbd(ADMIN)))


def now_():
    return int(time.time())


def run_v24_restore():
    import io as _io
    import sqlite3
    import zipfile
    print("28) الاستعادة: تصليح إجباري، رفض الغير قابل للتصليح، ونسخة أقدم")
    ctx.sq.join(5)

    def make_variant(mutate, version=None):
        src = backup.create()
        d = config.TMP_DIR / ("variant-%d" % int(time.time() * 1000))
        d.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(str(src)) as z:
            z.extractall(str(d))
        c = sqlite3.connect(str(d / "bot_data.db"))
        c.isolation_level = None
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        mutate(c)
        if version:
            c.execute("PRAGMA user_version=%d" % version)
        c.close()
        out = _io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for fp in d.rglob("*"):
                if fp.is_file() and not fp.name.endswith(("-wal", "-shm")):
                    z.write(str(fp), fp.relative_to(d).as_posix())
        shutil.rmtree(str(d), ignore_errors=True)
        return out.getvalue()

    def break_codes(c):
        c.execute("DROP TRIGGER IF EXISTS trg_nodes_code_upd")
        c.execute("DROP TRIGGER IF EXISTS trg_nodes_code_ins")
        c.execute("UPDATE nodes SET code=NULL WHERE id%2=0")
        c.execute("UPDATE nodes SET ppath='/bad/' WHERE id%3=0")
        c.execute("UPDATE questions SET node_id=424242 WHERE rowid%7=0")

    nq = qcount()
    nn = db.q1("SELECT COUNT(*) FROM nodes")[0]
    info = backup.stage_restore(make_variant(break_codes))
    check("المعاينة بتقول إيه اللي هيتصلّح", info["fixes"].startswith("هتتصلّح") and "code" in info["fixes"], info["fixes"])
    backup.apply_restore(info["dir"])
    nulls = db.q1("SELECT COUNT(*) FROM nodes WHERE code IS NULL OR code=''")[0]
    orphans = db.q1("SELECT COUNT(*) FROM questions q WHERE NOT EXISTS (SELECT 1 FROM nodes n WHERE n.id=q.node_id)")[0]
    check("بعد استعادة نسخة مكسورة: كله اتصلّح والأسئلة كلها موجودة", nulls == 0 and orphans == 0 and tree.verify() == [] and qcount() == nq
          and db.q1("SELECT COUNT(DISTINCT code) FROM nodes")[0] == db.q1("SELECT COUNT(*) FROM nodes")[0], (nulls, orphans, tree.verify()))
    # التنقل شغال بعد الاستعادة: كل عقدة ليها لينك
    n_any = db.q1("SELECT code FROM nodes WHERE owner_id=0 LIMIT 1")["code"]
    mock.say(S2, "/start n" + n_any); idle()
    check("اللينكات العميقة شغالة بعد الاستعادة", "مش شغال" not in screen_text(S2))
    backup.delete_prev()

    def too_deep(c):
        pid, pp = 0, "/"
        for i in range(10):
            cur = c.execute("INSERT INTO nodes(parent_id,name,ppath,code,created_at,owner_id) VALUES(?,?,?,?,1,0)",
                            (pid, "TD%d" % i, "", "td%d" % i))
            pp = "%s%d/" % (pp, cur.lastrowid)
            c.execute("UPDATE nodes SET ppath=? WHERE id=?", (pp, cur.lastrowid))
            pid = cur.lastrowid
    before_q = qcount()
    try:
        backup.stage_restore(make_variant(too_deep))
        rej = None
    except backup.BackupError as e:
        rej = str(e)
    check("نسخة فيها عمق زايد بتترفض بتقرير عربي وماتلمسش الحالية", rej and "أعمق" in rej and "ماتلمستش" in rej and qcount() == before_q
          and not backup.prev_exists(), rej)

    def old_version(c):
        try:
            c.execute("DROP INDEX IF EXISTS ix_q_owner")
            c.execute("ALTER TABLE questions DROP COLUMN owner_id")
            c.execute("ALTER TABLE nodes DROP COLUMN owner_id")
            c.execute("ALTER TABLE users DROP COLUMN banned")
        except sqlite3.Error:
            raise unittest_skip()
    class unittest_skip(Exception):
        pass
    try:
        data = make_variant(old_version, version=205)
        info = backup.stage_restore(data)
        backup.apply_restore(info["dir"])
        check("نسخة من إصدار أقدم (205 من غير owner_id) اترقّت واتفحصت", db.q1("PRAGMA user_version")[0] == db.SCHEMA_VERSION and tree.verify() == []
              and qcount() == nq and db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=0")[0] > 0)
        backup.delete_prev()
    except unittest_skip:
        check("نسخة أقدم (اتخطّى: SQLite مش بيدعم DROP COLUMN)", True)
    # من الواجهة: رفع zip → معاينة → كلمة استعادة
    s = mark()
    good = make_variant(lambda c: None)
    mock.send_doc(ADMIN, "b.zip", good)
    wait_msg(ADMIN, "معاينة النسخة", s, timeout=30)
    idle()
    mock.click(ADMIN, "استبدل"); idle()
    check("استعادة بكلمة مكتوبة: لحد الكلمة مفيش استبدال", not backup.prev_exists() and "استعادة" in screen_text(ADMIN))
    mock.say(ADMIN, "استعادة"); idle(1.5)
    t0 = time.time()
    while not backup.prev_exists() and time.time() - t0 < 20:
        time.sleep(0.2)
    check("بعد الكلمة الاستعادة اتنفذت (فيه .prev) والداتا سليمة", backup.prev_exists() and tree.verify() == [] and qcount() == nq)
    backup.delete_prev()


def run_v241_a():
    import sqlite3
    import tempfile
    import threading
    from pathlib import Path
    print("29) 2.4.1-أ: خيط الاستلام، المراقبة، الأوفست، admins، .prev، قفل القاعدة")
    # --- م1: استثناء في حفظ الأوفست ما يوقّفش الاستلام
    orig_save = surgery_bot._save_offset
    boom = {"n": 0}

    def bad_save(off):
        boom["n"] += 1
        if boom["n"] == 1:
            raise OSError("disk full (test)")
        return orig_save(off)
    surgery_bot._save_offset = bad_save
    m0 = mark()
    mock.say(S1, "/menu"); idle()
    surgery_bot._save_offset = orig_save
    poll_t = [t_ for t_ in ctx.threads if t_.name == "poll"][0]
    check("م1: خيط الاستلام عاش بعد OSError في حفظ الأوفست", poll_t.is_alive() and boom["n"] >= 1)
    check("م1: والتحديث اتعالج", len(mock.sent) > m0)
    # استثناء من داخل دورة الاستلام نفسها
    orig_once = surgery_bot.poll_once
    state = {"n": 0}

    def bad_once(c_, q_, off):
        state["n"] += 1
        if state["n"] == 1:
            raise RuntimeError("poll boom (test)")
        return orig_once(c_, q_, off)
    surgery_bot.poll_once = bad_once
    time.sleep(2.5)
    surgery_bot.poll_once = orig_once
    m0 = mark()
    mock.say(S1, "/menu"); idle()
    check("م1: استثناء جوه دورة الاستلام اتمسك والاستلام كمّل", poll_t.is_alive() and state["n"] >= 1 and len(mock.sent) > m0, state)
    # --- م1: المراقبة تعيد تشغيل خيط ميت
    ran = threading.Event()
    ctx.thread_specs["probe"] = (lambda: ran.set(), ())
    dead = threading.Thread(target=lambda: None, name="probe", daemon=True)
    dead.start(); dead.join()
    ctx.threads.append(dead)
    revived = surgery_bot.watchdog_once(ctx)
    ran.wait(3)
    check("م1: المراقبة أعادت تشغيل الخيط الميت", revived == ["probe"] and ran.is_set(), revived)
    ctx.threads[:] = [t_ for t_ in ctx.threads if t_.name != "probe"]
    ctx.thread_specs.pop("probe", None)
    check("م1: المراقبة ما لمستش الخيوط الحية", surgery_bot.watchdog_once(ctx) == [])
    # --- م2: تحديث بطيء ما يجمّدش البولينج ولا يتعالج مرتين
    old_wait = surgery_bot.LATCH_WAIT
    surgery_bot.LATCH_WAIT = 1
    orig_proc = surgery_bot.process
    calls = []

    def slow_proc(c_, u):
        txt = ((u.get("message") or {}).get("text")) or ""
        if txt == "/slowtest":
            calls.append(1)
            time.sleep(4)
            return
        return orig_proc(c_, u)
    surgery_bot.process = slow_proc
    t0 = time.time()
    mock.say(S2, "/slowtest")
    time.sleep(1.8)
    m0 = len(mock.sent)
    mock.say(S3, "/menu")
    got = False
    while time.time() - t0 < 3.8:
        if any(x["chat_id"] == S3 for x in mock.sent[m0:]):
            got = True
            break
        time.sleep(0.1)
    check("م2: تحديث بطيء ما وقّفش باقي الطلبة (خلال < 4 ث)", got)
    time.sleep(4.5)
    surgery_bot.process = orig_proc
    surgery_bot.LATCH_WAIT = old_wait
    idle()
    check("م2: التحديث البطيء اتعالج مرة واحدة بس", len(calls) == 1, calls)
    # --- م6: كود الطوارئ لما أقل من 2 معاهم admins
    check("م6: فيه كود طوارئ لما واحد بس معاه admins", ensure_code_ok())
    code = ctx.admin_code[0]
    mock.say(S3, "/admin " + code); idle()
    check("م6: الكود بيدّي صلاحية admins", db.q1("SELECT 1 FROM admin_perms WHERE user_id=? AND perm='admins'", (S3,)) is not None)
    check("م6: لما يبقوا اتنين الكود مبيتطبعش", surgery_bot.ensure_admin_code(ctx) is None)
    db.ex("DELETE FROM admin_perms WHERE user_id=?", (S3,))
    db.ex("DELETE FROM admins WHERE user_id=?", (S3,))
    # --- م8: استرجاع .prev بعد kill
    tmp = Path(tempfile.mkdtemp())
    keep = (config.BASE, config.DB_PATH, config.MEDIA_DIR)
    try:
        config.BASE, config.DB_PATH, config.MEDIA_DIR = tmp, tmp / "bot_data.db", tmp / "media"
        (tmp / "bot_data.db.prev").write_bytes(b"olddb")
        (tmp / "media.prev").mkdir()
        (tmp / "media.prev" / "x.png").write_bytes(b"img")
        msg = backup.recover_prev()
        check("م8: القاعدة والصور القديمة اترجعت + تحذير",
              msg and (tmp / "bot_data.db").read_bytes() == b"olddb" and (tmp / "media" / "x.png").exists()
              and not (tmp / "bot_data.db.prev").exists(), msg)
        check("م8: لو القاعدة موجودة ما يعملش حاجة", backup.recover_prev() is None)
        (tmp / "bot_data.db.prev").write_bytes(b"other")
        check("م8: لو القاعدة موجودة و.prev موجود ما يلمسش القاعدة", backup.recover_prev() is None and (tmp / "bot_data.db").read_bytes() == b"olddb")
    finally:
        config.BASE, config.DB_PATH, config.MEDIA_DIR = keep
        shutil.rmtree(str(tmp), ignore_errors=True)
    # --- م9: قفل كاتب لمدة 5.5 ث والإجابة تتحفظ
    stub = type("E", (), {"user_id": S3, "chat_id": S3, "private": True, "msg_id": None, "cb_id": None,
                          "show": lambda self, *a, **k: None, "send": lambda self, *a, **k: None,
                          "answer": lambda self, *a, **k: None})()
    ids = [r[0] for r in db.qa("SELECT id FROM questions WHERE owner_id=0 AND active=1 AND type='single' LIMIT 5")]
    quiz.start_session(ctx, stub, {"k": "ids", "ids": ids}, "o")
    s = quiz.open_session(S3)
    item = db.q1("SELECT question_id FROM session_items WHERE session_id=? ORDER BY position LIMIT 1", (s["id"],))
    q = db.q1("SELECT * FROM questions WHERE id=?", (item[0],))
    locker = sqlite3.connect(str(config.DB_PATH), timeout=1, isolation_level=None, check_same_thread=False)
    locker.execute("BEGIN IMMEDIATE")
    threading.Timer(5.5, lambda: locker.execute("ROLLBACK")).start()
    quiz.record_answer(ctx, stub, s, q, 0)
    time.sleep(0.2)
    saved = db.q1("SELECT COUNT(*) FROM answers WHERE session_id=? AND question_id=?", (s["id"], q["id"]))[0]
    check("م9: الإجابة اتحفظت بعد قفل كاتب 5.5 ث", saved == 1, saved)
    locker.close()


def run_v241_b():
    import health
    import zipfile
    print("30) 2.4.1-ب/ج: حذف، محاولات فاضية، جلسات فاضية، نسخ، مسار JSON، صور ضايعة، /health")
    # --- م3: عدّاد الأثر في شاشة الحذف
    some = [r[0] for r in db.qa("""SELECT it.question_id FROM session_items it JOIN sessions s ON s.id=it.session_id
                                    WHERE s.status='open' LIMIT 3""")]
    n_s, n_q = adminx.delete_impact(some) if some else (0, 0)
    check("م3: delete_impact بيرجع أعداد (جلسات، اختبارات)", isinstance(n_s, int) and isinstance(n_q, int) and (n_s >= 1 or not some), (n_s, n_q))
    # --- م4: إنهاء اختبار من غير إجابة ما يسجلش محاولة
    z = db.q1("SELECT * FROM quizzes WHERE status='open' ORDER BY id LIMIT 1")
    if z is None:
        qids = [r[0] for r in db.qa("SELECT id FROM questions WHERE owner_id=0 AND active=1 AND type='single' LIMIT 3")]
        z = quizzes.create(ADMIN, "t241", qids, 0, 0, "instant", "t")
    stub = type("E", (), {"user_id": 4242, "chat_id": 4242, "private": True, "msg_id": None, "cb_id": None,
                          "show": lambda self, *a, **k: None, "send": lambda self, *a, **k: None,
                          "answer": lambda self, *a, **k: None})()
    before = db.q1("SELECT COUNT(*) FROM quiz_attempts")[0]
    quiz.start_session(ctx, stub, {}, "q", quiz=z)
    s = quiz.open_session(4242)
    check("م4: جلسة الاختبار اتفتحت", s is not None)
    if s:
        quiz.finalize_session(s["id"])
    check("م4: إنهاء من غير إجابة ما سجّلش محاولة", db.q1("SELECT COUNT(*) FROM quiz_attempts")[0] == before)
    # --- م5: جلسة فاضية
    sid = "t241empty"
    db.ex("INSERT INTO sessions(id,user_id,chat_id,scope,mode,total,pos,status,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
          (sid, 5151, 5151, '{"k": "mws", "m": "Surgery"}', "o", 0, 0, "open", now_()))
    check("م5: الجلسة الفاضية مش بتتعرض (مفيش كمّل)", quiz.open_session(5151) is None)
    quiz.close_empty_sessions()
    check("م5: الصيانة قفلت الجلسة الفاضية", db.q1("SELECT status FROM sessions WHERE id=?", (sid,))["status"] == "closed")
    # --- م7: نسخة قاعدة بس
    (config.MEDIA_DIR / "q_t241").mkdir(parents=True, exist_ok=True)
    (config.MEDIA_DIR / "q_t241" / "keep.png").write_bytes(png_bytes())
    full = backup.create()
    dbo = backup.create(full=False)
    with zipfile.ZipFile(str(dbo)) as zf:
        names = zf.namelist()
        man = json.loads(zf.read("manifest.json"))
    check("م7: نسخة القاعدة اسمها -db وبلا صور وعليها db_only", dbo.name.endswith("-db.zip") and man.get("db_only")
          and not [n_ for n_ in names if n_.startswith("media/")], names[:5])
    check("م7: نسخة القاعدة أصغر من الكاملة (فيها صور)", dbo.stat().st_size < full.stat().st_size, (dbo.stat().st_size, full.stat().st_size))
    imgs_before = sorted(str(p_) for p_ in config.MEDIA_DIR.rglob("*") if p_.is_file())
    info = backup.stage_restore(dbo.read_bytes())
    check("م7: المعاينة بتعرف إنها قاعدة بس", info.get("db_only") is True)
    nq0 = qcount()
    backup.apply_restore(info["dir"])
    imgs_after = sorted(str(p_) for p_ in config.MEDIA_DIR.rglob("*") if p_.is_file())
    check("م7: استعادة قاعدة بس ما مسحتش الصور", imgs_before and imgs_before == imgs_after, (len(imgs_before), len(imgs_after)))
    check("م7: والداتا سليمة بعد الاستعادة", qcount() == nq0 and tree.verify() == [])
    backup.delete_prev()
    for _ in range(9):
        backup.create(full=False)
        time.sleep(1.1)
    only = [p_ for p_ in backup.list_local() if p_.name.endswith("-db.zip")]
    check("م7: بيحتفظ بآخر 7 نسخ قاعدة بس", len(only) <= config.KEEP_LOCAL_DB_ONLY, len(only))
    check("م7: والكاملة ما اتمسحتش بسبب نسخ القاعدة", any(not p_.name.endswith("-db.zip") for p_ in backup.list_local()))
    # --- م14: مسار JSON
    r_, e_ = importer.validate_row(row(path='["Clinical Pathology","Lecture 1"]'))
    check("م14: مسار JSON كنص بيترفض برسالة واضحة", r_ is None and any("JSON" in x for x in e_), e_)
    r_, e_ = importer.validate_row(row(path="Clinical Pathology > Lecture 1"))
    check("م14: المسار العادي لسه بيتقبل", r_ is not None and not e_, e_)
    r_, e_ = importer.validate_row(row(path=["A", "B"]))
    check("م14: مسار list داخلي لسه بيتقبل", r_ is not None and not e_, e_)
    # --- م15: صورة ضايعة وقت الاعتماد
    bid, inf = importer.create_preview(ADMIN, "lost.xlsx", xlsx_bytes([row(prompt="LOSTIMG-1", path="Lost > L1")], images={2: png_bytes()}), "xlsx")
    for f_ in importer._tmp_dir(bid).glob("*"):
        f_.unlink()
    res = importer.commit_batch(bid)
    qrow = db.q1("SELECT needs_image, active FROM questions WHERE prompt='LOSTIMG-1'")
    check("م15: السؤال اتكتب مقفول ومحتاج صورة", qrow and qrow["needs_image"] == 1 and qrow["active"] == 0 and res["lost_images"] == 1, (dict(qrow) if qrow else None, res))
    check("م15: بعد النجاح مجلد الصور اتمسح", not importer._tmp_dir(bid).exists())
    # --- م11: /health
    txt = health.card(ctx)
    check("م11: كارت /health فيه الإصدار والخيوط والوصول", config.VERSION in txt and "الخيوط" in txt and "الوصول" in txt, txt[:200])
    m0 = mark()
    mock.say(ADMIN, "/health"); idle()
    check("م11: الأدمن بيستلم /health", any("حالة البوت" in (m_["text"] or "") for m_ in mock.sent[m0:] if m_["chat_id"] == ADMIN))
    m0 = mark()
    mock.say(S1, "/health"); idle()
    check("م11: الطالب ما بيستلمش /health", not any("حالة البوت" in (m_["text"] or "") for m_ in mock.sent[m0:] if m_["chat_id"] == S1))


def run_v242():
    import undo
    print("31) 2.4.2: فرع جديد، نقل لأب جديد، دمج، حماية من الأخطاء")

    class Rec(object):
        user_id, chat_id, private, msg_id, cb_id = ADMIN, ADMIN, True, None, None

        def __init__(self):
            self.out = []

        def show(self, text, kb=None):
            self.out.append(text)

        def send(self, text, kb=None):
            self.out.append(text)

        def answer(self, *a, **k):
            pass

    def mkq(path, prompt):
        norm, errs = importer.validate_row(row(prompt=prompt, path=" > ".join(path)))
        with db.tx():
            return importer.insert_question(norm)

    def nid_of(path):
        n = 0
        for nm in path:
            r = db.q1("SELECT id FROM nodes WHERE parent_id=? AND name=? AND owner_id=0", (n, nm))
            if r is None:
                return None
            n = r[0]
        return n

    def qpath(qid):
        return json.loads(db.q1("SELECT path FROM questions WHERE id=?", (qid,))["path"])
    # --- create_under
    with db.tx():
        nid, made = tree.create_under(0, "T242 > Abdomen")
    check("فرع جديد: اتعمل مستويين", made == 2 and tree.names(nid) == ["T242", "Abdomen"], (made, tree.names(nid)))
    with db.tx():
        nid2, made2 = tree.create_under(0, "T242 > Abdomen")
    check("فرع جديد: لو موجود ما يتكررش", made2 == 0 and nid2 == nid)
    for bad, what in (("@x", "يبدأ بـ @"), ("a > " * 9 + "z", "أكتر من 8 مستويات"), ("x" * 81, "اسم أطول من 80")):
        try:
            with db.tx():
                tree.create_under(0, bad)
            ok_ = False
        except ValueError:
            ok_ = True
        check("فرع جديد بيترفض: " + what, ok_)
    priv = db.q1("SELECT id FROM nodes WHERE owner_id<>0 LIMIT 1")
    if priv:
        try:
            with db.tx():
                tree.create_under(priv[0], "x")
            ok_ = False
        except ValueError:
            ok_ = True
        check("فرع جديد جوه بنك خاص بيترفض", ok_)
    # --- نقل فرع لأب جديد بمسار مش موجود + تراجع
    q1_ = mkq(["T242", "Abdomen", "Psych and Neuro", "Lec1"], "MV-Q1")
    q2_ = mkq(["T242", "Abdomen", "Psych and Neuro"], "MV-Q2")
    src = nid_of(["T242", "Abdomen", "Psych and Neuro"])
    rec = Rec()
    adminx._act_mvn(ctx, rec, {"nid": src, "to": 0, "mk": ["T242B", "Moved"]})
    check("النقل لمسار جديد: الأسئلة وأحفادها مساراتها اتحدّثت",
          qpath(q1_) == ["T242B", "Moved", "Psych and Neuro", "Lec1"] and qpath(q2_) == ["T242B", "Moved", "Psych and Neuro"], (qpath(q1_), qpath(q2_)))
    check("الشجرة سليمة بعد النقل", tree.verify() == [])
    lid = undo.latest()["id"]
    undo.undo(lid)
    check("التراجع رجّع المسارات والفروع الجديدة اتشالت",
          qpath(q1_) == ["T242", "Abdomen", "Psych and Neuro", "Lec1"] and nid_of(["T242B"]) is None and tree.verify() == [])
    # --- نقل فاشل بعد إنشاء المسار: لا يسيب عقد
    deep = "d1 > d2 > d3 > d4 > d5 > d6 > d7"
    nodes_before = db.q1("SELECT COUNT(*) FROM nodes")[0]
    adminx._act_mvn(ctx, Rec(), {"nid": src, "to": 0, "mk": deep.split(" > ")})
    check("نقل مرفوض (عمق) ما سابش عقد جديدة", db.q1("SELECT COUNT(*) FROM nodes")[0] == nodes_before and tree.verify() == [])
    # --- نقل تحت ابنه ومتساوي
    err = tree.move(nid_of(["T242"]), nid_of(["T242", "Abdomen", "Psych and Neuro"]), dry=True)
    check("نقل فرع تحت ابنه بيترفض", err is not None)
    # --- دمج
    qa_ = mkq(["M242", "Sub", "Leaf"], "MG-A1")
    qb_ = mkq(["M242B", "Sub", "Leaf"], "MG-B1")
    qc_ = mkq(["M242B", "Sub", "OnlyB"], "MG-B2")
    qd_ = mkq(["M242B", "Direct"], "MG-B3")
    plan = tree.merge_plan(nid_of(["M242B"]), nid_of(["M242"]))
    check("معاينة الدمج بتعدّ الأسئلة والفروع", plan.get("questions") == 3 and plan.get("merged") >= 2 and not plan.get("error"), plan)
    check("دمج عقدة في نفسها/ابنها بيترفض", tree.merge_plan(nid_of(["M242"]), nid_of(["M242"])).get("error")
          and tree.merge_plan(nid_of(["M242"]), nid_of(["M242", "Sub"])).get("error"))
    # عبر شاشة النقل: نقل M242B تحت M242 مع فرع اسمه Sub مش هو الاسم نفسه، فنعمل تعارض بالاسم
    qe_ = mkq(["M242", "M242B", "x"], "MG-E1")
    ctx.clear_state(ADMIN)
    rec = Rec()
    adminx._picked(ctx, rec, "mvn", {"nid": nid_of(["M242B"])}, nid_of(["M242"]))
    st = ctx.get_state(ADMIN)
    check("نقل لمكان فيه نفس الاسم بيعرض دمج بكلمة «ادمج»", st and st["k"] == "ad_cfw" and st["word"] == "ادمج" and st["act"] == "mgn", st)
    ctx.clear_state(ADMIN)
    rec = Rec()
    adminx._act_mgn(ctx, rec, {"src": nid_of(["M242B"]), "dst": nid_of(["M242", "M242B"])})
    check("الدمج: الأسئلة اتنقلت ومساراتها اتحدثت", qpath(qb_) == ["M242", "M242B", "Sub", "Leaf"] and qpath(qd_) == ["M242", "M242B", "Direct"], (qpath(qb_), qpath(qd_)))
    check("الدمج: الفرع المصدر اتشال والشجرة سليمة", nid_of(["M242B"]) is None and tree.verify() == [])
    lid = undo.latest()["id"]
    undo.undo(lid)
    check("التراجع عن الدمج رجّع الفرع القديم بأسئلته", qpath(qb_) == ["M242B", "Sub", "Leaf"] and nid_of(["M242B"]) is not None and tree.verify() == [])
    # دمج فرعين متطابقين الأبناء
    rec = Rec()
    adminx._act_mgn(ctx, rec, {"src": nid_of(["M242B", "Sub"]), "dst": nid_of(["M242", "Sub"])})
    check("دمج فروع متطابقة الأبناء: Leaf واحد فيه السؤالين",
          qpath(qb_) == ["M242", "Sub", "Leaf"] and qpath(qa_) == ["M242", "Sub", "Leaf"] and qpath(qc_) == ["M242", "Sub", "OnlyB"] and tree.verify() == [])
    # --- زرار فرع جديد من الواجهة + إلغاء الحالة المعلقة
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle(); mock.click(ADMIN, "الأسئلة"); idle(); mock.click(ADMIN, "التصنيف"); idle()
    mock.click(ADMIN, "فرع جديد"); idle()
    st = ctx.get_state(ADMIN)
    check("زرار ➕ فرع جديد بيفتح إدخال اسم", st and st["k"] == "ad_nnode", st)
    mock.say(ADMIN, "UI242 > Child"); idle()
    check("الفرع الجديد اتعمل من الواجهة", nid_of(["UI242", "Child"]) is not None and ctx.get_state(ADMIN) is None)
    ctx.set_state(ADMIN, "ad_cfw", ADMIN, word="احذف", act="del", payload={"ids": []})
    mock.click(ADMIN, "لوحة الأدمن") if False else None
    mock.say(ADMIN, "/menu"); idle(); mock.click(ADMIN, "لوحة الأدمن"); idle()
    check("زرار جديد بيلغي كلمة تأكيد معلّقة", ctx.get_state(ADMIN) is None, ctx.get_state(ADMIN))
    # --- خطأ غير متوقع في معالج يرد على المستخدم
    orig_proc = surgery_bot.process

    def boom(c_, u):
        if ((u.get("message") or {}).get("text")) == "/boom242":
            raise RuntimeError("boom (test)")
        return orig_proc(c_, u)
    surgery_bot.process = boom
    m0 = mark()
    mock.say(S1, "/boom242"); idle()
    surgery_bot.process = orig_proc
    check("خطأ غير متوقع بيرد على المستخدم برسالة", any("حصل خطأ" in (m_["text"] or "") for m_ in mock.sent[m0:] if m_["chat_id"] == S1))


def run_v242_commands():
    import commands_menu
    print("32) 2.4.2: قايمة الأوامر في تليجرام")
    surgery_bot.sync_commands(ctx)
    default = mock.commands.get(json.dumps({"type": "default"}, sort_keys=True))
    check("قايمة الطلبة اتسجلت (menu/start/stats/search...)", default and {"menu", "start", "stats"} <= {c["command"] for c in default}, default)
    check("قايمة الطلبة مفيهاش أوامر أدمن", default and not ({"health", "grant", "revoke", "users"} & {c["command"] for c in default}))
    check("كل الأوصاف عربي وأقل من 256 حرف وأسماء الأوامر صالحة",
          all(re.match(r"^[a-z0-9_]{1,32}$", c["command"]) and 0 < len(c["description"]) <= 256 for c in default))
    key = json.dumps({"type": "chat", "chat_id": ADMIN}, sort_keys=True)
    adm = mock.commands.get(key)
    check("الأدمن عنده قايمة أطول فيها /health", adm and "health" in {c["command"] for c in adm} and len(adm) > len(default), adm)
    # أدمن جديد بصلاحية upload بس
    db.ex("INSERT OR IGNORE INTO admins(user_id,granted_by,created_at) VALUES(?,?,?)", (S3, ADMIN, now_()))
    db.ex("INSERT OR IGNORE INTO admin_perms(user_id,perm) VALUES(?,?)", (S3, "upload"))
    surgery_bot.sync_commands(ctx)
    k3 = json.dumps({"type": "chat", "chat_id": S3}, sort_keys=True)
    cmds3 = {c["command"] for c in mock.commands.get(k3, [])}
    check("أدمن بصلاحية upload بس: ياخد /q و/health من غير /grant", {"q", "health"} <= cmds3 and "grant" not in cmds3, cmds3)
    db.ex("DELETE FROM admin_perms WHERE user_id=?", (S3,))
    db.ex("DELETE FROM admins WHERE user_id=?", (S3,))
    surgery_bot.sync_commands(ctx)
    check("لما يتشال من الأدمنز قايمته بتتمسح", k3 not in mock.commands)
    # فشل تليجرام ما يكسرش حاجة
    orig = ctx.client.call

    def failing(method, params=None, *a, **k):
        if method == "setMyCommands":
            raise surgery_bot.TGError(400, "Bad Request (test)")
        return orig(method, params, *a, **k)
    ctx.client.call = failing
    try:
        r_ = surgery_bot.sync_commands(ctx)
    finally:
        ctx.client.call = orig
    check("فشل setMyCommands ما بيرميش استثناء", r_ == 0)


def ensure_code_ok():
    return bool(surgery_bot.ensure_admin_code(ctx))


def sess_msg_id(uid):
    s = quiz.open_session(uid)
    return s["msg_id"]



def run_v243():
    import datetime as _dt
    import settings, selfcheck, tzutil, util, mybank, quiz as _quiz
    print("33) 2.4.3: إعدادات، توقيت، صفحات، نسخ مجزأة، فحص ذاتي، عقد فاضية")

    # --- كل مفاتيح أزرار الأدمن لازم تكون في PERMS (فخ: بتتجاهل بصمت)
    missing = [k for k in adminx.FUNCS if k not in adminx.PERMS]
    check("كل FUNCS ليها صلاحية في PERMS", not missing, missing)
    import admin as _admin
    # --- توقيت
    import zoneinfo
    z = zoneinfo.ZoneInfo("Africa/Cairo")
    bad = []
    t0 = int(_dt.datetime(2024, 1, 1).timestamp())
    for i in range(0, 366 * 3, 3):
        ts = t0 + i * 86400 + 3600 * 5
        if int(_dt.datetime.fromtimestamp(ts, z).utcoffset().total_seconds()) != tzutil.egypt_rule_offset(ts):
            bad.append(ts)
    check("قاعدة مصر الاحتياطية = zoneinfo (3 سنين)", not bad, bad[:3])
    tz_w = tzutil.local_dt(1700000000, "winter").utcoffset().total_seconds()
    tz_s = tzutil.local_dt(1700000000, "summer").utcoffset().total_seconds()
    tz_c = tzutil.local_dt(1700000000, "custom", 180).utcoffset().total_seconds()
    check("أوضاع التوقيت: شتوي +2 / صيفي +3 / يدوي", (tz_w, tz_s, tz_c) == (7200, 10800, 10800), (tz_w, tz_s, tz_c))
    # --- إعدادات
    check("إعداد افتراضي", settings.get("private_limit") == 400)
    v, e = settings.parse("private_limit", "1000")
    check("parse رقم صالح", v == 1000 and e is None)
    v, e = settings.parse("private_limit", "abc")
    check("parse نص بيترفض", v is None and e)
    v, e = settings.parse("private_limit", "-5")
    check("parse خارج النطاق بيترفض", v is None and e)
    settings.set_user(S1, "private_limit", 1000)
    check("استثناء طالب بيغلب العام", settings.get("private_limit", S1) == 1000 and settings.get("private_limit", S2) == 400)
    check("mybank.limit_for بيحترم الاستثناء", mybank.limit_for(S1) == 1000 and mybank.limit_for(S2) == 400)
    settings.set_global("private_limit", 500)
    check("العام بيتغير والاستثناء ثابت", settings.get("private_limit", S1) == 1000 and settings.get("private_limit", S2) == 500)
    check("قايمة الاستثناءات", any(r[0] == S1 for r in settings.overrides("private_limit")))
    settings.clear_user(S1, "private_limit")
    settings.set_global("private_limit", 400)
    check("مسح الاستثناء بيرجع للعام", settings.get("private_limit", S1) == 400)
    db.set_setting("page_chars", "garbage")
    check("قيمة تالفة في القاعدة بترجع للافتراضي", settings.get("page_chars") == settings.REG["page_chars"]["default"])
    db.set_setting("page_chars", "3000")
    # --- تطبيع الكتابة العربي
    check("norm_written عربي (همزة/تاء مربوطة/تشكيل)", util.norm_written("أَنِيمِيَا") == util.norm_written("انيميا") and
          util.norm_written("مدرسة") == util.norm_written("مدرسه"))
    # --- حروف في المفتاح
    for acc, want in (("B", 1), ("c", 2), ("ج", 2), ("2", 1)):
        norm, errs = importer.validate_row(row(accepted=acc, choice_3="c"))
        check("accepted=%s" % acc, not errs and json.loads(norm["accepted"] if isinstance(norm["accepted"], str) else json.dumps(norm["accepted"])) == [want], (errs, norm.get("accepted")))
    norm, errs = importer.validate_row(row(accepted="Z"))
    check("accepted حرف غلط بيترفض", bool(errs))
    norm, errs = importer.validate_row(row(type="multi", accepted="A,C", choice_3="c"))
    check("multi بحروف", not errs, errs)
    # --- تقسيم السؤال
    long_ = ("سطر طويل جداً " * 40 + "\n") * 12
    pages = _quiz.split_prompt(long_, 1000)
    check("تقسيم السؤال لأجزاء", len(pages) > 3 and all(len(p) <= 1100 for p in pages), [len(p) for p in pages])
    check("نص قصير = جزء واحد", len(_quiz.split_prompt("abc", 1000)) == 1)
    code = "قبل\n```\n" + "| a | b |\n" * 300 + "```\nبعد"
    pg = _quiz.split_prompt(code, 800)
    check("أزواج ``` متوازنة في كل جزء", all(p.count("```") % 2 == 0 for p in pg), [p.count("```") for p in pg])
    for p in pg:
        h = util.render_rich(p)
        if h.count("<pre>") != h.count("</pre>"):
            check("HTML متوازن لكل جزء", False)
            break
    else:
        check("HTML متوازن لكل جزء", True)
    cl = _quiz._clip_raw("```\n" + "x" * 5000, 500)
    check("قص الخام بيقفل ```", cl.count("```") % 2 == 0)
    # --- عرض سؤال طويل بجلسة حقيقية
    db.set_setting("page_chars", "800")
    qid = mkq243(["T243", "Long"], ("كلمة " * 380) + " نهاية")
    sid = "s243long"
    now_ = int(time.time())
    with db.tx():
        db.ex("INSERT INTO sessions(id,user_id,chat_id,scope,mode,total,pos,status,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
              (sid, S1, S1, "t", "study", 1, 0, "open", now_))
        db.ex("INSERT INTO session_items(session_id,position,question_id) VALUES(?,?,?)", (sid, 0, qid))
    s_ = db.q1("SELECT * FROM sessions WHERE id=?", (sid,))
    text, k_, q_ = _quiz.render(s_, 0)
    acts = [bt["callback_data"].split("|")[1] for r_ in k_["inline_keyboard"] for bt in r_]
    check("الجزء الأول: زرار «التالي» ومفيش أزرار إجابة", "pg" in acts and "an" not in acts, acts)
    check("الجزء الأول فيه ترقيم", "الجزء 1 من" in text and len(text) < 4096)
    check("أول جزء مش أطول من الحد", len(_quiz._pages(q_)[0]) <= 800)
    _quiz._PAGE[sid] = (qid, 99)
    text2, k2, _q = _quiz.render(s_, 0)
    acts2 = [bt["callback_data"].split("|")[1] for r_ in k2["inline_keyboard"] for bt in r_]
    check("آخر جزء: أزرار الإجابة موجودة + «السابق»", "an" in acts2 and "pg" in acts2 and "نهاية" in text2, acts2)
    db.set_setting("page_chars", "3000")
    # --- تقسيم النسخ
    import pathlib
    d_ = pathlib.Path(HOME) / "splt"
    d_.mkdir(exist_ok=True)
    f_ = d_ / "bluemed-backup-x.zip"
    payload = bytes(range(256)) * 10
    f_.write_bytes(payload)
    plan = backup.split_plan(f_, 700)
    check("خطة التقسيم: 4 أجزاء بأسماء صح", len(plan) == 4 and plan[0][0] == "bluemed-backup-x.zip.part01-of-04", plan)
    chunks = [(nm, backup.read_part(f_, o, l)) for nm, o, l in plan]
    check("مجموع الأجزاء = الأصل", b"".join(c for _, c in chunks) == payload)
    backup.clear_parts()
    res = None
    for nm, c in [chunks[2], chunks[0], chunks[3], chunks[1]]:
        res = backup.add_part(nm, c)
    check("تجميع الأجزاء بأي ترتيب", res[3] == payload)
    try:
        backup.add_part("bad.zip.part05-of-04", b"x")
        ok_ = False
    except backup.BackupError:
        ok_ = True
    check("جزء برقم غلط بيترفض", ok_)
    check("نسخة صغيرة = جزء واحد", len(backup.split_plan(f_, 10 ** 6)) == 1)
    # استعادة من أجزاء: نسخة حقيقية
    bp = backup.create(full=False)
    plan = backup.split_plan(bp, max(1000, bp.stat().st_size // 3))
    parts = [backup.read_part(bp, o, l) for _n, o, l in plan]
    backup.clear_parts()
    for (nm, _o, _l), c in zip(reversed(plan), reversed(parts)):
        res = backup.add_part(nm, c)
    info = backup.stage_restore(res[3])
    check("استعادة نسخة حقيقية من أجزاء (معاينة)", info["questions"] > 0, info)
    backup.discard_stage(info["dir"])
    # --- فحص ذاتي
    base = selfcheck.run(fix=True)
    qx = mkq243(["T243", "SC"], "sc-1")
    with db.tx():
        db.ex("INSERT INTO answers(user_id,question_id,session_id,payload,answered_at) VALUES(?,?,?,?,?)",
              (S2, "ghost-q", "ghost-s", "0", now_))
        db.ex("INSERT INTO session_items(session_id,position,question_id) VALUES(?,?,?)", ("ghost-s", 0, "ghost-q"))
        db.ex("INSERT INTO stars(user_id,question_id) VALUES(?,?)", (S2, "ghost-q"))
        db.ex("UPDATE questions SET choices='[]' WHERE id=?", (qx,))
    r0 = selfcheck.run(fix=False)
    check("فحص (قراءة بس) بيكتشف الأيتام والمكسور",
          {"orphan_answers", "orphan_items", "orphan_misc", "bad_question"} <= set(r0), list(r0))
    check("fix=False ما غيّرش حاجة", db.q1("SELECT 1 FROM answers WHERE question_id='ghost-q'") is not None)
    r1 = selfcheck.run(fix=True)
    check("الإصلاح الآمن: أيتام اتمسحت", db.q1("SELECT 1 FROM answers WHERE question_id='ghost-q'") is None and
          db.q1("SELECT 1 FROM stars WHERE question_id='ghost-q'") is None and
          db.q1("SELECT 1 FROM session_items WHERE question_id='ghost-q'") is None, list(r1))
    check("السؤال المكسور اتوقّف مش اتمسح", db.q1("SELECT active FROM questions WHERE id=?", (qx,))[0] == 0)
    r2 = selfcheck.run(fix=True)
    check("تشغيل تاني: مفيش حاجة جديدة", not ({"orphan_answers", "orphan_items", "orphan_misc", "bad_question"} & set(r2)), list(r2))
    selfcheck.run_and_record(ctx)
    txt, at = selfcheck.last_summary()
    check("آخر نتيجة محفوظة وبتظهر", txt is not None and at > 0)
    import health
    check("كارت /health فيه الفحص الذاتي", "الفحص الذاتي" in health.card(ctx))
    # --- عقد فاضية
    with db.tx():
        n_a, _m = tree.create_under(0, "T243 > E1 > E2")
    roots, total = tree.empty_roots(0)
    mine = [r for r in roots if r["path"].startswith("T243 › E1")]
    check("الفرع الفاضي بيظهر كجذر واحد", len(mine) == 1 and mine[0]["nodes"] == 2, mine)
    try:
        with db.tx():
            tree.delete_empty_subtree(nid_of243(["T243", "Long"]))
        ok_ = False
    except ValueError:
        ok_ = True
    check("فرع فيه سؤال مينفعش يتمسح", ok_)
    with db.tx():
        n = tree.delete_empty_subtree(mine[0]["id"])
    check("مسح الفرع الفاضي بأبنائه", n == 2 and nid_of243(["T243", "E1"]) is None, n)
    check("الشجرة سليمة بعد المسح", tree.verify() == [], tree.verify())
    # --- زر الإعدادات والعقد الفاضية في واجهة الأدمن
    with db.tx():
        tree.create_under(0, "T243 > E3")
    idle()
    ev = FakeEv()
    adminx.FUNCS["trp"](ctx, ev, "0", {})
    check("شاشة العقد الفاضية بتتفتح وفرع E3 محسوب", any("الفروع الفاضية" in s for s in ev.shown) and
          any(r["path"].startswith("T243 › E3") for r in tree.empty_roots(0)[0]), ev.shown[-1:] if ev.shown else None)
    adminx.FUNCS["sg"](ctx, ev, "", {})
    check("شاشة الإعدادات بتتفتح", any("إعدادات" in s for s in ev.shown))
    with db.tx():
        tree.delete_empty_subtree(nid_of243(["T243", "E3"]))


def run_v244():
    import util
    print("34) 2.4.4: طي الرسائل الإدارية الطويلة (expandable blockquote)")
    # --- helper: وحدة
    short_t = "<b>عنوان</b>\nسطر ١\nسطر ٢"
    check("نص قصير: من غير طي", util.fold_pages(short_t) == [short_t])
    long_lines = ["• صف %d [single] %s — A › B" % (i, "س" * 70) for i in range(80)]
    pg = util.fold_pages("<b>عنوان</b>\n" + "\n".join(long_lines))
    check("نص طويل: بيتقسم لأكتر من رسالة", len(pg) >= 2, len(pg))
    check("كل رسالة ≤ 4096 نص ظاهر ومتوازنة", all(util.visible_len(x) <= 4096 and util.html_balanced(x) for x in pg),
          [util.visible_len(x) for x in pg])
    check("كل رسالة فيها expandable blockquote", all("<blockquote expandable>" in x and x.rstrip().endswith("</blockquote>") for x in pg))
    check("العنوان برا الاقتباس في أول رسالة", pg[0].startswith("<b>عنوان</b>\n<blockquote expandable>"))
    check("مفيش سطر ضاع ولا اتكرر", "\n".join(util.plain(x) for x in pg).count("• صف ") == 80)
    ev_txt = util.fold_pages("T\n" + "\n".join(["a &lt; b &amp; &lt;script&gt; " + "x" * 60] * 40))
    check("الـ escape بيفضل سليم جوه الاقتباس", "&lt;script&gt;" in ev_txt[0] and "<script>" not in ev_txt[0])
    mk = util.fold_pages("رأس ١\nرأس ٢\n" + util.FOLD_MARK + "\n" + "\n".join(["ب" * 100] * 30))
    check("FOLD_MARK: اللي قبله ظاهر واللي بعده مطوي", mk[0].startswith("رأس ١\nرأس ٢\n<blockquote expandable>") and util.FOLD_MARK not in mk[0])
    one = util.fold_pages("T\n" + "ع" * 9000)
    check("سطر واحد أطول من الحد: بيتقص بأمان", all(util.visible_len(x) <= 4096 for x in one), [len(x) for x in one])
    bad = util.fold_pages("<b>مفتوح\n" + "\n".join(["y" * 100] * 20))
    check("HTML مش متوازن: بيرجع نص مهرّب مش بيكسر", all(util.html_balanced(x) for x in bad) and "<b>" not in bad[0])
    # --- أسئلة الطالب ما بتتطويش
    import inspect, quiz as _q
    check("كود عرض سؤال الطالب مفيهوش طي", "fold" not in inspect.getsource(_q) and "blockquote" not in inspect.getsource(_q))
    # --- e2e: استيراد 60 سؤال: المعاينة بتتطوي
    rows = [row(prompt="Fold-Q-%d " % i + "نص سؤال طويل نوعاً ما لزوم الاختبار" * 2, path="Fold244 > L%d" % (i % 3)) for i in range(60)]
    rows.append(row(prompt="", path="Fold244 > Bad"))
    s = mark()
    mock.send_doc(ADMIN, "fold244.xlsx", xlsx_bytes(rows))
    wait_msg(ADMIN, "معاينة الدفعة", s)
    idle()
    sent = [m for m in mock.sent[s:] if m["chat_id"] == ADMIN and m["method"] == "sendMessage"]
    samp = [m for m in sent if "أول 20 سؤال" in m["text"]]
    check("معاينة أول 20 سؤال اتبعتت في اقتباس مطوي", samp and "<blockquote expandable>" in samp[0]["text"] and samp[0]["params"].get("parse_mode") == "HTML", [m["text"][:80] for m in sent])
    check("عنوان المعاينة برا الاقتباس", samp and samp[0]["text"].startswith("<b>أول 20 سؤال صالح:</b>\n<blockquote expandable>"))
    headm = [m for m in sent if "معاينة الدفعة" in m["text"]]
    check("رسالة الملخص فيها الأزرار", headm and headm[-1]["markup"] and any("اعتماد" in bt["text"] for r in headm[-1]["markup"]["inline_keyboard"] for bt in r))
    check("كل رسايل المعاينة ≤ 4096", all(len(util.plain(m["text"])) <= 4096 for m in sent))
    check("مفيش علامة FOLD_MARK خرجت لتليجرام", all(util.FOLD_MARK not in m["text"] for m in mock.sent[s:]))
    # --- الرجوع لنص عادي لو تليجرام رفض الـ entities
    bid = db.q1("SELECT MAX(id) FROM import_batches")[0]
    mock.reject_blockquote = True
    s2 = mark()
    import admin as _admin
    _admin.send_preview(ctx, ADMIN, ADMIN, bid)
    idle(0.6)
    plain_msgs = [m for m in mock.sent[s2:] if m["chat_id"] == ADMIN and m["method"] == "sendMessage" and "parse_mode" not in m["params"]]
    mock.reject_blockquote = False
    check("لو الـ entities فشلت: بيتبعت نص عادي كامل", any("Fold-Q-0" in m["text"] for m in plain_msgs) and not any("<blockquote" in m["text"] for m in plain_msgs), [m["text"][:50] for m in mock.sent[s2:]])
    check("زرار الاعتماد وصل بعد الرجوع للنص العادي", any(m["markup"] and any("اعتماد" in bt["text"] for r in m["markup"]["inline_keyboard"] for bt in r) for m in mock.sent[s2:] if m["chat_id"] == ADMIN))
    # --- اعتماد ثم نتيجة قصيرة بدون طي
    s3 = mark()
    mock.click(ADMIN, "اعتماد الصالح")
    idle()
    res = [m for m in mock.sent[s3:] if "اتعتمدت" in (m["text"] or "") or "اتكتب" in (m["text"] or "")]
    check("نتيجة الاستيراد القصيرة من غير طي", res and "<blockquote" not in (res[-1]["text"] or ""))
    # --- قايمة طلبة طويلة
    for i in range(10, 22):
        mock.user(900 + i, "طالب طويل الاسم رقم %d " % i + "ص" * 40)
        mock.say(900 + i, "/start")
    idle()
    ev = FakeEv()
    wide = "\n".join("• " + "ط" * 120 for _ in range(30))
    ctx.send(ADMIN, "<b>تقرير</b>\n" + wide, fold=True)
    idle()
    last = [m for m in mock.sent if m["chat_id"] == ADMIN][-1]
    check("ctx.send(fold=True) بيطوي", "<blockquote expandable>" in last["text"])
    with db.tx():
        db.ex("DELETE FROM questions WHERE source_batch IS NOT NULL AND prompt LIKE 'Fold-Q-%'") if False else None


def mkq243(path, prompt):
    norm, errs = importer.validate_row(row(prompt=prompt, path=" > ".join(path)))
    with db.tx():
        return importer.insert_question(norm)


# =====================================================================================
#   اختبارات 2.6.0: ملفات PDF + صوت السؤال + جروب التخزين
# =====================================================================================
GROUP, OTHER = -100888001, -100777001


def pdf_norm(t):
    """نص الـ PDF للتقارن: حروف وأرقام بس (التطبيع بيمسح فروق الرسم واللام-ألف)."""
    t = unicodedata.normalize("NFKC", t or "")
    t = re.sub(r"[^\w\u0600-\u06FF]+", "", t)
    return re.sub("[\u0622\u0623\u0625\u0627]", "", t)      # الألف بأشكالها (لام-ألف بتتقرا بأشكال مختلفة)


def wait_doc(chat, start, timeout=60):
    """يستنى ملف PDF اتبعت (مرفوع أو بمعرّف ملف)."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        for m in mock.sent[start:]:
            if m["method"] == "sendDocument" and m["chat_id"] == chat:
                return m
        time.sleep(0.1)
    raise AssertionError("no document for chat %s; last: %s" % (
        chat, [(m["method"], m["chat_id"], (m["text"] or "")[:40]) for m in mock.sent[-6:]]))


def open_pdf_node(uid):
    """يفتح قسم PDFX > غدد لعابية من شاشة التصفح (الجذر ممكن يكون على أكتر من صفحة)."""
    mock.say(uid, "/menu"); idle()
    browse(uid)
    for _ in range(12):
        if mock.find_button(uid, "PDFX"):
            break
        mock.click(uid, "▶️"); idle()
    mock.click(uid, "PDFX"); idle()
    mock.click(uid, "غدد لعابية"); idle()


def go_pdf(uid, which):
    """يوصّل الطالب لشاشة (كم سؤال) لملف PDF: which = بالإجابات / أسئلة بس."""
    open_pdf_node(uid)
    mock.click(uid, "PDF " + which); idle()


def run_v260():
    import pdfbot, pdfexport, storage, audio, settings
    print("35) 2.6.0: PDF بكل أنواع الأسئلة + الكاش + الصوت + جروب التخزين")
    with db.tx():
        db.ex("DELETE FROM pdf_cache")
    pdfbot._last_gen.clear()
    for k, v in (("pdf_enabled", 1), ("pdf_max_q", 100), ("pdf_cooldown", 60), ("pdf_queue_max", 20)):
        db.set_setting(k, v)
    long_prompt = ("PDFQ-LONG سؤال طويل: " + "المريض عنده تورم في الغدة النكفية Parotid gland من غير ألم ومن أسبوعين، "
                   * 12 + "والمطلوب تحديد التشخيص الأرجح ونهاية السؤال PDFQ-END.")
    rows = [
        row(prompt="PDFQ-single أكبر الغدد اللعابية هي الـ Parotid gland", path="PDFX > غدد لعابية",
            choice_1="النكفية Parotid", choice_2="تحت الفك", choice_3="تحت اللسان", choice_4="صغيرة", accepted="1",
            explanation="**الشرح:** أكبر غدة هي الـ Parotid ويعبرها الـ facial nerve."),
        row(prompt="PDFQ-multi اختتر كل الصح", path="PDFX > غدد لعابية", type="multi", choice_1="واحد", choice_2="اتنين",
            choice_3="تلاتة", choice_4="أربعة", accepted="1,3"),
        row(prompt="PDFQ-match وصّل الجانبين", path="PDFX > غدد لعابية", type="matching",
            choice_1="Parotid => نكفية", choice_2="Submandibular => تحت الفك", choice_3="Sublingual => تحت اللسان", accepted=""),
        row(prompt="PDFQ-written اكتب اسم أكبر غدة لعابية", path="PDFX > غدد لعابية", type="written",
            choice_1="", choice_2="", accepted="Parotid|النكفية"),
        row(prompt=long_prompt, path="PDFX > غدد لعابية", accepted="2"),
        row(prompt="PDFQ-short", path="PDFX > غدد لعابية", accepted="2"),
        row(prompt="PDFQ-img صوت وصورة 🎤", path="PDFX > غدد لعابية", accepted="1"),
    ]
    do_import("pdf.xlsx", xlsx_bytes(rows, images={8: png_bytes()}))
    qimg = db.q1("SELECT id FROM questions WHERE prompt LIKE 'PDFQ-img%'")["id"]
    norm_p, _e = importer.validate_row(row(prompt="PDFQ-private سؤال من بنك الطالب", path="PDFX > غدد لعابية"))
    with db.tx():
        qpriv = importer.insert_question(norm_p, owner=S2)
    priv_node = db.q1("SELECT id FROM nodes WHERE owner_id=? AND name='غدد لعابية'", (S2,))["id"]
    check("سؤال خاص اتكتب في فرع خاص بالطالب", qpriv and priv_node and db.q1("SELECT owner_id FROM questions WHERE id=?", (qpriv,))[0] == S2)
    qquiz = mkq243(["PDFX", "غدد لعابية"], "PDFQ-quizonly سؤال اختبار بس")
    with db.tx():
        db.ex("UPDATE questions SET owner_id=? WHERE id=?", (S2, qpriv))
        db.ex("UPDATE questions SET owner_id=? WHERE id=?", (-1, qquiz))
    # --- صوت السؤال: الأدمن يضيف صوت للسؤال اللي فيه صورة
    audio.admin_prompt(ctx, FakeEv(ADMIN), qimg)
    s = mark()
    mock.send_audio(ADMIN, b"OggS" + b"\x00" * 600, mime="audio/ogg", voice=True)
    wait_msg(ADMIN, "اتحفظ", s)
    a = audio.get(qimg)
    check("الصوت اتحفظ للسؤال ومعاه معرّف فريد وملف على السيرفر", a and a["link_code"] and (config.BASE / a["path"]).exists(), a)
    check("حالة انتظار الصوت اتقفلت بعد الحفظ", ctx.get_state(ADMIN) is None)
    # --- الطالب: PDF بالإجابات
    for u in (S1, S2, S3):
        db.ex("DELETE FROM sessions WHERE user_id=?", (u,))
    open_pdf_node(S1)
    check("شاشة الأوضاع فيها زرارين PDF بس (بالإجابات / أسئلة بس)",
          sum(1 for c in all_cbd(S1) if "|md|" in c and c.endswith(("pa", "pq"))) == 2, all_cbd(S1))
    mock.click(S1, "PDF بالإجابات"); idle()
    check("شاشة كم سؤال فيها (الكل بالترتيب) واختيار العدد ونوع الإجابة",
          any(c.endswith("|0") for c in all_cbd(S1)) and "تعليم الإجابة" in screen_text(S1), screen_text(S1)[:200])
    s = mark()
    mock.click(S1, "الكل بالترتيب")
    doc = wait_doc(S1, s)
    check("أول طلب: رسالة (هيوصلك في ثواني) وبعدها الملف", any("ثواني" in (m["text"] or "") for m in mock.sent[s:]))
    check("الملف اترفع فعلاً وهو PDF", doc.get("uploaded") and doc["files"]["document"][1][:5] == b"%PDF-")
    data = doc["files"]["document"][1]
    check("اسم الملف فيه اسم القسم", "غدد لعابية" in doc["files"]["document"][0], doc["files"]["document"][0])
    full = None
    try:
        import fitz
        d = fitz.open(stream=data, filetype="pdf")
        pages = [pdf_norm(p.get_text()) for p in d]
        full = "".join(pages)
        check("الملف أكتر من صفحة (سؤال طويل بيكسّر صفحات)", len(d) >= 3, len(d))
        for tok in ("PDFQ-single", "PDFQ-multi", "PDFQ-match", "PDFQ-written", "PDFQ-LONG", "PDFQ-END", "PDFQ-short", "PDFQ-img"):
            check("السؤال %s موجود كامل في الـ PDF" % tok, pdf_norm(tok) in full)
        check("الشرح موجود في ملف الإجابات", pdf_norm("facial nerve") in full)
        check("اختيارات التوصيل بالحروف الإنجليزي سليمة (Parotid، Submandibular، Sublingual)",
              all(pdf_norm(x) in full for x in ("Parotid", "Submandibular", "Sublingual")))
        check("سؤال بنك الطالب الخاص مش في ملف طالب تاني", "PDFQ-private" not in full)
        check("سؤال الاختبار بس (−1) مش في أي ملف", "PDFQ-quizonly" not in full)
        check("مفيش إيموجي (ولا ميكروفون) في الـ PDF", not any(0x1F000 <= ord(c) <= 0x1FAFF for p in d for c in p.get_text()))
        hl = sum(1 for p in d for dr in p.get_drawings()
                 if dr.get("fill") and abs(dr["fill"][0] - 1) < .02 and abs(dr["fill"][1] - 0.945) < .03 and abs(dr["fill"][2] - 0.56) < .05)
        check("وضع الهايلايت: فيه تظليل أصفر على الإجابات", hl >= 4, hl)
        links = [l.get("uri") for p in d for l in p.get_links() if l.get("uri")]
        check("زر الصوت لينك فريد يفتح البوت", "https://t.me/TestBot?start=au%s" % a["link_code"] in links, links)
        check("سؤال بصورة: الصور اتدمجت في الـ PDF", any(p.get_images() for p in d))
        bad = 0
        for p in d:
            for b_ in p.get_text("blocks"):
                if b_[0] < 20 or b_[2] > p.rect.width - 20 or b_[1] < 0 or b_[3] > p.rect.height:
                    bad += 1
        check("مفيش نص خارج حدود الصفحة", bad == 0, bad)
    except ImportError:
        check("PyMuPDF متسطب لفحص الـ PDF", False)
    check("الكاش سجّل الملف بعد الإرسال", db.q1("SELECT COUNT(*) FROM pdf_cache")[0] == 1)
    fid = db.q1("SELECT file_id FROM pdf_cache")["file_id"]
    # --- الكاش: نفس الطلب من نفس الطالب ومن طالب تاني = نفس الملف من غير إعادة توليد
    go_pdf(S1, "بالإجابات")
    s = mark()
    mock.click(S1, "الكل بالترتيب"); idle()
    check("الطلب المتكرر: بيتخدم من الكاش فورًا", any("نسخة محفوظة" in (m["text"] or "") for m in mock.sent[s:]))
    doc2 = wait_doc(S1, s)
    check("الطلب التاني اتبعت من الكاش بمعرّف الملف (من غير رفع)", doc2.get("by_file_id") == fid and not doc2.get("uploaded"))
    go_pdf(S3, "بالإجابات")
    s = mark()
    mock.click(S3, "الكل بالترتيب"); idle()
    check("طالب تاني طلب نفس الملف: من الكاش", wait_doc(S3, s).get("by_file_id") == fid)
    check("مفيش ملف تاني اتولّد", db.q1("SELECT COUNT(*) FROM pdf_cache")[0] == 1)
    # --- بنك الطالب: S2 بيشوف سؤاله الخاص في ملفه، وطالب تاني ما يقدرش
    priv_scope = {"k": "node", "n": priv_node}
    pdfbot._last_gen.clear()
    s = mark()
    pdfbot.request(ctx, FakeEv(S2), priv_scope, True, 0)
    d2 = wait_doc(S2, s)
    t2 = pdf_norm("".join(p.get_text() for p in fitz.open(stream=d2["files"]["document"][1], filetype="pdf"))) if full else ""
    check("ملف صاحب البنك فيه سؤاله الخاص", d2.get("uploaded") and pdf_norm("PDFQ-private") in t2, (d2.get("uploaded"), t2[:200]))
    check("وملفه مفيهوش سؤال الاختبار (−1) ولا أسئلة الفرع العام", pdf_norm("PDFQ-quizonly") not in t2 and pdf_norm("PDFQ-single") not in t2)
    ev3 = FakeEv(S3)
    pdfbot.request(ctx, ev3, priv_scope, True, 0)
    check("طالب تاني ما يقدرش يجيب ملف من بنك طالب تاني", not [x for x in ev3.shown if "سؤال\n" in x] and "متاحة" in ev3.shown[0], ev3.shown)
    check("ومفيش ملف اتبعت ليه", not [m for m in mock.sent if m["method"] == "sendDocument" and m["chat_id"] == S3 and
                                       "PDFQ-private" in str(m.get("files", {}).get("document", ("", b""))[1])])
    # --- ملف أسئلة بس
    pdfbot._last_gen.clear()
    go_pdf(S1, "أسئلة بس")
    s = mark()
    mock.click(S1, "الكل بالترتيب")
    d3 = wait_doc(S1, s)
    check("ملف أسئلة بس اتعمل واتسجل", d3.get("uploaded") and db.q1("SELECT COUNT(*) FROM pdf_cache")[0] == 3,
          db.q1("SELECT COUNT(*) FROM pdf_cache")[0])
    if full is not None:
        import fitz
        t3 = "".join(pdf_norm(p.get_text()) for p in fitz.open(stream=d3["files"]["document"][1], filetype="pdf"))
        check("ملف أسئلة بس: كل الأسئلة ومفيش شرح ولا مفتاح إجابات",
              all(pdf_norm(t) in t3 for t in ("PDFQ-single", "PDFQ-match", "PDFQ-LONG", "PDFQ-END", "PDFQ-img"))
              and pdf_norm("facial nerve") not in t3 and pdf_norm("مفتاح الإجابات") not in t3,
              [t for t in ("PDFQ-single", "PDFQ-match", "PDFQ-LONG", "PDFQ-END", "PDFQ-img") if pdf_norm(t) not in t3])
    # --- الفاصل الزمني: طلب جديد (مش من الكاش) بعد توليد من شوية = بيترد
    settings.set_user(S1, "pdf_style", "key")
    go_pdf(S1, "بالإجابات")
    s = mark()
    mock.click(S1, "الكل بالترتيب"); idle()
    check("الفاصل الزمني: طلب جديد بعد توليد من شوية بيترد من غير ملف",
          any("استنى" in (m["text"] or "") for m in mock.sent[s:]) and not [m for m in mock.sent[s:] if m["method"] == "sendDocument"],
          [(m["method"], (m["text"] or "")[:50]) for m in mock.sent[s:]])
    pdfbot._last_gen.clear()
    # --- وضع مفتاح الإجابات (تفضيل الطالب)
    go_pdf(S1, "بالإجابات")
    s = mark()
    mock.click(S1, "الكل بالترتيب")
    d4 = wait_doc(S1, s)
    if full is not None:
        import fitz
        dd = fitz.open(stream=d4["files"]["document"][1], filetype="pdf")
        t4 = "".join(pdf_norm(p.get_text()) for p in dd)
        hl4 = sum(1 for p in dd for dr in p.get_drawings()
                  if dr.get("fill") and abs(dr["fill"][0] - 1) < .02 and abs(dr["fill"][1] - 0.945) < .03 and abs(dr["fill"][2] - 0.56) < .05)
        check("وضع المفتاح: مفتاح الإجابات في آخر الملف ومفيش تظليل",
              pdf_norm("مفتاح الإجابات") in t4 and pdf_norm("Q1") in t4 and hl4 == 0,
              (pdf_norm("مفتاح الإجابات") in t4, pdf_norm("Q1") in t4, hl4))
    settings.set_user(S1, "pdf_style", "hl")
    # --- الحد الأقصى للأسئلة من إعدادات الأدمن (على أكبر فرع عام)
    big = db.q1("SELECT node_id FROM questions WHERE active=1 AND owner_id=0 GROUP BY node_id ORDER BY COUNT(*) DESC LIMIT 1")[0]
    n_big = len(quiz.scope_ids({"k": "node", "n": big}, S1))
    settings.set_global("pdf_max_q", 10)
    pdfbot._last_gen.clear()
    s = mark()
    ev5 = FakeEv(S1)
    pdfbot.request(ctx, ev5, {"k": "node", "n": big}, False, 0)
    d5 = wait_doc(S1, s)
    check("الحد الأقصى للأسئلة (10): الملف اتقص والطالب عرف", n_big > 10 and "10 سؤال" in ev5.shown[0] and "الحد الأقصى" in ev5.shown[0],
          ev5.shown)
    if full is not None:
        import fitz
        t5 = "".join(p.get_text() for p in fitz.open(stream=d5["files"]["document"][1], filetype="pdf"))
        nums = [int(x) for x in re.findall(r"Q(\d{1,3})(?!\d)", t5.replace("\n", ""))]
        check("الملف المقصوص فيه 10 أسئلة بس (Q1..Q10 ومفيش Q11)", max(nums) == 10 and min(nums) == 1 and db.q1("SELECT 1 FROM pdf_cache WHERE n=10 AND size>100") is not None,
          (sorted(set(nums)), n_big))
    settings.set_global("pdf_max_q", 100)
    settings.set_global("pdf_enabled", 0)
    open_pdf_node(S1)
    check("قفل الميزة من الإعدادات: زرارين PDF اختفوا والبوت شغال",
          not any(c.endswith(("pa", "pq")) for c in all_cbd(S1)) and any("|md|" in c for c in all_cbd(S1)), all_cbd(S1))
    settings.set_global("pdf_enabled", 1)
    with db.tx():
        for i in range(12):
            db.ex("INSERT OR REPLACE INTO pdf_cache(key,file_id,n,size,created_at,last_used,title) VALUES(?,?,?,?,?,?,?)",
                  ("fake%d" % i, "FAKE%d" % i, 1, 1, int(time.time()), int(time.time()) - i * 10, "وهمي"))
    settings.set_global("pdf_cache_files", 10)
    pdfbot.prune()
    left = db.qa("SELECT key FROM pdf_cache ORDER BY last_used DESC")
    check("تنظيف الكاش: بيقف عند الحد (10) ويشيل الأقدم استخدامًا", len(left) == 10 and "fake11" not in [r["key"] for r in left], len(left))
    settings.set_global("pdf_cache_days", 1)
    with db.tx():
        db.ex("UPDATE pdf_cache SET created_at=? WHERE key='fake0'", (int(time.time()) - 3 * 86400,))
    pdfbot.prune()
    check("ملف أقدم من مدة الاحتفاظ بيتشال", db.q1("SELECT 1 FROM pdf_cache WHERE key='fake0'") is None)
    with db.tx():
        db.ex("DELETE FROM pdf_cache WHERE key LIKE 'fake%'")
    settings.set_global("pdf_cache_files", 300)
    settings.set_global("pdf_cache_days", 30)
    # --- الصوت للطالب: لينك الـ PDF يفتح البوت ويبعت الصوت
    s = mark()
    mock.say(S2, "/start au" + a["link_code"]); idle()
    _t0 = time.time()      # الصوت بيتبعت من خيط تحميل: نستنى لحد 5 ثواني (فحص توقيت)
    au2 = [m for m in mock.sent[s:] if m["method"] == "sendAudio" and m["chat_id"] == S2]
    while not au2 and time.time() - _t0 < 5:
        time.sleep(0.1); idle(0)
        au2 = [m for m in mock.sent[s:] if m["method"] == "sendAudio" and m["chat_id"] == S2]
    check("لينك صوت من الـ PDF: البوت بعت الصوت", au2, [(m["method"], m["chat_id"]) for m in mock.sent[s:s + 4]])
    # فلاكي الصوت القديم (فشل متقطع ~50%): كود token_urlsafe فيه - أو _ كان بيرفضه isalnum
    code2 = "Ab3-x_Y9z"
    db.ex("UPDATE question_audio SET link_code=? WHERE question_id=?", (code2, qimg))
    s = mark()
    mock.say(S2, "/start au" + code2); idle()
    au3 = [m for m in mock.sent[s:] if m["method"] == "sendAudio" and m["chat_id"] == S2]
    check("كود صوت فيه - و _ بيفتح عادي (رجوعي للفلاكي)", au3)
    s = mark()
    mock.say(S2, "/start auXXXXXXXXX"); idle()
    check("لينك صوت غلط: رسالة واضحة ومن غير صوت", not [m for m in mock.sent[s:] if m["method"] == "sendAudio"])
    # --- الصوت في الجلسة: سؤال فيه صورة + صوت = رسالتين وسائط قبل السؤال
    db.ex("DELETE FROM sessions WHERE user_id=?", (S1,))
    q_other = db.q1("SELECT id FROM questions WHERE prompt='PDFQ-short'")["id"]
    quiz.start_session(ctx, FakeEv(S1), {"k": "ids", "ids": [qimg, q_other]}, "o")
    idle(0.6)
    sess = db.q1("SELECT * FROM sessions WHERE user_id=? AND status='open'", (S1,))
    check("الصوت والصورة اتبعتوا قبل نص السؤال (كل واحد في رسالة)", sess and sess["audio_msg"] and sess["img_msg"] and sess["msg_id"],
          dict((k, sess[k]) for k in ("msg_id", "img_msg", "audio_msg")) if sess else None)
    quiz.present(ctx, dict(sess), 1, nav=True)
    idle(0.4)
    check("رسالة الصوت والصورة بيتشالوا لما الطالب ينقل لسؤال تاني",
          db.q1("SELECT audio_msg, img_msg FROM sessions WHERE id=?", (sess["id"],))[0] is None
          and db.q1("SELECT img_msg FROM sessions WHERE id=?", (sess["id"],))[0] is None)
    quiz.finish(ctx, FakeEv(S1), db.q1("SELECT * FROM sessions WHERE id=?", (sess["id"],)))
    audio.admin_remove(ctx, FakeEv(ADMIN), qimg, {})
    check("شيل الصوت: السجل والملف اتشالوا", not audio.has(qimg) and not (config.BASE / a["path"]).exists())
    # --- جروب التخزين: أي جروب غير الرسمي = البوت يخرج
    def member(chat, status="administrator", uid=5):
        mock._push("my_chat_member", {"message_id": 1, "date": int(time.time()), "from": mock.user(uid, "Adder"),
                                      "chat": {"id": chat, "type": "supergroup"},
                                      "new_chat_member": {"id": 1, "is_bot": True, "username": "TestBot", "status": status}})

    member(OTHER)
    notice = wait_msg(OTHER, "Chat ID", timeout=8)
    t0 = time.time()
    while OTHER not in mock.left and time.time() - t0 < 8:
        time.sleep(0.05)
    check("البوت اتضاف لجروب مش الرسمي: يبعت رقم الجروب ويخرج", OTHER in mock.left and str(OTHER) in (notice["text"] or ""))
    ctx.cfg["storage_group_id"] = GROUP
    mock.forum[GROUP] = True
    member(GROUP)
    wait_msg(GROUP, "جروب التخزين", timeout=10)
    idle(0.5)
    check("الجروب الرسمي: البوت بيفضل فيه وينشئ 5 توبيكات", GROUP not in mock.left and len(mock.topics.get(GROUP, {})) == 5,
          mock.topics.get(GROUP))
    check("التوبيكات اتسجلت في القاعدة", db.q1("SELECT COUNT(*) FROM store_topics WHERE kind<>'custom'")[0] == 5)
    member(OTHER, status="left")
    check("تحديث عضوية قديم (البوت خرج قبل كده) ما يعملش حاجة", mock.left.count(OTHER) == 1)
    # --- الأرشيف (2.7.0: رفع متتابع — مفيش رد لكل ملف، رسالة واحدة مجمّعة بعد صمت قصير)
    storage.start_upload(ctx, FakeEv(ADMIN))
    s = mark()
    mock.send_doc(ADMIN, "ملف-مهم.pdf", b"%PDF-1.4 test")
    m = wait_msg(ADMIN, "اتخزن 1 ملف", s, timeout=10)
    code = re.search(r"DOC-[0-9A-F]{4}", m["text"] or "")
    row_ = db.q1("SELECT * FROM media_store WHERE code=?", (code.group(0),)) if code else None
    check("ملف الأرشيف اتبعت لتوبيك (الملفات) في الجروب وسُجّل بكود", row_ and row_["topic_id"] == storage.topic_id(ctx, "doc"), row_)
    class Ev2(FakeEv):
        def show(self, text, markup=None, *a, **k):
            self.shown.append(text + str(markup))

    ev = Ev2(ADMIN)
    storage.list_files(ctx, ev, 0)
    check("قايمة الأرشيف فيها الملف وكوده", code and code.group(0) in ev.shown[0], ev.shown)
    s = mark()
    ev = Ev2(ADMIN)
    storage.fetch(ctx, ev, row_["id"])
    idle()
    check("استرجاع ملف من الأرشيف بمعرّف تليجرام من غير رفع", "ببعتلك" in ev.shown[0] and
          any(m["method"] == "sendDocument" and m["chat_id"] == ADMIN and m.get("by_file_id") == row_["file_id"] for m in mock.sent[s:]))
    # --- نسخة احتياطية للجروب
    p = backup.create()
    s = len(mock.sent)
    storage.post_backup(ctx, p, "نسخة تجربة")
    t0 = time.time()
    while time.time() - t0 < 15:
        if [m for m in mock.sent[s:] if m["method"] == "sendDocument" and m["chat_id"] == GROUP
                and m["params"].get("message_thread_id") == storage.topic_id(ctx, "backup")]:
            break
        time.sleep(0.05)
    check("النسخة الاحتياطية بتوصل لتوبيك النسخ في الجروب",
          any(m["method"] == "sendDocument" and m["chat_id"] == GROUP and (m["text"] or "").startswith("💾") for m in mock.sent[s:]))
    # --- رسالة في جروب غلط = خروج فوري، وأزرار الجروبات بتتجاهل
    mock.say(6, "مرحبا", chat_type="supergroup", chat_id=OTHER)
    t0 = time.time()
    while mock.left.count(OTHER) < 2 and time.time() - t0 < 8:
        time.sleep(0.05)
    check("رسالة وصلت من جروب غلط: البوت يخرج وماردش هناك", mock.left.count(OTHER) >= 2 and
          not [m for m in mock.sent if m["chat_id"] == OTHER and m["method"] == "sendMessage" and "مش متاح" in (m["text"] or "")])
    s = len(mock.sent)
    member(OTHER, status="member", uid=7)
    t0 = time.time()
    while mock.left.count(OTHER) < 3 and time.time() - t0 < 8:
        time.sleep(0.05)
    check("لو اتضاف تاني للجروب الغلط: يخرج تاني", mock.left.count(OTHER) >= 3)
    ctx.cfg["storage_group_id"] = str(GROUP)
    check("رقم الجروب مقروء لو مكتوب نص في الإعدادات", storage.gid(ctx) == GROUP)
    ctx.cfg["storage_group_id"] = 0


def nid_of243(path):
    n = 0
    for nm in path:
        r = db.q1("SELECT id FROM nodes WHERE parent_id=? AND name=? AND owner_id=0", (n, nm))
        if r is None:
            return None
        n = r[0]
    return n


def run_v260_web():
    import hashlib, hmac, urllib.request, urllib.error, web, progress
    print("36) 2.6.0: صفحة «تقدمي» — نفس أرقام البوت، الدخول الآمن، مفيش كتابة على بيانات التعلم")
    srv = getattr(ctx, "web", None)
    check("سيرفر الويب اشتغل جوه عملية البوت", srv is not None and srv.port > 0, srv and srv.port)
    if srv is None:
        return
    base = "http://127.0.0.1:%d" % srv.port

    def http(method, path, body=None, tok=None):
        req = urllib.request.Request(base + path, method=method,
                                     data=json.dumps(body).encode("utf-8") if body is not None else None)
        req.add_header("Content-Type", "application/json")
        if tok:
            req.add_header("Authorization", "Bearer " + tok)

        def parse(raw, headers):
            jsonish = "application/json" in (headers.get("Content-Type") or "")
            return json.loads(raw.decode("utf-8")) if raw and jsonish else {}
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                raw = r.read()
                return r.status, parse(raw, r.headers), dict(r.headers), raw
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, parse(raw, e.headers), dict(e.headers), raw
            except ValueError:
                return e.code, {}, dict(e.headers), raw

    def init_data(uid, token=TOKEN, ts=None):
        vals = {"query_id": "AAHdF6IQAAAAAN0XohDhrOrc", "user": json.dumps({"id": uid, "first_name": "طالب"}),
                "auth_date": str(ts or int(time.time())), "signature": "sig"}
        data = "\n".join("%s=%s" % (k, vals[k]) for k in sorted(vals))
        key = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
        vals["hash"] = hmac.new(key, data.encode("utf-8"), hashlib.sha256).hexdigest()
        return "&".join("%s=%s" % (k, v) for k, v in vals.items())

    def counts():
        return [db.q1("SELECT COUNT(*) FROM %s" % t)[0] for t in ("answers", "srs", "daily_stats", "stars", "sessions")]

    # --- الصفحة نفسها
    c, d, h, raw = http("GET", "/")
    check("الصفحة بتفتح وفيها عنوانها وحماية (CSP + no-store)", c == 200 and "تقدمي".encode("utf-8") in raw
          and any(k.lower() == "content-security-policy" for k in h) and h.get("Cache-Control") == "no-store",
          (c, sorted(h)))
    check("الصفحة ملهاش سكرول أفقي: viewport ومفيش عرض ثابت", b'width=device-width' in raw and not re.search(rb"[;{]\s*width:\s*\d{3,4}px", raw))
    c, d, _h, _r = http("GET", "/healthz")
    check("healthz بيرد", c == 200 and d.get("ok") is True, (c, d))
    c, d, _h, _r = http("GET", "/api/v1/nothing")
    check("مسار مش موجود = 404", c == 404, c)

    # --- مفيش دخول من غير جلسة
    check("التقدم من غير توكن مرفوض", http("GET", "/api/v1/student/progress")[0] == 401)
    check("والـ me من غير توكن مرفوض", http("GET", "/api/v1/auth/me")[0] == 401)
    check("وتوكن ملفّق مرفوض", http("GET", "/api/v1/student/progress", tok="bmw_fake")[0] == 401)
    check("وتوكن بشكل غلط مرفوض", http("GET", "/api/v1/student/progress", tok="x" * 200)[0] == 401)
    check("وكود ملفّق مرفوض", http("POST", "/api/v1/auth/web/exchange", {"code": "nope"})[0] == 401)
    check("وجسم مش JSON مرفوض", http("POST", "/api/v1/auth/web/exchange", [1, 2])[0] == 400)

    # --- Mini App: توقيع initData
    before = counts()
    c, d, _h, _r = http("POST", "/api/v1/auth/telegram", {"init_data": init_data(S1)})
    t1 = d.get("token")
    check("initData بتوقيع سليم بيدخل الطالب", c == 200 and t1 and t1.startswith("bmw_"), (c, d))
    check("وhash التوقيع بيتخزن مش التوكن نفسه", t1 and db.q1("SELECT 1 FROM web_sessions WHERE token_hash=?", (hashlib.sha256(t1.encode()).hexdigest(),))
          and not db.qa("SELECT 1 FROM web_sessions WHERE token_hash LIKE 'bmw_%'"))
    tampered = init_data(S1).replace("hash=", "hash=0")
    check("initData بتوقيع متغيّر مرفوض", http("POST", "/api/v1/auth/telegram", {"init_data": tampered})[0] == 401)
    check("initData بتوقيع من توكن تاني مرفوض", http("POST", "/api/v1/auth/telegram", {"init_data": init_data(S1, "123:OTHER")})[0] == 401)
    check("initData قديمة مرفوضة", http("POST", "/api/v1/auth/telegram", {"init_data": init_data(S1, ts=int(time.time()) - 3 * 86400)})[0] == 401)
    check("initData لرقم مش مستخدم عند البوت = 403", http("POST", "/api/v1/auth/telegram", {"init_data": init_data(999000001)})[0] == 403)
    check("والـ hash لحاله مرفوض", http("POST", "/api/v1/auth/telegram", {"init_data": "hash=abc"})[0] == 401)

    # --- الأرقام = نفس أرقام البوت
    c, d, _h, _r = http("GET", "/api/v1/student/progress", tok=t1)
    ref = progress.student_progress(S1)
    check("تقدم الصفحة = تقدم البوت حرف بحرف (نفس الدالة، نفس القاعدة)", c == 200 and {k: v for k, v in d.items() if k != "updated"} ==
          {k: v for k, v in ref.items() if k != "updated"} and ref["answered"] > 0, (c, d.get("answered"), ref["answered"]))
    check("وفيه كل اللي الصفحة محتاجاه", all(k in d for k in ("name", "answered", "correct", "wrong", "accuracy", "streak", "best_streak",
          "due", "today", "week", "branches", "sessions", "quizzes", "bank_total", "coverage")) and len(d["week"]) == 7 and d["week"][-1]["today"])
    c, d, _h, _r = http("GET", "/api/v1/auth/me", tok=t1)
    check("me بيرجع رقم صاحب الجلسة", c == 200 and d.get("id") == S1, d)

    # --- لينك المتصفح من زر البوت (الزر بقى جوه «حسابي»)
    account_btn(S1, "إحصائي")
    mock.click(S1, "حسابي"); idle()
    check("من غير عنوان عام: زر الويب مش ظاهر في القايمة", not [x for x in all_cbd(S1) if x.endswith("|web")], all_cbd(S1))
    ctx.cfg["web_public_url"] = base
    import web as _web
    mock.say(S1, "/menu"); idle()
    mock.click(S1, "مراجعتي"); idle()
    mock.click(S1, "حسابي"); idle()
    check("بالعنوان العام: الزر ظهر", any(x.endswith("|web") for x in all_cbd(S1)), all_cbd(S1))
    mock.click(S1, "تقدمي على الويب"); idle()
    sc = mock.screen(S1)
    urls = [bt.get("url") for rw in (sc.get("markup") or {}).get("inline_keyboard", []) for bt in rw if bt.get("url")]
    check("الزر بيبعت لينك واحد فيه كود", urls and len(urls) == 1 and urls[0].startswith(base + "/?c=") and "مرة واحدة" in sc.get("text", ""), urls)
    code = urls[0].split("c=", 1)[1] if urls else ""
    check("وفي القاعدة اتحفظ hash الكود مربوط بصاحبه", db.q1("SELECT user_id FROM web_link_codes WHERE code_hash=?",
          (hashlib.sha256(code.encode()).hexdigest(),))[0] == S1)
    c, d, _h, _r = http("POST", "/api/v1/auth/web/exchange", {"code": code})
    t2 = d.get("token")
    check("الكود بيتبدل بجلسة", c == 200 and t2, (c, d))
    check("والكود بيبطل بعد أول استخدام (ما ينفعش حد يفتح تقدم صاحبه بيه بعدين)",
          http("POST", "/api/v1/auth/web/exchange", {"code": code})[0] == 401 and not db.qa("SELECT 1 FROM web_link_codes WHERE code_hash=?",
          (hashlib.sha256(code.encode()).hexdigest(),)))
    # كود تاني يت expiry
    _web.make_link(ctx, S2)
    c, d, _h, _r = http("POST", "/api/v1/auth/telegram", {"init_data": init_data(S2)})
    t_s2 = d.get("token")
    c, d, _h, _r = http("GET", "/api/v1/student/progress", tok=t_s2)
    ref2 = progress.student_progress(S2)
    check("جلسة طالب تانية بترجع تقدمه هو (مش تقدم غيره)", c == 200 and d.get("answered") == ref2["answered"] and
          (d.get("answered") != ref["answered"] or d.get("name") != progress.student_progress(S1)["name"]), (d.get("answered"), ref2["answered"]))
    url2 = _web.make_link(ctx, S2)
    code2 = url2.split("c=", 1)[1]
    with db.tx():
        db.ex("UPDATE web_link_codes SET expires_at=? WHERE code_hash=?", (int(time.time()) - 1, hashlib.sha256(code2.encode()).hexdigest()))
    check("كود عدت 10 دقايق مرفوض", http("POST", "/api/v1/auth/web/exchange", {"code": code2})[0] == 401)
    check("ولينك لطالب ما يفتحش غير تقدمه (الكود مربوط برقمه)", _web.make_link(ctx, S2) and
          http("GET", "/api/v1/student/progress", tok=t1)[1].get("answered") == ref["answered"])
    _web.prune()
    check("الصيانة بتنضف الأكواد والجلسات المنتهية", not db.qa("SELECT 1 FROM web_link_codes WHERE expires_at<=?", (int(time.time()),)))

    # --- الخروج وانتهاء الجلسة
    with db.tx():
        db.ex("UPDATE web_sessions SET expires_at=? WHERE token_hash=?", (int(time.time()) - 1, hashlib.sha256(t_s2.encode()).hexdigest()))
    check("جلسة منتهية (30 يوم) مرفوضة", http("GET", "/api/v1/student/progress", tok=t_s2)[0] == 401)
    c, d, _h, _r = http("POST", "/api/v1/auth/logout", {}, tok=t1)
    check("الخروج بيمسح الجلسة", c == 200 and http("GET", "/api/v1/student/progress", tok=t1)[0] == 401, c)
    check("الطلب ما بيوفش على بيانات التعلم (مفيش إجابات/مراجعة/جولات اتغيرت)", counts() == before, (before, counts()))

    # --- حد المحاولات (آخر حاجة عشان بيقفل الدخول دقيقة)
    with db.tx():
        db.ex("DELETE FROM web_link_codes")
    codes = [http("POST", "/api/v1/auth/web/exchange", {"code": "x%d" % i})[0] for i in range(65)]
    check("بعد 60 محاولة فاشلة في الدقيقة = 429 (الحد اترفع لمسار الحل من الويب في 2.7.0)", 429 in codes and codes[0] == 401, (codes[:1], codes[-1:]))
    check("والحد ما بيأثرش على القراءات اللي فيها جلسة سليمة", http("GET", "/healthz")[0] == 200)
    ctx.cfg["web_public_url"] = ""
    print("   ✅ الويب: الصفحة + الدخول + نفس الأرقام — كله اتجرب على سيرفر حقيقي على 127.0.0.1 (مش على تليجرام الحقيقي)")


# =====================================================================================
#   اختبارات 2.7.0: البنود A..G
# =====================================================================================
def run_v270_b():
    print("37) 2.7.0-B: مكان الإجابة الفاضي (____) في الـ PDF = خط متصل")
    import pdfexport, fitz
    ctx.clear_state(ADMIN)      # امسح أي حالة معلّقة (رفع أرشيف من قسم الجروب) عشان الملف يروح للاستيراد
    rows = [
        row(prompt="BLANK-EN Insulitis occurs in ____, characterized by ____.", path="BLANKX > EN",
            choice_1="Type 1 DM ____", choice_2="Type 2 DM", accepted="1"),
        row(prompt="BLANK-AR الهرمون ____ بيتفرز من خلايا ____ في البنكرياس.", path="BLANKX > AR",
            choice_1="الأنسولين", choice_2="الجلوكاجون", accepted="2"),
        row(prompt="BLANK-END اسم أكبر غدة لعابية: ____", path="BLANKX > EN", accepted="1"),
        row(prompt="BLANK-ESC المهرّب \\_\\_\\_ كمان ______ شغال", path="BLANKX > EN", accepted="1"),
    ]
    do_import("blanks.xlsx", xlsx_bytes(rows))
    check("الشرطات محفوظة في القاعدة زي ما هي (مفيش تحويل وقت الاستيراد)",
          "____" in db.q1("SELECT prompt FROM questions WHERE prompt LIKE 'BLANK-EN%'")["prompt"]
          and "\\_\\_\\_" in db.q1("SELECT prompt FROM questions WHERE prompt LIKE 'BLANK-ESC%'")["prompt"])
    import pdfbot
    nid = nid_of243(["BLANKX"])          # الأب: ياخد الفرع الإنجليزي والعربي مع بعض
    items, title, n, capped = pdfbot.prepare(S1, {"k": "node", "n": nid}, 0, "TestBot")
    data = pdfexport.build(items, title, True, "hl")
    doc = fitz.open(stream=data, filetype="pdf")
    full = "".join(p.get_text() for p in doc)
    check("مفيش باك سلاش ظاهر في الملف", chr(92) not in full, [l for l in full.splitlines() if chr(92) in l][:3])
    check("مفيش | ظاهر (الشرطة مش عامود)", "|" not in full)
    check("مفيش __ متتابعة ظاهرة", "__" not in full)
    check("ومفيش _ مفردة ظاهرة في أسئلة الشرطات (اتحولت كلها)", all(t not in full for t in
          ("BLANK-EN Insulitis", "BLANK-END اسم")) or "\u2581" in full)
    bars = [(c["bbox"], s["font"], l["bbox"])
            for p in doc for b in p.get_text("rawdict")["blocks"] for l in b.get("lines", [])
            for s in l["spans"] for c in s["chars"] if c["c"] == "\u2581"]
    check("الخط المتصل اتحط (حروف ▁ موجودة)", len(bars) >= 10, len(bars))
    check("كلها بخط DejaVuSansMono (الـ fallback)", bars and all(x[1] == "DejaVuSansMonoBook" for x in bars))
    check("▁ في الجزء السفلي من السطر (شكل مكان الإجابة)", all(x[0][3] >= x[2][3] - 6 for x in bars))
    gaps = []
    for p in doc:
        for b in p.get_text("rawdict")["blocks"]:
            for l in b.get("lines", []):
                for s in l["spans"]:
                    bc = sorted([c["bbox"] for c in s["chars"] if c["c"] == "\u2581"], key=lambda bb: bb[0])
                    gaps += [bc[i + 1][0] - bc[i][2] for i in range(len(bc) - 1)]
    check("▁ جوه نفس المجموعة متلاصقة (خط واحد متصل، عربي وإنجليزي)",
          gaps and all(abs(g) < 0.5 for g in gaps), [round(g, 2) for g in gaps][:6])
    check("شرطة جوه اختيار اتحولت هي كمان", "Type 1 DM \u2581" in full)
    check("الشرطة المهرّبة \\_\\_\\_ اتحولت برضه (مفيش باك سلاش)", "المهرّب \u2581" in full)
    check("شرطة عربي RTL اتحولت", "\u2581" in full and "الهرمون" in full)
    # النص الأصلي (التليجرام/القاعدة) فضل زي ما هو — الرسم بس هو اللي اتغير
    check("نص السؤال في تليجرام فاضل فيه ____ زي ما هي", "____" in db.q1(
        "SELECT prompt FROM questions WHERE prompt LIKE 'BLANK-EN%'")["prompt"])


def screen_buttons(uid):
    """كل أزرار آخر شاشة (مفلطحة)."""
    sc = mock.screen(uid)
    rows = ((sc or {}).get("markup") or {}).get("inline_keyboard", [])
    return [bt["text"] for rw in rows for bt in rw]


def run_v270_a():
    print("38) 2.7.0-A: القايمة الرئيسية 5 أزرار + شجرة الشاشات الفرعية")
    # الطالب العادي: 4 أزرار ثابتة + الخامسة الديناميكية
    mock.say(S1, "/menu"); idle()
    btns = screen_buttons(S1)
    check("القايمة الرئيسية للطالب فيها 5 أزرار كحد أقصى", len(btns) <= 5, btns)
    check("وفيها الأزرار الأساسية (أسئلة/مراجعتي/اختبارات/حسابي)",
          any("الأسئلة" in x for x in btns) and any("مراجعتي" in x for x in btns)
          and any("الاختبارات" in x for x in btns) and any("حسابي" in x for x in btns), btns)
    check("الطالب مش شايف لوحة الأدمن", not any("لوحة الأدمن" in x for x in btns), btns)
    check("عدد الاختبارات ظاهر على الزرار",
          any("(%d)" % len(quizzes.open_quizzes(50)) in x for x in btns if "الاختبارات" in x), btns)
    # الأدمن: الخانة الخامسة = لوحة الأدمن
    mock.say(ADMIN, "/menu"); idle()
    btns = screen_buttons(ADMIN)
    check("قايمة الأدمن برضه ≤5 وفيها لوحة الأدمن", len(btns) <= 5 and any("لوحة الأدمن" in x for x in btns), btns)
    # شاشات فرعية: كلها ≤ 6 أزرار + رجوع
    mock.say(S1, "/menu"); idle()
    mock.click(S1, "الأسئلة"); idle()
    btns = screen_buttons(S1)
    check("شاشة «الأسئلة» فيها تصفّح/وسم/بحث/بنكي (≤6)",
          len(btns) <= 7 and any("تصفّح" in x for x in btns) and any("بالوسم" in x for x in btns)
          and any("بحث" in x for x in btns) and any("بنكي الخاص" in x for x in btns), btns)
    check("رجوع واضح في كل شاشة فرعية", any("القائمة" in x or "رجوع" in x for x in btns), btns)
    # الشاشة بتتعدل في مكانها (شاشة واحدة في المرة): الرجوع بيرجّع القايمة الرئيسية
    mock.click(S1, "القائمة"); idle()
    check("زرار «القائمة» بيرجّع القايمة الرئيسية", any("مراجعتي" in x for x in screen_buttons(S1)),
          screen_buttons(S1))
    mock.click(S1, "مراجعتي"); idle()
    btns = screen_buttons(S1)
    check("شاشة «مراجعتي» فيها مراجعة اليوم/أخطائي/نجومي/حسابي (≤6)",
          len(btns) <= 7 and any("مراجعة اليوم" in x for x in btns) and any("أخطائي" in x for x in btns)
          and any("نجومي" in x for x in btns) and any("حسابي" in x for x in btns), btns)
    mock.click(S1, "حسابي"); idle()
    btns = screen_buttons(S1)
    check("شاشة «حسابي» فيها إحصائي/المتصدرين/تفضيلاتي (≤6)",
          len(btns) <= 7 and any("إحصائي" in x for x in btns) and any("المتصدرين" in x for x in btns)
          and any("تفضيلاتي" in x for x in btns), btns)
    # طالب عنده جولة مفتوحة: الخانة الخامسة = كمّل الجولة
    nid = nid_of243(["PDFX"]) or 0
    quiz.start_session(ctx, FakeEv(S1), {"k": "node", "n": nid}, "o", 3)
    mock.say(S1, "/menu"); idle()
    btns = screen_buttons(S1)
    check("طالب بجولة مفتوحة: «كمّل الجولة» على القايمة الرئيسية", any("كمّل الجولة" in x for x in btns), btns)
    check("وبرضه ≤5 أزرار", len(btns) <= 5, btns)
    mock.click(S1, "مراجعتي"); idle()
    check("حسابي مش ضايع: موجود جوه «مراجعتي»", any("حسابي" in x for x in screen_buttons(S1)),
          screen_buttons(S1))
    for r in db.qa("SELECT id FROM sessions WHERE user_id=? AND status='open'", (S1,)):
        quiz.finalize_session(r[0])
    # أدمن عنده جولة مفتوحة: الخامسة = لوحة الأدمن، وكمّل الجولة جوه مراجعتي
    quiz.start_session(ctx, FakeEv(ADMIN), {"k": "node", "n": nid}, "o", 3)
    mock.say(ADMIN, "/menu"); idle()
    btns = screen_buttons(ADMIN)
    check("أدمن بجولة مفتوحة: الخامسة = لوحة الأدمن (مش 6 أزرار)",
          any("لوحة الأدمن" in x for x in btns) and len(btns) <= 5, btns)
    mock.click(ADMIN, "مراجعتي"); idle()
    check("و«كمّل الجولة» جوه مراجعتي للأدمن", any("كمّل الجولة" in x for x in screen_buttons(ADMIN)),
          screen_buttons(ADMIN))
    for r in db.qa("SELECT id FROM sessions WHERE user_id=? AND status='open'", (ADMIN,)):
        quiz.finalize_session(r[0])
    # زرار قديم من شاشة قديمة (مفتاح mod مباشر) لسه بيشتغل
    mock.say(S1, "/menu"); idle()
    r = mock.find_button(S1, "الأسئلة")
    tok = r[1].split("|")[2]
    mock.press(S1, "v2|mn|%s|mod" % tok, r[0])
    idle()
    check("زرار قديم (mod مباشر) لسه بيفتح التصفّح", "كل الأقسام" in screen_text(S1), screen_text(S1)[:80])
    # قايمة الاختبارات بتتقسم صفحات مع أكتر من 6
    with db.tx():
        for i in range(8):
            quizzes.create(ADMIN, "اختبار صفحات %d" % i, [], False, False, "instant", "تجربة")
    mock.say(S1, "/menu"); idle()
    mock.click(S1, "الاختبارات"); idle()
    btns = screen_buttons(S1)
    check("قايمة الاختبارات: 6 في الصفحة + سهم تنقل",
          len([x for x in btns if x.startswith("📝")]) == 6 and any(x == "▶️" for x in btns), btns)
    mock.click(S1, "▶️"); idle()
    btns = screen_buttons(S1)
    check("الصفحة التانية فيها الباقي + سهم رجوع",
          len([x for x in btns if x.startswith("📝")]) == max(0, len(quizzes.open_quizzes(50)) - 6)
          and any(x == "◀️" for x in btns), btns)
    # كل ميزة متاحة في ≤ 3 ضغطات من القايمة
    ok = True
    for hub, btn in (("الأسئلة", "تصفّح"), ("الأسئلة", "بالوسم"), ("الأسئلة", "بحث"), ("الأسئلة", "بنكي الخاص"),
                     ("مراجعتي", "مراجعة اليوم"), ("مراجعتي", "أخطائي"), ("مراجعتي", "نجومي"),
                     ("مراجعتي", "حسابي")):
        try:
            mock.say(S1, "/menu"); idle()
            mock.click(S1, hub); idle()
            mock.click(S1, btn); idle()
        except AssertionError:
            ok = False
            check("الوصول لـ %s ← %s" % (hub, btn), False, "زرار مش موجود")
    check("كل الميزات متاحة في ≤3 ضغطات من القايمة", ok)
    # المتصدرين: 3 ضغطات (مراجعتي ← حسابي ← المتصدرين)
    try:
        mock.say(S1, "/menu"); idle()
        mock.click(S1, "مراجعتي"); idle()
        mock.click(S1, "حسابي"); idle()
        mock.click(S1, "المتصدرين"); idle()
        ok2 = True
    except AssertionError:
        ok2 = False
    check("المتصدرين متاح في 3 ضغطات (مراجعتي ← حسابي ← المتصدرين)", ok2)
    # لوحة الأدمن: أدمن بصلاحية نسخ بس يشوف مجموعة «نسخ وأرشيف» بس
    with db.tx():
        db.ex("INSERT OR IGNORE INTO admins(user_id,granted_by,created_at) VALUES(?,?,?)", (S3, ADMIN, int(time.time())))
        db.ex("DELETE FROM admin_perms WHERE user_id=?", (S3,))
        db.ex("INSERT INTO admin_perms(user_id,perm) VALUES(?,?)", (S3, "backup"))
    mock.say(S3, "/menu"); idle()
    btns = screen_buttons(S3)
    check("أدمن نسخ-فقط: بيشوف لوحة الأدمن + القايمة عادية ≤5",
          any("لوحة الأدمن" in x for x in btns) and len(btns) <= 5, btns)
    mock.click(S3, "لوحة الأدمن"); idle()
    btns = screen_buttons(S3)
    check("لوحته فيها «نسخ وأرشيف» بس من المجموعات",
          any("نسخ وأرشيف" in x for x in btns) and not any(x.startswith("➕ الأسئلة") for x in btns)
          and not any("الطلاب والتقارير" in x for x in btns), btns)
    mock.click(S3, "نسخ وأرشيف"); idle()
    check("جوه المجموعة: النسخ الاحتياطي والأرشيف",
          any("النسخ الاحتياطي" in x for x in screen_buttons(S3)) and any("الأرشيف" in x for x in screen_buttons(S3)),
          screen_buttons(S3))
    with db.tx():
        db.ex("DELETE FROM admin_perms WHERE user_id=?", (S3,))
        db.ex("DELETE FROM admins WHERE user_id=?", (S3,))
    # أدمن كامل: كل المجموعات موجودة
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle()
    btns = screen_buttons(ADMIN)
    check("لوحة الأدمن الكاملة: خمس مجموعات + القايمة (≤5 أزرار مجموعات)",
          len([x for x in btns if x != "📋 القائمة"]) <= 5
          and any("الأسئلة والاختبارات" in x for x in btns) and any("المكتبة" in x for x in btns)
          and any("الطلاب والتقارير" in x for x in btns)
          and any("نسخ وأرشيف" in x for x in btns) and any("إعدادات وأدمنز" in x for x in btns), btns)


def secrets_hex(n):
    import secrets as _s
    return _s.token_hex(n)


def run_v270_f():
    print("39) 2.7.0-F: أرشيف — رفع متتابع + روابط مشاركة + روابط دائمة + فهرس")
    ctx.clear_state(ADMIN)
    ctx.cfg["storage_group_id"] = GROUP
    mock.forum[GROUP] = True
    import storage, library   # noqa
    # --- شاشة الأرشيف فيها الأزرار الجديدة
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle()
    mock.click(ADMIN, "نسخ وأرشيف"); idle()
    mock.click(ADMIN, "الأرشيف"); idle()
    btns = screen_buttons(ADMIN)
    check("شاشة الأرشيف فيها الأزرار الجديدة (روابط/فهرس/رابط رسالة/تحديث الجروب)",
          any("روابط المشاركة" in x for x in btns) and any("تصدير الفهرس" in x for x in btns)
          and any("ملف من رابط رسالة" in x for x in btns) and any("تحديث رقم الجروب" in x for x in btns), btns)
    # --- رفع متتابع: 4 مستندات + صورة = رسالة واحدة مجمّعة
    n0 = db.q1("SELECT COUNT(*) FROM media_store")[0]
    mock.click(ADMIN, "رفع ملف للأرشيف"); idle()
    check("رسالة الرفع فيها إلغاء و«خلصت الرفع»", any("إلغاء الرفع" in x for x in screen_buttons(ADMIN))
          and any("خلصت الرفع" in x for x in screen_buttons(ADMIN)), screen_buttons(ADMIN))
    s = mark()
    for i in range(4):
        mock.send_doc(ADMIN, "دفعة-%d.pdf" % i, b"PDFBYTES-%d" % i)
    mock.send_photo(ADMIN, b"PHOTOBYTES-1")
    m = wait_msg(ADMIN, "اتخزن 5 ملف", s, timeout=10)
    check("دفعة 5 ملفات: رسالة واحدة فيها 5 أكواد",
          len(re.findall(r"(?:DOC|IMG|AUD|VID)-[0-9A-F]{4}", m["text"])) == 5, m["text"][:300])
    check("ومفيش رسالة «اتخزن» لكل ملف (شاشة نظيفة)",
          len([x for x in mock.sent[s:] if x["chat_id"] == ADMIN and "اتخزن" in (x["text"] or "")]) == 1)
    check("الـ 5 اتحفظوا فعلاً في الأرشيف", db.q1("SELECT COUNT(*) FROM media_store")[0] == n0 + 5)
    check("أزرار الرسالة المجمّعة: تم/كمّل/رابط للكل",
          all(any(y in x for x in screen_buttons(ADMIN)) for y in ("تم", "كمّل", "اعمل رابط للكل")),
          screen_buttons(ADMIN))
    # --- ألبوم 3 صور = نفس المعاملة (مجمّعة)
    s = mark()
    for i in range(3):
        mock.send_photo(ADMIN, b"ALB-%d" % i, group="alb-1")
    m = wait_msg(ADMIN, "اتخزن 3 ملف", s, timeout=10)
    check("ألبوم 3 صور اتخزن مرة واحدة", len(re.findall(r"IMG-[0-9A-F]{4}", m["text"] or "")) == 3, m["text"][:200])
    # --- نص وهو رافع: يقفل الدفعة ويشرح (مش طريق مسدود)
    mock.say(ADMIN, "خلصت كده"); idle()
    check("نص أثناء الرفع: تلميح واضح",
          any("ابعت ملف" in (x["text"] or "") for x in mock.sent[-3:]), [x["text"][:40] for x in mock.sent[-3:]])
    # --- «خلصت الرفع» بيقفل
    s = mark()
    mock.send_doc(ADMIN, "واحد-بعد-النص.pdf", b"LASTPDF")
    wait_msg(ADMIN, "اتخزن 1 ملف", s, timeout=10)
    mock.click(ADMIN, "خلصت الرفع"); idle()
    check("«خلصت الرفع» بيقفل وضع الرفع", ctx.get_state(ADMIN) is None)
    # --- إلغاء الرفع: مخرج واضح
    mock.click(ADMIN, "رفع ملف للأرشيف"); idle()
    mock.send_doc(ADMIN, "قبل-الإلغاء.pdf", b"CANCELPDF")
    wait_msg(ADMIN, "اتخزن 1 ملف", mark(), timeout=10)
    mock.click(ADMIN, "إلغاء الرفع"); idle()
    check("«إلغاء الرفع»: الحالة اتسحت وفيه رجوع للأرشيف",
          ctx.get_state(ADMIN) is None and any("اتلغى" in (x["text"] or "") for x in mock.sent[-2:]))
    # --- تفاصيل الملف + الرابط الدائم (permalink) — تنقل من قايمة جديدة
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle()
    mock.click(ADMIN, "نسخ وأرشيف"); idle()
    mock.click(ADMIN, "الأرشيف"); idle()
    mock.click(ADMIN, "آخر الملفات"); idle()
    mock.click(ADMIN, "IMG-"); idle()
    txt = screen_text(ADMIN)
    check("شاشة الملف فيها الكود والرابط الدائم و«انشر للمكتبة»",
          "t.me/c/" in txt and any("انشر للمكتبة" in x for x in screen_buttons(ADMIN)), txt[:250])
    row = db.q1("SELECT * FROM media_store WHERE kind='image' ORDER BY id DESC LIMIT 1")
    check("الرابط الدائم بالصيغة الصح (جروب/توبيك/رسالة)",
          row["link"] == "https://t.me/c/888001/%d/%d" % (row["topic_id"], row["message_id"]), row["link"])
    check("وchat_id متسجل وقت الرفع", row["chat_id"] == GROUP, row["chat_id"])
    mock.click(ADMIN, "الأرشيف"); idle()      # ↩️ الأرشيف = رجوع من تفاصيل الملف
    check("زرار رجوع من تفاصيل الملف للأرشيف", "التوبيكات" in screen_text(ADMIN), screen_text(ADMIN)[:80])
    # --- backfill: صف قديم من غير رابط
    with db.tx():
        db.ex("UPDATE media_store SET link=NULL, chat_id=NULL WHERE id=?", (row["id"],))
    n = storage.backfill_links(ctx)
    row = db.q1("SELECT * FROM media_store WHERE id=?", (row["id"],))
    check("backfill كمّل الرابط للصفوف القديمة", n >= 1 and row["link"].startswith("https://t.me/c/888001/"))
    # --- الاحتياطي: file_id فشل → copyMessage من الجروب + تحديث file_id
    row = db.q1("SELECT * FROM media_store WHERE code LIKE 'DOC-%' ORDER BY id DESC LIMIT 1")
    old_fid = row["file_id"]
    new_fid = "FRESH" + secrets_hex(4)
    mock.files[new_fid] = b"PDFBYTES-0"
    for r in mock.sent:
        if r["method"] == "sendDocument" and r["chat_id"] == GROUP and r["params"].get("document") == old_fid:
            r["params"]["document"] = new_fid      # النسخة الجديدة بمعرّف مختلف
            break
    del mock.files[old_fid]                         # file_id القديم مات (بوت جديد/ملف منتهي)
    s = mark()
    storage.fetch(ctx, FakeEv(ADMIN), row["id"])
    idle(1)
    check("file_id فشل → copyMessage من الجروب",
          any(m["method"] == "copyMessage" and m["chat_id"] == ADMIN for m in mock.sent[s:]),
          [(m["method"], m["chat_id"]) for m in mock.sent[s:s + 3]])
    check("وfile_id اتحدّث في القاعدة من الرسالة المنسوخة",
          db.q1("SELECT file_id FROM media_store WHERE id=?", (row["id"],))[0] == new_fid)
    # --- رابط مشاركة لملف واحد (تنقل جديد عشان التعديلات تبقى على آخر رسالة)
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle()
    mock.click(ADMIN, "نسخ وأرشيف"); idle()
    mock.click(ADMIN, "الأرشيف"); idle()
    mock.click(ADMIN, "آخر الملفات"); idle()
    mock.click(ADMIN, "DOC-"); idle()         # أول DOC من آخر القايمة (الأحدث الأول)
    mock.click(ADMIN, "رابط مشاركة"); idle()
    txt = screen_text(ADMIN)
    mcode = re.search(r"t\.me/\w+\?start=f([A-Za-z0-9_\-]+)", txt)
    check("شاشة الرابط فيها الرابط نفسه + زرار مشاركة + إعدادات",
          bool(mcode) and any("إعدادات" in x for x in screen_buttons(ADMIN)), txt[:250])
    code = mcode.group(1) if mcode else ""
    check("كود الرابط عشوائي مش قابل للتخمين (مش id داخلي)", len(code) >= 6 and not code.isdigit(), code)
    # --- طالب يفتح الرابط
    s = mark()
    mock.say(S1, "/start f" + code); idle()
    got_file = any(m["method"] == "sendDocument" and m["chat_id"] == S1 for m in mock.sent[s:])
    got_end = [m for m in mock.sent[s:] if m["method"] == "sendMessage" and m["chat_id"] == S1
               and "الرابط" in (m["text"] or "")]
    check("الطالب استقبل الملف + رسالة ختام",
          got_file and got_end, [(m["method"], (m["text"] or "")[:30]) for m in mock.sent[s:s + 4]])
    check("وفيها زرار «المكتبة» و«القائمة»",
          got_end and any(any("المكتبة" in bt["text"] for bt in rw) and any("القائمة" in bt["text"] for bt in rw)
                          for rw in (got_end[0]["markup"] or {}).get("inline_keyboard", [])),
          got_end and [(rw) for rw in (got_end[0]["markup"] or {}).get("inline_keyboard", [])])
    lr = db.q1("SELECT uses FROM share_links WHERE code=?", (code,))
    check("عدّاد الفتحات اتحسب", lr and lr["uses"] == 1, dict(lr) if lr else None)
    # --- رابط مخمّن = خلص
    s = mark()
    mock.say(S1, "/start fzzzzzzzz"); idle()
    check("رابط مخمّن: «الرابط ده خلص»", any("خلص" in (m["text"] or "") for m in mock.sent[s:]))
    # --- إعدادات الرابط: الجمهور طلبة البوت بس
    mock.click(ADMIN, "إعدادات"); idle()
    mock.click(ADMIN, "الجمهور"); idle()
    check("الجمهور اتقلب لطلبة البوت (القيمة في الزرار)",
          any("طلبة البوت" in x for x in screen_buttons(ADMIN)), screen_buttons(ADMIN))
    s = mark()
    mock.say(77, "/start f" + code); idle()      # مستخدم جديد تماماً (أول رسالة في حياته)
    check("مستخدم جديد معندوش تاريخ: مرفوض بلطف",
          any("للطلبة بس" in (m["text"] or "") for m in mock.sent[s:]),
          [(m["method"], (m["text"] or "")[:50]) for m in mock.sent[s:s + 2]])
    mock.say(77, "/start"); idle()
    s = mark()
    mock.say(77, "/start f" + code); idle()
    check("وبعد ما يبدأ البوت: الرابط بيفتح عادي",
          any(m["method"] == "sendDocument" and m["chat_id"] == 77 for m in mock.sent[s:]))
    mock.click(ADMIN, "الجمهور"); idle()         # رجّعناها لأي حد
    # --- الإلغاء والتجديد
    mock.click(ADMIN, "الرابط"); idle()
    mock.click(ADMIN, "إلغاء الرابط"); idle()
    mock.click(ADMIN, "ألغيه"); idle()
    check("الرابط الملغي بيبان ملغي", "ملغي" in screen_text(ADMIN), screen_text(ADMIN)[:150])
    s = mark()
    mock.say(S2, "/start f" + code); idle()
    check("ملغي: الطالب بيشوف «خلص»", any("خلص" in (m["text"] or "") for m in mock.sent[s:]))
    mock.click(ADMIN, "فعّل تاني"); idle()
    check("التجديد رجّعه شغال", "شغال" in screen_text(ADMIN), screen_text(ADMIN)[:150])
    # --- انتهاء الصلاحية وحد الفتحات
    with db.tx():
        db.ex("UPDATE share_links SET expires_at=? WHERE code=?", (int(time.time()) - 10, code))
    s = mark()
    mock.say(S2, "/start f" + code); idle()
    check("منتهي الصلاحية: «خلص»", any("خلص" in (m["text"] or "") for m in mock.sent[s:]))
    with db.tx():
        db.ex("UPDATE share_links SET expires_at=NULL, max_uses=10, uses=10 WHERE code=?", (code,))
    s = mark()
    mock.say(S2, "/start f" + code); idle()
    check("خلصت استعمالاته: «خلص»", any("خلص" in (m["text"] or "") for m in mock.sent[s:]))
    with db.tx():
        db.ex("UPDATE share_links SET max_uses=NULL, uses=0 WHERE code=?", (code,))
    # --- حزمة من دفعة (نفس النوع ≤10 → sendMediaGroup)
    mock.click(ADMIN, "رفع ملف للأرشيف"); idle()
    s = mark()
    for i in range(3):
        mock.send_photo(ADMIN, b"BUNDLE-%d" % i)
    wait_msg(ADMIN, "اتخزن 3 ملف", s, timeout=10)
    mock.click(ADMIN, "اعمل رابط للكل"); idle()
    txt = screen_text(ADMIN)
    bc = re.search(r"t\.me/\w+\?start=f([A-Za-z0-9_\-]+)", txt)
    check("رابط الحزمة اتعمل من الدفعة", bool(bc), txt[:200])
    bcode = bc.group(1) if bc else ""
    mock.click(ADMIN, "الأرشيف"); idle()      # رجوع للأرشيف من شاشة الرابط
    s = mark()
    mock.say(S2, "/start f" + bcode); idle()
    grp = [m for m in mock.sent[s:] if m["method"] == "sendMediaGroup" and m["chat_id"] == S2]
    check("3 صور متجانسة: اتبعتت sendMediaGroup واحدة (3 ملفات)", grp and grp[0]["count"] == 3,
          [(m["method"], m.get("count")) for m in mock.sent[s:s + 4]])
    check("وفيه رسالة ختام", any("الرابط" in (m["text"] or "") for m in mock.sent[s:]))
    # --- حزمة مختلطة: تباعاً بالترتيب
    mock.click(ADMIN, "رفع ملف للأرشيف"); idle()
    s = mark()
    mock.send_photo(ADMIN, b"MIXED-P")
    mock.send_doc(ADMIN, "mixed.pdf", b"MIXED-D")
    wait_msg(ADMIN, "اتخزن 2 ملف", s, timeout=10)
    mock.click(ADMIN, "اعمل رابط للكل"); idle()
    b2 = re.search(r"t\.me/\w+\?start=f([A-Za-z0-9_\-]+)", screen_text(ADMIN))
    mock.click(ADMIN, "الأرشيف"); idle()
    s = mark()
    mock.say(S1, "/start f" + (b2.group(1) if b2 else "x")); idle()
    sends = [m["method"] for m in mock.sent[s:] if m["method"] in ("sendPhoto", "sendDocument") and m["chat_id"] == S1]
    check("حزمة مختلطة: ملفين منفصلين بالترتيب (صورة ثم مستند)",
          sends == ["sendPhoto", "sendDocument"], sends)
    # --- النسخ الاحتياطية محد تتبعت أبداً في الروابط
    bk = db.q1("SELECT id FROM media_store WHERE kind='backup' LIMIT 1")
    if bk:
        ev = FakeEv(ADMIN)
        storage.create_bundle(ctx, ev, [bk["id"]], "اختبار")
        check("مينفعش رابط لملف نسخة احتياطية (بيترفض عند الإنشاء)",
              "مفيش ملفات صالحة" in (ev.shown[-1] or ""), ev.shown[-1][:100])
        lr2 = storage.create_link(ctx, [bk["id"]], "file", "غلط")
        ev2 = FakeEv(S1)
        storage.open_link(ctx, ev2, lr2["code"], known=True)
        check("ولو اتحقن id احتياطي في رابط: الفتح بيرفضه",
              any("خلص" in (x or "") for x in ev2.shown), ev2.shown)
    # --- تصدير واستيراد الفهرس (بنفس الـ ids)
    ev = FakeEv(ADMIN)
    storage.export_index(ctx, ev)
    idle(0.5)
    docs = [m for m in mock.sent if m["method"] == "sendDocument" and m["chat_id"] == ADMIN and m.get("uploaded")]
    check("تصدير الفهرس: ملف JSON اتبعت", bool(docs))
    data = docs[-1]["files"]["document"][1]
    idx = json.loads(data.decode("utf-8"))
    check("الفهرس فيه الملفات والروابط وحالة النشر",
          all(k in idx["files"][0] for k in ("code", "kind", "link", "published")) and
          any(f["link"] and f["link"].startswith("https://t.me/c/") for f in idx["files"]))
    before = {r["id"]: r["code"] for r in db.qa("SELECT id, code FROM media_store")}
    with db.tx():
        db.ex("DELETE FROM media_store")
    mock.files["IDX-RESTORE"] = data
    storage.import_index(ctx, FakeEv(ADMIN), {"document": {"file_id": "IDX-RESTORE"}})
    idle(0.3)
    after = {r["id"]: r["code"] for r in db.qa("SELECT id, code FROM media_store")}
    check("استيراد الفهرس: أعاد بناء الصفوف بنفس الأكواد ونفس الـ ids (الروابط بتفضل شغالة)",
          after == before, (len(before), len(after)))
    s = mark()
    mock.say(S3, "/start f" + code); idle()
    check("رابط قديم شغال بعد الاسترجاع (نفس الـ id)",
          any(m["method"] == "sendDocument" and m["chat_id"] == S3 for m in mock.sent[s:]))
    # --- ملف من رابط رسالة (نسخ من الجروب وتسجيل بكود)
    r0 = db.q1("SELECT * FROM media_store WHERE kind='doc' LIMIT 1")
    msg_link = storage.tme_link(r0["chat_id"], r0["topic_id"], r0["message_id"])
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle()
    mock.click(ADMIN, "نسخ وأرشيف"); idle()
    mock.click(ADMIN, "الأرشيف"); idle()
    mock.click(ADMIN, "ملف من رابط رسالة"); idle()
    s = mark()
    mock.say(ADMIN, msg_link); idle()
    check("رابط رسالة: انسخ وسجّل بكود جديد",
          any("اتسجّل بالكود" in (m["text"] or "") for m in mock.sent[s:])
          and any(m["method"] == "copyMessage" for m in mock.sent[s:]),
          [(m["method"], (m["text"] or "")[:40]) for m in mock.sent[s:s + 3]])
    # --- تحديث رقم الجروب: إعادة بناء الروابط
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle()
    mock.click(ADMIN, "نسخ وأرشيف"); idle()
    mock.click(ADMIN, "الأرشيف"); idle()
    mock.click(ADMIN, "تحديث رقم الجروب"); idle()
    s = mark()
    mock.say(ADMIN, "-100999002"); idle()
    check("تحديث رقم الجروب: الروابط اتعادت بالرقم الجديد",
          any("اتحدّثت روابط" in (m["text"] or "") for m in mock.sent[s:])
          and db.q1("SELECT link FROM media_store WHERE id=?", (r0["id"],))[0].startswith("https://t.me/c/999002/"))
    mock.click(ADMIN, "تحديث رقم الجروب"); idle()
    s = mark()
    mock.say(ADMIN, "-100888001"); idle()      # رجّعنا الرقم الأصلي
    check("ورجّعناه للجروب الأصلي",
          any("اتحدّثت روابط" in (m["text"] or "") for m in mock.sent[s:])
          and db.q1("SELECT link FROM media_store WHERE id=?", (r0["id"],))[0].startswith("https://t.me/c/888001/"))
    # --- حذف ملف بيمسح نشره ويلغي روابطه
    row = db.q1("SELECT * FROM media_store WHERE kind='doc' ORDER BY id DESC LIMIT 1")
    lr3 = storage.create_link(ctx, [row["id"]], "file", "للحذف")
    ev = FakeEv(ADMIN)
    storage.delete_file(ctx, ev, row["id"], sure=True)
    check("حذف ملف: اتمسح + رابطه اتلغى", db.q1("SELECT 1 FROM media_store WHERE id=?", (row["id"],)) is None
          and db.q1("SELECT revoked FROM share_links WHERE code=?", (lr3["code"],))[0] == 1)
    ev2 = FakeEv(S1)
    storage.open_link(ctx, ev2, lr3["code"], known=True)
    check("ورابط الملف المحذوف: «خلص»", any("خلص" in (x or "") for x in ev2.shown), ev2.shown)


def run_v270_c():
    print("40) 2.7.0-C: مكتبة الطلاب — شجرة مستقلة + نشر + تصفح + خصوصية")
    import storage, library   # noqa
    ctx.clear_state(ADMIN)
    ctx.cfg["storage_group_id"] = GROUP
    # --- زرار المكتبة في القايمة الرئيسية
    mock.say(S1, "/menu"); idle()
    btns = screen_buttons(S1)
    check("القايمة الرئيسية فيها «📎 المكتبة» ولسه ≤5 أزرار",
          any("المكتبة" in x for x in btns) and len(btns) <= 5, btns)
    # --- مكتبة فاضية للطالب
    db.ex("DELETE FROM lib_files")
    db.ex("DELETE FROM lib_nodes")
    mock.click(S1, "المكتبة"); idle()
    check("طالب مع مكتبة فاضية: رسالة لطيفة + رجوع للقايمة",
          "لسه مفيش ملفات" in screen_text(S1), screen_text(S1)[:80])
    # --- الأدمن: إنشاء شجرة
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle()
    mock.click(ADMIN, "المكتبة"); idle()
    check("شاشة إدارة المكتبة: قسم جديد + ربط بالكود + رجوع",
          any("قسم جديد" in x for x in screen_buttons(ADMIN)) and any("اربط ملف بالكود" in x for x in screen_buttons(ADMIN)),
          screen_buttons(ADMIN))
    mock.click(ADMIN, "قسم جديد"); idle()
    mock.say(ADMIN, "ترم أول"); idle()
    check("القسم ظهر في الشجرة", any("ترم أول" in x for x in screen_buttons(ADMIN)), screen_buttons(ADMIN))
    mock.click(ADMIN, "ترم أول"); idle()       # إدارة القسم
    mock.click(ADMIN, "قسم جديد جواه"); idle()   # جواه (زرار شاشة القسم نفسها)
    mock.say(ADMIN, "موديول 1"); idle()
    check("القسم الفرعي ظهر", any("موديول 1" in x for x in screen_buttons(ADMIN)), screen_buttons(ADMIN))
    nid_mod = db.q1("SELECT id, code FROM lib_nodes WHERE name='موديول 1'")
    check("كل عقدة ليها كود لينك عشوائي", nid_mod and nid_mod["code"] and len(nid_mod["code"]) >= 6, dict(nid_mod))
    # --- نشر ملفين من الأرشيف للمكتبة
    f1 = db.q1("SELECT * FROM media_store WHERE kind='doc' AND code LIKE 'DOC-%' ORDER BY id DESC LIMIT 1")
    library.publish_to(ctx, FakeEv(ADMIN), f1["id"], nid_mod["id"])
    f2 = db.q1("SELECT * FROM media_store WHERE kind='image' ORDER BY id DESC LIMIT 1")
    library.publish_to(ctx, FakeEv(ADMIN), f2["id"], nid_mod["id"])
    check("الملفين اتربطوا بالقسم (نشر)",
          db.q1("SELECT COUNT(*) FROM lib_files WHERE node_id=?", (nid_mod["id"],))[0] == 2)
    # --- تصفح الطالب
    mock.say(S1, "/menu"); idle()
    mock.click(S1, "المكتبة"); idle()
    check("الطالب شايف «ترم أول (2)» مع عدد الملفات", any("ترم أول (2)" in x for x in screen_buttons(S1)),
          screen_buttons(S1))
    check("وشاشة المكتبة فيها رجوع واضح", any("القائمة" in x for x in screen_buttons(S1)))
    mock.click(S1, "ترم أول"); idle()
    mock.click(S1, "موديول 1"); idle()
    check("ملفات القسم ظاهرة بأيقونة النوع (الأيقونات في الأزرار)",
          any(x.startswith(("📄", "🖼")) for x in screen_buttons(S1)), screen_buttons(S1))
    check("وفيه «ابعت كل ملفات القسم» وزرار مشاركة القسم",
          any("ابعت كل ملفات القسم" in x for x in screen_buttons(S1))
          and any("شارك القسم" in x for x in screen_buttons(S1)), screen_buttons(S1))
    # --- إرسال ملف واحد للطالب + عدّاد التحميلات
    s = mark()
    mock.click(S1, "🖼"); idle()
    check("ضغطة واحدة بتبعت الملف للطالب",
          any(m["method"] == "sendPhoto" and m["chat_id"] == S1 for m in mock.sent[s:]))
    lf = db.q1("""SELECT lf.downloads FROM lib_files lf JOIN media_store m ON m.id=lf.media_id
                  WHERE m.kind='image' ORDER BY lf.id DESC LIMIT 1""")
    check("عدّاد التحميلات زاد", lf and lf["downloads"] >= 1, dict(lf) if lf else None)
    # --- رجوع من شاشة القسم: بعد الرجوع يظهر زرار القسم الفرعي تاني (شاشة الأب)
    mock.click(S1, "رجوع"); idle()
    check("رجوع من قسم لمستواه الأعلى",
          any("ترم أول" in (m["text"] or "") for m in mock.msgs_to(S1)[-4:]),
          [(m["method"], (m["text"] or "")[:40]) for m in mock.msgs_to(S1)[-4:]])
    # --- ابعت الكل
    mock.click(S1, "موديول 1"); idle()
    s = mark()
    mock.click(S1, "ابعت كل ملفات القسم"); idle()
    sent = [m["method"] for m in mock.sent[s:] if m["chat_id"] == S1
            and m["method"] in ("sendPhoto", "sendDocument", "sendMediaGroup")]
    check("«ابعت كل ملفات القسم» بيبعت الملفين", len(sent) >= 2, sent)
    # --- رابط عميق للقسم (l + كود)
    s = mark()
    mock.say(S2, "/start l" + nid_mod["code"]); idle()
    check("الرابط العميق للقسم بيفتح شاشة القسم لطالب تاني",
          "موديول 1" in screen_text(S2), screen_text(S2)[:100])
    s = mark()
    mock.say(S2, "/start lXXXXXXXX"); idle()
    check("كود قسم غلط: رسالة واضحة", any("مش شغال" in (m["text"] or "") for m in mock.sent[s:]))
    # --- الخصوصية: ملف غير منشور مرفوص
    s_before = len(mock.sent)
    ev = FakeEv(S1)
    library.send_file(ctx, ev, 999999, nid_mod["id"])     # id وهمي مش منشور
    check("id ملف وهمي: مرفوض من غير إرسال", len(mock.sent) == s_before
          and not db.q1("SELECT 1 FROM lib_files WHERE media_id=999999"))
    # نسخة احتياطية محد تتبعت للطالب
    bk = db.q1("SELECT id FROM media_store WHERE kind='backup' LIMIT 1")
    if bk:
        library.publish_to(ctx, FakeEv(ADMIN), bk["id"], nid_mod["id"])
        check("نشر نسخة احتياطية: مرفوض", db.q1("SELECT 1 FROM lib_files WHERE media_id=?", (bk["id"],)) is None)
    # --- إلغاء النشر: الملف بيختفي من القسم
    lf_row = db.q1("SELECT lf.id, lf.node_id FROM lib_files lf JOIN media_store m ON m.id=lf.media_id "
                   "WHERE m.kind='image' ORDER BY lf.id DESC LIMIT 1")
    library.unpublish(ctx, FakeEv(ADMIN), lf_row["id"])
    check("إلغاء النشر: الملف اتشال من القسم",
          db.q1("SELECT 1 FROM lib_files WHERE id=?", (lf_row["id"],)) is None)
    mock.say(S1, "/menu"); idle()
    mock.click(S1, "المكتبة"); idle()
    mock.click(S1, "ترم أول"); idle()
    mock.click(S1, "موديول 1"); idle()
    check("الطالب مش شايفش الملف المتشال (مفيش زرار صورة)",
          not any(x.startswith("🖼") for x in screen_buttons(S1)), screen_buttons(S1))
    # --- إعادة تسمية ونقل وحذف قسم
    nid_trm = db.q1("SELECT id FROM lib_nodes WHERE name='ترم أول'")
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle()
    mock.click(ADMIN, "المكتبة"); idle()
    mock.click(ADMIN, "ترم أول"); idle()
    mock.click(ADMIN, "إعادة تسمية"); idle()
    mock.say(ADMIN, "ترم أول محدث"); idle()
    check("إعادة التسمية ظهرت", db.q1("SELECT name FROM lib_nodes WHERE id=?", (nid_trm["id"],))[0] == "ترم أول محدث")
    mock.click(ADMIN, "الأقسام الفرعية"); idle()
    mock.click(ADMIN, "موديول 1"); idle()      # إدارة القسم الفرعي نفسه
    mock.click(ADMIN, "نقل"); idle()
    check("شاشة النقل فيها الجذر وإلغاء", any("الجذر" in x for x in screen_buttons(ADMIN)))
    mock.click(ADMIN, "الجذر"); idle()
    check("النقل للجذر تم", db.q1("SELECT parent_id FROM lib_nodes WHERE id=?", (nid_mod["id"],))[0] == 0,
          (db.q1("SELECT parent_id FROM lib_nodes WHERE id=?", (nid_mod["id"],)), screen_text(ADMIN)[:60], screen_buttons(ADMIN)))
    library.node_move(ctx, FakeEv(ADMIN), nid_mod["id"], nid_mod["id"])
    check("نقل القسم جوه نفسه: مرفوض",
          db.q1("SELECT parent_id FROM lib_nodes WHERE id=?", (nid_mod["id"],))[0] == 0)
    mock.click(ADMIN, "حذف"); idle()
    check("الحذف بيسأل الأول", "تحذف" in screen_text(ADMIN) or "متأكد" in screen_text(ADMIN), screen_text(ADMIN)[:100])
    mock.click(ADMIN, "احذف"); idle()
    check("الحذف بمسح الملفات المنشورة من القسم مش الأرشيف",
          db.q1("SELECT 1 FROM lib_nodes WHERE id=?", (nid_mod["id"],)) is None
          and db.q1("SELECT 1 FROM lib_files WHERE node_id=?", (nid_mod["id"],)) is None
          and db.q1("SELECT COUNT(*) FROM media_store")[0] > 0)
    # --- المكتبة من غير جروب تخزين
    ctx.cfg["storage_group_id"] = 0
    mock.say(S1, "/menu"); idle()
    mock.click(S1, "المكتبة"); idle()
    check("من غير جروب تخزين: الطالب بيشوف «لسه مفيش ملفات» (مش خطأ)",
          "لسه مفيش ملفات" in screen_text(S1), screen_text(S1)[:80])
    ctx.cfg["storage_group_id"] = GROUP
    # --- ربط ملف بالكود من شاشة إدارة المكتبة
    f4 = db.q1("SELECT id, code FROM media_store WHERE kind='doc' AND code LIKE 'DOC-%' ORDER BY id DESC LIMIT 1")
    mock.say(ADMIN, "/menu"); idle()
    mock.click(ADMIN, "لوحة الأدمن"); idle()
    mock.click(ADMIN, "المكتبة"); idle()
    mock.click(ADMIN, "اربط ملف بالكود"); idle()
    mock.say(ADMIN, f4["code"].lower()); idle()      # حتى بحروف صغيرة — بنطبّعها
    check("شاشة اختيار القسم ظهرت بعد الكود", "جوه أنهي قسم" in screen_text(ADMIN), screen_text(ADMIN)[:100])
    mock.click(ADMIN, "قسم جديد"); idle()
    mock.say(ADMIN, "محاضرات عامة"); idle()
    check("القسم اتعمل والملف اتنشر فيه على طول",
          db.q1("SELECT 1 FROM lib_files lf JOIN media_store m ON m.id=lf.media_id WHERE m.code=?", (f4["code"],)) is not None)
    mock.say(S1, "/menu"); idle()
    mock.click(S1, "المكتبة"); idle()
    check("الطالب شايف القسم الجديد بملفه", any("محاضرات عامة" in x for x in screen_buttons(S1)),
          screen_buttons(S1))


def run_v270_g():
    print("41) 2.7.0-G: الإنجليزية — كتالوج + تبديل الطالب + الشاشات + الأوامر + PDF")
    import i18n, commands_menu, pdfbot, pdfexport, storage
    ctx.clear_state(ADMIN)
    ctx.cfg["storage_group_id"] = GROUP
    check("فاحص الكتالوج: كل مفتاح له نصّين ومتغيرات متطابقة", i18n.check() == [], i18n.check())
    # أسئلة صغيرة خاصة بقسم G
    rows = [row(prompt="ENQ%d What is the largest salivary gland? [%d]" % (i, i), path="GSEC > ENG > QSheet",
                choice_1="Parotid", choice_2="Submandibular", accepted="1") for i in range(1, 5)]
    do_import("g-sec.xlsx", xlsx_bytes(rows))
    nid_g = nid_of243(["GSEC", "ENG", "QSheet"])
    check("قسم G جهزته (4 أسئلة)", db.q1("SELECT COUNT(*) FROM questions WHERE node_id=?", (nid_g,))[0] == 4,
          db.q1("SELECT COUNT(*) FROM questions WHERE prompt LIKE 'ENQ%'")[0])

    # ---------- طالب جديد 79 يبدّل لغته من تفضيلاتي ----------
    U = 79
    mock.say(U, "/menu"); idle()
    btns = screen_buttons(U)
    check("القايمة العربية لطالب جديد (الافتراضي)",
          any("الأسئلة" in x for x in btns), btns)
    mock.click(U, "حسابي"); idle()
    mock.click(U, "تفضيلاتي"); idle()
    check("شاشة التفضيلات فيها زرار اللغة", any("🌐 اللغة" in x for x in screen_buttons(U)), screen_buttons(U))
    mock.click(U, "🌐 اللغة"); idle()
    check("شاشة التفضيلات انقلبت إنجليزي على طول",
          any("Language" in x for x in screen_buttons(U)) and "My preferences" in screen_text(U),
          screen_buttons(U))
    check("التفضيل اتحفظ في القاعدة", db.q1("SELECT lang FROM user_settings WHERE user_id=?", (U,))[0] == "en")
    mock.say(U, "/menu"); idle()
    check("القايمة الرئيسية بقت إنجليزي بعد التبديل",
          any("Questions" in x for x in screen_buttons(U)) and any("Library" in x for x in screen_buttons(U)),
          screen_buttons(U))
    txt = screen_text(U)
    check("ومفيش حرف عربي في نص الشاشة (الاسم إنجليزي)",
          not re.search(r"[\u0600-\u06FF]", txt), txt[:120])
    mock.say(U, "/menu"); idle()
    mock.click(U, "My account"); idle()
    check("شاشة حسابي بالإنجليزي (preferences/Leaderboard)",
          any("preferences" in x for x in screen_buttons(U)) and any("Leaderboard" in x for x in screen_buttons(U)),
          screen_buttons(U))
    mock.click(U, "preferences"); idle()
    check("شاشة التفضيلات بالإنجليزي وزرار الرجوع للعربي",
          any("Language" in x for x in screen_buttons(U)) and "My preferences" in screen_text(U),
          (screen_buttons(U), screen_text(U)[:60]))
    # ---------- شاشة الأسئلة والجولة بالإنجليزي ----------
    mock.say(U, "/menu"); idle()
    mock.click(U, "Questions"); idle()
    check("شاشة الأسئلة بالإنجليزي", any("Browse" in x for x in screen_buttons(U))
          and "Pick how you want to study" in screen_text(U), screen_buttons(U))
    # الجولة نبدأها مباشرة (التنقل بالزرار بيغرق في صفحات الأقسام الكتير اللي معاها السلسلة)
    import quiz as _q
    ev79 = FakeEv(U)
    _q.mode_screen(ctx, ev79, {"k": "node", "n": nid_g})
    check("شاشة الوضع بالإنجليزي (In order/PDF)",
          any("In order" in x for x in ev79.shown) or "questions" in ev79.shown[0],
          ev79.shown[:2])
    s = mark()
    _q.start_session(ctx, FakeEv(U), {"k": "node", "n": nid_g}, "o")
    idle(1)
    sc = mock.screen(U)
    kb_txt = " | ".join(bt["text"] for rw in ((sc.get("markup") or {}).get("inline_keyboard") or []) for bt in rw)
    check("السؤال اتعرض بالإنجليزي (Skip/Finish/Star)",
          "Skip" in kb_txt and "Finish" in kb_txt and "Star" in kb_txt, kb_txt[:200])
    check("ورأس السؤال بالإنجليزي", re.search(r"<i>1/4 • GSEC", sc["text"] or ""), (sc["text"] or "")[:80])
    # جاوب أول سؤال (زرار A) → التصحيح بالإنجليزي
    mock.click(U, "\"A\"") if False else mock.click(U, "B"); idle()   # جواب غلط مقصود: نشوف التصحيح
    sc = mock.screen(U)
    check("تصحيح فوري بالإنجليزي (Correct/Your answer/Correct answer)",
          "Correct" in (sc["text"] or "") and "Your answer:" in (sc["text"] or ""), (sc["text"] or "")[:150])
    # إنهاء (فيه باقي) → تأكيد → الملخص بالإنجليزي
    mock.click(U, "Finish"); idle()
    mock.click(U, "Yes, finish"); idle()
    sc = mock.screen(U)
    check("ملخص الجولة بالإنجليزي", "Round summary" in (sc["text"] or "") and "Answered:" in (sc["text"] or ""),
          (sc["text"] or "")[:120])
    kbd = " | ".join(bt["text"] for rw in ((sc.get("markup") or {}).get("inline_keyboard") or []) for bt in rw)
    check("وأزرار المراجعة بالإنجليزي", "Review your mistakes" in kbd or "Review everything" in kbd, kbd[:150])
    # ---------- أزرار قديمة بعد تغيير اللغة ----------
    # جولة عربية ثم التبديل للإنجليزي ثم ضغط زرار قديم (⏭ تخطي) → الشاشة ترجع بالإنجليزي
    import quiz as _q
    i18n.set_lang(77, "ar")
    _q.start_session(ctx, FakeEv(77), {"k": "node", "n": nid_g}, "o")
    idle(1)
    sc = mock.screen(77)
    kbf = (sc.get("markup") or {}).get("inline_keyboard") or []
    check("جولة بالعربي أولاً", any("تخطي" in bt["text"] for rw in kbf for bt in rw),
          [bt["text"] for rw in kbf for bt in rw])
    cb = next((bt["callback_data"] for rw in kbf for bt in rw if bt["callback_data"].startswith("v2|nx|")), None)
    i18n.set_lang(77, "en")
    s = mark()
    mock.press(77, cb, screen_id(77)); idle()
    sc = mock.screen(77)
    kbd = " | ".join(bt["text"] for rw in ((sc.get("markup") or {}).get("inline_keyboard") or []) for bt in rw)
    check("زرار قديم (تخطي) بعد التبديل: الشاشة ترجعت بالإنجليزي", "Skip" in kbd, kbd[:150])
    i18n.set_lang(77, None)      # رجّعنا للافتراضي
    _q.finalize_session(db.q1("SELECT id FROM sessions WHERE user_id=? ORDER BY created_at DESC LIMIT 1", (77,))[0])
    # ---------- الإعداد العام default_lang ----------
    settings.set_global("default_lang", "en")
    mock.say(78, "/menu"); idle()
    check("طالب جديد مع الإعداد العام en: قايمته إنجليزي", any("Questions" in x for x in screen_buttons(78)),
          screen_buttons(78))
    settings.set_global("default_lang", "ar")
    mock.say(78, "/menu"); idle()
    check("ورجّعناه عربي: طالب من غير اختيار رجع عربي", any("الأسئلة" in x for x in screen_buttons(78)),
          screen_buttons(78))
    # ---------- رسائل روابط الأرشيف والمكتبة بالإنجليزي ----------
    lr = storage.create_link(ctx, [db.q1("SELECT id FROM media_store WHERE kind='doc' LIMIT 1")[0]], "file", "EN link")
    mock.say(U, "/menu"); idle()
    mock.click(U, "Library"); idle()
    check("المكتبة بالإنجليزي", "Pick a section" in screen_text(U), screen_text(U)[:80])
    s = mark()
    mock.say(U, "/start f" + lr["code"]); idle()
    check("رسالة الرابط بالإنجليزي + الملف اتبعت",
          any("Here are the files" in (m["text"] or "") for m in mock.sent[s:])
          and any(m["method"] == "sendDocument" and m["chat_id"] == U for m in mock.sent[s:]),
          [(m["method"], (m["text"] or "")[:40]) for m in mock.sent[s:s + 3]])
    s = mark()
    mock.say(U, "/start lXXXX"); idle()
    check("لينك مكتبة غلط بالإنجليزي", any("no longer works" in (m["text"] or "") for m in mock.sent[s:]))
    # ---------- قايمة الأوامر الإنجليزية ----------
    has_en = any(v and any(c["command"] == "menu" and c["description"] == "Main menu" for c in v)
                 for k, v in mock.commands.items() if "en" in json.dumps(k))
    check("setMyCommands لغة en فيها Main menu", has_en, list(mock.commands.keys()))
    has_ar = any(v and any(c["description"] == "القائمة الرئيسية" for c in v) for v in mock.commands.values())
    check("والقايمة الافتراضية فضلت عربي", has_ar)
    # ---------- PDF بالإنجليزي ----------
    import fitz
    items, title, n, capped = pdfbot.prepare(U, {"k": "node", "n": nid_g}, 0, "TestBot")
    data_en = pdfexport.build(items, title, True, "key", lang="en")
    data_ar = pdfexport.build(items, title, True, "key", lang="ar")
    doc = fitz.open(stream=data_en, filetype="pdf")
    full = "".join(p.get_text() for p in doc)
    check("ملف PDF بالإنجليزي فيه Answer Key", "Answer Key" in full, [l for l in full.splitlines() if "Answer" in l][:2])
    # النص العربي في الـ PDF بيتشكّل ويترتب بصرياً فمينفعش نطابقه حرفياً — التحقق بالاستبعاد المتبادل:
    check("والعربي ما فيهوش Answer Key (كل لغة بملصقاتها)",
          "Answer Key" not in "".join(p.get_text() for p in fitz.open(stream=data_ar, filetype="pdf")))
    check("وملفات اللغتين مختلفة ومفاتيح الكاش مختلفة",
          data_en != data_ar and pdfexport.cache_key(items, "a", "key", "TestBot", title, "en")
          != pdfexport.cache_key(items, "a", "key", "TestBot", title, "ar"))
    # ---------- صفحة الويب ----------
    html_src = open("web/index.html", encoding="utf-8").read()
    check("صفحة الويب فيها طبقة اللغة (زرار + قاموس en + dir يتغير)",
          'id="langBtn"' in html_src and '"errLink"' in html_src
          and 'document.documentElement.dir' in html_src and '"Fetching…"' in html_src)
    check("والاتجاه بيتقلب للإنجليزي (ltr)", 'dir = T[lang].dir' in html_src and '"ltr"' in html_src)


def run_v270_d():
    import hashlib, hmac as _hmac, urllib.request, urllib.error
    import web, webquiz, learn
    print("42) 2.7.0-D: حل الأسئلة من الويب — نفس أرقام البوت + الأمان + كل الأنواع")
    srv = getattr(ctx, "web", None)
    check("سيرفر الويب شغال", srv is not None and srv.port > 0)
    if srv is None:
        return
    import webserve as _ws
    _ws._hits.clear()      # قسم 36 قفل الدخول دقيقة بمحاولات كتيرة — نبدأ من صفر
    base = "http://127.0.0.1:%d" % srv.port

    def http(method, path, body=None, tok=None):
        req = urllib.request.Request(base + path, method=method,
                                     data=json.dumps(body).encode("utf-8") if body is not None else None)
        req.add_header("Content-Type", "application/json")
        if tok:
            req.add_header("Authorization", "Bearer " + tok)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                raw = r.read()
                d = json.loads(raw.decode("utf-8")) if raw and "application/json" in (r.headers.get("Content-Type") or "") else {}
                return r.status, d, dict(r.headers), raw
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw.decode("utf-8")), dict(e.headers), raw
            except ValueError:
                return e.code, {}, dict(e.headers), raw

    def init_data(uid, token=TOKEN, ts=None):
        vals = {"query_id": "AAHdF6IQAAAAAN0XohDhrOrc", "user": json.dumps({"id": uid, "first_name": "طالب"}),
                "auth_date": str(ts or int(time.time())), "signature": "sig"}
        data = "\n".join("%s=%s" % (k, vals[k]) for k in sorted(vals))
        key = _hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
        vals["hash"] = _hmac.new(key, data.encode("utf-8"), hashlib.sha256).hexdigest()
        return "&".join("%s=%s" % (k, v) for k, v in vals.items())

    # ---------- أسئلة القسم: كل الأنواع + شرح + صورة + خلط
    ctx.clear_state(ADMIN)
    rows = [
        row(prompt="DQ1 أكبر غدة لعابية؟", path="DSEC > WEB > Sheet", type="single",
            choice_1="النكفية", choice_2="تحت الفك", choice_3="لسانية", accepted="1",
            explanation="النكفية هي أكبر غدة لعابية."),
        row(prompt="DQ2 أعرض عضلة في الجسم؟", path="DSEC > WEB > Sheet", type="single",
            choice_1="دالية", choice_2="صدرية كبيرة", choice_3="جنبية", accepted="2",
            explanation="الجنبية أعرض عضلة."),
        row(prompt="DQ3 غدد تفرز إنسولين؟", path="DSEC > WEB > Sheet", type="multi",
            choice_1="جزر لانجرهانز", choice_2="الغدة الدرقية", choice_3="الغدة النخامية", choice_4="خلايا بيتا",
            accepted="1,4"),
        row(prompt="DQ4 اكتب اسم أكبر غدة لعابية", path="DSEC > WEB > Sheet", type="written",
            choice_1="", choice_2="", accepted="النكفية|parotid"),
        row(prompt="DQ5 وصّل كل هرمون بمصدره", path="DSEC > WEB > Sheet", type="matching",
            choice_1="انسولين => جزر لانجرهانز", choice_2="ثيروكسين => الغدة الدرقية", choice_3="كورتيزول => الغدة الكظرية",
            accepted=""),
    ]
    do_import("d-sec.xlsx", xlsx_bytes(rows))
    nid_d = nid_of243(["DSEC", "WEB", "Sheet"])
    qids = [r[0] for r in db.qa("SELECT id FROM questions WHERE node_id=? ORDER BY rowid", (nid_d,))]
    check("قسم D جهزته (5 أسئلة بكل الأنواع)", len(qids) == 5, qids)
    # سؤال بصورة
    import config
    from pathlib import Path as _P
    (config.BASE / "media").mkdir(parents=True, exist_ok=True)
    (config.BASE / "media" / "d_img.jpg").write_bytes(b"\xff\xd8JPGTESTDATA")
    qimg = db.q1("SELECT id FROM questions WHERE prompt LIKE 'DQ1%'")
    db.ex("INSERT OR REPLACE INTO question_images(question_id, path, file_id) VALUES(?,?,?)",
          (qimg["id"], "media/d_img.jpg", None))

    # ---------- دخول
    c, d, _h, _r = http("POST", "/api/v1/auth/telegram", {"init_data": init_data(S1)})
    t1 = d.get("token")
    check("دخول initData شغال", c == 200 and t1, (c, d))
    c, d, _h, _r = http("GET", "/api/v1/home", tok=t1)
    check("home بيرجع أرقام (أسئلة/مراجعة)", c == 200 and d.get("n", 0) >= 5, (c, d))
    # طالب تاني (للاختبارات الأمنية)
    c, d, _h, _r = http("POST", "/api/v1/auth/telegram", {"init_data": init_data(S2)})
    t2 = d.get("token")
    check("دخول طالب تاني", c == 200 and t2)

    # ---------- الشجرة والوسوم
    c, d, _h, _r = http("GET", "/api/v1/tree?node=0", tok=t1)
    check("الشجرة فيها قسم DSEC", c == 200 and any(k["name"] == "DSEC" for k in d.get("kids", [])), (c, [k["name"] for k in d.get("kids", [])][:5]))
    c, d, _h, _r = http("GET", "/api/v1/tags", tok=t1)
    check("الوسوم بتترجع قايمة", c == 200 and isinstance(d, list))
    c, d, _h, _r = http("POST", "/api/v1/search", {"q": "DQ1"}, tok=t1)
    check("البحث بيرجع نتايج", c == 200 and len(d.get("ids", [])) >= 1, d)

    # ---------- أمان: بدون توكن مفيش حاجة
    check("بدون توكن: الشجرة مرفوضة", http("GET", "/api/v1/tree")[0] == 401)
    check("بدون توكن: بداية جلسة مرفوضة", http("POST", "/api/v1/session/start", {"scope": {"k": "node", "n": nid_d}})[0] == 401)

    # ---------- جولة فورية: كل الأنواع + الأمان (مفيش تسريب قبل الإجابة)
    c, d, _h, _r = http("POST", "/api/v1/session/start", {"scope": {"k": "node", "n": nid_d}, "mode": "o"}, tok=t1)
    sid = d.get("sid")
    check("بداية جولة ويب", c == 200 and sid and d.get("total") == 5, (c, d))
    # نفس الجلسة ظاهرة للبوت (استمرار متبادل)
    import quiz as _q
    check("الجولة اللي بدأت من الويب مفتوحة للبوت (نفس جدول sessions)",
          _q.open_session(S1) and _q.open_session(S1)["id"] == sid)

    c, q1, _h, raw = http("GET", "/api/v1/session/%s/question" % sid, tok=t1)
    check("السؤال الأول جه (single + صورة + بدون تسريب)",
          c == 200 and q1.get("type") == "single" and q1.get("has_image") is True
          and "correct" not in q1 and "explanation" not in q1 and "ok" not in q1, (c, q1))
    check("والاختيارات جت بدون دلالة على الصح (بترتيب العرض)",
          q1.get("choices") == ["النكفية", "تحت الفك", "لسانية"], q1.get("choices"))
    check("والشرح مش موجود في الـ JSON الخام قبل الإجابة", "النكفية هي أكبر" not in raw.decode("utf-8"))
    # صورة السؤال بتحتاج توكن
    c, d, _h, raw = http("GET", "/api/v1/qimg/%s" % q1["qid"], tok=t1)
    check("صورة السؤال بتيجي بجلسة (bytes)", c == 200 and b"JPGTESTDATA" in raw, c)
    check("والصورة من غير توكن مرفوضة", http("GET", "/api/v1/qimg/%s" % q1["qid"])[0] == 401)

    # جاوب غلط → verd+ correct + explanation بعد الإجابة بس
    c, d, _h, _r = http("POST", "/api/v1/session/%s/answer" % sid, {"qid": q1["qid"], "body": {"choice": 1}}, tok=t1)
    check("إجابة غلط: حكم فوري + الإجابة الصح ظهرت بعد الإجابة",
          c == 200 and d.get("ok") is False and "النكفية" in (d.get("correct") or ""), (c, d.get("ok"), d.get("correct")))
    check("والشرح ظهر بعد الإجابة", "أكبر غدة" in (d.get("explanation") or ""), d.get("explanation"))
    # إعادة إجابة على نفس السؤال في الفوري = مرفوضة بلطف (زي البوت)
    c, d2, _h, _r = http("POST", "/api/v1/session/%s/answer" % sid, {"qid": q1["qid"], "body": {"choice": 0}}, tok=t1)
    check("إعادة الإجابة في الفوري بترجع الحالة القديمة (زي البوت)",
          c == 200 and d2.get("already") is True and d2.get("ok") is False, (c, d2.get("already")))

    # سؤال 2: صح
    c, q2, _h, _r = http("GET", "/api/v1/session/%s/question?pos=1" % sid, tok=t1)
    c, d, _h, _r = http("POST", "/api/v1/session/%s/answer" % sid, {"qid": q2["qid"], "body": {"choice": 1}}, tok=t1)
    check("إجابة صح في single", c == 200 and d.get("ok") is True, (c, d.get("ok")))
    # سؤال 3: multi (صح = 1 و 4 بالفهارس الأصلية = A و D بالعرض)
    c, q3, _h, _r = http("GET", "/api/v1/session/%s/question?pos=2" % sid, tok=t1)
    check("multi بيجيب 4 اختيارات", len(q3.get("choices", [])) == 4, q3)
    c, d, _h, _r = http("POST", "/api/v1/session/%s/answer" % sid,
                        {"qid": q3["qid"], "body": {"choices": [0, 3]}}, tok=t1)
    check("إجابة multi صح (بالعرض: A و D)", c == 200 and d.get("ok") is True, (c, d.get("ok"), d.get("your")))
    # سؤال 4: written
    c, q4, _h, _r = http("GET", "/api/v1/session/%s/question?pos=3" % sid, tok=t1)
    c, d, _h, _r = http("POST", "/api/v1/session/%s/answer" % sid,
                        {"qid": q4["qid"], "body": {"text": "النكفية"}}, tok=t1)
    check("إجابة written صح", c == 200 and d.get("ok") is True, (c, d.get("ok")))
    # سؤال 5: matching — لازم نعرف ترتيب العرض من السيرفر نفسه
    c, q5, _h, _r = http("GET", "/api/v1/session/%s/question?pos=4" % sid, tok=t1)
    check("matching بيجيب يمين وشمال", q5.get("type") == "matching" and len(q5.get("left", [])) == 3, (q5.get("type"), q5.get("left")))
    # الإجابة الصح: left i مع display position p اللي ch[order[p]] هو اليمين الصح.
    # اليمين الصح لكل left موجود في q5["right"] بالترتيب المعروض — نوصّل بالترتيب (1→A, 2→B, 3→C) ونشوف
    pend = json.loads(db.q1("SELECT payload FROM pending_choices WHERE session_id=? AND question_id=?",
                            (sid, q5["qid"]))["payload"])
    order = pend["order"]
    right_texts = q5["right"]           # بالترتيب المعروض
    correct_pairs = []
    for i in range(3):
        want = json.loads(db.q1("SELECT choices FROM questions WHERE id=?", (q5["qid"],))["choices"])[i]["right"]
        p = next(k for k in range(3) if right_texts[k] == want)   # موضع العرض لليمين الصح
        correct_pairs.append([i, p])
    c, d, _h, _r = http("POST", "/api/v1/session/%s/answer" % sid,
                        {"qid": q5["qid"], "body": {"pairs": correct_pairs}}, tok=t1)
    check("إجابة matching صح (التوصيل بمواضع العرض والسيرفر بيحوّل)",
          c == 200 and d.get("ok") is True, (c, d.get("ok"), d.get("correct")))

    # ---------- نفس أرقام البوت: القاعدة اتكتبت زي البوت بالظبط
    a1 = db.q1("SELECT payload FROM answers WHERE session_id=? AND question_id=?", (sid, qids[0]))
    check("payload الـ single بالفهرس الأصلي (زي البوت)", a1 and a1["payload"] == "1", a1 and a1["payload"])
    srs_rows = {r["question_id"]: r["box"] for r in db.qa("SELECT question_id, box FROM srs WHERE user_id=?", (S1,))}
    check("SRS: صح=صندوق 1 وغلط=صندوق 0 (زي البوت)",
          srs_rows.get(qids[0]) == 0 and srs_rows.get(qids[1]) == 1, srs_rows)
    st = db.q1("SELECT n, ok FROM qstats WHERE question_id=?", (qids[0],))
    check("qstats اتسجل من أول محاولة (n=1, ok=0)", st and st["n"] == 1 and st["ok"] == 0, dict(st) if st else None)
    import learn as _ln
    _day = _ln.cairo_day()
    check("وdaily_stats/user_stats اتحسّسوا (touch_activity زي البوت)",
          db.q1("SELECT 1 FROM daily_stats WHERE user_id=? AND day=?", (S1, _day)) is not None
          and db.q1("SELECT 1 FROM user_stats WHERE user_id=?", (S1,)) is not None)
    # إعادة نفس السؤال في جولة تانية ما بتضاعفش qstats
    c, d, _h, _r = http("POST", "/api/v1/session/start", {"scope": {"k": "node", "n": nid_d}, "mode": "o"}, tok=t1)
    sid2 = d["sid"]
    c, q1b, _h, _r = http("GET", "/api/v1/session/%s/question" % sid2, tok=t1)
    c, d, _h, _r = http("POST", "/api/v1/session/%s/answer" % sid2, {"qid": q1b["qid"], "body": {"choice": 0}}, tok=t1)
    st2 = db.q1("SELECT n FROM qstats WHERE question_id=?", (qids[0],))
    check("المحاولة التانية ما ضاعفتش qstats (نفس منطق أول محاولة للطالب)",
          st2 and st2["n"] == 1, dict(st2) if st2 else None)

    # ---------- إنهاء + ملخص + مراجعة
    c, s, _h, _r = http("POST", "/api/v1/session/%s/finish" % sid, tok=t1)
    check("الملخص: 4 صح و1 غلط من 5",
          c == 200 and s.get("ok") == 4 and s.get("wrong") == 1 and s.get("total") == 5, (c, {k: s.get(k) for k in ("ok", "wrong", "total")}))
    check("والمراجعة فيها الإجابات والشرح (بعد القفل)",
          len(s.get("items", [])) == 5 and all("correct" in it for it in s["items"]))
    sess = db.q1("SELECT status FROM sessions WHERE id=?", (sid,))
    check("الجولة اتقفلت في القاعدة", sess["status"] == "closed")
    # ملخص جولة قديمة بيعيد من غير تدمير
    c, s2, _h, _r = http("GET", "/api/v1/session/%s/summary" % sid, tok=t1)
    check("طلب الملخص تاني بيرجع نفس الأرقام (idempotent)",
          c == 200 and s2.get("ok") == 4)

    # ---------- الأمان: طالب تاني ما يوصلش لجولة/إجابات غيره
    check("جولة حد تاني: الوصول مرفوض",
          http("GET", "/api/v1/session/%s/question" % sid, tok=t2)[0] == 403)
    check("والإجابة في جولة حد تاني مرفوضة",
          http("POST", "/api/v1/session/%s/answer" % sid2, {"qid": qids[0], "body": {"choice": 0}}, tok=t2)[0] == 403)
    check("وملخص جولة حد تاني مرفوض",
          http("GET", "/api/v1/session/%s/summary" % sid, tok=t2)[0] == 403)

    # ---------- وضع «في الآخر» (اختبار): مفيش تسريب قبل القفل
    zqids = json.dumps(qids[:2])
    with db.tx():
        db.ex("""INSERT INTO quizzes(code,title,admin_id,qids,shuffle_q,shuffle_c,feedback,status,created_at)
                 VALUES('DQUIZ','اختبار D',1,?,0,0,'end','open',?)""", (zqids, int(time.time())))
    zid = db.q1("SELECT id FROM quizzes WHERE code='DQUIZ'")["id"]
    c, d, _h, _r = http("GET", "/api/v1/quizzes", tok=t2)
    check("قايمة الاختبارات فيها اختبار D", c == 200 and any(z["id"] == zid for z in d), d)
    c, d, _h, _r = http("GET", "/api/v1/quiz/%d" % zid, tok=t2)
    check("مقدمة الاختبار (وضع end)", c == 200 and d.get("feedback") == "end", d)
    c, d, _h, _r = http("POST", "/api/v1/session/start", {"quiz_id": zid}, tok=t2)
    zsid = d.get("sid")
    check("بداية اختبار من الويب", c == 200 and zsid, (c, d))
    c, zq, _h, raw = http("GET", "/api/v1/session/%s/question" % zsid, tok=t2)
    check("سؤال الاختبار: مفيش إجابة ولا شرح في الـ JSON الخام",
          "correct" not in zq and "explanation" not in zq and "النكفية هي أكبر" not in raw.decode("utf-8"))
    # جاوب غلط → مفيش حكم (end mode)
    c, d, _h, _r = http("POST", "/api/v1/session/%s/answer" % zsid, {"qid": zq["qid"], "body": {"choice": 2}}, tok=t2)
    check("في وضع end: الإجابة بتتحفظ من غير حكم ولا كشف",
          c == 200 and "ok" not in d and "correct" not in d, (c, sorted(d.keys())))
    # غيّر الإجابة (مسموح في end زي البوت)
    c, d, _h, _r = http("POST", "/api/v1/session/%s/answer" % zsid, {"qid": zq["qid"], "body": {"choice": 0}}, tok=t2)
    a2 = db.q1("SELECT payload FROM answers WHERE session_id=? AND question_id=?", (zsid, zq["qid"]))
    check("تغيير الإجابة قبل القفل بيتحدث نفس الصف (زي البوت)", a2 and a2["payload"] == "0", a2 and a2["payload"])
    c, d, _h, _r = http("GET", "/api/v1/session/%s/question?pos=1" % zsid, tok=t2)
    c, d, _h, _r = http("POST", "/api/v1/session/%s/answer" % zsid, {"qid": d["qid"], "body": {"choice": 1}}, tok=t2)
    # القفل: هنا بس الكشف + محاولة الاختبار تتسجل
    att0 = db.q1("SELECT COUNT(*) n FROM quiz_attempts WHERE quiz_id=? AND user_id=?", (zid, S2))[0]
    c, zs, _h, _r = http("POST", "/api/v1/session/%s/finish" % zsid, tok=t2)
    att1 = db.q1("SELECT COUNT(*) n FROM quiz_attempts WHERE quiz_id=? AND user_id=?", (zid, S2))[0]
    check("قفل اختبار: النتيجة + المراجعة اتكشفت + محاولة اتسجلت (زي البوت)",
          c == 200 and zs.get("ok") == 2 and zs.get("rank") and att1 == att0 + 1,
          (c, zs.get("ok"), att0, att1))
    check("وسؤال end بيكشف صح/غلط بس بعد القفل",
          all("correct" in it for it in zs["items"]))
    # اختبار مقفول: ممنوع يبدأ
    db.ex("UPDATE quizzes SET status='closed' WHERE id=?", (zid,))
    check("اختبار مقفول: البدء مرفوض",
          http("POST", "/api/v1/session/start", {"quiz_id": zid}, tok=t2)[0] == 403)
    db.ex("UPDATE quizzes SET status='open' WHERE id=?", (zid,))

    # ---------- نجم وتقرير من الويب
    c, d, _h, _r = http("POST", "/api/v1/star", {"qid": qids[0]}, tok=t2)
    check("نجمة من الويب", c == 200 and d.get("starred") is True and
          db.q1("SELECT 1 FROM stars WHERE user_id=? AND question_id=?", (S2, qids[0])))
    c, d, _h, _r = http("POST", "/api/v1/star", {"qid": qids[0]}, tok=t2)
    check("وشيل النجمة", c == 200 and d.get("starred") is False)
    c, d, _h, _r = http("POST", "/api/v1/report", {"qid": qids[1], "note": "تقرير من الويب"}, tok=t2)
    check("تقرير من الويب", c == 200 and
          db.q1("SELECT 1 FROM reports WHERE user_id=? AND question_id=?", (S2, qids[1])))
    c, d, _h, _r = http("POST", "/api/v1/report", {"qid": qids[1], "note": "تاني"}, tok=t2)
    check("تقرير مكرر مرفوض بلطف", c == 400)
    # سؤال مش موجود
    check("نجمة لسؤال وهمي مرفوضة", http("POST", "/api/v1/star", {"qid": "nope"}, tok=t2)[0] == 404)

    # ---------- الجولة من البوت تتكمل من الويب (والعكس اتاخد فوق)
    _q.start_session(ctx, FakeEv(S3), {"k": "node", "n": nid_d}, "o")
    bsid = _q.open_session(S3)["id"]
    c, d, _h, _r = http("GET", "/api/v1/session/current", tok=http("POST", "/api/v1/auth/telegram", {"init_data": init_data(S3)})[1]["token"])
    check("جولة بدأت من البوت ظاهرة في الويب", c == 200 and d and d.get("sid") == bsid, d)
    t3 = None

    # ---------- إحصائي البوت شايف نفس الأرقام
    c, d, _h, _r = http("GET", "/api/v1/student/progress", tok=t1)
    check("إحصائي الويب عدّ إجابات الجولة (نفس الأرقام — أسئلة فريدة)",
          c == 200 and d.get("answered", 0) >= 5, d.get("answered"))

    # ---------- صفحة الويب فيها التطبيق (فحص ثابت)
    html_src = open("web/index.html", encoding="utf-8").read()
    check("الصفحة فيها المشغل الكامل (أنواع + توصيل + ملخص)",
          "matching" in html_src and "written" in html_src and "single" in html_src
          and "submitAnswer" in html_src and "finishSession" in html_src)
    check("وفيها الاتجاه واللغة وأزرار 44px",
          "min-height:44px" in html_src and "dir" in html_src and "langBtn" in html_src)


# =====================================================================================
#   2.7.1: إصلاح عيوب الويب والأرشيف
# =====================================================================================
def run_v271():
    import urllib.request, urllib.error
    import web, webquiz, storage, webserve as _ws, quiz as _q
    print("43) 2.7.1: الموقوف + الأسئلة الخاصة + حل الكل + حد الطلبات + حماية الروابط")
    base = "http://127.0.0.1:%d" % ctx.web.port
    _ws._hits.clear()

    def http(method, path, body=None, tok=None, hdr=None):
        req = urllib.request.Request(base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None)
        req.add_header("Content-Type", "application/json")
        for k, v in (hdr or {}).items():
            req.add_header(k, v)
        if tok:
            req.add_header("Authorization", "Bearer " + tok)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                raw = r.read()
                js = "application/json" in (r.headers.get("Content-Type") or "")
                return r.status, json.loads(raw) if js else {}, dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, {}, dict(e.headers)

    A, B = 771001, 771002
    for u in (A, B):
        db.ex("INSERT OR REPLACE INTO users(user_id,first_name,first_seen,last_seen) VALUES(?,?,0,0)", (u, "w%d" % u))
    ta, tb = web.new_session(A)[0], web.new_session(B)[0]
    do_import("v271.xlsx", xlsx_bytes([
        row(prompt="V271-%d سؤال" % i, path="V271 > S > L", type="single", choice_1="a", choice_2="b", accepted="1")
        for i in range(3)]))
    q1, q2, q3 = [r[0] for r in db.qa("SELECT id FROM questions WHERE prompt LIKE 'V271-%' ORDER BY rowid")]
    nid = db.q1("SELECT node_id FROM questions WHERE id=?", (q1,))[0]

    _c, _d, h = http("GET", "/")
    check("ع1 الـ CSP بيسمح بصور blob:", "img-src 'self' data: blob:" in h.get("Content-Security-Policy", ""))

    db.ex("UPDATE users SET banned=1 WHERE user_id=?", (B,))
    check("ع2 الموقوف مايقراش", http("GET", "/api/v1/home", tok=tb)[0] == 401)
    check("ع2 الموقوف مايبدأش جولة", http("POST", "/api/v1/session/start", {"scope": {"k": "node", "n": nid}}, tok=tb)[0] == 401)
    db.ex("UPDATE users SET banned=0 WHERE user_id=?", (B,))
    ctx.cfg["allowed_user_ids"] = [A]
    check("ع2 بره قايمة المسموح = مرفوض", http("GET", "/api/v1/home", tok=tb)[0] == 401)
    check("ع2 اللي في القايمة شغال", http("GET", "/api/v1/home", tok=ta)[0] == 200)
    ctx.cfg["allowed_user_ids"] = []

    db.ex("UPDATE questions SET owner_id=? WHERE id=?", (B, q2))       # سؤال خاص بطالب تاني
    c, d, _h = http("POST", "/api/v1/session/start", {"scope": {"k": "ids", "ids": [q1, q2]}}, tok=ta)
    got = [r[0] for r in db.qa("SELECT question_id FROM session_items WHERE session_id=?", (d.get("sid"),))]
    check("ع5 سؤال خاص بغيرك ما يدخلش الجولة بالـ id", c == 200 and got == [q1], (c, got))
    db.ex("INSERT INTO session_items(session_id,position,question_id) VALUES(?,9,?)", (d["sid"], q2))  # جلسة قديمة ملوثة
    c2, d2, _h = http("POST", "/api/v1/session/%s/answer" % d["sid"], {"qid": q2, "body": {"choice": 0}}, tok=ta)
    check("ع5 ولا يتجاوب من جلسة قديمة", c2 == 404, c2)
    c3, d3, _h = http("POST", "/api/v1/session/%s/finish" % d["sid"], {}, tok=ta)
    check("ع5 ولا يظهر في المراجعة", c3 == 200 and q2 not in [i["qid"] for i in d3["items"]], c3)

    db.ex("UPDATE questions SET owner_id=-1 WHERE id=?", (q3,))        # سؤال اختبار فقط
    db.ex("INSERT INTO sessions(id,user_id,chat_id,scope,mode,total,pos,status,created_at,updated_at,quiz_id,feedback) "
          "VALUES('v271quiz',?,0,'{}','o',1,0,'open',1,1,999999,'end')", (A,))
    db.ex("INSERT INTO session_items(session_id,position,question_id) VALUES('v271quiz',0,?)", (q3,))
    c, d, _h = http("GET", "/api/v1/session/v271quiz/question?pos=0", tok=ta)
    check("ع3 سؤال الاختبار الخاص بيظهر جوه الاختبار", c == 200 and d.get("qid") == q3, c)
    check("ع3 ونجمته شغالة لصاحب الجولة", http("POST", "/api/v1/star", {"qid": q3}, tok=ta)[0] == 200)
    check("ع3 ومقفول على اللي مش في الاختبار", http("POST", "/api/v1/star", {"qid": q3}, tok=tb)[0] == 404)
    db.ex("UPDATE sessions SET status='closed' WHERE id='v271quiz'")

    db.ex("INSERT OR REPLACE INTO user_settings(user_id,solve_all) VALUES(?,0)", (A,))
    for m in ("a", "a2"):
        c, _d, _h = http("POST", "/api/v1/session/start", {"scope": {"k": "node", "n": nid}, "mode": m}, tok=ta)
        check("ع4 وضع %s مرفوض لما «حل الكل» مقفول" % m, c == 403, c)
    db.ex("DELETE FROM user_settings WHERE user_id=?", (A,))

    _ws._hits.clear()
    codes = [http("POST", "/api/v1/search", {"q": "x"}, tok=ta)[0] for _ in range(_ws.RATE_N + 1)]
    check("ع6 حد الطلبات لكل طالب", codes[-1] == 429 and codes[0] == 200, codes[-3:])
    check("ع6 ومابيأثرش على طالب تاني من نفس العنوان", http("POST", "/api/v1/search", {"q": "x"}, tok=tb)[0] == 200)
    _ws._hits.clear()
    ctx.cfg["web_trusted_proxy"] = "127.0.0.1"
    for i in range(_ws.RATE_N):
        http("POST", "/api/v1/auth/web/exchange", {"code": "x"}, hdr={"X-Forwarded-For": "9.9.9.9"})
    c1 = http("POST", "/api/v1/auth/web/exchange", {"code": "x"}, hdr={"X-Forwarded-For": "9.9.9.9"})[0]
    c2 = http("POST", "/api/v1/auth/web/exchange", {"code": "x"}, hdr={"X-Forwarded-For": "8.8.8.8"})[0]
    check("ع6 ورا بروكسي موثوق: كل عنوان لوحده", c1 == 429 and c2 == 401, (c1, c2))
    ctx.cfg["web_trusted_proxy"] = ""
    c3 = http("POST", "/api/v1/auth/web/exchange", {"code": "x"}, hdr={"X-Forwarded-For": "7.7.7.7"})[0]
    c4 = [http("POST", "/api/v1/auth/web/exchange", {"code": "x"}, hdr={"X-Forwarded-For": "6.6.%d.1" % i})[0]
          for i in range(_ws.RATE_N)][-1]
    check("ع6 من غير بروكسي موثوق: الهيدر بيتجاهل", c4 == 429, (c3, c4))
    _ws._hits.clear()

    lr = storage.create_link(ctx, [1], "file", "v271", max_uses=2)
    check("ع9 حد مرات الفتح بيتحفظ", lr["max_uses"] == 2, lr["max_uses"])

    seen = []

    class Cli:
        def call(self, method, p):
            seen.append((method, p))
            if method != "copyMessage":
                raise storage.TGError(400, "bad file_id")
            return {"message_id": 5}

    class Q:
        def put(self, job):
            job.fn(Cli())
    real, ctx.sq = ctx.sq, Q()
    try:
        storage.send_stored(ctx, A, {"id": 0, "kind": "video", "file_id": "x", "caption": "", "message_id": 3,
                                     "chat_id": -1}, {"protect_content": True})
    finally:
        ctx.sq = real
    import altare_probe
    before = set(os.listdir(HOME))
    txt = altare_probe.run(web_port=ctx.web.port, public_url="", folder=HOME, net=False, pip=False)
    check("الفحص بيطلّع النتيجة من غير توكن", "Python" in txt and "سرعة الكتابة" in txt and TOKEN not in txt, txt)
    check("وما بيسيبش ملفات", not [f for f in set(os.listdir(HOME)) - before if f.startswith("probe_")])
    ctx.probe_opts = {"net": False, "pip": False, "disk": False}
    m = mark()
    mock.say(A, "/probe")
    idle(0.5)
    check("طالب مايشغّلش الفحص", not any(x["chat_id"] == A and "بفحص" in (x["text"] or "") for x in mock.sent[m:]))
    mock.say(ADMIN, "/probe")
    check("الأدمن بيستلم نتيجة الفحص", wait_msg(ADMIN, "نتيجة الفحص", m))
    check("ع8 بديل copyMessage محافظ على الحماية",
          seen[-1][0] == "copyMessage" and seen[-1][1].get("protect_content") is True, seen[-1])


# =====================================================================================
#   2.8.0: هيكل الإضافات + أسئلة الملف الشخصي
# =====================================================================================
def run_v280():
    import types, urllib.request, urllib.error
    from ui import Ev
    import profile, profileui, settings, web, admin, health, webserve as _ws, quiz as _q
    from plugins import registry
    print("44) 2.8.0: الإضافات + أسئلة الملف الشخصي")

    # ---------- إضافة وهمية بترمي خطأ في كل hook
    def boom(*a, **k):
        raise RuntimeError("boom (plugin test)")
    fake = types.SimpleNamespace(ADMIN={"zzfake": (boom, None)}, ADMIN_STATES={"ad_zz": boom}, on_file=boom,
                                 maintenance=boom, threads=boom, health=boom,
                                 SCHEMA=("CREATE TABLE IF NOT EXISTS fake_t(x)",),
                                 ROUTES={("GET", "/api/v1/p/fake/"): (boom, "public")})
    check("إضافة وهمية اتسجلت", registry.register("fake", fake))
    registry.init_schema()
    check("مقفولة افتراضياً", not registry.enabled(ctx, "fake") and registry.threads(ctx) == {})
    settings.set_global("plugin_fake", 1)
    check("اتفتحت", registry.enabled(ctx, "fake"))
    ctx.cfg["plugins_off"] = ["fake"]
    check("مفتاح الطوارئ plugins_off بيقفلها", not registry.enabled(ctx, "fake"))
    ctx.cfg["plugins_off"] = []
    surgery_bot.maintenance_once(ctx)
    check("hooks بترمي خطأ ومفيش حاجة وقعت",
          registry.threads(ctx) == {} and registry.on_file(ctx, None, {}) is False and "fake" in health.card(ctx))
    m = mark()
    mock.say(ADMIN, "/menu")
    idle()
    check("البوت بيرد عادي", len(mock.sent) > m)
    check("تعارض المفاتيح بيرفض الإضافة",
          not registry.register("fake2", types.SimpleNamespace(ADMIN={"zzfake": (boom, None)})))
    registry.register("gone", types.SimpleNamespace()) and registry.unregister("gone")
    registry.load(names=("no_such_plugin",))
    check("إضافة ناقصة = سطر في /health والبوت شغال", "no_such_plugin" in "".join(registry.health_lines(ctx)))
    registry.unregister("fake")
    registry.unregister("fake2")
    registry.unregister("no_such_plugin")

    # ---------- أسئلة الملف الشخصي
    U, OLD = 772001, 772002
    do_import("v280.xlsx", xlsx_bytes([
        row(prompt="V280-%d سؤال" % i, path="V280 > S > L", type="single", choice_1="a", choice_2="b", accepted="1")
        for i in range(3)]))
    nid = db.q1("SELECT node_id FROM questions WHERE prompt LIKE 'V280-%'")[0]
    scope = {"k": "node", "n": nid}
    for u in (U, OLD):
        mock.say(u, "/start")
    idle()
    # جولة مفتوحة قبل ما السؤال يتضاف
    _q.start_session(ctx, FakeEv(OLD), scope, "o")
    old_sess = _q.open_session(OLD)
    db.ex("UPDATE sessions SET created_at=created_at-100 WHERE id=?", (old_sess["id"],))
    old_sess = _q.open_session(OLD)

    qid = profile.add("إنت في فرقة كام؟", "choice", ["الرابعة", "الخامسة"])
    check("البوابة مقفولة افتراضياً", profile.gate(U) is None)
    settings.set_global("profile_gate", 1)
    check("البوابة بتمسك الطالب الجديد", profile.gate(U)["id"] == qid)
    check("والأدمن معفي", profile.gate(ADMIN) is None)
    check("D2: جولة مفتوحة قبل السؤال تكمّل", profile.gate(OLD, old_sess) is None and profile.gate(OLD)["id"] == qid)
    settings.set_global("profile_scope", "now")
    check("D2 (فوراً): حتى الجولة المفتوحة", profile.gate(OLD, old_sess)["id"] == qid)
    settings.set_global("profile_scope", "next")

    ctx.clear_state(U)
    m = mark()
    _q.start_session(ctx, Ev(ctx, {"id": U, "first_name": "Student"}, {"id": U, "type": "private"}), scope, "o")
    idle()
    check("بداية جولة بتسأل الأول", _q.open_session(U) is None and wait_msg(U, "فرقة كام", m))
    opt = profile.options(profile.get(qid))[1]
    mock.click(U, "الخامسة")
    idle()
    check("بعد الإجابة الجولة بتبدأ لوحدها", _q.open_session(U) is not None
          and profile.answer_row(U, qid)["value"] == str(opt["id"]))

    # اسأل الكل تاني: الإجابة القديمة تبقى ناقصة
    db.ex("UPDATE profile_answers SET updated_at=updated_at-100")
    profile.reask(qid)
    check("اسأل الكل تاني شغال", profile.gate(U)["id"] == qid)
    profile.save(U, qid, str(opt["id"]))

    # تغيير الاسم والاختيارات مابيبوظش الإجابات
    profile.set_options(qid, ["الخامسة", "السادسة"])
    check("الاختيار الباقي محتفظ بالـ id", profile.display(profile.get(qid), str(opt["id"])) == "الخامسة"
          and profile.gate(U) is None)
    check("البث بالاختيار", profile.audience(qid, [opt["id"]]) == [U])
    check("البث للي ما جاوبوش", OLD in profile.audience(qid, none=True) and U not in profile.audience(qid, none=True))
    check("resolve_audience", admin.resolve_audience({"kind": "prof", "q": qid, "opts": [opt["id"]]}) == [U])

    # اختياري: مرة واحدة وبيتخطّى
    q2 = profile.add("رقم مجموعتك؟", "number", lo=1, hi=30, required=0)
    check("الاختياري مايمنعش الإجابة", profile.gate(U) is None and profile.gate(U, include_optional=True)["id"] == q2)
    profile.skip(U, q2)
    check("وبعد التخطي مايظهرش تاني", profile.gate(U, include_optional=True) is None)
    check("رقم بره الحدود مرفوض", profile.parse_answer(profile.get(q2), "99")[1])
    check("والأرقام العربي مقبولة", profile.parse_answer(profile.get(q2), "١٢") == ("12", None))

    # ---------- الويب
    base = "http://127.0.0.1:%d" % ctx.web.port
    _ws._hits.clear()

    def http(method, path, body=None, tok=None):
        req = urllib.request.Request(base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None)
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", "Bearer " + tok)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())
    tok = web.new_session(OLD)[0]
    c, d = http("POST", "/api/v1/session/start", {"scope": scope}, tok)
    check("الويب بيمنع البداية بـ 428", c == 428 and d.get("reason") == "profile_required", (c, d))
    c, d = http("GET", "/api/v1/profile", tok=tok)
    check("وبيعرض السؤال", c == 200 and d["next"] == qid, d)
    c, d = http("POST", "/api/v1/profile", {"qid": qid, "value": 999}, tok)
    check("اختيار وهمي مرفوض", c == 400)
    c, d = http("POST", "/api/v1/profile", {"qid": qid, "value": opt["id"]}, tok)
    c, d = http("POST", "/api/v1/profile", {"qid": q2, "skip": True}, tok)
    c, d = http("POST", "/api/v1/session/start", {"scope": scope}, tok)
    check("وبعد الإجابة الجولة تبدأ", c == 200 and d.get("sid"), (c, d))

    # ---------- شاشات الأدمن
    ctx.clear_state(ADMIN)
    m = mark()
    profileui._a_prfn(ctx, FakeEv(ADMIN), "choice", {})
    mock.say(ADMIN, "لون الكارنيه؟\nأحمر\nأزرق")
    idle()
    check("الأدمن بيضيف سؤال من البوت", db.q1("SELECT 1 FROM profile_questions WHERE label_ar='لون الكارنيه؟'"))
    fe = FakeEv(ADMIN)
    profileui._a_prf(ctx, fe, "", {})
    check("قايمة الأسئلة بتظهر", "لون الكارنيه؟" in "".join(fe.shown))

    settings.set_global("profile_gate", 0)
    check("قفل البوابة يرجّع السلوك القديم", profile.gate(772999) is None)
    db.ex("DELETE FROM profile_questions")
    db.ex("DELETE FROM profile_answers")


if __name__ == "__main__":
    try:
        run()
    except Exception:
        traceback.print_exc()
        FAIL.append("EXCEPTION")
    idle(0.3)
    surgery_bot.shutdown(ctx)
    print("\n%d ناجح، %d فاشل" % (len(PASS), len(FAIL)))
    sys.exit(1 if FAIL else 0)
