# -*- coding: utf-8 -*-
"""2.4.3: سجل الإعدادات الحية. كل حد/إعداد قابل للتعديل من واجهة الأدمن بدل الكود.
بعض الإعدادات ليها استثناء لكل طالب (جدول setting_overrides). الأولوية: استثناء الطالب ← القيمة العامة ← الافتراضي."""
import db

# key: label, kind (int|choice), default, lo, hi, unit, user (قابل للاستثناء لكل طالب), presets/choices, help
REG = {
    "private_limit": dict(label="حد أسئلة البنك الخاص للطالب", kind="int", default=400, lo=10, hi=5000, unit="سؤال", user=True,
                          presets=(200, 400, 600, 1000, 2000),
                          help="أقصى عدد أسئلة الطالب يقدر يرفعها في بنكه الخاص. لو نزّلته تحت اللي الطالب رافعه بالفعل، أسئلته بتفضل زي ما هي بس مش هيقدر يرفع أكتر."),
    "student_file_mb": dict(label="أقصى حجم لملف الطالب", kind="int", default=5, lo=1, hi=20, unit="ميجا", user=True,
                            presets=(2, 5, 10, 15, 20), help="حجم ملف الأسئلة اللي الطالب يرفعه لبنكه الخاص. تليجرام بيسمح للبوت يحمّل لحد 20 ميجا."),
    "answer_ttl_days": dict(label="مدة الاحتفاظ بإجابات الطلاب", kind="int", default=7, lo=1, hi=365, unit="يوم", user=False,
                            presets=(1, 3, 7, 14, 30, 60, 90), help="الإجابات القديمة بتتمسح. الإحصائيات الدايمة (الصعوبة والمراجعة) بتفضل."),
    "backup_every_hours": dict(label="النسخ الاحتياطي التلقائي كل", kind="int", default=24, lo=0, hi=720, unit="ساعة", user=False,
                               presets=(0, 6, 12, 24, 48, 168), help="0 = متوقف. النسخة اليومية قاعدة بس، وأسبوعياً نسخة كاملة."),
    "backup_part_mb": dict(label="حجم جزء النسخة المبعوتة", kind="int", default=10, lo=1, hi=19, unit="ميجا", user=False,
                           presets=(5, 10, 15, 19), help="النسخة الأكبر من كده بتتقسّم لأجزاء بالحجم ده قبل ما تتبعت لتليجرام (الاستعادة من تليجرام حدها 20 ميجا)."),
    "keep_full_backups": dict(label="عدد النسخ الكاملة المحفوظة على السيرفر", kind="int", default=3, lo=1, hi=30, unit="نسخة", user=False,
                              presets=(1, 3, 5, 10), help=""),
    "keep_db_backups": dict(label="عدد نسخ القاعدة المحفوظة على السيرفر", kind="int", default=7, lo=1, hi=60, unit="نسخة", user=False,
                            presets=(3, 7, 14, 30), help=""),
    "page_chars": dict(label="طول صفحة السؤال الطويل", kind="int", default=3000, lo=800, hi=3800, unit="حرف", user=False,
                       presets=(1500, 2000, 3000, 3600),
                       help="السؤال الأطول من كده بيتقسّم لصفحات وزرار «الجزء التالي»، وأزرار الإجابة بتظهر تحت آخر جزء."),
    "max_session_q": dict(label="أقصى عدد أسئلة في الجولة", kind="int", default=200, lo=10, hi=500, unit="سؤال", user=False,
                          presets=(50, 100, 200, 300, 500), help="أقصى «عدد معين» الطالب يقدر يختاره."),
    "tz_mode": dict(label="التوقيت", kind="choice", default="auto", user=False,
                    choices=(("auto", "تلقائي (القاهرة صيفي/شتوي)"), ("winter", "شتوي ثابت +2"), ("summer", "صيفي ثابت +3"), ("custom", "يدوي")),
                    help="بيأثر على السلسلة اليومية والتذكيرات والتقرير الأسبوعي وأوقات الشاشات."),
    "tz_custom_min": dict(label="الفرق اليدوي عن UTC", kind="int", default=120, lo=-720, hi=840, unit="دقيقة", user=False,
                          presets=(120, 180), help="بيستخدم بس لو التوقيت «يدوي». 120 = +2 ساعة."),
    "pdf_enabled": dict(label="ملفات PDF للطلاب", kind="int", default=1, lo=0, hi=1, unit="", user=False,
                         presets=(0, 1), help="1 = زرار PDF شغال للطلاب. 0 = مقفول (الملفات المحفوظة بتفضل)."),
    "pdf_max_q": dict(label="أقصى عدد أسئلة في ملف PDF", kind="int", default=100, lo=10, hi=500, unit="سؤال", user=False,
                       presets=(25, 50, 100, 200, 500),
                       help="لو النطاق فيه أسئلة أكتر، الملف ياخد أول العدد ده (أو عينة عشوائية منه)."),
    "pdf_queue_max": dict(label="أقصى عدد ملفات PDF في طابور التجهيز", kind="int", default=20, lo=1, hi=100, unit="ملف", user=False,
                           presets=(5, 10, 20, 50), help="لو الطابور امتلأ، الطالب ياخد رسالة «جرّب بعد دقيقة». الطلبات المتطابقة بتتحسب ملف واحد."),
    "pdf_cooldown": dict(label="الفاصل بين طلبات PDF لنفس الطالب", kind="int", default=60, lo=0, hi=600, unit="ثانية", user=False,
                         presets=(0, 15, 30, 60, 120, 300),
                         help="بيطبق على الملفات الجديدة بس. الملف المحفوظ قبل كده بيتبعت على طول من غير انتظار."),
    "pdf_cache_files": dict(label="عدد ملفات PDF المحفوظة على السيرفر", kind="int", default=300, lo=10, hi=5000, unit="ملف", user=False,
                            presets=(50, 100, 300, 1000), help="الأقدم استخدام بيتشال من السيرفر، ولسه يتبعت من نسخة تليجرام."),
    "pdf_cache_days": dict(label="مدة الاحتفاظ بملف PDF قبل تجديده", kind="int", default=30, lo=1, hi=365, unit="يوم", user=False,
                           presets=(7, 14, 30, 90), help="بعد المدة دي الملف بيتعمل تاني لما يتطلب (ضمان إن التمبلت والصور مظبوطة)."),
    "pdf_style": dict(label="شكل الإجابة في ملف PDF", kind="choice", default="hl", user=True,
                      choices=(("hl", "تعليم الإجابة الصح بالأصفر"), ("key", "مفتاح الإجابات في آخر الملف")),
                      help="كل طالب يقدر يغيّرها من «تفضيلاتي»."),
    "written_arabic_norm": dict(label="تساهل إجابات «اكتب الإجابة» بالعربي", kind="int", default=1, lo=0, hi=1, unit="", user=False,
                                presets=(0, 1), help="1 = ا/أ/إ/آ واحد، ة/ه واحد، ي/ى واحد، والتشكيل يتجاهل. 0 = مقارنة حرفية."),
    "default_lang": dict(label="اللغة الافتراضية للبوت", kind="choice", default="ar", user=False,
                         choices=(("ar", "العامية المصرية"), ("en", "English")),
                         help="لغة شاشات الطالب للي ما اختروش لغة في «تفضيلاتي». الطالب اللي اختار لغة يفضل على اختياره."),
    "profile_gate": dict(label="أسئلة الملف الشخصي قبل الحل", kind="int", default=0, lo=0, hi=1, unit="", user=False,
                         presets=(0, 1), help="1 = الطالب لازم يرد على الأسئلة الإجبارية قبل ما يحل."),
    "profile_scope": dict(label="الطلاب القدامى يتسألوا", kind="choice", default="next", user=False,
                          choices=(("next", "عند أول جولة جديدة"), ("now", "فوراً حتى في نص الجولة"), ("new", "ولا مرة (الجدد بس)")),
                          help="بيطبق على أي سؤال جديد أو «اسأل الكل تاني»."),
}
ORDER = ["profile_gate", "profile_scope", "private_limit", "student_file_mb", "answer_ttl_days", "backup_every_hours", "backup_part_mb", "keep_full_backups",
         "keep_db_backups", "page_chars", "max_session_q", "tz_mode", "tz_custom_min", "written_arabic_norm", "default_lang",
         "pdf_enabled", "pdf_max_q", "pdf_queue_max", "pdf_cooldown", "pdf_cache_files", "pdf_cache_days", "pdf_style"]


def parse(key, raw):
    """يحوّل النص لقيمة صالحة. يرجع (value, error)."""
    d = REG[key]
    raw = str(raw).strip()
    if d["kind"] == "choice":
        ok = [c[0] for c in d["choices"]]
        return (raw, None) if raw in ok else (None, "القيمة لازم تكون واحدة من: " + ", ".join(ok))
    if key == "tz_custom_min" and raw.replace("+", "").replace(".", "", 1).replace("-", "", 1).replace(",", "").isdigit() and abs(float(raw.replace(",", "."))) <= 14:
        raw = str(int(round(float(raw.replace(",", ".")) * 60)))        # كتب ساعات (مثلاً 3 أو 3.5) نحوّلها لدقايق
    try:
        v = int(float(raw.replace(",", ".")))
    except ValueError:
        return None, "اكتب رقم بس"
    if not d["lo"] <= v <= d["hi"]:
        return None, "القيمة لازم تكون من %d لـ %d" % (d["lo"], d["hi"])
    return v, None


def default(key):
    return REG[key]["default"]


def get(key, uid=None):
    """القيمة الفعلية: استثناء الطالب ← العامة ← الافتراضي. بترجع int أو str (للـ choice)."""
    d = REG[key]
    raw = None
    if uid is not None and d.get("user"):
        r = db.q1("SELECT value FROM setting_overrides WHERE user_id=? AND key=?", (uid, key))
        if r:
            raw = r["value"]
    if raw is None:
        raw = db.get_setting(key, None)
    if raw is None:
        return d["default"]
    v, err = parse(key, raw)
    return d["default"] if err else v


def set_global(key, value):
    db.set_setting(key, value)
    if key.startswith("tz_"):
        import tzutil
        tzutil.reset_cache()


def set_user(uid, key, value):
    db.ex("INSERT OR REPLACE INTO setting_overrides(user_id,key,value) VALUES(?,?,?)", (uid, key, str(value)))


def clear_user(uid, key):
    return db.ex("DELETE FROM setting_overrides WHERE user_id=? AND key=?", (uid, key)).rowcount


def overrides(key):
    return db.qa("""SELECT o.user_id, o.value, u.first_name FROM setting_overrides o
                    LEFT JOIN users u ON u.user_id=o.user_id WHERE o.key=? ORDER BY o.user_id""", (key,))


def label_value(key, v):
    d = REG[key]
    if d["kind"] == "choice":
        return dict(d["choices"]).get(v, str(v))
    if key == "backup_every_hours" and v == 0:
        return "متوقف"
    if key == "written_arabic_norm":
        return "شغال" if v else "مقفول"
    if key == "pdf_enabled":
        return "شغال" if v else "مقفول"
    return ("%s %s" % (v, d["unit"])).strip()
