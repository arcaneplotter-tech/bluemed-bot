# -*- coding: utf-8 -*-
"""2.8.0: شاشات أسئلة الملف الشخصي — الطالب (سؤال/تعديل) والأدمن (إدارة + البث)."""
import adminx
import db
import i18n
import profile
import settings
from ui import b, kb, mk_token
from util import esc


# ================================================================ الطالب
def ask(ctx, ev, q, resume=None):
    """يعرض سؤال واحد. resume = اللي الطالب كان عايز يعمله، بيتنفذ بعد الإجابة."""
    uid = ev.user_id
    L = i18n.lang_of(uid)
    t = mk_token(uid)
    ctx.set_state(uid, "prof", ev.chat_id, qid=q["id"], resume=resume)
    lines = ["🎓 <b>%s</b>" % esc(q["label_ar"]), "<i>%s</i>" % i18n.t("prf.privacy", L)]
    rows = []
    if q["kind"] == "choice":
        rows = [[b(o["ar"], "prq", t, "a:%d:%d" % (q["id"], o["id"]))] for o in profile.options(q)]
    elif q["kind"] == "number":
        lines.append(i18n.t("prf.number", L, lo=q["lo"], hi=q["hi"]))
    else:
        lines.append(i18n.t("prf.text", L))
    if not q["required"]:
        rows.append([b(i18n.t("prf.skip", L), "prq", t, "s:%d" % q["id"])])
    ev.send("\n".join(lines), kb(*rows) if rows else None)


def ask_if_needed(ctx, ev, resume, session=None, include_optional=False):
    """True = اتعرض سؤال، وقّف اللي كنت بتعمله."""
    q = profile.gate(ev.user_id, session, include_optional)
    if q is None:
        return False
    ask(ctx, ev, q, resume)
    return True


def _continue(ctx, ev, resume):
    import quiz
    if not resume:
        mine(ctx, ev)
    elif "sid" in resume:
        s = quiz.open_session(ev.user_id)
        if s:
            quiz.resume(ctx, ev)
    else:
        z = None
        if resume.get("quiz_id"):
            import quizzes
            z = quizzes.get(resume["quiz_id"])
            if not z:
                return quiz.main_menu(ctx, ev)
        quiz.start_session(ctx, ev, resume["scope"], resume["mode"], resume.get("n"), quiz=z)


def _answered(ctx, ev, q, value):
    st = ctx.get_state(ev.user_id)
    resume = st.get("resume") if st and st["k"] == "prof" else None
    profile.save(ev.user_id, q["id"], value)
    ctx.clear_state(ev.user_id)
    ev.send(i18n.t("prf.saved", i18n.lang_of(ev.user_id), v=esc(profile.display(q, value))))
    _continue(ctx, ev, resume)


def on_button(ctx, ev, extra):
    """prq: a:<qid>:<opt> إجابة · s:<qid> تخطّي · e:<qid> تعديل · l قايمة بياناتي."""
    part = extra.split(":")
    if part[0] == "l":
        return mine(ctx, ev)
    q = profile.get(int(part[1]))
    if not q or not q["active"]:
        ev.send(i18n.t("prf.gone", i18n.lang_of(ev.user_id)))
        return
    if part[0] == "e":
        return ask(ctx, ev, q)
    if part[0] == "s":
        st = ctx.get_state(ev.user_id)
        resume = st.get("resume") if st and st["k"] == "prof" else None
        profile.skip(ev.user_id, q["id"])
        ctx.clear_state(ev.user_id)
        return _continue(ctx, ev, resume)
    value, err = profile.parse_answer(q, part[2])
    if err:
        ev.send(err)
        return
    _answered(ctx, ev, q, value)


def on_text(ctx, ev, st, text):
    q = profile.get(st["qid"])
    if not q or not q["active"]:
        ctx.clear_state(ev.user_id)
        ev.send(i18n.t("prf.gone", i18n.lang_of(ev.user_id)))
        return
    value, err = profile.parse_answer(q, text)
    if err:
        ev.send(err)
        return
    _answered(ctx, ev, q, value)


def mine(ctx, ev):
    uid = ev.user_id
    L = i18n.lang_of(uid)
    t = mk_token(uid)
    lines, rows = [i18n.t("prf.title", L)], []
    for q in profile.questions():
        a = profile.answer_row(uid, q["id"])
        lines.append("• %s: <b>%s</b>" % (esc(q["label_ar"]), esc(profile.display(q, a["value"] if a else None))))
        rows.append([b("✏️ %s" % q["label_ar"][:40], "prq", t, "e:%d" % q["id"])])
    rows.append([b(i18n.t("menu.home", L), "mn", t, "home")])
    ev.show("\n".join(lines), kb(*rows))


# ================================================================ الأدمن
_P = "ad"
adminx.PERMS.update({k: "admins" for k in ("prf", "prfv", "prfn", "prfk", "prft", "prfr", "prfl", "prfo",
                                             "prfg", "prfs")})
adminx.PERMS.update({k: "broadcast" for k in ("prbq", "prbo", "prbt", "prbn", "prbok")})
reg = adminx._reg

STATES = ("ad_prfnew", "ad_prfname", "ad_prfopts")


@reg
def _a_prf(ctx, ev, arg, data):
    t = mk_token(ev.user_id)
    on = settings.get("profile_gate") == 1
    scope = settings.get("profile_scope")
    lines = ["🎓 <b>أسئلة الملف الشخصي</b>",
             "البوابة: %s" % ("✅ شغالة" if on else "⛔ مقفولة (محدش بيتسأل)"),
             "الطلاب القدامى: %s" % settings.label_value("profile_scope", scope), ""]
    rows = []
    for q in profile.questions(active_only=False):
        n = db.q1("SELECT COUNT(*) FROM profile_answers WHERE question_id=? AND skipped=0", (q["id"],))[0]
        flag = ("" if q["active"] else "⛔ ") + ("❗" if q["required"] else "◽️")
        lines.append("%s %s — %d إجابة" % (flag, esc(q["label_ar"]), n))
        rows.append([b("%s %s" % (flag, q["label_ar"][:40]), _P, t, "prfv:%d" % q["id"])])
    lines.append("\n❗ إجباري · ◽️ اختياري")
    rows.append([b("➕ سؤال جديد", _P, t, "prfn")])
    rows.append([b("⛔ اقفل البوابة" if on else "✅ شغّل البوابة", _P, t, "prfg"), b("👴 القدامى", _P, t, "prfs")])
    rows.append(adminx._bk(ev, "pn", "↩️ اللوحة"))
    ev.show("\n".join(lines), kb(*rows), fold=True)


@reg
def _a_prfg(ctx, ev, arg, data):
    settings.set_global("profile_gate", 0 if settings.get("profile_gate") == 1 else 1)
    _a_prf(ctx, ev, "", {})


@reg
def _a_prfs(ctx, ev, arg, data):
    order = [c[0] for c in settings.REG["profile_scope"]["choices"]]
    cur = settings.get("profile_scope")
    settings.set_global("profile_scope", order[(order.index(cur) + 1) % len(order)])
    _a_prf(ctx, ev, "", {})


@reg
def _a_prfv(ctx, ev, arg, data):
    q = profile.get(int(arg))
    if not q:
        return _a_prf(ctx, ev, "", {})
    t = mk_token(ev.user_id)
    lines = ["🎓 <b>%s</b>" % esc(q["label_ar"]),
             "النوع: %s · %s · %s" % (profile.KINDS[q["kind"]], "إجباري" if q["required"] else "اختياري",
                                      "فعّال" if q["active"] else "مقفول")]
    if q["kind"] == "choice":
        for o in profile.options(q):
            n = db.q1("SELECT COUNT(*) FROM profile_answers WHERE question_id=? AND value=?", (q["id"], str(o["id"])))[0]
            lines.append("• %s (%d)" % (esc(o["ar"]), n))
    elif q["kind"] == "number":
        lines.append("من %d لـ %d" % (q["lo"], q["hi"]))
    rows = [[b("خليه اختياري" if q["required"] else "خليه إجباري", _P, t, "prfk:%d" % q["id"]),
             b("⛔ اقفله" if q["active"] else "✅ فعّله", _P, t, "prft:%d" % q["id"])],
            [b("✏️ غيّر النص", _P, t, "prfl:%d" % q["id"]), b("🔁 اسأل الكل تاني", _P, t, "prfr:%d" % q["id"])]]
    if q["kind"] == "choice":
        rows.append([b("📝 غيّر الاختيارات", _P, t, "prfo:%d" % q["id"])])
    rows.append(adminx._bk(ev, "prf", "↩️ الأسئلة"))
    ev.show("\n".join(lines), kb(*rows), fold=True)


@reg
def _a_prfk(ctx, ev, arg, data):
    profile.toggle(int(arg), "required")
    _a_prfv(ctx, ev, arg, data)


@reg
def _a_prft(ctx, ev, arg, data):
    profile.toggle(int(arg), "active")
    _a_prfv(ctx, ev, arg, data)


@reg
def _a_prfr(ctx, ev, arg, data):
    profile.reask(int(arg))
    ev.send("🔁 تمام، كل الطلاب هيتسألوا السؤال ده تاني.")
    _a_prfv(ctx, ev, arg, data)


@reg
def _a_prfn(ctx, ev, arg, data):
    """prfn → اختيار النوع، prfn:<kind> → اكتب السؤال."""
    if arg not in profile.KINDS:
        t = mk_token(ev.user_id)
        ev.show("نوع الإجابة إيه؟", kb(*[[b(v, _P, t, "prfn:%s" % k)] for k, v in profile.KINDS.items()]
                                        + [adminx._bk(ev, "prf", "↩️ الأسئلة")]))
        return
    ctx.set_state(ev.user_id, "ad_prfnew", ev.chat_id, qkind=arg)
    how = {"choice": "ابعت السؤال في أول سطر، وتحته كل اختيار في سطر. مثال:\nإنت في فرقة كام؟\nالرابعة\nالخامسة",
           "number": "ابعت السؤال في أول سطر، وفي التاني الحدين. مثال:\nرقم فرقتك؟\n1-6",
           "text": "ابعت نص السؤال."}[arg]
    ev.send(how + "\n\n/cancel للإلغاء.")


@reg
def _a_prfl(ctx, ev, arg, data):
    ctx.set_state(ev.user_id, "ad_prfname", ev.chat_id, qid=int(arg))
    ev.send("ابعت النص الجديد. /cancel للإلغاء.")


@reg
def _a_prfo(ctx, ev, arg, data):
    q = profile.get(int(arg))
    ctx.set_state(ev.user_id, "ad_prfopts", ev.chat_id, qid=q["id"])
    ev.send("ابعت الاختيارات كلها، كل واحد في سطر. الحالية:\n%s\n\nاللي تسيبه بنفس اسمه إجاباته بتفضل. /cancel للإلغاء."
            % esc("\n".join(o["ar"] for o in profile.options(q))))


def on_admin_text(ctx, ev, st, text):
    lines = [x.strip() for x in text.split("\n") if x.strip()]
    try:
        if st["k"] == "ad_prfnew":
            lo = hi = None
            if st["qkind"] == "number":
                part = (lines[1] if len(lines) > 1 else "").split("-")
                try:
                    lo, hi = int(part[0]), int(part[1])
                except (ValueError, IndexError):
                    raise ValueError("اكتب الحدين في السطر التاني كده: 1-6")
            qid = profile.add(lines[0] if lines else "", st["qkind"], lines[1:], lo, hi)
        elif st["k"] == "ad_prfname":
            qid = st["qid"]
            profile.rename(qid, text)
        else:
            qid = st["qid"]
            profile.set_options(qid, lines)
    except ValueError as e:
        ev.send("⚠️ %s" % e)
        return
    ctx.clear_state(ev.user_id)
    _a_prfv(ctx, ev, str(qid), {})


# ---------------------------------------------------------------- البث بالإجابة
def _draft(ctx, ev):
    st = ctx.get_state(ev.user_id)
    if not st or "text" not in st:
        ev.send("ابدأ البث من اللوحة.")
        return None
    return st


@reg
def _a_prbq(ctx, ev, arg, data):
    """prbq → أنهي سؤال؟ · prbq:<qid> → اختيارات."""
    st = _draft(ctx, ev)
    if not st:
        return
    t = mk_token(ev.user_id)
    if not arg:
        rows = [[b(q["label_ar"][:40], _P, t, "prbq:%d" % q["id"])]
                for q in profile.questions() if q["kind"] == "choice"]
        if not rows:
            ev.send("مفيش سؤال اختيارات لسه. اعمله من «🎓 أسئلة الملف الشخصي».")
            return
        ev.send("البث حسب أنهي سؤال؟", kb(*rows))
        return
    st["aud"] = {"kind": "prof", "q": int(arg), "opts": []}
    _pick(ctx, ev, st)


def _pick(ctx, ev, st):
    q = profile.get(st["aud"]["q"])
    t = mk_token(ev.user_id)
    rows = [[b(("✅ " if o["id"] in st["aud"]["opts"] else "") + o["ar"], _P, t, "prbo:%d" % o["id"])]
            for o in profile.options(q)]
    rows.append([b("➡️ كمّل", _P, t, "prbok"), b("❔ اللي ما جاوبوش", _P, t, "prbn")])
    ev.show("🎓 <b>%s</b>\nاختار واحد أو أكتر:" % esc(q["label_ar"]), kb(*rows))


@reg
def _a_prbo(ctx, ev, arg, data):
    st = _draft(ctx, ev)
    if not st or st.get("aud", {}).get("kind") != "prof":
        return
    opts = st["aud"]["opts"]
    opts.remove(int(arg)) if int(arg) in opts else opts.append(int(arg))
    _pick(ctx, ev, st)


def _confirm(ctx, ev, st):
    import admin
    if not admin.resolve_audience(st["aud"]):
        ev.send("مفيش حد في الاختيار ده دلوقتي.")
        return
    admin._bc_confirm(ctx, ev, st)


@reg
def _a_prbok(ctx, ev, arg, data):
    st = _draft(ctx, ev)
    if st and st.get("aud", {}).get("kind") == "prof" and st["aud"]["opts"]:
        _confirm(ctx, ev, st)
    elif st:
        ev.send("اختار اختيار واحد على الأقل.")


@reg
def _a_prbn(ctx, ev, arg, data):
    st = _draft(ctx, ev)
    if st and st.get("aud", {}).get("kind") == "prof":
        st["aud"]["none"] = True
        _confirm(ctx, ev, st)
