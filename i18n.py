# -*- coding: utf-8 -*-
"""2.7.0: طبقة الترجمة — كتالوج نصّين (ar مصرية / en) + fallback للعربي.

القواعد:
  - كل نص ثابت جديد للطالب لازم يعدّي t("key", lang, **vars).
  - المتغيرات بأسماء %(name)s — وفاحص check() بيطمّن إن ar/en متطابقين في المتغيرات.
  - المحتوى نفسه (أسئلة/اختيارات/شرح) ما يتترجمش — الترجمة للواجهة بس.
  - لغة الطالب: user_settings.lang (اختياره) ← default_lang العامة (من الإعدادات) ← عربي.
  - لوحة الأدمن لسه بالعربي في الجولة دي (موثّق في التقرير)."""
import re

import db
import settings

CATALOG = {
    # ---------- القايمة الرئيسية ----------
    "menu.questions": {"ar": "📚 الأسئلة", "en": "📚 Questions"},
    "menu.review": {"ar": "🔁 مراجعتي", "en": "🔁 My review"},
    "menu.quizzes": {"ar": "📝 الاختبارات", "en": "📝 Quizzes"},
    "menu.quizzes_n": {"ar": "📝 الاختبارات (%(n)d)", "en": "📝 Quizzes (%(n)d)"},
    "menu.library": {"ar": "📎 المكتبة", "en": "📎 Library"},
    "menu.admin": {"ar": "🛠 لوحة الأدمن", "en": "🛠 Admin panel"},
    "menu.cont": {"ar": "▶️ كمّل الجولة", "en": "▶️ Continue round"},
    "menu.me": {"ar": "📊 حسابي", "en": "📊 My account"},
    "menu.home": {"ar": "📋 القائمة", "en": "📋 Menu"},
    "menu.back": {"ar": "↩️ رجوع", "en": "↩️ Back"},
    "menu.hello": {"ar": "أهلاً يا %(name)s 👋\nفي %(n)d سؤال جاهز.%(extra)s\n\n<i>إجاباتك بتتمسح لوحدها بعد %(ret)d يوم.</i>",
                   "en": "Hi %(name)s 👋\n%(n)d questions are ready.%(extra)s\n\n<i>Your answers get auto-deleted after %(ret)d days.</i>"},
    "menu.streak": {"ar": "\n🔥 سلسلتك: %(n)d يوم", "en": "\n🔥 Your streak: %(n)d day(s)"},
    "menu.due_line": {"ar": "\n🔁 في %(n)d حاجة تراجعها النهاردة.", "en": "\n🔁 %(n)d item(s) due for review today."},
    "menu.empty": {"ar": "أهلاً بيك 👋\nلسه مفيش أسئلة اتفعّلت.\nتقدر تحط أسئلتك من «الأسئلة ← بنكي الخاص».",
                   "en": "Hi there 👋\nNo questions are active yet.\nYou can add your own from Questions → My bank."},
    # ---------- شاشة الأسئلة ----------
    "q.title": {"ar": "📚 <b>الأسئلة</b>\nاختار إزاي عايز تذاكر:", "en": "📚 <b>Questions</b>\nPick how you want to study:"},
    "q.browse": {"ar": "📂 تصفّح", "en": "📂 Browse"},
    "q.by_tag": {"ar": "🏷 بالوسم", "en": "🏷 By tag"},
    "q.search": {"ar": "🔎 بحث", "en": "🔎 Search"},
    "q.mybank": {"ar": "📁 بنكي الخاص (%(n)d)", "en": "📁 My bank (%(n)d)"},
    # ---------- شاشة المراجعة ----------
    "rv.title": {"ar": "🔁 <b>مراجعتي</b>", "en": "🔁 <b>My review</b>"},
    "rv.due_note": {"ar": "\nفي %(n)d حاجة تراجعها النهاردة 🔔", "en": "\n%(n)d item(s) due today 🔔"},
    "rv.today": {"ar": "🔁 مراجعة اليوم", "en": "🔁 Today's review"},
    "rv.today_n": {"ar": "🔁 مراجعة اليوم (%(n)d)", "en": "🔁 Today's review (%(n)d)"},
    "rv.wrong": {"ar": "❌ أخطائي", "en": "❌ My mistakes"},
    "rv.stars": {"ar": "⭐ نجومي", "en": "⭐ My stars"},
    "rv.last": {"ar": "📖 راجع آخر جولة", "en": "📖 Review last round"},
    "rv.due_zero": {"ar": "مفيش حاجة تراجعها النهاردة 👌\nأي سؤال بتجاوبه برجعهولك بعد يوم، وبعدها يومين، وتلاتة، وخمسة، وسبعة وهكذا، عشان يثبت في دماغك.",
                    "en": "Nothing due for review today 👌\nAny question you answer comes back after a day, then 2, 3, 5, 7 days and so on — so it sticks."},
    "rvw.head": {"ar": "<i>مراجعة %(i)d/%(n)d • %(path)s</i>", "en": "<i>Review %(i)d/%(n)d • %(path)s</i>"},
    "rvw.img_note": {"ar": "🖼 <i>السؤال ده فيه صورة (بتظهر وقت الحل).</i>", "en": "🖼 <i>This question has an image (shown while solving).</i>"},
    "rvw.skipped": {"ar": "⏭ <b>ما جاوبتش على السؤال ده.</b>", "en": "⏭ <b>You didn't answer this one.</b>"},
    "rvw.deleted": {"ar": "السؤال ده اتمسح.", "en": "This question was removed."},
    # ---------- الإحصائي والتنزيل ----------
    "st.title": {"ar": "📊 <b>إحصائياتك</b> (آخر %(d)d يوم)", "en": "📊 <b>Your stats</b> (last %(d)d days)"},
    "st.answered": {"ar": "أسئلة اتجاوبت: %(n)d", "en": "Questions answered: %(n)d"},
    "st.ok": {"ar": "✅ صح: %(n)d (%(p)d%%)", "en": "✅ Correct: %(n)d (%(p)d%%)"},
    "st.wrong": {"ar": "❌ غلط: %(n)d", "en": "❌ Wrong: %(n)d"},
    "st.stars": {"ar": "⭐ نجوم: %(s)d   🚩 تقارير: %(r)d", "en": "⭐ Stars: %(s)d   🚩 Reports: %(r)d"},
    "st.streak": {"ar": "\n🔥 سلسلتك: %(s)d يوم (أفضل: %(b)d)", "en": "\n🔥 Your streak: %(s)d day(s) (best: %(b)d)"},
    "st.due": {"ar": "🔁 محتاج مراجعة النهاردة: %(n)d", "en": "🔁 Due for review today: %(n)d"},
    "st.mastery": {"ar": "الإتقان حسب القسم", "en": "Mastery by section"},
    "st.mastery_line": {"ar": "• %(n)s: %(p)d%% متقن (%(s)d/%(t)d شفتها)", "en": "• %(n)s: %(p)d%% mastered (%(s)d/%(t)d seen)"},
    "st.dl_private": {"ar": "📥 هبعتلك ملف تقدمك في الخاص.", "en": "📥 Sending your progress file here in private."},
    "st.dl_caption": {"ar": "📥 تقدمك الحالي", "en": "📥 Your current progress"},
    # ---------- البحث ----------
    "srch.need_word": {"ar": "اكتب كلمة للبحث.", "en": "Type a word to search."},
    "srch.none": {"ar": "🔎 ملقيتش نتايج لـ «%(k)s».", "en": "🔎 No results for “%(k)s”."},
    "srch.found": {"ar": "🔎 <b>%(n)d نتيجة</b>", "en": "🔎 <b>%(n)d result(s)</b>"},
    "srch.solve": {"ar": "▶️ حل النتايج دي", "en": "▶️ Solve these results"},
    "cnt.need_number": {"ar": "لازم رقم أكبر من صفر.", "en": "Please send a number greater than zero."},
    # ---------- تقرير السؤال ----------
    "rp.prompt": {"ar": "اكتب ملاحظتك على السؤال ده (لحد 500 حرف). لو غيّرت رأيك ابعت /cancel.",
                  "en": "Write your note about this question (up to 500 characters). To cancel, send /cancel."},
    "rp.too_long": {"ar": "الملاحظة أطول من 500 حرف. اختصرها.", "en": "The note is longer than 500 characters. Please shorten it."},
    "rp.duplicate": {"ar": "إنت مبلّغ عن السؤال ده قبل كده والتقرير لسه مفتوح. شكراً!",
                     "en": "You already reported this question and the report is still open. Thanks!"},
    "rp.thanks": {"ar": "✅ وصل التقرير. شكراً!", "en": "✅ Report received. Thanks!"},
    # ---------- حسابي ----------
    "me.title": {"ar": "📊 <b>حسابي</b>", "en": "📊 <b>My account</b>"},
    "me.stats": {"ar": "📊 إحصائي", "en": "📊 My stats"},
    "me.board": {"ar": "🔥 المتصدرين", "en": "🔥 Leaderboard"},
    "me.prefs": {"ar": "⚙️ تفضيلاتي", "en": "⚙️ My preferences"},
    "me.web": {"ar": "🌐 تقدمي على الويب", "en": "🌐 My progress on the web"},
    "me.dl": {"ar": "📥 تنزيل تقدمي", "en": "📥 Download my progress"},
    "me.clear": {"ar": "🗑 مسح تقدمي", "en": "🗑 Erase my progress"},
    # ---------- تصفّح الشجرة ----------
    "node.pick": {"ar": "📚 <b>%(path)s</b>\nاختار اللي عايزه:", "en": "📚 <b>%(path)s</b>\nPick what you want:"},
    "node.root_path": {"ar": "كل الأقسام", "en": "All sections"},
    "node.bank_path": {"ar": "بنكي الخاص", "en": "My bank"},
    "node.empty": {"ar": "📭 الفرع ده فاضي دلوقتي (مفيش أسئلة فعّالة).", "en": "📭 This branch is empty right now (no active questions)."},
    "node.all": {"ar": "🎯 كل ده (%(n)d)", "en": "🎯 Everything (%(n)d)"},
    "node.own": {"ar": "📄 الأسئلة المباشرة بس (%(n)d)", "en": "📄 Direct questions only (%(n)d)"},
    "node.share": {"ar": "🔗 مشاركة", "en": "🔗 Share"},
    "nv.mastery": {"ar": " • إتقان %(p)d%%", "en": " • mastery %(p)d%%"},
    "nv.empty_adm": {"ar": " • فاضي (للأدمن بس)", "en": " • empty (admins only)"},
    "nv.closed_adm": {"ar": " • كله مقفول (للأدمن بس)", "en": " • all inactive (admins only)"},
    "share.link": {"ar": "🔗 <b>رابط %(t)s</b>\n<code>%(url)s</code>\nأي طالب يدوس عليه يفتح الأسئلة دي على طول.",
                   "en": "🔗 <b>Link to %(t)s</b>\n<code>%(url)s</code>\nAny student who taps it opens these questions right away."},
    "share.btn": {"ar": "📤 شارك الرابط", "en": "📤 Share link"},
    # ---------- شاشة الوضع ----------
    "mode.empty": {"ar": "مفيش أسئلة متاحة في %(w)s.", "en": "No questions available in %(w)s."},
    "mode.count": {"ar": "🎯 <b>%(w)s</b>\nفيه %(n)d سؤال", "en": "🎯 <b>%(w)s</b>\n%(n)d questions"},
    "mode.ordered": {"ar": "📖 بالترتيب", "en": "📖 In order"},
    "mode.random": {"ar": "🎲 عشوائي", "en": "🎲 Random"},
    "mode.fixed_n": {"ar": "🔢 عدد معين", "en": "🔢 Specific count"},
    "mode.pdf_answers": {"ar": "📄 PDF بالإجابات", "en": "📄 PDF with answers"},
    "mode.pdf_questions": {"ar": "📄 PDF أسئلة بس", "en": "📄 PDF questions only"},
    "mode.unsolved": {"ar": "🏆 اللي ماحلتهوش (%(n)d)", "en": "🏆 Not solved yet (%(n)d)"},
    "mode.choose_n": {"ar": "اكتب عدد الأسئلة اللي عايزها (من 1 لـ %(n)d) أو اختار من تحت:",
                      "en": "Type how many questions you want (1 to %(n)d), or pick below:"},
    # ---------- وسوم/بحث ----------
    "tag.title": {"ar": "🏷 <b>اختار وسم</b>", "en": "🏷 <b>Pick a tag</b>"},
    "tag.none": {"ar": "مفيش وسوم لسه.", "en": "No tags yet."},
    "srch.prompt": {"ar": "اكتب الكلمة اللي بتدور عليها (عربي أو إنجليزي).", "en": "Type the word you're looking for (Arabic or English)."},
    # ---------- الجلسة: عرض السؤال ----------
    "qq.head": {"ar": "<i>%(pos)d/%(total)d • %(path)s</i>", "en": "<i>%(pos)d/%(total)d • %(path)s</i>"},
    "qq.page": {"ar": "<i>📄 الجزء %(i)d من %(n)d</i>", "en": "<i>📄 Part %(i)d of %(n)d</i>"},
    "qq.more": {"ar": "<i>… كمّل في الجزء التالي ▶️</i>", "en": "<i>… continue in the next part ▶️</i>"},
    "qq.multi_hint": {"ar": "<i>اختار كل الإجابات الصح وبعدين دوس تأكيد</i>", "en": "<i>Select all correct answers, then confirm</i>"},
    "qq.written_hint": {"ar": "✍️ <i>اكتب إجابتك في رسالة.</i>", "en": "✍️ <i>Type your answer in a message.</i>"},
    "qq.match_pick": {"ar": "<i>اختار مقابل (%(n)d)</i>", "en": "<i>Pick the match (%(n)d)</i>"},
    "qq.match_confirm": {"ar": "<i>اضغط تأكيد</i>", "en": "<i>Tap confirm</i>"},
    "qq.part_prev": {"ar": "◀️ الجزء السابق", "en": "◀️ Previous part"},
    "qq.part_next": {"ar": "الجزء التالي ▶️", "en": "Next part ▶️"},
    "qq.prev": {"ar": "◀️ السابق", "en": "◀️ Previous"},
    "qq.next": {"ar": "▶️ التالي", "en": "▶️ Next"},
    "qq.skip": {"ar": "⏭ تخطي", "en": "⏭ Skip"},
    "qq.confirm": {"ar": "✔️ تأكيد", "en": "✔️ Confirm"},
    "qq.reset": {"ar": "↩️ إعادة", "en": "↩️ Reset"},
    "qq.star_add": {"ar": "⭐ نجمة", "en": "⭐ Star"},
    "qq.star_remove": {"ar": "🌟 شيل النجمة", "en": "🌟 Unstar"},
    "qq.report": {"ar": "🚩 تقرير", "en": "🚩 Report"},
    "qq.finish_left": {"ar": "⏹ إنهاء (باقي %(n)d)", "en": "⏹ Finish (%(n)d left)"},
    "qq.finish_now": {"ar": "🏁 النتيجة", "en": "🏁 Results"},
    "qq.chosen": {"ar": "\n\n✅ <b>اخترت:</b>\n%(ans)s\n<i>ولسه تقدر تغيّرها قبل ما تنهي.</i>",
                  "en": "\n\n✅ <b>Selected:</b>\n%(ans)s\n<i>You can still change it before finishing.</i>"},
    # ---------- التصحيح ----------
    "res.ok": {"ar": "✅ <b>صح</b>", "en": "✅ <b>Correct</b>"},
    "res.wrong": {"ar": "❌ <b>غلط</b>", "en": "❌ <b>Wrong</b>"},
    "res.your": {"ar": "<b>إجابتك:</b>\n%(a)s", "en": "<b>Your answer:</b>\n%(a)s"},
    "res.correct": {"ar": "<b>الإجابة الصحيحة:</b>\n%(a)s", "en": "<b>Correct answer:</b>\n%(a)s"},
    "res.explain": {"ar": "💡 <b>الشرح:</b>\n%(e)s", "en": "💡 <b>Explanation:</b>\n%(e)s"},
    # ---------- الجلسة: دورة الحياة ----------
    "sess.all_done": {"ar": "خلصت كل الأسئلة اللي هنا 👏\nتحب نعيدها من الأول؟", "en": "You've solved everything here 👏\nWant to start over?"},
    "sess.restart": {"ar": "🔁 من الأول", "en": "🔁 Start over"},
    "sess.empty": {"ar": "مفيش أسئلة هنا دلوقتي.", "en": "No questions here right now."},
    "sess.none": {"ar": "مفيش أسئلة هنا.", "en": "No questions here."},
    "sess.no_active": {"ar": "مفيش جولة شغالة دلوقتي.", "en": "No round in progress right now."},
    "sess.items_gone": {"ar": "الأسئلة اللي كانت في الجولة دي اتقفلت.", "en": "The questions in that round were deactivated."},
    "sess.stop": {"ar": "تمام، وقفت.", "en": "Alright, stopped."},
    "sess.count_prompt": {"ar": "اكتب عدد الأسئلة اللي عايزها (من 1 لـ %(n)d) أو اختار من تحت:", "en": "Type how many questions you want (1 to %(n)d), or pick below:"},
    "sess.clear_q": {"ar": "هتمسح كل إجاباتك اللي اتسجلت (النجوم والتقارير وجدول المراجعة هيفضلوا زي ما هما). متأكد؟",
                     "en": "This erases all your recorded answers (stars, reports and the review schedule stay as they are). Sure?"},
    "sess.finish_q": {"ar": "لسه باقي <b>%(n)d</b> سؤال ماجاوبتش عليهم. تنهي كده؟", "en": "<b>%(n)d</b> question(s) still unanswered. Finish anyway?"},
    "sess.finish_yes": {"ar": "✅ أيوه أنهي", "en": "✅ Yes, finish"},
    "sess.cont_btn": {"ar": "↩️ كمّل", "en": "↩️ Keep going"},
    "sess.last_q": {"ar": "ده آخر سؤال. باقي <b>%(n)d</b> ماجاوبتش عليهم.", "en": "That was the last question. <b>%(n)d</b> unanswered."},
    "sess.back_btn": {"ar": "↩️ ارجع", "en": "↩️ Go back"},
    "sess.already": {"ar": "جاوبت السؤال ده خلاص. دوس ▶️ للي بعده", "en": "You already answered this one. Tap ▶️ for the next"},
    "sess.clear_yes": {"ar": "✅ أيوه امسح", "en": "✅ Yes, erase"},
    "sess.cancel": {"ar": "إلغاء", "en": "Cancel"},
    "sess.cleared": {"ar": "اتمسح تقدمك.", "en": "Your progress was erased."},
    "sess.locked_quiz": {"ar": "🔒 الاختبار ده اتقفل.", "en": "🔒 This quiz was closed."},
    # ---------- النتائج ----------
    "sum.round": {"ar": "🏁 <b>ملخص الجولة</b>\nاتجاوب: %(a)d من %(t)d\n✅ صح: %(ok)d (%(p)d%%)\n❌ غلط: %(w)d\n⏭ تخطي: %(s)d",
                  "en": "🏁 <b>Round summary</b>\nAnswered: %(a)d of %(t)d\n✅ Correct: %(ok)d (%(p)d%%)\n❌ Wrong: %(w)d\n⏭ Skipped: %(s)d"},
    "sum.quiz": {"ar": "🏁 <b>انتهى اختبار «%(t)s»</b>", "en": "🏁 <b>Quiz «%(t)s» finished</b>"},
    "sum.score": {"ar": "الدرجة: <b>%(s)d من %(t)d</b> (%(p)d%%)", "en": "Score: <b>%(s)d of %(t)d</b> (%(p)d%%)"},
    "sum.line": {"ar": "✅ صح: %(ok)d   ❌ غلط: %(w)d   ⏭ فاتت: %(sk)d", "en": "✅ Correct: %(ok)d   ❌ Wrong: %(w)d   ⏭ Missed: %(sk)d"},
    "sum.time": {"ar": "⏱ الوقت: %(d)s", "en": "⏱ Time: %(d)s"},
    "sum.rank": {"ar": "🏅 ترتيبك: <b>%(r)d من %(n)d</b>", "en": "🏅 Your rank: <b>%(r)d of %(n)d</b>"},
    "sum.rank_pct": {"ar": " — أعلى من %(p)d%% من المشاركين", "en": " — higher than %(p)d%% of participants"},
    "sum.rank_official": {"ar": "🏅 ترتيبك الرسمي (أول محاولة): %(r)d من %(n)d", "en": "🏅 Your official rank (first attempt): %(r)d of %(n)d"},
    "sum.practice": {"ar": "<i>المحاولة دي للتدريب بس، الترتيب بيفضل زي أول محاولة.</i>",
                     "en": "<i>This attempt is practice only; the ranking stays from your first attempt.</i>"},
    "sum.review_wrong": {"ar": "📝 راجع أخطائك (%(n)d)", "en": "📝 Review your mistakes (%(n)d)"},
    "sum.review_all": {"ar": "📖 راجع الكل", "en": "📖 Review everything"},
    # ---------- الاختبارات ----------
    "qz.none": {"ar": "مفيش اختبارات مفتوحة دلوقتي.", "en": "No open quizzes right now."},
    "qz.title": {"ar": "📝 <b>الاختبارات المفتوحة</b> (%(n)d)", "en": "📝 <b>Open quizzes</b> (%(n)d)"},
    "qz.n_q": {"ar": "%(n)d سؤال", "en": "%(n)d questions"},
    "qz.fb_instant": {"ar": "الإجابات الصح بتظهرلك بعد كل سؤال.", "en": "Correct answers are shown after each question."},
    "qz.fb_end": {"ar": "الإجابات الصح بتظهرلك في الآخر.", "en": "Correct answers are shown at the end."},
    "qz.can_change": {"ar": "وتقدر ترجع للأسئلة وتغيّر إجابتك قبل ما تنهي.", "en": "You can go back and change answers before you finish."},
    "qz.first_try": {"ar": "\nمحاولتك الأولى: %(s)d من %(t)d — ترتيبك %(r)d من %(n)d",
                     "en": "\nYour first attempt: %(s)d of %(t)d — rank %(r)d of %(n)d"},
    "qz.first_try_note": {"ar": "<i>أي محاولة بعدها للتدريب والترتيب بيفضل زي أول محاولة.</i>",
                          "en": "<i>Any later attempt is practice; the ranking keeps the first attempt.</i>"},
    "qz.closed": {"ar": "\n🔒 الاختبار مقفول.", "en": "\n🔒 The quiz is closed."},
    "qz.try_again": {"ar": "🔁 حاول مجدداً", "en": "🔁 Try again"},
    "qz.start": {"ar": "▶️ ابدأ الاختبار", "en": "▶️ Start quiz"},
    "qz.board_btn": {"ar": "🏆 المتصدرين", "en": "🏆 Leaderboard"},
    "qz.share": {"ar": "📤 شارك الاختبار", "en": "📤 Share quiz"},
    "qz.missing": {"ar": "الاختبار ده مش موجود.", "en": "That quiz doesn't exist."},
    "qz.board_title": {"ar": "🏆 <b>متصدرين «%(t)s»</b>", "en": "🏆 <b>Leaderboard for “%(t)s”</b>"},
    "qz.board_rule": {"ar": "<i>الترتيب بأول محاولة لكل واحد</i>", "en": "<i>Ranked by each student's first attempt</i>"},
    "qz.board_empty": {"ar": "\nلسه محدش خلّص الاختبار.", "en": "\nNobody has finished the quiz yet."},
    "qz.your_rank": {"ar": "\n👉 ترتيبك: %(r)d من %(n)d", "en": "\n👉 Your rank: %(r)d of %(n)d"},
    "qz.to_quiz": {"ar": "↩️ للاختبار", "en": "↩️ Back to quiz"},
    "cons.ask": {"ar": "قبل ما أوريك المتصدرين: تحب اسمك (%(n)s) يظهر للناس؟\n<i>لو قلت لأ هتظهر كـ «طالب مجهول»، وتقدر تغيّر ده بعدين من تفضيلاتي.</i>",
                 "en": "Before I show you the leaderboard: want your name (%(n)s) to be visible?\n<i>If you say no you'll appear as “Anonymous student”; you can change this later in My preferences.</i>"},
    "cons.yes": {"ar": "✅ أيوه أظهر اسمي", "en": "✅ Yes, show my name"},
    "cons.no": {"ar": "🙈 لأ، خليني مجهول", "en": "🙈 No, keep me anonymous"},
    "name.me": {"ar": "أنت", "en": "You"},
    "name.anon": {"ar": "طالب مجهول", "en": "Anonymous student"},
    # ---------- المتصدرين (سلاسل) ----------
    "streak.title": {"ar": "🔥 <b>أطول سلاسل المذاكرة</b>", "en": "🔥 <b>Longest study streaks</b>"},
    "streak.rule": {"ar": "<i>كل يوم بتجاوب فيه سؤال واحد على الأقل بيزوّد سلسلتك</i>",
                    "en": "<i>Answer at least one question a day to grow your streak</i>"},
    "streak.empty": {"ar": "\nلسه مفيش حد.", "en": "\nNobody yet."},
    "streak.line": {"ar": "%(medal)s %(name)s — %(d)d يوم", "en": "%(medal)s %(name)s — %(d)d day(s)"},
    "streak.rank": {"ar": "\n👉 ترتيبك: %(r)d (%(d)d يوم)", "en": "\n👉 Your rank: %(r)d (%(d)d day(s))"},
    "streak.start": {"ar": "\nابدأ سلسلتك النهاردة بسؤال واحد.", "en": "\nStart your streak today with one question."},
    # ---------- التفضيلات ----------
    "pf.title": {"ar": "⚙️ <b>تفضيلاتي</b>", "en": "⚙️ <b>My preferences</b>"},
    "pf.remind": {"ar": "🔔 التذكير اليومي: <b>%(s)s</b>%(off)s", "en": "🔔 Daily reminder: <b>%(s)s</b>%(off)s"},
    "pf.on": {"ar": "شغال", "en": "on"},
    "pf.off": {"ar": "مقفول", "en": "off"},
    "pf.off_admin": {"ar": " (متوقف من الأدمن)", "en": " (disabled by the admin)"},
    "pf.hour": {"ar": "⏰ ساعة التذكير (بتوقيت القاهرة): %(h)d:00", "en": "⏰ Reminder hour (Cairo time): %(h)d:00"},
    "pf.name": {"ar": "👤 اسمي في المتصدرين: <b>%(s)s</b>", "en": "👤 My name on leaderboards: <b>%(s)s</b>"},
    "pf.name_shown": {"ar": "ظاهر", "en": "visible"},
    "pf.name_anon": {"ar": "مجهول", "en": "anonymous"},
    "pf.name_unset": {"ar": "لسه ما اخترتش", "en": "not chosen yet"},
    "pf.remind_off_btn": {"ar": "🔕 اقفل التذكير", "en": "🔕 Turn reminder off"},
    "pf.remind_on_btn": {"ar": "🔔 شغّل التذكير", "en": "🔔 Turn reminder on"},
    "pf.pdf_hl": {"ar": "📄 ملف PDF: تعليم الإجابة", "en": "📄 PDF style: highlight the answer"},
    "pf.pdf_key": {"ar": "📄 ملف PDF: مفتاح الإجابات", "en": "📄 PDF style: answer key"},
    "pf.lang": {"ar": "🌐 اللغة: العربية", "en": "🌐 Language: English"},
    "pf.lang_hint": {"ar": "🌐 اللغة بقت إنجليزي — أي وقت تقدر ترجّعها من هنا.", "en": "🌐 Language switched to Arabic — you can switch back anytime from here."},
    # ---------- المسح والتنزيل ----------
    "clr.done": {"ar": "اتمسح تقدمك.", "en": "Your progress was erased."},
    # ---------- المكتبة ----------
    "lib.title": {"ar": "📎 <b>المكتبة</b>", "en": "📎 <b>Library</b>"},
    "lib.pick": {"ar": "اختار القسم أو الملف:", "en": "Pick a section or a file:"},
    "lib.empty": {"ar": "لسه مفيش ملفات.", "en": "No files here yet."},
    "lib.node_empty": {"ar": "القسم ده لسه فاضي.", "en": "This section is still empty."},
    "lib.send_all": {"ar": "📩 ابعت كل ملفات القسم (%(n)d)", "en": "📩 Send all files in this section (%(n)d)"},
    "lib.share_node": {"ar": "🔗 شارك القسم", "en": "🔗 Share section"},
    "lib.sending": {"ar": "📩 ببعتلك %(n)d ملف من القسم ده.", "en": "📩 Sending you %(n)d file(s) from this section."},
    "lib.not_available": {"ar": "الملف ده مش متاح.", "en": "This file isn't available."},
    "lib.link_dead": {"ar": "📎 الرابط ده مش شغال (القسم اتحذف أو اتغير).", "en": "📎 This link no longer works (the section was removed or changed)."},
    # ---------- روابط الأرشيف (رسائل الطالب) ----------
    "sl.done": {"ar": "📩 دي الملفات اللي في الرابط (%(n)d)", "en": "📩 Here are the files in this link (%(n)d)"},
    "sl.title": {"ar": "📦 %(t)s", "en": "📦 %(t)s"},
    "sl.missing": {"ar": "<i>و%(n)d ملف منهم اتشال من الأرشيف.</i>", "en": "<i>%(n)d of them were removed from the archive.</i>"},
    "sl.expired": {"ar": "🤷 الرابط ده خلص (اتلغى أو انتهت صلاحيته).", "en": "🤷 This link is no longer valid (revoked or expired)."},
    "sl.gone": {"ar": "🤷 الرابط ده خلص (ملفاته اتحذفت).", "en": "🤷 This link is no longer valid (its files were removed)."},
    "sl.students_only": {"ar": "🔒 الرابط ده للطلبة بس. ابدأ البوت الأول (/start) وبعدين افتح الرابط تاني.",
                         "en": "🔒 This link is for enrolled students only. Start the bot first (/start), then open the link again."},
    # ---------- صوت السؤال ----------
    "au.missing": {"ar": "🎧 الصوت ده مش موجود (السؤال اتحذف أو اتغير).", "en": "🎧 This audio isn't available (the question was removed or changed)."},
    "au.sending": {"ar": "🎧 ببعتلك صوت السؤال ده.", "en": "🎧 Sending you this question's audio."},
    "au.caption": {"ar": "🎧 صوت السؤال:\n%(q)s", "en": "🎧 Question audio:\n%(q)s"},
    # ---------- أوامر القايمة ----------
    "cmd.start": {"ar": "تشغيل البوت وعرض القايمة", "en": "Start the bot and show the menu"},
    "cmd.menu": {"ar": "القايمة الرئيسية", "en": "Main menu"},
    "cmd.help": {"ar": "الشرح والاستخدام", "en": "Help and usage"},
    "cmd.stats": {"ar": "إحصائياتك", "en": "Your stats"},
    "cmd.id": {"ar": "رقم الشات (للأدمن)", "en": "Chat ID (for admins)"},
    "cmd.search": {"ar": "دوّر على سؤال بكلمة", "en": "Search for a question"},
    "cmd.cancel": {"ar": "وقّف اللي إنت فيه", "en": "Stop what you're doing"},
    # ---------- صفحة الويب ----------
    "web.not_ready": {"ar": "صفحة الويب مش متظبطة لسه (محتاجة web_public_url في إعدادات البوت).",
                      "en": "The web page isn't set up yet (needs web_public_url in the bot settings)."},
    "web.link": {"ar": "🌐 <b>صفحة تقدمك على الويب</b>\nاللينك ده يشتغل مرة واحدة ويصلح 10 دقايق، وبيفتح تقدمك بس "
                 "(نفس الأرقام اللي عند البوت بالظبط). كل مرة محتاجها اطلبه من هنا.",
                 "en": "🌐 <b>Your progress page on the web</b>\nThis link works once and expires in 10 minutes, and opens only your progress "
                 "(exactly the same numbers as in the bot). Ask for it here whenever you need it."},
    "web.open": {"ar": "🌐 افتح صفحة تقدمي", "en": "🌐 Open my progress page"},
    # ---------- ملصقات الـ PDF ----------
    "pdf.sub_plain": {"ar": "أسئلة", "en": "Questions"},
    "pdf.sub_answers": {"ar": "أسئلة **وإجابات** وشرح", "en": "Questions **with answers** and explanations"},
    "pdf.sub_key": {"ar": "أسئلة **ومفتاح** الإجابات", "en": "Questions **and answer key**"},
    "pdf.n_q": {"ar": "%(n)d سؤال", "en": "%(n)d questions"},
    "pdf.key_title": {"ar": "مفتاح الإجابات", "en": "Answer Key"},
    "pdf.explain": {"ar": "تفسير السؤال ومناقشته", "en": "Explanation and discussion"},
}


# 2.8.0: أسئلة الملف الشخصي
CATALOG.update({
    "prf.privacy": {"ar": "الإجابة بتظهر لإدارة البوت.", "en": "Your answer is visible to the bot admins."},
    "prf.number": {"ar": "اكتب رقم من %(lo)d لـ %(hi)d.", "en": "Type a number from %(lo)d to %(hi)d."},
    "prf.text": {"ar": "اكتب إجابتك.", "en": "Type your answer."},
    "prf.skip": {"ar": "⏭ تخطّي", "en": "⏭ Skip"},
    "prf.saved": {"ar": "✅ اتسجلت: %(v)s", "en": "✅ Saved: %(v)s"},
    "prf.gone": {"ar": "السؤال ده اتشال.", "en": "This question was removed."},
    "prf.title": {"ar": "🎓 <b>بياناتي</b>", "en": "🎓 <b>My details</b>"},
    "prf.btn": {"ar": "🎓 بياناتي", "en": "🎓 My details"},
})


def t(key, lang="ar", **kw):
    """نص مترجم: en/ar حسب اللغة، fallback للعربي، والكتالوج ناقص = المفتاح نفسه (بيبان في الفحص)."""
    e = CATALOG.get(key)
    if not e:
        return key
    s = e.get(lang) or e.get("ar") or key
    if kw:
        try:
            return s % kw
        except (KeyError, ValueError, TypeError):
            return s
    return s


def lang_of(uid):
    """لغة الطالب: اختياره ← الإعداد العام default_lang ← عربي."""
    r = db.q1("SELECT lang FROM user_settings WHERE user_id=?", (uid,))
    if r and r["lang"]:
        return r["lang"]
    try:
        gl = settings.get("default_lang")
    except KeyError:
        gl = "ar"
    return gl if gl in ("ar", "en") else "ar"


def set_lang(uid, lang):
    if lang not in ("ar", "en"):
        lang = None
    db.ex("INSERT OR IGNORE INTO user_settings(user_id) VALUES(?)", (uid,))
    db.ex("UPDATE user_settings SET lang=? WHERE user_id=?", (lang, uid))


def check():
    """فاحص الكتالوج: كل مفتاح لازم له نصّين، والمتغيرات متطابقة في الاتنين. يرجّع قايمة مشاكل."""
    problems = []
    for key, e in sorted(CATALOG.items()):
        if "ar" not in e:
            problems.append("مفتاح %s مفيهوش عربي" % key)
        if "en" not in e:
            problems.append("مفتاح %s مفيهوش إنجليزي" % key)
        ar, en = e.get("ar", ""), e.get("en", "")
        va = set(re.findall(r"%\((\w+)\)", ar))
        ve = set(re.findall(r"%\((\w+)\)", en))
        if va != ve:
            problems.append("مفتاح %s متغيرات مختلفة ar=%s en=%s" % (key, sorted(va), sorted(ve)))
    return problems

