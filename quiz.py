# -*- coding: utf-8 -*-
"""جانب الطالب: القائمة، تصفح الشجرة، الجلسات (رسالة واحدة بتقدم ورجوع)، الاختبارات، المراجعة، التفضيلات."""
import csv
import io
import json
import html
import re
import logging
import time
import random
import secrets
import sqlite3
from urllib.parse import quote

import config
import db
import i18n
import learn
import quizzes
import settings
import tree
from tg import Job, TGError
from ui import b, kb, mk_token, urlb
from util import (LETTERS as L, csv_safe, esc, fits, fmt_ts, norm_search, norm_written, now,
                  render_rich, short)

SESSION_ACTIONS = {"pg", "an", "tg", "cf", "mp", "mr", "sk", "nx", "pv", "bk", "st", "sr", "rp"}
NAV_ACTIONS = {"mn", "nv", "md", "ct", "cl", "qz", "rv", "pf", "lb", "su", "pn", "lib", "prq"}
TOKEN_TTL = 3 * 86400
KIND_ICON = {"theory": "📘", "practical": "🔬", "case": "🧩"}
PAGE = 10
HOURS = (8, 12, 16, 18, 20, 22)


# ------------------------------------------------------------ أدوات
def get_question(qid):
    return db.q1("SELECT * FROM questions WHERE id=?", (qid,))


def retention_days():
    return db.get_int("answer_ttl_days", 7)


def solve_all_allowed(uid):
    if db.get_int("solve_all_enabled", 1) != 1:
        return False
    r = db.q1("SELECT solve_all FROM user_settings WHERE user_id=?", (uid,))
    return r is None or r["solve_all"] is None or r["solve_all"] == 1


def qpath(q):
    try:
        p = json.loads(q["path"])
    except (ValueError, TypeError):
        p = []
    if p:
        return " › ".join(p)
    return " › ".join(x for x in (q["module"], q["section"], q["lecture"]) if x and x != "-")


def _int(x):
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


def is_correct(q, payload):
    try:
        acc = json.loads(q["accepted"])
        ch = json.loads(q["choices"])
        t = q["type"]
        if t == "single":
            return isinstance(payload, int) and acc == [payload]
        if t == "multi":
            return sorted(payload) == sorted(acc)
        if t == "written":
            return norm_written(payload) in {norm_written(a) for a in acc}
        if t == "matching":
            pairs, order = payload["pairs"], payload["order"]
            n = len(ch)
            return len(pairs) == n and {p[0] for p in pairs} == set(range(n)) and \
                all(order[p] == l for l, p in pairs)
    except Exception:
        return False
    return False


def _letter(i, perm):
    d = perm.index(i) if perm and i in perm else i
    return L[d] if d < len(L) else str(d + 1)


def _ctext(ch, i, perm=None):
    return "%s) %s" % (_letter(i, perm), esc(ch[i]))


def _by_disp(items, perm):
    return sorted(items, key=lambda i: perm.index(i) if perm and i in perm else i)


def payload_text(q, payload, perm=None):
    try:
        ch = json.loads(q["choices"])
        t = q["type"]
        if t == "single":
            return _ctext(ch, payload, perm)
        if t == "multi":
            return "\n".join(_ctext(ch, i, perm) for i in _by_disp(payload, perm))
        if t == "written":
            return esc(payload)
        order = payload["order"]
        return "\n".join("%s ← %s" % (esc(ch[l]["left"]), esc(ch[order[p]]["right"]))
                         for l, p in sorted(payload["pairs"]))
    except Exception:
        return "—"


def correct_text(q, perm=None):
    ch = json.loads(q["choices"])
    acc = json.loads(q["accepted"])
    t = q["type"]
    if t in ("single", "multi"):
        return "\n".join(_ctext(ch, i, perm) for i in _by_disp(acc, perm))
    if t == "written":
        return "\n".join(esc(a) for a in acc[:5]) + ("\n…" if len(acc) > 5 else "")
    return "\n".join("%s ← %s" % (esc(c["left"]), esc(c["right"])) for c in ch)


def result_text(q, payload, ok, perm=None, lang="ar"):
    for lim in (1500, 800, 250):
        parts = [i18n.t("res.ok", lang) if ok else i18n.t("res.wrong", lang),
                 i18n.t("res.your", lang, a=payload_text(q, payload, perm)),
                 i18n.t("res.correct", lang, a=correct_text(q, perm))]
        if q["explanation"]:
            parts.append(i18n.t("res.explain", lang, e=esc(q["explanation"][:lim])))
        txt = "\n\n".join(parts)
        if fits(txt):
            return txt
    return txt


# ------------------------------------------------------------ النطاق
def _like_esc(s):
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def user_answer_rows(uid):
    """آخر إجابة لكل سؤال (ضمن مدة الاحتفاظ) مع تقييمها بالمفتاح الحالي."""
    rows = db.qa("""SELECT a.id AS aid, a.payload, a.answered_at, q.* FROM answers a
                    JOIN questions q ON q.id=a.question_id
                    WHERE a.id IN (SELECT MAX(id) FROM answers WHERE user_id=? GROUP BY question_id)
                    ORDER BY a.id""", (uid,))
    out = []
    for r in rows:
        try:
            p = json.loads(r["payload"])
        except ValueError:
            p = None
        out.append((r, p, is_correct(r, p)))
    return out


def scope_ids(scope, uid):
    k = scope.get("k", "node")
    if k == "node":
        nid = scope.get("n", 0)
        if nid:
            nd = tree.get(nid)
            if not nd or nd["owner_id"] not in (0, uid):
                return []
        if scope.get("own") and nid:
            return [r[0] for r in db.qa("SELECT id FROM questions WHERE active=1 AND node_id=? ORDER BY rowid", (nid,))]
        return tree.subtree_qids(nid)
    if k == "tag":
        pat = '%"' + _like_esc(json.dumps(scope["t"], ensure_ascii=False)[1:-1]) + '"%'
        rows = db.qa("SELECT id, tags FROM questions WHERE active=1 AND owner_id=0 AND tags LIKE ? ESCAPE '\\' ORDER BY rowid", (pat,))
        return [r["id"] for r in rows if scope["t"] in json.loads(r["tags"])]
    if k == "stars":
        return [r[0] for r in db.qa("""SELECT q.id FROM stars s JOIN questions q ON q.id=s.question_id
                                       WHERE s.user_id=? AND q.active=1 AND q.owner_id IN (0, ?)
                                       ORDER BY s.created_at""", (uid, uid))]
    if k == "wrong":
        return [r["id"] for r, p, ok in user_answer_rows(uid) if not ok and r["active"] and r["owner_id"] in (0, uid)]
    if k == "due":
        return learn.due_ids(uid)
    if k == "ids":
        return [i for i in scope["ids"]
                if db.q1("SELECT 1 FROM questions WHERE id=? AND active=1 AND owner_id IN (0, ?)", (i, uid))]
    return []


def scope_desc(scope):
    k = scope.get("k", "node")
    if k == "node":
        p = tree.display_names(scope.get("n", 0)) if scope.get("n") else []
        return (" › ".join(esc(x) for x in p) or "كل الأسئلة") + (" (اللي مباشرة تحته بس)" if scope.get("own") else "")
    return {"tag": "🏷 وسم: " + esc(scope.get("t", "")), "stars": "⭐ أسئلتي المنجّمة",
            "wrong": "❌ أخطائي", "ids": "🔎 نتائج البحث", "due": "🔁 مراجعة اليوم"}.get(k, "")


# ------------------------------------------------------------ روابط
def bot_link(ctx, payload):
    return "https://t.me/%s?start=%s" % (ctx.username or "BOT", payload)


def node_link(ctx, node):
    return bot_link(ctx, "n" + node["code"])


def quiz_link(ctx, quiz):
    return bot_link(ctx, "z" + quiz["code"])


def share_url(link, title=""):
    return "https://t.me/share/url?url=%s&text=%s" % (quote(link, safe=""), quote(title, safe=""))


# ------------------------------------------------------------ عرض السؤال
def ensure_pending(sid, q):
    if q["type"] not in ("multi", "matching"):
        return None
    r = db.q1("SELECT payload FROM pending_choices WHERE session_id=? AND question_id=?", (sid, q["id"]))
    if r:
        return json.loads(r["payload"])
    if q["type"] == "multi":
        p = {"sel": []}
    else:
        n = len(json.loads(q["choices"]))
        order = list(range(n))
        for _ in range(10):
            random.shuffle(order)
            if order != list(range(n)):
                break
        p = {"order": order, "pairs": []}
    db.ex("INSERT OR IGNORE INTO pending_choices(session_id,question_id,payload) VALUES(?,?,?)",
          (sid, q["id"], json.dumps(p)))
    return p


def save_pending(sid, qid, p):
    db.ex("UPDATE pending_choices SET payload=? WHERE session_id=? AND question_id=?",
          (json.dumps(p), sid, qid))


_PAGE = {}  # sid -> (qid, page)


_TAGRE = re.compile(r"<[^>]+>")


def _clip_raw(raw, n):
    raw = str(raw)
    if len(raw) <= n:
        return raw
    raw = raw[:n].rstrip() + " …"
    if raw.count("```") % 2:
        raw += "\n```"
    return raw


def split_prompt(raw, limit):
    """يقسم نص السؤال الخام لأجزاء بحد limit حرف، على حدود سطر/مسافة، ويحافظ على أزواج ```."""
    raw = str(raw)
    limit = max(500, int(limit or 3000))
    if len(raw) <= limit:
        return [raw]
    parts, cur = [], raw
    while len(cur) > limit:
        cut = max(cur.rfind("\n", 0, limit), cur.rfind(" ", 0, limit))
        if cut < limit // 2:
            cut = limit
        parts.append(cur[:cut])
        cur = cur[cut:].lstrip("\n ")
    parts.append(cur)
    out, reopen = [], False
    for p in parts:
        if reopen:
            p = "```\n" + p
        reopen = p.count("```") % 2 == 1
        if reopen:
            p += "\n```"
        out.append(p)
    return out


def _pages(q):
    import settings
    return split_prompt(q["prompt"], settings.get("page_chars"))


def question_text(q, pos, total, pending, perm=None, page=0, lang="ar"):
    ch = json.loads(q["choices"])
    t = q["type"]
    head = i18n.t("qq.head", lang, pos=pos + 1, total=total, path=esc(short(qpath(q), 70)))
    pages = _pages(q)
    page = min(max(page, 0), len(pages) - 1)
    body = render_rich(pages[page])
    if len(pages) > 1:
        head += "\n" + i18n.t("qq.page", lang, i=page + 1, n=len(pages))
        if page < len(pages) - 1:
            return head + "\n\n" + body + "\n\n" + i18n.t("qq.more", lang)
    if t in ("single", "multi"):
        order = perm or list(range(len(ch)))
        extra = "\n".join("%s) %s" % (L[d], esc(ch[o])) for d, o in enumerate(order))
        if t == "multi":
            extra += "\n\n" + i18n.t("qq.multi_hint", lang)
    elif t == "written":
        extra = i18n.t("qq.written_hint", lang)
    else:
        order, pairs = pending["order"], pending["pairs"]
        got = {l: p for l, p in pairs}
        lines = []
        for i, c in enumerate(ch):
            lines.append("%d) %s  ←  %s" % (i + 1, esc(c["left"]), L[got[i]] if i in got else "؟"))
        opts = "\n".join("%s) %s" % (L[p], esc(ch[order[p]]["right"])) for p in range(len(ch)))
        nxt = len(pairs)
        hint = i18n.t("qq.match_pick", lang, n=nxt + 1) if nxt < len(ch) else i18n.t("qq.match_confirm", lang)
        extra = "\n".join(lines) + "\n\n" + opts + "\n\n" + hint
    return head + "\n\n" + body + "\n\n" + extra


def _find(sid, pos, step):
    if step >= 0:
        r = db.q1("""SELECT si.position FROM session_items si JOIN questions q ON q.id=si.question_id
                     WHERE si.session_id=? AND si.position>=? AND q.active=1 ORDER BY si.position LIMIT 1""", (sid, pos))
    else:
        r = db.q1("""SELECT si.position FROM session_items si JOIN questions q ON q.id=si.question_id
                     WHERE si.session_id=? AND si.position<=? AND q.active=1 ORDER BY si.position DESC LIMIT 1""", (sid, pos))
    return r[0] if r else None


def _unanswered(sid):
    return db.q1("""SELECT COUNT(*) FROM session_items si JOIN questions q ON q.id=si.question_id
                    WHERE si.session_id=? AND q.active=1 AND NOT EXISTS
                    (SELECT 1 FROM answers a WHERE a.session_id=si.session_id AND a.question_id=si.question_id)""", (sid,))[0]


def _has_image(qid):
    return db.q1("SELECT 1 FROM question_images WHERE question_id=?", (qid,)) is not None


def render(s, pos):
    """يبني (نص، كيبورد، q) لموضع في الجلسة، وينشئ توكن جديد للعرض ده."""
    sid, uid = s["id"], s["user_id"]
    lang = i18n.lang_of(uid)
    row = db.q1("SELECT question_id, perm FROM session_items WHERE session_id=? AND position=?", (sid, pos))
    q = get_question(row[0])
    perm = json.loads(row[1]) if row[1] else None
    ans = db.q1("SELECT payload FROM answers WHERE session_id=? AND question_id=?", (sid, q["id"]))
    payload = json.loads(ans["payload"]) if ans else None
    pend = ensure_pending(sid, q)
    starred = db.q1("SELECT 1 FROM stars WHERE user_id=? AND question_id=?", (uid, q["id"])) is not None
    instant = s["feedback"] == "instant"
    db.ex("DELETE FROM callback_tokens WHERE session_id=?", (sid,))
    tok = mk_token(uid, sid=sid, qid=q["id"], ttl=TOKEN_TTL)
    ch = json.loads(q["choices"])
    t = q["type"]
    rows = []
    answered = ans is not None
    npg = len(_pages(q))
    pg = 0
    if npg > 1:
        cur = _PAGE.get(sid)
        pg = cur[1] if cur and cur[0] == q["id"] else 0
        pg = min(pg, npg - 1)
    if npg > 1 and pg < npg - 1:
        text = question_text(q, pos, s["total"], pend, perm, pg, lang)
        nv = []
        if pg > 0:
            nv.append(b(i18n.t("qq.part_prev", lang), "pg", tok, pg - 1))
        nv.append(b(i18n.t("qq.part_next", lang), "pg", tok, pg + 1))
        rows.append(nv)
    elif answered and instant:
        res = result_text(q, payload, is_correct(q, payload), perm, lang)
        full = question_text(q, pos, s["total"], pend, perm, pg, lang) + "\n\n" + res
        text = full if fits(full) else (i18n.t("qq.head", lang, pos=pos + 1, total=s["total"], path="") + "\n\n" + res)
        if npg > 1:
            rows.append([b(i18n.t("qq.part_prev", lang), "pg", tok, pg - 1)])
    else:
        text = question_text(q, pos, s["total"], pend, perm, pg, lang)
        if npg > 1:
            rows.append([b(i18n.t("qq.part_prev", lang), "pg", tok, pg - 1)])
        if answered:
            text += i18n.t("qq.chosen", lang, ans=payload_text(q, payload, perm))
    if not (npg > 1 and pg < npg - 1) and not (answered and instant):
        order = perm or list(range(len(ch)))
        if t == "single":
            rows.append([b(("✅ " if answered and payload == o else "") + L[d], "an", tok, d) for d, o in enumerate(order)])
        elif t == "multi":
            sel = set(pend["sel"])
            rows.append([b(("✅ " if o in sel else "") + L[d], "tg", tok, d) for d, o in enumerate(order)])
            rows.append([b(i18n.t("qq.confirm", lang), "cf", tok)])
        elif t == "matching":
            pairs = pend["pairs"]
            used = {p for _, p in pairs}
            if len(pairs) < len(ch):
                rows.append([b(L[p], "mp", tok, p) for p in range(len(ch)) if p not in used])
            else:
                rows.append([b(i18n.t("qq.confirm", lang), "cf", tok)])
            if pairs:
                rows.append([b(i18n.t("qq.reset", lang), "mr", tok)])
    prev_p = _find(sid, pos - 1, -1)
    next_p = _find(sid, pos + 1, 1)
    nav = []
    if prev_p is not None:
        nav.append(b(i18n.t("qq.prev", lang), "pv", tok))
    if next_p is not None:
        nav.append(b(i18n.t("qq.next", lang) if answered else i18n.t("qq.skip", lang), "nx", tok))
    if nav:
        rows.append(nav)
    star_row = [b(i18n.t("qq.star_remove", lang) if starred else i18n.t("qq.star_add", lang), "sr", tok)]
    if q["owner_id"] <= 0:
        star_row.append(b(i18n.t("qq.report", lang), "rp", tok))
    rows.append(star_row)
    left = _unanswered(sid)
    rows.append([b(i18n.t("qq.finish_now", lang) if left == 0 else i18n.t("qq.finish_left", lang, n=left), "st", tok)])
    return text, kb(*rows), q


def _save_msg(sid, col):
    def fn(res):
        with db.shared():
            db.ex("UPDATE sessions SET %s=? WHERE id=?" % col, (res["message_id"], sid))
    return fn


def _photo_job(ctx, chat_id, qid, on_ok=None):
    def fn(client):
        img = db.q1("SELECT * FROM question_images WHERE question_id=?", (qid,))
        if not img:
            return None
        path = config.BASE / img["path"]
        if img["file_id"]:
            try:
                return client.call("sendPhoto", {"chat_id": chat_id, "photo": img["file_id"]})
            except TGError as e:
                if e.code != 400 or "chat" in e.desc.lower() or not path.exists():
                    raise
        if not path.exists():
            return None
        res = client.call("sendPhoto", {"chat_id": chat_id},
                          files={"photo": (path.name, path.read_bytes(), "application/octet-stream")})
        ph = res["photo"][-1]
        with db.shared():
            db.ex("UPDATE question_images SET file_id=?, file_unique_id=? WHERE question_id=?",
                  (ph["file_id"], ph.get("file_unique_id"), qid))
        return res
    ctx.sq.put(Job(fn=fn, chat_id=chat_id, on_ok=on_ok))


def present(ctx, s, pos, ev=None, nav=False, new_msg=False):
    """يعرض الموضع في رسالة الجلسة: تعديل في مكانها، أو رسالة جديدة لو فيه صورة/أول مرة."""
    sid, chat = s["id"], s["chat_id"]
    db.ex("UPDATE sessions SET pos=?, updated_at=? WHERE id=?", (pos, now(), sid))
    s = db.q1("SELECT * FROM sessions WHERE id=?", (sid,))
    text, k, q = render(s, pos)
    old_msg = s["msg_id"]
    if ev is not None and ev.msg_id and ev.chat_id == chat:
        old_msg = ev.msg_id
    has_img = _has_image(q["id"])
    import audio
    has_au = audio.has(q["id"])
    if new_msg or (nav and (has_img or has_au or s["img_msg"] or s["audio_msg"])):
        # الصورة والصوت كل واحد في رسالة وسائط قبل نص السؤال، واتنين بيتشالوا قبل ما ننقل
        for col in ("img_msg", "audio_msg"):
            if s[col]:
                ctx.delete(chat, s[col])
                db.ex("UPDATE sessions SET %s=NULL WHERE id=?" % col, (sid,))
        if has_img:
            _photo_job(ctx, chat, q["id"], on_ok=_save_msg(sid, "img_msg"))
        if has_au:
            audio.job(ctx, chat, q["id"], on_ok=_save_msg(sid, "audio_msg"))
        if old_msg:
            if new_msg:
                ctx.edit_markup(chat, old_msg, None)
            else:
                ctx.delete(chat, old_msg)
        db.ex("UPDATE sessions SET msg_id=NULL WHERE id=?", (sid,))
        ctx.send(chat, text, k, on_ok=_save_msg(sid, "msg_id"))
        return
    if old_msg:
        ctx.edit(chat, old_msg, text, k)
        if old_msg != s["msg_id"]:
            db.ex("UPDATE sessions SET msg_id=? WHERE id=?", (old_msg, sid))
    else:
        ctx.send(chat, text, k, on_ok=_save_msg(sid, "msg_id"))


# ------------------------------------------------------------ الجلسات
def _drop_session_state(sid):
    db.ex("DELETE FROM callback_tokens WHERE session_id=?", (sid,))
    db.ex("DELETE FROM pending_choices WHERE session_id=?", (sid,))


def current_qid(sess):
    r = db.q1("SELECT question_id FROM session_items WHERE session_id=? AND position=?", (sess["id"], sess["pos"]))
    return r[0] if r else None


def _maxq():
    import settings
    return settings.get("max_session_q")


def open_session(uid):
    """م5: الجلسة الفاضية (من غير أسئلة) ما بتتعرضش ولا بتتعرض «كمّل» ليها؛ الصيانة بتقفلها."""
    return db.q1("""SELECT * FROM sessions s WHERE s.user_id=? AND s.status='open'
                    AND EXISTS (SELECT 1 FROM session_items i WHERE i.session_id=s.id)
                    ORDER BY s.created_at DESC LIMIT 1""", (uid,))


def close_empty_sessions():
    """م5: يقفل الجلسات المفتوحة اللي مفيهاش ولا سؤال. بيرجع العدد."""
    n = 0
    for r in db.qa("""SELECT s.id FROM sessions s WHERE s.status='open'
                      AND NOT EXISTS (SELECT 1 FROM session_items i WHERE i.session_id=s.id)"""):
        finalize_session(r[0])
        n += 1
    return n


def _make_perms(ids):
    perms = {}
    for i in range(0, len(ids), 400):
        ch = ids[i:i + 400]
        for r in db.qa("SELECT id, type, choices, shuffle_ok FROM questions WHERE id IN (%s)" % ",".join("?" * len(ch)), ch):
            if r["shuffle_ok"] and r["type"] in ("single", "multi"):
                n = len(json.loads(r["choices"]))
                p = list(range(n))
                for _ in range(8):
                    random.shuffle(p)
                    if p != list(range(n)):
                        break
                perms[r["id"]] = p
    return perms


def finalize_session(sid):
    """يقفل الجلسة: يطبّق التعلم لو وضع (الإجابة في الآخر)، ويسجل محاولة الاختبار. بيتنفذ مرة واحدة."""
    s = db.q1("SELECT * FROM sessions WHERE id=?", (sid,))
    if not s:
        return None
    if s["finalized"]:
        return s
    with db.tx():
        rows = db.qa("""SELECT a.payload, q.* FROM answers a JOIN questions q ON q.id=a.question_id
                        WHERE a.session_id=?""", (sid,))
        results = []
        ok_n = 0
        for r in rows:
            try:
                p = json.loads(r["payload"])
            except ValueError:
                p = None
            ok = is_correct(r, p)
            ok_n += 1 if ok else 0
            results.append((r["id"], ok))
            if s["feedback"] == "end":
                learn.apply_learning(s["user_id"], r, ok, p)
        t = now()
        db.ex("UPDATE sessions SET status='closed', closed_at=?, finalized=1 WHERE id=?", (t, sid))
        _drop_session_state(sid)
        if s["quiz_id"] and rows:      # م4: ما نسجّلش محاولة من غير إجابات
            quizzes.record_attempt(s["quiz_id"], s["user_id"], sid, ok_n, len(rows), s["total"],
                                   max(1, t - (s["created_at"] or t)), results)
    return db.q1("SELECT * FROM sessions WHERE id=?", (sid,))


def finalize_stale():
    """جلسات (الإجابة في الآخر) اللي اتساب فيها أكتر من 24 ساعة: نقفلها وننسب النتيجة."""
    n = 0
    cut = now() - 86400
    for r in db.qa("""SELECT id FROM sessions WHERE status='open' AND feedback='end'
                      AND COALESCE(updated_at, created_at)<?""", (cut,)):
        finalize_session(r[0])
        n += 1
    return n


def start_session(ctx, ev, scope, mode, n=None, quiz=None):
    uid = ev.user_id
    import profileui
    if profileui.ask_if_needed(ctx, ev, {"scope": scope, "mode": mode, "n": n,
                                         "quiz_id": quiz["id"] if quiz is not None else None}, include_optional=True):
        return
    feedback, shuffle_c, quiz_id = "instant", 0, None
    if quiz is not None:
        if quiz["status"] != "open":
            ev.show("🔒 الاختبار ده اتقفل.", kb([b("📋 القائمة", "mn", mk_token(uid), "home")]))
            return
        ids = quizzes.question_ids(quiz)
        feedback, shuffle_c, quiz_id = quiz["feedback"], quiz["shuffle_c"], quiz["id"]
        scope = {"k": "quiz", "z": quiz["id"]}
    else:
        ids = scope_ids(scope, uid)
        if mode == "a":
            done = {r[0] for r in db.qa("SELECT DISTINCT question_id FROM answers WHERE user_id=?", (uid,))}
            ids = [i for i in ids if i not in done]
            random.shuffle(ids)
        elif mode in ("a2", "r", "n"):
            random.shuffle(ids)
            if mode == "r":
                ids = ids[:_maxq()]
            elif mode == "n":
                ids = ids[:max(1, min(int(n or 1), _maxq()))]
    if not ids:
        if mode == "a":
            L = i18n.lang_of(uid)
            ev.show(i18n.t("sess.all_done", L),
                    kb([b(i18n.t("sess.restart", L), "md", mk_token(uid, {"scope": scope}), "a2")],
                       [b(i18n.t("menu.home", L), "mn", mk_token(uid), "home")]))
        else:
            L = i18n.lang_of(uid)
            ev.show(i18n.t("sess.empty", L), kb([b(i18n.t("menu.home", L), "mn", mk_token(uid), "home")]))
        return
    perms = _make_perms(ids) if shuffle_c else {}
    sid = secrets.token_hex(6)
    for old in db.qa("SELECT id, msg_id, chat_id, img_msg, audio_msg FROM sessions "
                     "WHERE user_id=? AND status='open'", (uid,)):
        finalize_session(old["id"])
        if old["msg_id"]:
            ctx.edit_markup(old["chat_id"], old["msg_id"], None)
        for col in ("img_msg", "audio_msg"):
            if old[col]:
                ctx.delete(old["chat_id"], old[col])
    with db.tx() as c:
        c.execute("""INSERT INTO sessions(id,user_id,chat_id,scope,mode,total,pos,status,tag,created_at,updated_at,
                     quiz_id,feedback) VALUES(?,?,?,?,?,?,0,'open',?,?,?,?,?)""",
                  (sid, uid, ev.chat_id, json.dumps(scope, ensure_ascii=False), mode, len(ids),
                   scope.get("t") if scope.get("k") == "tag" else None, now(), now(), quiz_id, feedback))
        c.executemany("INSERT INTO session_items(session_id,position,question_id,perm) VALUES(?,?,?,?)",
                      [(sid, i, q, json.dumps(perms[q]) if q in perms else None) for i, q in enumerate(ids)])
    s = db.q1("SELECT * FROM sessions WHERE id=?", (sid,))
    pos = _find(sid, 0, 1)
    if pos is None:
        ev.send(i18n.t("sess.none", i18n.lang_of(uid)))
        return
    present(ctx, s, pos, ev=None, new_msg=True)


def resume(ctx, ev):
    s = open_session(ev.user_id)
    if not s:
        ev.show(i18n.t("sess.no_active", i18n.lang_of(ev.user_id)),
                kb([b(i18n.t("menu.home", i18n.lang_of(ev.user_id)), "mn", mk_token(ev.user_id), "home")]))
        return
    pos = _find(s["id"], s["pos"], 1)
    if pos is None:
        pos = _find(s["id"], s["pos"], -1)
    if pos is None:
        finalize_session(s["id"])
        ev.send(i18n.t("sess.items_gone", i18n.lang_of(ev.user_id)))
        return
    import profileui
    if profileui.ask_if_needed(ctx, ev, {"sid": s["id"]}, session=s):
        return
    if ev.chat_id != s["chat_id"]:
        db.ex("UPDATE sessions SET chat_id=? WHERE id=?", (ev.chat_id, s["id"]))
        s = db.q1("SELECT * FROM sessions WHERE id=?", (s["id"],))
    present(ctx, s, pos, ev=None, new_msg=True)


def summary_data(s):
    rows = db.qa("""SELECT a.payload, q.* FROM answers a JOIN questions q ON q.id=a.question_id
                    WHERE a.session_id=?""", (s["id"],))
    ok = sum(1 for r in rows if is_correct(r, json.loads(r["payload"])))
    return {"answered": len(rows), "ok": ok, "wrong": len(rows) - ok,
            "skipped": max(0, s["total"] - len(rows))}


def _fmt_dur(sec):
    sec = int(sec or 0)
    return "%d:%02d" % (sec // 60, sec % 60) if sec < 3600 else "%d:%02d:%02d" % (sec // 3600, sec % 3600 // 60, sec % 60)


def summary_text(s, lang="ar"):
    d = summary_data(s)
    pct = int(round(100.0 * d["ok"] / d["answered"])) if d["answered"] else 0
    if s["quiz_id"]:
        z = quizzes.get(s["quiz_id"])
        att = db.q1("SELECT * FROM quiz_attempts WHERE session_id=?", (s["id"],))
        score_pct = int(round(100.0 * d["ok"] / s["total"])) if s["total"] else 0
        lines = [i18n.t("sum.quiz", lang, t=esc(z["title"] if z else "?")),
                 i18n.t("sum.score", lang, s=d["ok"], t=s["total"], p=score_pct),
                 i18n.t("sum.line", lang, ok=d["ok"], w=d["wrong"], sk=d["skipped"]),
                 i18n.t("sum.time", lang, d=_fmt_dur(att["duration"] if att else 0))]
        if att:
            r, n, p = quizzes.rank_of(s["quiz_id"], s["user_id"])
            if att["attempt_no"] == 1:
                line = i18n.t("sum.rank", lang, r=r, n=n)
                if p is not None:
                    line += i18n.t("sum.rank_pct", lang, p=p)
                lines.append(line)
            else:
                lines.append(i18n.t("sum.rank_official", lang, r=r, n=n))
                lines.append(i18n.t("sum.practice", lang))
        return "\n".join(lines)
    return i18n.t("sum.round", lang, a=d["answered"], t=s["total"], ok=d["ok"], p=pct, w=d["wrong"], s=d["skipped"])


def summary_kb(ctx, s):
    uid = s["user_id"]
    L = i18n.lang_of(uid)
    t = mk_token(uid)
    d = summary_data(s)
    rows = []
    bad = d["wrong"] + d["skipped"]
    rv = []
    if bad:
        rv.append(b(i18n.t("sum.review_wrong", L, n=bad), "rv", t, "w%s" % s["id"]))
    if d["answered"]:
        rv.append(b(i18n.t("sum.review_all", L), "rv", t, "a%s" % s["id"]))
    if rv:
        rows.append(rv)
    if s["quiz_id"]:
        z = quizzes.get(s["quiz_id"])
        rows.append([b("🏆 المتصدرين", "qz", t, "l%d" % s["quiz_id"]), b("🔁 حاول مجدداً", "qz", t, "s%d" % s["quiz_id"])])
        if z:
            rows.append([urlb("📤 شارك الاختبار", share_url(quiz_link(ctx, z), z["title"]))])
    rows.append([b("📋 القائمة", "mn", t, "home"), b("❌ أخطائي", "mn", t, "wrong")])
    return kb(*rows)


def finish(ctx, ev, s):
    s = finalize_session(s["id"])
    for col in ("img_msg", "audio_msg"):
        if s[col]:
            ctx.delete(s["chat_id"], s[col])
    txt, k = summary_text(s, i18n.lang_of(s["user_id"])), summary_kb(ctx, s)
    if ev.msg_id and ev.chat_id == s["chat_id"]:
        ctx.edit(s["chat_id"], ev.msg_id, txt, k)
    else:
        ctx.send(s["chat_id"], txt, k)
    db.ex("UPDATE sessions SET msg_id=NULL, img_msg=NULL, audio_msg=NULL WHERE id=?", (s["id"],))


# ------------------------------------------------------------ الأزرار داخل الجلسة
def on_session_action(ctx, ev, action, trow, extra):
    sid, qid = trow["session_id"], trow["qid"]
    s = db.q1("SELECT * FROM sessions WHERE id=?", (sid,))
    if not s or s["status"] != "open" or s["user_id"] != ev.user_id or current_qid(s) != qid:
        ev.answer("الزرار ده قديم، افتح السؤال تاني")
        return
    q = get_question(qid)
    if not q:
        ev.answer("الزرار ده قديم، افتح السؤال تاني")
        return
    if ev.msg_id and ev.private and ev.chat_id == s["chat_id"] and s["msg_id"] != ev.msg_id:
        db.ex("UPDATE sessions SET msg_id=? WHERE id=?", (ev.msg_id, sid))
        s = db.q1("SELECT * FROM sessions WHERE id=?", (sid,))
    if action in ("an", "tg", "cf", "mp", "mr"):
        import profileui
        if profileui.ask_if_needed(ctx, ev, {"sid": sid}, session=s):
            ev.answer()
            return
    pos = s["pos"]
    prow = db.q1("SELECT perm FROM session_items WHERE session_id=? AND position=?", (sid, pos))
    perm = json.loads(prow[0]) if prow and prow[0] else None
    if action == "st":
        ev.answer()
        left = _unanswered(sid)
        if left and extra != "y":
            t = mk_token(ev.user_id, sid=sid, qid=qid, ttl=TOKEN_TTL)
            _l = i18n.lang_of(ev.user_id)
            ev.show(i18n.t("sess.finish_q", _l, n=left),
                    kb([b(i18n.t("sess.finish_yes", _l), "st", t, "y"), b(i18n.t("sess.cont_btn", _l), "bk", t)]))
            return
        finish(ctx, ev, s)
        return
    if action == "bk":
        ev.answer()
        present(ctx, s, pos, ev)
        return
    if action == "pg":
        ev.answer()
        try:
            n = int(extra)
        except (TypeError, ValueError):
            n = 0
        _PAGE[sid] = (qid, max(0, n))
        present(ctx, s, pos, ev)
        return
    if action in ("nx", "sk", "pv"):
        ev.answer()
        p = _find(sid, pos + 1, 1) if action in ("nx", "sk") else _find(sid, pos - 1, -1)
        if p is None:
            if action == "pv":
                return
            t = mk_token(ev.user_id, sid=sid, qid=qid, ttl=TOKEN_TTL)
            left = _unanswered(sid)
            if left == 0:
                finish(ctx, ev, s)
            else:
                _l = i18n.lang_of(ev.user_id)
                ev.show(i18n.t("sess.last_q", _l, n=left),
                        kb([b(i18n.t("sess.finish_yes", _l), "st", t, "y"), b(i18n.t("sess.back_btn", _l), "bk", t)]))
            return
        present(ctx, s, p, ev, nav=True)
        return
    if action == "sr":
        ev.answer()
        with db.tx():
            if db.q1("SELECT 1 FROM stars WHERE user_id=? AND question_id=?", (ev.user_id, qid)):
                db.ex("DELETE FROM stars WHERE user_id=? AND question_id=?", (ev.user_id, qid))
            else:
                db.ex("INSERT OR IGNORE INTO stars(user_id,question_id,created_at) VALUES(?,?,?)", (ev.user_id, qid, now()))
        present(ctx, s, pos, ev)
        return
    if action == "rp":
        ev.answer()
        ctx.set_state(ev.user_id, "rep", ev.chat_id, qid=qid)
        ev.send(i18n.t("rp.prompt", i18n.lang_of(ev.user_id)))
        return
    instant = s["feedback"] == "instant"
    answered = db.q1("SELECT 1 FROM answers WHERE session_id=? AND question_id=?", (sid, qid)) is not None
    if answered and instant:
        ev.answer(i18n.t("sess.already", i18n.lang_of(ev.user_id)))
        return
    t = q["type"]
    n = len(json.loads(q["choices"]))
    order = perm or list(range(n))
    if action == "an" and t == "single":
        d = _int(extra)
        if d is None or not 0 <= d < n:
            ev.answer("الزرار ده قديم، افتح السؤال تاني")
            return
        ev.answer()
        record_answer(ctx, ev, s, q, order[d])
        return
    pend = ensure_pending(sid, q)
    if action == "tg" and t == "multi":
        d = _int(extra)
        if d is None or not 0 <= d < n:
            ev.answer("الزرار ده قديم، افتح السؤال تاني")
            return
        ev.answer()
        sel = set(pend["sel"])
        sel ^= {order[d]}
        pend["sel"] = sorted(sel)
        save_pending(sid, qid, pend)
        present(ctx, s, pos, ev)
        return
    if action == "mp" and t == "matching":
        p = _int(extra)
        used = {x[1] for x in pend["pairs"]}
        if p is None or not 0 <= p < n or p in used or len(pend["pairs"]) >= n:
            ev.answer("الزرار ده قديم، افتح السؤال تاني")
            return
        ev.answer()
        pend["pairs"].append([len(pend["pairs"]), p])
        save_pending(sid, qid, pend)
        present(ctx, s, pos, ev)
        return
    if action == "mr" and t == "matching":
        ev.answer()
        pend["pairs"] = []
        save_pending(sid, qid, pend)
        present(ctx, s, pos, ev)
        return
    if action == "cf":
        if t == "multi":
            if not pend["sel"]:
                ev.answer("اختار إجابة واحدة على الأقل", True)
                return
            ev.answer()
            record_answer(ctx, ev, s, q, sorted(pend["sel"]))
            return
        if t == "matching":
            if len(pend["pairs"]) != n:
                ev.answer("كمّل التوصيل الأول", True)
                return
            ev.answer()
            record_answer(ctx, ev, s, q, {"order": pend["order"], "pairs": pend["pairs"]})
            return
    ev.answer("الزرار ده قديم، افتح السؤال تاني")


def record_answer(ctx, ev, s, q, payload):
    """م9: محاولة تانية بعد ثانية لو القاعدة مقفولة (OperationalError)، وبعدها رسالة للطالب."""
    for attempt in (0, 1):
        try:
            return _record_answer_once(ctx, ev, s, q, payload)
        except sqlite3.OperationalError:
            logging.getLogger("bot").warning("record_answer: database busy (attempt %d)", attempt + 1)
            if attempt == 0:
                time.sleep(1)
    try:
        ev.answer("السيرفر مشغول لحظة، دوس على إجابتك تاني", True)
    except Exception:
        pass


def _record_answer_once(ctx, ev, s, q, payload):
    """تسجيل الإجابة وإعادة عرض نفس الرسالة (بالنتيجة لو الوضع فوري)."""
    ok = is_correct(q, payload)
    instant = s["feedback"] == "instant"
    try:
        with db.tx():
            existing = db.q1("SELECT 1 FROM answers WHERE session_id=? AND question_id=?", (s["id"], q["id"])) is not None
            if existing:
                if instant:
                    return
                db.ex("UPDATE answers SET payload=?, answered_at=? WHERE session_id=? AND question_id=?",
                      (json.dumps(payload, ensure_ascii=False), now(), s["id"], q["id"]))
            else:
                db.ex("INSERT INTO answers(user_id,question_id,session_id,payload,answered_at) VALUES(?,?,?,?,?)",
                      (s["user_id"], q["id"], s["id"], json.dumps(payload, ensure_ascii=False), now()))
                learn.touch_activity(s["user_id"])
            if instant:
                learn.apply_learning(s["user_id"], q, ok, payload)
    except sqlite3.IntegrityError:
        return
    s = db.q1("SELECT * FROM sessions WHERE id=?", (s["id"],))
    present(ctx, s, s["pos"], ev)


def handle_written_text(ctx, ev, text):
    """نص عادي أثناء سؤال written. يرجع True لو اتعامل معاه."""
    s = open_session(ev.user_id)
    if not s or s["chat_id"] != ev.chat_id:
        return False
    qid = current_qid(s)
    q = get_question(qid) if qid else None
    if not q or q["type"] != "written":
        return False
    if s["feedback"] == "instant" and db.q1("SELECT 1 FROM answers WHERE session_id=? AND question_id=?", (s["id"], qid)):
        return False
    import profileui
    if profileui.ask_if_needed(ctx, ev, {"sid": s["id"]}, session=s):
        return True
    if len(text) > 500:
        ev.send("الإجابة أطول من 500 حرف. اختصرها.")
        return True
    record_answer(ctx, ev, s, q, text)
    return True


# ------------------------------------------------------------ المراجعة (بعد الجولة)
def _review_items(sid, which):
    out = []
    rows = db.qa("""SELECT si.question_id, a.payload FROM session_items si
                    JOIN questions q ON q.id=si.question_id
                    LEFT JOIN answers a ON a.session_id=si.session_id AND a.question_id=si.question_id
                    WHERE si.session_id=? AND q.active=1 ORDER BY si.position""", (sid,))
    for r in rows:
        if which == "a" or r["payload"] is None:
            out.append(r["question_id"])
        elif not is_correct(get_question(r["question_id"]), json.loads(r["payload"])):
            out.append(r["question_id"])
    return out


def review_start(ctx, ev, sid, which):
    s = db.q1("SELECT * FROM sessions WHERE id=? AND user_id=?", (sid, ev.user_id))
    if not s:
        ev.send("الجولة دي اتمسحت لأن مدة الاحتفاظ بالإجابات خلصت.")
        return
    items = _review_items(sid, which)
    if not items:
        ev.show("مفيش حاجة تتراجع، كله تمام 👌", kb([b("📋 القائمة", "mn", mk_token(ev.user_id), "home")]))
        return
    review_screen(ctx, ev, {"sid": sid, "items": items, "i": 0})


def review_screen(ctx, ev, data, i=None):
    i = data["i"] if i is None else i
    items = data["items"]
    i = max(0, min(i, len(items) - 1))
    data["i"] = i
    qid = items[i]
    q = get_question(qid)
    if not q:
        ev.show(i18n.t("rvw.deleted", i18n.lang_of(ev.user_id)), kb([b(i18n.t("menu.home", i18n.lang_of(ev.user_id)), "mn", mk_token(ev.user_id), "home")]))
        return
    sid = data["sid"]
    it = db.q1("SELECT perm FROM session_items WHERE session_id=? AND question_id=?", (sid, qid))
    perm = json.loads(it[0]) if it and it[0] else None
    ans = db.q1("SELECT payload FROM answers WHERE session_id=? AND question_id=?", (sid, qid))
    ch = json.loads(q["choices"])
    _l = i18n.lang_of(ev.user_id)
    parts = [i18n.t("rvw.head", _l, i=i + 1, n=len(items), path=esc(short(qpath(q), 60))), render_rich(_clip_raw(q["prompt"], 1800))]
    if q["type"] in ("single", "multi"):
        order = perm or list(range(len(ch)))
        parts.append("\n".join("%s) %s" % (L[d], esc(ch[o])) for d, o in enumerate(order)))
    if _has_image(qid):
        parts.append(i18n.t("rvw.img_note", _l))
    if ans is None:
        parts.append(i18n.t("rvw.skipped", _l))
        parts.append("<b>الإجابة الصحيحة:</b>\n" + correct_text(q, perm))
        if q["explanation"]:
            parts.append("💡 " + esc(q["explanation"][:800]))
    else:
        payload = json.loads(ans["payload"])
        parts.append(result_text(q, payload, is_correct(q, payload), perm))
    text = "\n\n".join(parts)
    if not fits(text):
        # نقص الخام قبل التهريب بدل قص HTML (كان ممكن يقطع وسم فيرفضه تليجرام)
        parts[1] = esc(_clip_raw(q["prompt"], 600).replace("```", ""))
        text = "\n\n".join(parts)
        if not fits(text):
            text = text.replace("<pre>", "").replace("</pre>", "")
            text = html.escape(html.unescape(_TAGRE.sub("", text)))[:3900]
    t = mk_token(ev.user_id, data)
    starred = db.q1("SELECT 1 FROM stars WHERE user_id=? AND question_id=?", (ev.user_id, qid)) is not None
    nav = []
    if i > 0:
        nav.append(b(i18n.t("qq.prev", _l), "rv", t, "p"))
    if i < len(items) - 1:
        nav.append(b(i18n.t("qq.next", _l), "rv", t, "n"))
    ev.show(text, kb(nav, [b(i18n.t("qq.star_remove", _l) if starred else i18n.t("qq.star_add", _l), "rv", t, "s")],
                     [b(i18n.t("menu.home", _l), "mn", t, "home")]))


# ------------------------------------------------------------ القائمة والتنقل
def _back_row(ev):
    return [b(i18n.t("menu.home", i18n.lang_of(ev.user_id)), "mn", mk_token(ev.user_id), "home")]


def main_menu(ctx, ev):
    """2.7.0: القايمة الرئيسية = 4 أزرار ثابتة + الخانة الخامسة الديناميكية (أدمن > جولة مفتوحة > حسابي).
    عمرك ما تشوف أكتر من 5. لو الخانة الخامسة مشغولة، «حسابي» بيظهر جوه «مراجعتي»."""
    n = db.q1("SELECT COUNT(*) FROM questions WHERE active=1 AND owner_id=0")[0]
    uid = ev.user_id
    L = i18n.lang_of(uid)
    t = mk_token(uid)
    nq = len(quizzes.open_quizzes(50))
    due = learn.due_count(uid)
    sess = open_session(uid)
    rows = [[b(i18n.t("menu.questions", L), "mn", t, "qs"), b(i18n.t("menu.review", L), "mn", t, "rv")],
            [b(i18n.t("menu.quizzes_n", L, n=nq) if nq else i18n.t("menu.quizzes", L), "mn", t, "quizzes"),
             b(i18n.t("menu.library", L), "mn", t, "lib")]]
    if ev.private and db.is_admin(uid):
        rows.append([b(i18n.t("menu.admin", L), "ad", t, "pn")])
    elif sess:
        rows.append([b(i18n.t("menu.cont", L), "mn", t, "cont")])
    else:
        rows.append([b(i18n.t("menu.me", L), "mn", t, "me")])
    streak, _best = learn.user_streak(uid)
    extra = (i18n.t("menu.streak", L, n=streak) if streak else "") + \
        (i18n.t("menu.due_line", L, n=due) if due else "")
    txt = i18n.t("menu.hello", L, name=esc(ev.name or ""), n=n, extra=extra, ret=retention_days())
    if not n:
        txt = i18n.t("menu.empty", L)
    ev.show(txt, kb(*rows))


# ------------------------------------------------ شاشات القايمة الفرعية (شجرة المنيو)
def _menu_questions(ctx, ev):
    """📚 الأسئلة: تصفّح الشجرة، الوسوم، البحث، البنك الخاص."""
    uid = ev.user_id
    L = i18n.lang_of(uid)
    t = mk_token(uid)
    mine = db.q1("SELECT COUNT(*) FROM questions WHERE owner_id=?", (uid,))[0]
    rows = [[b(i18n.t("q.browse", L), "mn", t, "mod"), b(i18n.t("q.by_tag", L), "mn", t, "tag")],
            [b(i18n.t("q.search", L), "mn", t, "search"), b(i18n.t("q.mybank", L, n=mine), "su", t, "home")]]
    rows.append(_back_row(ev))
    ev.show(i18n.t("q.title", L), kb(*rows))


def _menu_review(ctx, ev):
    """🔁 مراجعتي: مراجعة اليوم، أخطائي، نجومي، كمّل الجولة، راجع آخر جولة."""
    uid = ev.user_id
    L = i18n.lang_of(uid)
    t = mk_token(uid)
    due = learn.due_count(uid)
    rows = [[b(i18n.t("rv.today_n", L, n=due) if due else i18n.t("rv.today", L), "mn", t, "due"),
             b(i18n.t("rv.wrong", L), "mn", t, "wrong")],
            [b(i18n.t("rv.stars", L), "mn", t, "star")]]
    if open_session(uid):
        rows.append([b(i18n.t("menu.cont", L), "mn", t, "cont")])
    last = db.q1("""SELECT s.id FROM sessions s WHERE s.user_id=? AND s.status='closed' AND s.finalized=1
                    AND EXISTS (SELECT 1 FROM answers a WHERE a.session_id=s.id)
                    ORDER BY s.closed_at DESC LIMIT 1""", (uid,))
    if last:
        rows.append([b(i18n.t("rv.last", L), "rv", t, "a%s" % last["id"])])
    # «حسابي» موجود هنا دايماً: لو الخانة الخامسة في القايمة مشغولة (لوحة الأدمن أو كمّل الجولة) يوصل له من هنا
    rows.append([b(i18n.t("menu.me", L), "mn", t, "me")])
    rows.append(_back_row(ev))
    txt = i18n.t("rv.title", L)
    if due:
        txt += i18n.t("rv.due_note", L, n=due)
    ev.show(txt, kb(*rows))


def _menu_account(ctx, ev):
    """📊 حسابي: الإحصائيات، المتصدرين، التفضيلات، الويب، التنزيل، المسح."""
    uid = ev.user_id
    L = i18n.lang_of(uid)
    t = mk_token(uid)
    rows = [[b(i18n.t("me.stats", L), "mn", t, "stats"), b(i18n.t("me.board", L), "lb", t, "s")],
            [b(i18n.t("me.prefs", L), "pf", t, "")]]
    import web
    if web.available(ctx):
        rows.append([b(i18n.t("me.web", L), "mn", t, "web")])
    rows.append([b(i18n.t("me.dl", L), "mn", t, "dl"), b(i18n.t("me.clear", L), "mn", t, "clr")])
    rows.append(_back_row(ev))
    ev.show(i18n.t("me.title", L), kb(*rows))


def node_screen(ctx, ev, nid, page=0):
    uid = ev.user_id
    L = i18n.lang_of(uid)
    node = tree.get(nid) if nid else None
    if nid and not node:
        main_menu(ctx, ev)
        return
    is_adm = db.is_admin(uid)
    # الطالب مابيشوفش الفروع الفاضية. الأدمن بيشوفها كلها بعلامة (0) عشان فرع جديد ما "يختفيش".
    kids = [k for k in tree.children(nid) if k["cnt"] > 0 or is_adm]
    own = db.q1("SELECT COUNT(*) FROM questions WHERE active=1 AND node_id=?", (nid,))[0] if nid else 0
    if not kids and not own:
        back = [b(i18n.t("menu.back", L), "nv", mk_token(uid, {"n": nid}), "back")] if nid else []
        ev.show(i18n.t("node.empty", L), kb(back + _back_row(ev)))
        return
    if not kids:
        mode_screen(ctx, ev, {"k": "node", "n": nid})
        return
    # ملحوظة: مفيش نزول تلقائي للابن الوحيد. كان بيخلّي زرار «رجوع» يرجع لنفس الشاشة.
    tok = mk_token(uid, {"n": nid})
    rows = []
    for k in kids[page * PAGE:(page + 1) * PAGE]:
        m, seen, tot = learn.mastery(uid, k["id"], k["cnt"])
        suffix = i18n.t("nv.mastery", L, p=int(100.0 * m / tot)) if seen and tot else ""
        if not k["cnt"]:
            suffix = i18n.t("nv.empty_adm", L) if not tree.count_subtree(k["id"], active_only=False) else i18n.t("nv.closed_adm", L)
        has_kids = db.q1("SELECT 1 FROM nodes WHERE parent_id=?", (k["id"],)) is not None
        icon = "📂" if has_kids else KIND_ICON.get(k["kind"], "📄")
        rows.append([b("%s %s (%d)%s" % (icon, k["name"], k["cnt"], suffix), "nv", tok, "c%d" % k["id"])])
    nav = []
    if page > 0:
        nav.append(b("◀️", "nv", tok, "pg%d" % (page - 1)))
    if (page + 1) * PAGE < len(kids):
        nav.append(b("▶️", "nv", tok, "pg%d" % (page + 1)))
    if nav:
        rows.append(nav)
    total_here = tree.count_subtree(nid)
    if total_here:
        rows.append([b(i18n.t("node.all", L, n=total_here), "nv", tok, "all")])
    if own:
        rows.append([b(i18n.t("node.own", L, n=own), "nv", tok, "own")])
    last = []
    if node and node["owner_id"] == 0:
        last.append(b(i18n.t("node.share", L), "nv", tok, "ln"))
    last.append(b(i18n.t("menu.back", L), "nv", tok, "back"))
    rows.append(last)
    path = " › ".join(esc(x) for x in tree.display_names(nid)) if nid else i18n.t("node.root_path", L)
    if node and node["owner_id"] and not tree.display_names(nid):
        path = i18n.t("node.bank_path", L)
    ev.show(i18n.t("node.pick", L, path=path), kb(*rows))


def mode_screen(ctx, ev, scope):
    L = i18n.lang_of(ev.user_id)
    ids = scope_ids(scope, ev.user_id)
    n = len(ids)
    if not n:
        ev.show(i18n.t("mode.empty", L, w=scope_desc(scope)), kb(_back_row(ev)))
        return
    tok = mk_token(ev.user_id, {"scope": scope})
    rows = [[b(i18n.t("mode.ordered", L), "md", tok, "o"), b(i18n.t("mode.random", L), "md", tok, "r")],
            [b(i18n.t("mode.fixed_n", L), "md", tok, "n")]]
    import pdfbot
    if pdfbot.available():
        rows.insert(1, [b(i18n.t("mode.pdf_answers", L), "md", tok, "pa"), b(i18n.t("mode.pdf_questions", L), "md", tok, "pq")])
    txt = i18n.t("mode.count", L, w=scope_desc(scope), n=n)
    if solve_all_allowed(ev.user_id):
        done = {r[0] for r in db.qa("SELECT DISTINCT question_id FROM answers WHERE user_id=?", (ev.user_id,))}
        left = sum(1 for i in ids if i not in done)
        rows.append([b(i18n.t("mode.unsolved", L, n=left), "md", tok, "a")])
    foot = []
    node = tree.get(scope["n"]) if scope.get("k") == "node" and scope.get("n") else None
    if node:
        if node["owner_id"] == 0:
            foot.append(b(i18n.t("node.share", L), "md", tok, "ln"))
        back = {"bank": 1} if (node["owner_id"] and not node["parent_id"]) else {"n": node["parent_id"]}
        foot.append(b(i18n.t("menu.back", L), "nv", mk_token(ev.user_id, back), "reload"))
    foot.append(b(i18n.t("menu.home", L), "mn", tok, "home"))
    rows.append(foot)
    ev.show(txt, kb(*rows))


def share_node(ctx, ev, nid):
    node = tree.get(nid)
    if not node or node["owner_id"] != 0:
        return
    L = i18n.lang_of(ev.user_id)
    link = node_link(ctx, node)
    title = " › ".join(tree.names(nid))
    ev.send(i18n.t("share.link", L, t=esc(title), url=link),
            kb([urlb(i18n.t("share.btn", L), share_url(link, title))]))


def on_nav(ctx, ev, action, trow, extra):
    data = json.loads(trow["data"]) if trow["data"] else {}
    uid = ev.user_id
    ev.answer()
    if action == "prq":
        import profileui
        profileui.on_button(ctx, ev, extra)
    elif action == "su":
        import mybank
        mybank.on_action(ctx, ev, extra, data)
    elif action == "mn":
        _on_menu(ctx, ev, extra)
    elif action == "nv":
        nid = data.get("n", 0)
        if data.get("bank"):
            import mybank
            mybank.bank_screen(ctx, ev)
            return
        if extra == "reload":
            node_screen(ctx, ev, nid)
        elif extra.startswith("pg"):
            node_screen(ctx, ev, nid, _int(extra[2:]) or 0)
        elif extra == "all":
            mode_screen(ctx, ev, {"k": "node", "n": nid})
        elif extra == "own":
            mode_screen(ctx, ev, {"k": "node", "n": nid, "own": 1})
        elif extra == "ln":
            share_node(ctx, ev, nid)
        elif extra == "back":
            node = tree.get(nid) if nid else None
            if not node:
                main_menu(ctx, ev)
            elif node["owner_id"] and not node["parent_id"]:
                import mybank
                mybank.bank_screen(ctx, ev)
            else:
                node_screen(ctx, ev, node["parent_id"])
        elif extra.startswith("c"):
            cid = _int(extra[1:])
            c = tree.get(cid) if cid else None
            if c and c["parent_id"] == nid:
                node_screen(ctx, ev, cid)
    elif action == "md":
        scope = data["scope"]
        if extra == "n":
            ctx.set_state(uid, "cnt", ev.chat_id, scope=scope)
            tk = mk_token(uid, {"scope": scope})
            ev.show("اكتب عدد الأسئلة اللي عايزها (من 1 لـ %d) أو اختار من تحت:" % max(1, min(_maxq(), len(scope_ids(scope, uid)))),
                    kb([b("10", "ct", tk, 10), b("25", "ct", tk, 25), b("50", "ct", tk, 50)]))
        elif extra == "ln":
            share_node(ctx, ev, scope.get("n", 0))
        elif extra in ("o", "r", "a", "a2"):
            if extra in ("a", "a2") and not solve_all_allowed(uid):
                return
            start_session(ctx, ev, scope, extra)
        elif extra == "pdfback":
            mode_screen(ctx, ev, scope)
        elif extra in ("pa", "pq"):
            import pdfbot
            pdfbot.count_screen(ctx, ev, scope, extra == "pa")
    elif action == "pn":
        import pdfbot
        pdfbot.request(ctx, ev, data["scope"], data.get("pdf") == "a", _int(extra) or 0)
    elif action == "ct":
        n = _int(extra)
        if n and n > 0:
            ctx.clear_state(uid)
            start_session(ctx, ev, data["scope"], "n", n)
    elif action == "cl":
        if extra == "y":
            db.ex("DELETE FROM answers WHERE user_id=?", (uid,))
            ev.show(i18n.t("sess.cleared", i18n.lang_of(uid)), kb(_back_row(ev)))
        else:
            main_menu(ctx, ev)
    elif action == "rv":
        _on_review(ctx, ev, data, extra)
    elif action == "qz":
        _on_quiz(ctx, ev, extra)
    elif action == "pf":
        _on_prefs(ctx, ev, extra)
    elif action == "lb":
        streak_board(ctx, ev)
    elif action == "lib":
        import library
        library.on_action(ctx, ev, json.loads(trow["data"]) if trow["data"] else {}, extra)


def _on_review(ctx, ev, data, extra):
    if "items" not in data:
        if extra and extra[0] in "wa" and len(extra) > 1:
            review_start(ctx, ev, extra[1:], extra[0])
        return
    i = data["i"]
    if extra == "n":
        review_screen(ctx, ev, data, i + 1)
    elif extra == "p":
        review_screen(ctx, ev, data, i - 1)
    elif extra == "s":
        qid = data["items"][i]
        with db.tx():
            if db.q1("SELECT 1 FROM stars WHERE user_id=? AND question_id=?", (ev.user_id, qid)):
                db.ex("DELETE FROM stars WHERE user_id=? AND question_id=?", (ev.user_id, qid))
            else:
                db.ex("INSERT OR IGNORE INTO stars(user_id,question_id,created_at) VALUES(?,?,?)", (ev.user_id, qid, now()))
        review_screen(ctx, ev, data, i)


def _on_menu(ctx, ev, key):
    uid = ev.user_id
    L = i18n.lang_of(uid)
    if key == "cx":
        ctx.clear_state(uid)
        ev.send(i18n.t("sess.stop", L))
        main_menu(ctx, ev)
    elif key == "home":
        main_menu(ctx, ev)
    elif key == "qs":
        _menu_questions(ctx, ev)
    elif key == "rv":
        _menu_review(ctx, ev)
    elif key == "me":
        _menu_account(ctx, ev)
    elif key == "mod":
        node_screen(ctx, ev, 0)
    elif key == "tag":
        tags = {}
        for r in db.qa("SELECT tags FROM questions WHERE active=1 AND owner_id=0"):
            for t in json.loads(r["tags"]):
                tags[t] = tags.get(t, 0) + 1
        if not tags:
            ev.show(i18n.t("tag.none", L), kb(_back_row(ev)))
            return
        names = sorted(tags)[:40]
        tok = mk_token(uid, {"o": names, "tags": True})
        rows = [[b("%s (%d)" % (n, tags[n]), "tp", tok, i)] for i, n in enumerate(names)]
        rows.append([b(i18n.t("menu.back", L), "mn", tok, "home")])
        ev.show(i18n.t("tag.title", L), kb(*rows))
    elif key == "star":
        mode_screen(ctx, ev, {"k": "stars"})
    elif key == "wrong":
        mode_screen(ctx, ev, {"k": "wrong"})
    elif key == "due":
        if learn.due_count(uid) == 0:
            ev.show(i18n.t("rv.due_zero", L), kb(_back_row(ev)))
            return
        start_session(ctx, ev, {"k": "due"}, "o")
    elif key == "quizzes":
        quiz_list(ctx, ev)
    elif key.startswith("qzp"):
        quiz_list(ctx, ev, _int(key[3:]) or 0)
    elif key == "lib":
        import library
        library.screen(ctx, ev)
    elif key == "search":
        ctx.set_state(uid, "srch", ev.chat_id)
        ev.send(i18n.t("srch.prompt", L))
    elif key == "stats":
        stats(ctx, ev)
    elif key == "cont":
        resume(ctx, ev)
    elif key == "clr":
        tk = mk_token(uid)
        ev.show(i18n.t("sess.clear_q", L),
                kb([b(i18n.t("sess.clear_yes", L), "cl", tk, "y"), b(i18n.t("sess.cancel", L), "cl", tk, "n")]))
    elif key == "dl":
        send_progress(ctx, ev)
    elif key == "web":
        import web
        web.send_link(ctx, ev)


def on_tag_pick(ctx, ev, trow, extra):
    ev.answer()
    data = json.loads(trow["data"])
    i = _int(extra)
    if i is not None and 0 <= i < len(data["o"]):
        mode_screen(ctx, ev, {"k": "tag", "t": data["o"][i]})


# ------------------------------------------------------------ الاختبارات (جانب الطالب)
QZ_PAGE = 6


def quiz_list(ctx, ev, page=0):
    """2.7.0: قايمة الاختبارات متقسم صفحات (6 في الصفحة) عشان الشاشة ماتبقاش مرصوصة."""
    L = i18n.lang_of(ev.user_id)
    qs = quizzes.open_quizzes(50)
    t = mk_token(ev.user_id)
    if not qs:
        ev.show(i18n.t("qz.none", L), kb(_back_row(ev)))
        return
    page = max(0, min(page, (len(qs) - 1) // QZ_PAGE))
    rows = [[b("📝 %s" % z["title"], "qz", t, "i%d" % z["id"])] for z in qs[page * QZ_PAGE:(page + 1) * QZ_PAGE]]
    nav = []
    if page > 0:
        nav.append(b("◀️", "mn", t, "qzp%d" % (page - 1)))
    if (page + 1) * QZ_PAGE < len(qs):
        nav.append(b("▶️", "mn", t, "qzp%d" % (page + 1)))
    if nav:
        rows.append(nav)
    rows.append(_back_row(ev))
    ev.show(i18n.t("qz.title", L, n=len(qs)), kb(*rows))


def quiz_intro(ctx, ev, z):
    uid = ev.user_id
    L = i18n.lang_of(uid)
    t = mk_token(uid)
    n = len(json.loads(z["qids"]))
    mine = quizzes.attempts_of(z["id"], uid)
    txt = ["📝 <b>%s</b>" % esc(z["title"]), i18n.t("qz.n_q", L, n=n),
           i18n.t("qz.fb_instant", L) if z["feedback"] == "instant" else i18n.t("qz.fb_end", L)]
    if z["feedback"] == "end":
        txt.append(i18n.t("qz.can_change", L))
    if mine:
        r, tot, _p = quizzes.rank_of(z["id"], uid)
        txt.append(i18n.t("qz.first_try", L, s=mine[0]["score"], t=mine[0]["total"], r=r, n=tot))
        txt.append(i18n.t("qz.first_try_note", L))
    if z["status"] != "open":
        txt.append(i18n.t("qz.closed", L))
    rows = []
    if z["status"] == "open":
        rows.append([b(i18n.t("qz.try_again", L) if mine else i18n.t("qz.start", L), "qz", t, "s%d" % z["id"])])
    rows.append([b(i18n.t("qz.board_btn", L), "qz", t, "l%d" % z["id"])])
    rows.append([urlb(i18n.t("qz.share", L), share_url(quiz_link(ctx, z), z["title"]))])
    rows.append([b(i18n.t("menu.home", L), "mn", t, "home")])
    ev.show("\n".join(txt), kb(*rows))


def _on_quiz(ctx, ev, extra):
    kind, zid = extra[:1], _int(extra[1:])
    z = quizzes.get(zid) if zid else None
    if not z:
        ev.show(i18n.t("qz.missing", i18n.lang_of(ev.user_id)), kb(_back_row(ev)))
        return
    if kind == "i":
        quiz_intro(ctx, ev, z)
    elif kind == "s":
        start_session(ctx, ev, {}, "q", quiz=z)
    elif kind == "l":
        quiz_board(ctx, ev, z)


def _name_for(row_name, show, uid, me):
    return i18n.t("name.me", i18n.lang_of(me)) if uid == me else learn.display_name(row_name, show)


def need_name_consent(ctx, ev, then):
    """لو الطالب لسه ما اختارش: نسأله قبل ما يظهر اسمه في أي لوحة. يرجع True لو لازم نوقف."""
    if learn.get_prefs(ev.user_id)["show_name"] is not None:
        return False
    L = i18n.lang_of(ev.user_id)
    t = mk_token(ev.user_id)
    ev.show(i18n.t("cons.ask", L, n=esc(ev.name or "")),
            kb([b(i18n.t("cons.yes", L), "pf", t, "nm1:" + then)], [b(i18n.t("cons.no", L), "pf", t, "nm0:" + then)]))
    return True


def quiz_board(ctx, ev, z):
    if need_name_consent(ctx, ev, "l%d" % z["id"]):
        return
    L = i18n.lang_of(ev.user_id)
    top, _n = quizzes.leaderboard(z["id"], 10)
    medals = ["🥇", "🥈", "🥉"]
    lines = [i18n.t("qz.board_title", L, t=esc(z["title"])), i18n.t("qz.board_rule", L)]
    if not top:
        lines.append(i18n.t("qz.board_empty", L))
    me_in = False
    for i, r in enumerate(top):
        me_in = me_in or r["user_id"] == ev.user_id
        lines.append("%s %s — %d/%d • %s" % (medals[i] if i < 3 else "%d." % (i + 1),
                                          esc(_name_for(r["first_name"], r["show_name"], r["user_id"], ev.user_id)),
                                          r["score"], r["total"], _fmt_dur(r["duration"])))
    if not me_in:
        r, tot, _p = quizzes.rank_of(z["id"], ev.user_id)
        if r:
            lines.append(i18n.t("qz.your_rank", L, r=r, n=tot))
    t = mk_token(ev.user_id)
    ev.show("\n".join(lines), kb([b(i18n.t("qz.to_quiz", L), "qz", t, "i%d" % z["id"])], [b(i18n.t("menu.home", L), "mn", t, "home")]))


def streak_board(ctx, ev):
    if need_name_consent(ctx, ev, "s"):
        return
    L = i18n.lang_of(ev.user_id)
    rows = learn.streak_board(10)
    medals = ["🥇", "🥈", "🥉"]
    lines = [i18n.t("streak.title", L), i18n.t("streak.rule", L)]
    if not rows:
        lines.append(i18n.t("streak.empty", L))
    me_in = False
    for i, r in enumerate(rows):
        me_in = me_in or r["user_id"] == ev.user_id
        lines.append(i18n.t("streak.line", L, medal=medals[i] if i < 3 else "%d." % (i + 1),
                            name=esc(_name_for(r["first_name"], r["show_name"], r["user_id"], ev.user_id)), d=r["streak"]))
    if not me_in:
        rk = learn.streak_rank(ev.user_id)
        s, _best = learn.user_streak(ev.user_id)
        lines.append(i18n.t("streak.rank", L, r=rk, d=s) if rk else i18n.t("streak.start", L))
    ev.show("\n".join(lines), kb(_back_row(ev)))


# ------------------------------------------------------------ التفضيلات
def prefs_screen(ctx, ev):
    p = learn.get_prefs(ev.user_id)
    L = i18n.lang_of(ev.user_id)
    t = mk_token(ev.user_id)
    on = bool(p["remind"])
    glob = db.get_int("reminders_enabled", 1)
    txt = [i18n.t("pf.title", L),
           i18n.t("pf.remind", L, s=i18n.t("pf.on", L) if on else i18n.t("pf.off", L),
                  off="" if glob else i18n.t("pf.off_admin", L)),
           i18n.t("pf.hour", L, h=p["remind_hour"]),
           i18n.t("pf.name", L, s=i18n.t("pf.name_shown", L) if p["show_name"] == 1 else
                  (i18n.t("pf.name_anon", L) if p["show_name"] == 0 else i18n.t("pf.name_unset", L)))]
    st = settings.get("pdf_style", ev.user_id)
    rows = [[b(i18n.t("pf.remind_off_btn", L) if on else i18n.t("pf.remind_on_btn", L), "pf", t, "rm")],
            [b(i18n.t("pf.pdf_hl", L) if st == "hl" else i18n.t("pf.pdf_key", L), "pf", t, "ps")],
            [b(("✅ " if p["remind_hour"] == h else "") + "%d" % h, "pf", t, "h%d" % h) for h in HOURS],
            [b(i18n.t("pf.lang", L), "pf", t, "lg")],
            [b("👤 " + (i18n.t("pf.name_shown", L) if p["show_name"] != 1 else i18n.t("pf.name_anon", L)),
               "pf", t, "nm%d" % (1 if p["show_name"] != 1 else 0))],
            [b(i18n.t("menu.home", L), "mn", t, "home")]]
    import profile
    if profile.questions():
        rows.insert(-1, [b(i18n.t("prf.btn", L), "prq", t, "l")])
    ev.show("\n".join(txt), kb(*rows))


def _on_prefs(ctx, ev, extra):
    uid = ev.user_id
    if extra == "rm":
        learn.set_pref(uid, "remind", 0 if learn.get_prefs(uid)["remind"] else 1)
    elif extra == "ps":
        settings.set_user(uid, "pdf_style", "key" if settings.get("pdf_style", uid) == "hl" else "hl")
    elif extra == "lg":
        # 2.7.0: تبديل لغة الطالب ar ↔ en (الافتراضي يفضل لللغير اللي ما اختروش)
        i18n.set_lang(uid, "en" if i18n.lang_of(uid) == "ar" else "ar")
    elif extra.startswith("h"):
        h = _int(extra[1:])
        if h in HOURS:
            learn.set_pref(uid, "remind_hour", h)
    elif extra.startswith("nm"):
        v, _, then = extra[2:].partition(":")
        if v in ("0", "1"):
            learn.set_pref(uid, "show_name", int(v))
        if then == "s":
            streak_board(ctx, ev)
            return
        if then.startswith("l"):
            z = quizzes.get(_int(then[1:]) or 0)
            if z:
                quiz_board(ctx, ev, z)
                return
    prefs_screen(ctx, ev)


# ------------------------------------------------------------ إحصائيات وتقدم
def stats(ctx, ev):
    uid = ev.user_id
    rows = user_answer_rows(uid)
    n = len(rows)
    ok = sum(1 for _, _, c in rows if c)
    stars = db.q1("SELECT COUNT(*) FROM stars WHERE user_id=?", (uid,))[0]
    reps = db.q1("SELECT COUNT(*) FROM reports WHERE user_id=?", (uid,))[0]
    pct = int(round(100.0 * ok / n)) if n else 0
    streak, best = learn.user_streak(uid)
    _l = i18n.lang_of(uid)
    lines = [i18n.t("st.title", _l, d=retention_days()),
             i18n.t("st.answered", _l, n=n), i18n.t("st.ok", _l, n=ok, p=pct), i18n.t("st.wrong", _l, n=n - ok),
             i18n.t("st.stars", _l, s=stars, r=reps),
             i18n.t("st.streak", _l, s=streak, b=best),
             i18n.t("st.due", _l, n=learn.due_count(uid))]
    tops = [k for k in tree.children(0) if k["cnt"] > 0]
    if tops:
        lines.append("\n<b>" + i18n.t("st.mastery", _l) + "</b>")
        for k in tops[:8]:
            m, seen, tot = learn.mastery(uid, k["id"], k["cnt"])
            lines.append(i18n.t("st.mastery_line", _l, n=esc(k["name"]), p=int(100.0 * m / tot) if tot else 0, s=seen, t=tot))
    ev.show("\n".join(lines), kb(_back_row(ev)))


def progress_csv(uid):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["question_id", "path", "type", "prompt", "your_answer", "correct_now", "answered_at"])
    for r, p, ok in user_answer_rows(uid):
        ans = p if isinstance(p, str) else json.dumps(p, ensure_ascii=False)
        w.writerow([csv_safe(x) for x in (r["id"], qpath(r), r["type"], r["prompt"], ans,
                                          "yes" if ok else "no", fmt_ts(r["answered_at"]))])
    return out.getvalue().encode("utf-8-sig")


def send_progress(ctx, ev):
    data = progress_csv(ev.user_id)
    if not ev.private:
        ev.send(i18n.t("st.dl_private", i18n.lang_of(ev.user_id)))
    ctx.document(ev.user_id, "my_progress.csv", data, i18n.t("st.dl_caption", i18n.lang_of(ev.user_id)), "text/csv")


# ------------------------------------------------------------ البحث والتقارير
def search(ctx, ev, kw):
    words = [w for w in norm_search(kw).split(" ") if w]
    if not words:
        ev.send(i18n.t("srch.need_word", i18n.lang_of(ev.user_id)))
        return
    sql, args = "SELECT id, prompt, path, module, section, lecture FROM questions WHERE active=1 AND owner_id IN (0, ?)", [ev.user_id]
    for w in words[:5]:
        sql += " AND search_text LIKE ? ESCAPE '\\'"
        args.append("%" + _like_esc(w) + "%")
    rows = db.qa(sql + " ORDER BY rowid LIMIT 20", args)
    if not rows:
        ev.send(i18n.t("srch.none", i18n.lang_of(ev.user_id), k=esc(kw)))
        return
    lines = [i18n.t("srch.found", i18n.lang_of(ev.user_id), n=len(rows))]
    for i, r in enumerate(rows, 1):
        lines.append("%d) %s — <i>%s</i>" % (i, esc(short(r["prompt"], 90)), esc(short(qpath(r), 60))))
    tok = mk_token(ev.user_id, {"scope": {"k": "ids", "ids": [r["id"] for r in rows]}})
    _l = i18n.lang_of(ev.user_id)
    ev.send("\n".join(lines), kb([b(i18n.t("srch.solve", _l), "md", tok, "o")], [b(i18n.t("menu.home", _l), "mn", tok, "home")]))


def handle_state_text(ctx, ev, st, text):
    k = st["k"]
    _l = i18n.lang_of(ev.user_id)
    if k == "prof":
        import profileui
        profileui.on_text(ctx, ev, st, text)
    elif k == "srch":
        ctx.clear_state(ev.user_id)
        search(ctx, ev, text)
    elif k == "cnt":
        n = _int(text.strip())
        if n is None or n <= 0:
            ev.send(i18n.t("cnt.need_number", _l))
            return
        ctx.clear_state(ev.user_id)
        avail = len(scope_ids(st["scope"], ev.user_id))
        start_session(ctx, ev, st["scope"], "n", min(n, avail, _maxq()))
    elif k == "stu_up":
        ev.send("ابعتلي الملف نفسه (Excel أو CSV أو JSON). ولو غيّرت رأيك ابعت /cancel.")
    elif k == "rep":
        if len(text) > 500:
            ev.send(i18n.t("rp.too_long", _l))
            return
        ctx.clear_state(ev.user_id)
        if db.q1("SELECT 1 FROM reports WHERE user_id=? AND question_id=? AND status='open'",
                 (ev.user_id, st["qid"])):
            ev.send(i18n.t("rp.duplicate", _l))
            return
        db.ex("INSERT INTO reports(user_id,question_id,note,created_at,status) VALUES(?,?,?,?,'open')",
              (ev.user_id, st["qid"], text.strip(), now()))
        ev.send(i18n.t("rp.thanks", _l))


# ------------------------------------------------------------ الروابط العميقة
def on_start(ctx, ev, payload, known=True):
    payload = (payload or "").strip()
    if payload.startswith("z") and len(payload) > 1:
        z = quizzes.by_code(payload[1:])
        if z:
            quiz_intro(ctx, ev, z)
            return
        ev.send("الرابط ده مش شغال (الاختبار اتحذف).")
    elif payload.startswith("au") and len(payload) > 2:
        import audio
        audio.by_link(ctx, ev, payload[2:])
        return
    elif payload.startswith("n") and len(payload) > 1:
        n = tree.by_code(payload[1:])
        if n and n["owner_id"] == 0:
            node_screen(ctx, ev, n["id"])
            return
        ev.send("الرابط ده مش شغال (القسم اتحذف أو اتغير).")
    elif payload.startswith("f") and len(payload) > 1:
        # 2.7.0: رابط مشاركة ملف/حزمة من الأرشيف (f + كود عشوائي)
        import storage
        storage.open_link(ctx, ev, payload[1:], known=known)
        return
    elif payload.startswith("l") and len(payload) > 1:
        # 2.7.0: رابط عميق لقسم في المكتبة (l + كود العقدة)
        import library
        library.open_node_link(ctx, ev, payload[1:])
        return
    main_menu(ctx, ev)
