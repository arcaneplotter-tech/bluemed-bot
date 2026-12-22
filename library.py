# -*- coding: utf-8 -*-
"""2.7.0: مكتبة الطلاب — ملفات منشورة بعتها الأدمن، شجرة مستقلة عن شجرة الأسئلة.

جداول مستقلة (lib_nodes/lib_files) بدل إعادة استخدام nodes عشان:
  1) أي استعلام قديم على شجرة الأسئلة بيفضل زي ما هو (صفر كسر).
  2) عقد المكتبة مستحيل تظهر في تصفّح الأسئلة مهما حصل (مش محتاجين فلتر kind في كل حتة).
  3) الترتيب والأكواد والأعمدة بتاعة المكتبة حرّة من غير قيود شجرة الأسئلة.

الخصوصية: كل استعلام طالب بيعمل JOIN مع media_store ويشيل kind='backup'،
والملف بيظهر للطالب بس لو مربوط بعقدة (الربط = النشر، والفصل = إلغاء النشر)."""
import json
import secrets

import db
import i18n
from ui import b, kb, mk_token, urlb
from util import esc, now
import storage

PAGE = 8


def _back(uid):
    return [b("📋 القائمة", "mn", mk_token(uid), "home")]


def _get(nid):
    return db.q1("SELECT * FROM lib_nodes WHERE id=?", (nid,)) if nid else None


def _kids(nid):
    return db.qa("SELECT * FROM lib_nodes WHERE parent_id=? ORDER BY pos, id", (nid,))


def _files(nid):
    """ملفات عقدة — المنشورة بس، ومستحيل نسخة احتياطية."""
    return db.qa("""SELECT lf.id AS lf_id, lf.title, lf.downloads, m.* FROM lib_files lf
                    JOIN media_store m ON m.id=lf.media_id
                    WHERE lf.node_id=? AND m.kind<>'backup' ORDER BY lf.pos, lf.id""", (nid,))


def _files_of_tree(nid):
    """ملفات العقدة وكل عقبانها بالترتيب (للإرسال الجماعي)."""
    out = list(_files(nid))
    for k in _kids(nid):
        out.extend(_files_of_tree(k["id"]))
    return out


def _count_files(nid):
    """عدد ملفات الشجرة كلها تحت العقدة (للعرض جنب اسم القسم)."""
    return len(_files_of_tree(nid)) if nid else \
        db.q1("""SELECT COUNT(*) FROM lib_files lf JOIN media_store m ON m.id=lf.media_id
                 WHERE m.kind<>'backup'""")[0]


def _names(nid):
    """مسار العقدة من الجذر (للعناوين والأزرار)."""
    out = []
    while nid:
        n = _get(nid)
        if not n:
            break
        out.append(n["name"])
        nid = n["parent_id"]
    return list(reversed(out))


def _code(nid=None):
    while True:
        c = secrets.token_hex(4)
        if not db.q1("SELECT 1 FROM lib_nodes WHERE code=?", (c,)):
            return c


def node_link(ctx, node):
    return "https://t.me/%s?start=l%s" % (ctx.username or "BOT", node["code"])


# ------------------------------------------------------------ الطالب
def screen(ctx, ev):
    """📎 المكتبة: الجذور + عدد الملفات. شاشة واحدة في المرة (5-8 عناصر)."""
    L = i18n.lang_of(ev.user_id)
    if not storage.enabled(ctx):
        ev.show(i18n.t("lib.title", L) + "\n" + i18n.t("lib.empty", L), kb(_back(ev.user_id)))
        return
    roots = _kids(0)
    total = _count_files(0)
    if not roots and not total:
        ev.show(i18n.t("lib.title", L) + "\n" + i18n.t("lib.empty", L), kb(_back(ev.user_id)))
        return
    _node_rows(ctx, ev, 0, 0)


def node_screen(ctx, ev, nid, page=0):
    n = _get(nid)
    if nid and not n:
        screen(ctx, ev)
        return
    _node_rows(ctx, ev, nid, page)


def _node_rows(ctx, ev, nid, page):
    uid = ev.user_id
    L = i18n.lang_of(uid)
    t = mk_token(uid, {"n": nid})
    kids = _kids(nid)
    files = _files(nid)
    rows = []
    shown = kids[page * PAGE:(page + 1) * PAGE]
    for k in shown:
        cnt = _count_files(k["id"])
        rows.append([b("📁 %s (%d)" % (esc(k["name"]), cnt) if cnt else "📁 %s" % esc(k["name"]),
                      "lib", t, "c%d" % k["id"])])
    for f in files[:PAGE]:        # ملفات العقدة مباشرة (الباقي مع العقبان أو بالتمرير)
        rows.append([b("%s %s" % (storage.KIND_ICON.get(f["kind"], "📄"),
                                  esc(storage.short(f["title"] or f["name"] or f["code"], 40))),
                       "lib", t, "f%d" % f["lf_id"])])
    nav = []
    if page > 0:
        nav.append(b("◀️", "lib", t, "p%d" % (page - 1)))
    if (page + 1) * PAGE < len(kids):
        nav.append(b("▶️", "lib", t, "p%d" % (page + 1)))
    if nav:
        rows.append(nav)
    tree_files = _files_of_tree(nid) if nid else []
    if len(tree_files) > 1:
        rows.append([b(i18n.t("lib.send_all", L, n=len(tree_files)), "lib", t, "all")])
    if nid and tree_files:
        rows.append([urlb(i18n.t("lib.share_node", L), "https://t.me/share/url?url=" + node_link(ctx, _get(nid)))])
    back = [b(i18n.t("menu.back", L), "lib", mk_token(uid, {"n": (_get(nid) or {"parent_id": 0})["parent_id"]}), "r")]
    if not nid:
        back = _back(ev.user_id)
    rows.append(back)
    title = " › ".join(esc(x) for x in _names(nid)) if nid else i18n.t("lib.title", L).replace("📎 ", "")
    txt = i18n.t("lib.title", L) if not nid else ("📎 <b>%s</b>" % title)
    txt += "\n" + i18n.t("lib.pick", L)
    if nid and not kids and not files:
        txt = ("📎 <b>%s</b>" % title) + "\n" + i18n.t("lib.node_empty", L)
    ev.show(txt, kb(*rows))


def send_file(ctx, ev, lfid, nid):
    """بعت ملف من المكتبة + عدّاد التحميلات. التحقق: الملف منشور في العقدة دي ومش نسخة احتياطية."""
    r = db.q1("""SELECT lf.id AS lf_id, m.* FROM lib_files lf JOIN media_store m ON m.id=lf.media_id
                 WHERE lf.id=? AND lf.node_id=? AND m.kind<>'backup'""", (lfid, nid))
    if not r:
        ev.answer(i18n.t("lib.not_available", i18n.lang_of(ev.user_id)))
        return
    storage.send_stored(ctx, ev.chat_id, r)
    db.ex("UPDATE lib_files SET downloads=downloads+1 WHERE id=?", (lfid,))
    ev.answer()


def send_all(ctx, ev, nid):
    L = i18n.lang_of(ev.user_id)
    files = _files_of_tree(nid)
    if not files:
        ev.answer(i18n.t("lib.node_empty", L))
        return
    storage._send_many(ctx, ev.chat_id, files, None)
    ev.send(i18n.t("lib.sending", L, n=len(files)), kb(_back(ev.user_id)))


def open_node_link(ctx, ev, code):
    """رابط عميق لقسم في المكتبة (/start l&lt;code&gt;)."""
    n = db.q1("SELECT * FROM lib_nodes WHERE code=?", (code,))
    if not n:
        ev.send(i18n.t("lib.link_dead", i18n.lang_of(ev.user_id)))
        return
    node_screen(ctx, ev, n["id"])


def on_action(ctx, ev, data, extra):
    """أزرار المكتبة (action=lib). التحقق دايمًا من العقدة المتفق عليها جوه التوكن."""
    ev.answer()
    nid = (data or {}).get("n", 0)
    if not extra:
        node_screen(ctx, ev, nid)
    elif extra == "r":
        node_screen(ctx, ev, nid)
    elif extra.startswith("c"):
        node_screen(ctx, ev, int(extra[1:]))
    elif extra.startswith("p"):
        node_screen(ctx, ev, nid, int(extra[1:]))
    elif extra.startswith("f"):
        send_file(ctx, ev, int(extra[1:]), nid)
    elif extra == "all":
        send_all(ctx, ev, nid)


# ------------------------------------------------------------ الأدمن
def adm_screen(ctx, ev, nid=0, page=0):
    """إدارة المكتبة: شجرة الأقسام + ربط الملفات. كل زرار له رجوع واضح."""
    uid = ev.user_id
    t = mk_token(uid, {"n": nid})
    kids = _kids(nid)
    rows = []
    shown = kids[page * PAGE:(page + 1) * PAGE]
    for k in shown:
        rows.append([b("📁 %s (%d ملف)" % (esc(k["name"]), _count_files(k["id"])), "ad", t, "lib:%d" % k["id"])])
    nav = []
    if page > 0:
        nav.append(b("◀️", "ad", t, "libp:%d:%d" % (nid, page - 1)))
    if (page + 1) * PAGE < len(kids):
        nav.append(b("▶️", "ad", t, "libp:%d:%d" % (nid, page + 1)))
    if nav:
        rows.append(nav)
    rows.append([b("➕ قسم جديد", "ad", t, "libn:%d" % nid),
                 b("📎 اربط ملف بالكود", "ad", t, "libl")])
    if nid:
        rows.append([b("↩️ رجوع", "ad", t, "lib:%d" % (_get(nid) or {"parent_id": 0})["parent_id"])])
    rows.append([b("↩️ لوحة الأدمن", "ad", mk_token(uid), "pn")])
    title = " › ".join(esc(x) for x in _names(nid)) if nid else "المكتبة"
    ev.show("📎 <b>المكتبة — إدارة</b>\n<b>%s</b>" % title, kb(*rows))


def adm_node(ctx, ev, nid):
    """إدارة قسم واحد: إعادة تسمية/نقل/حذف/ترتيب + ملفاته (فصل/تحميلات)."""
    n = _get(nid)
    if not n:
        adm_screen(ctx, ev)
        return
    uid = ev.user_id
    t = mk_token(uid, {"n": nid})
    rows = [[b("✏️ إعادة تسمية", "ad", t, "libr:%d" % nid), b("↔️ نقل", "ad", t, "libm:%d" % nid)],
            [b("⬆️", "ad", t, "libo:%d:up" % nid), b("⬇️", "ad", t, "libo:%d:dn" % nid),
             b("🗑 حذف", "ad", t, "libd:%d" % nid)],
            [b("➕ قسم جديد جواه", "ad", t, "libn:%d" % nid)],
            [b("📁 الأقسام الفرعية", "ad", t, "libp:%d:0" % nid)]]
    for f in _files(nid)[:10]:
        rows.append([b("%s %s • %d تحميل" % (storage.KIND_ICON.get(f["kind"], "📄"),
                                              esc(storage.short(f["title"] or f["name"] or f["code"], 36)),
                                              f["downloads"]),
                       "ad", t, "libx:%d" % f["lf_id"])])
    if nid:
        rows.append([b("↩️ رجوع", "ad", t, "lib:%d" % n["parent_id"])])
    rows.append([b("↩️ لوحة الأدمن", "ad", mk_token(uid), "pn")])
    ev.show("📎 <b>%s</b> — إدارة القسم\nالمسار: %s" % (esc(n["name"]),
                                                  " › ".join(esc(x) for x in _names(nid))),
            kb(*rows))


def node_new_start(ctx, ev, parent):
    ctx.set_state(ev.user_id, "ad_libname", ev.chat_id, parent=parent)
    ev.send("✍️ اكتب اسم القسم الجديد تحت «%s»:" %
            (" › ".join(_names(parent)) or "الجذر"),
            kb([b("⬅️ إلغاء", "ad", mk_token(ev.user_id, {"n": parent}), "lib:%d" % parent)]))


def node_new(ctx, ev, text, parent, publish=None):
    """قسم جديد. لو جاي من شاشة نشر ملف → ننشره جواه على طول."""
    name = text.strip()[:120]
    if not name:
        ev.send("الاسم فاضي. اكتب اسم تاني.")
        return
    pos = (db.q1("SELECT MAX(pos) FROM lib_nodes WHERE parent_id=?", (parent,))[0] or 0) + 1
    code = _code()
    with db.tx():
        db.ex("INSERT INTO lib_nodes(parent_id,name,pos,code,created_at) VALUES(?,?,?,?,?)",
              (parent, name, pos, code, now()))
    nid = db.q1("SELECT id FROM lib_nodes WHERE code=?", (code,))
    ctx.clear_state(ev.user_id)
    if publish:
        publish_to(ctx, ev, publish, nid["id"])
        return
    adm_screen(ctx, ev, parent)


def node_rename_start(ctx, ev, nid):
    n = _get(nid)
    if not n:
        return
    ctx.set_state(ev.user_id, "ad_libren", ev.chat_id, sid=nid)
    ev.send("✍️ اكتب الاسم الجديد لـ «%s»:" % esc(n["name"]),
            kb([b("⬅️ إلغاء", "ad", mk_token(ev.user_id, {"n": nid}), "lib:%d" % nid)]))


def node_rename(ctx, ev, text):
    st = ctx.get_state(ev.user_id)
    nid = (st or {}).get("sid")
    name = text.strip()[:120]
    if not nid or not name:
        ev.send("الاسم فاضي أو القسم مش موجود.")
        return
    db.ex("UPDATE lib_nodes SET name=? WHERE id=?", (name, nid))
    ctx.clear_state(ev.user_id)
    adm_node(ctx, ev, nid)


def node_del(ctx, ev, nid, sure=False):
    n = _get(nid)
    if not n:
        adm_screen(ctx, ev)
        return
    if not sure:
        t = mk_token(ev.user_id, {"n": nid})
        kids = len(_kids(nid))
        ev.show("🗑 تحذف «%s»؟%s\nالملفات نفسها بتفضل في الأرشيف، بس بتتشال من المكتبة."
                % (esc(n["name"]), ("\nوفيه جواه %d قسم فرعي هيتمسحوا كمان." % kids) if kids else ""),
                kb([b("✅ احذف", "ad", t, "libd:%d:y" % nid), b("إلغاء", "ad", t, "lib:%d" % nid)]))
        return
    doomed = _subtree_ids(nid)
    with db.tx():
        for i in doomed:
            db.ex("DELETE FROM lib_files WHERE node_id=?", (i,))
            db.ex("DELETE FROM lib_nodes WHERE id=?", (i,))
    ev.show("🗑 اتحذف «%s» مع عقبانه." % esc(n["name"]),
            kb([b("↩️ المكتبة", "ad", mk_token(ev.user_id), "lib:0")]))


def _subtree_ids(nid):
    out = [nid]
    for k in _kids(nid):
        out.extend(_subtree_ids(k["id"]))
    return out


def node_order(ctx, ev, nid, how):
    n = _get(nid)
    if not n:
        return
    sibs = _kids(n["parent_id"])
    ids = [k["id"] for k in sibs]
    i = ids.index(nid)
    j = i - 1 if how == "up" else i + 1
    if j < 0 or j >= len(ids):
        ev.answer()
        return
    with db.tx():
        db.ex("UPDATE lib_nodes SET pos=? WHERE id=?", (j, nid))
        db.ex("UPDATE lib_nodes SET pos=? WHERE id=?", (i, ids[j]))
    adm_node(ctx, ev, nid)


def node_move_pick(ctx, ev, nid):
    """نقل قسم: يختار الأب الجديد (الجذر أو أي قسم ما عدا نفسه وعقبانه)."""
    n = _get(nid)
    if not n:
        return
    uid = ev.user_id
    t = mk_token(uid, {"n": nid})
    bad = set(_subtree_ids(nid))
    rows = [[b("📍 الجذر", "ad", t, "libmv:%d:0" % nid)]]
    for r in db.qa("SELECT id, name FROM lib_nodes ORDER BY id"):
        if r["id"] not in bad:
            rows.append([b("📁 %s" % esc(" › ".join(_names(r["id"]))[:56]), "ad", t, "libmv:%d:%d" % (nid, r["id"]))])
    rows.append([b("⬅️ إلغاء", "ad", t, "lib:%d" % nid)])
    ev.show("↔️ انقل «%s» جوه أنهي قسم؟" % esc(n["name"]), kb(*rows))


def node_move(ctx, ev, nid, parent):
    if parent and (parent in _subtree_ids(nid) or not _get(parent)):
        ev.answer("مينفعش تنقل القسم جوه نفسه.")
        return
    db.ex("UPDATE lib_nodes SET parent_id=? WHERE id=?", (parent, nid))
    ev.answer()
    adm_node(ctx, ev, nid)


def link_by_code_start(ctx, ev):
    ctx.set_state(ev.user_id, "ad_libcode", ev.chat_id)
    ev.send("📎 اكتب كود الملف من الأرشيف (مثال: <code>DOC-3F9A</code>):",
            kb([b("⬅️ إلغاء", "ad", mk_token(ev.user_id), "lib:0")]))


def publish_pick(ctx, ev, sid):
    """من شاشة ملف الأرشيف: اختار قسم المكتبة اللي هيتنشر فيه."""
    r = db.q1("SELECT * FROM media_store WHERE id=? AND kind<>'backup'", (sid,))
    if not r:
        ev.show("الملف مش موجود.", kb([b("↩️ الأرشيف", "ad", mk_token(ev.user_id), "arc")]))
        return
    t = mk_token(ev.user_id, {"f": sid})
    rows = []
    for n in db.qa("SELECT id FROM lib_nodes ORDER BY id"):
        cnt = len(_files_of_tree(n["id"]))
        rows.append([b("📁 %s" % esc(" › ".join(_names(n["id"]))[:50] + (" (%d)" % cnt if cnt else "")),
                     "ad", t, "libp2:%d:%d" % (sid, n["id"]))])
    rows.append([b("➕ قسم جديد", "ad", t, "libn2:%d" % sid)])
    rows.append([b("⬅️ إلغاء", "ad", t, "arcg:%d" % sid)])
    ev.show("📎 تنشر «%s» جوه أنهي قسم؟" % esc(storage.short(r["name"] or r["code"], 50)), kb(*rows))


def publish_to(ctx, ev, sid, nid):
    """الربط = النشر. ملف واحد ممكن يتربط بأكتر من قسم."""
    r = db.q1("SELECT * FROM media_store WHERE id=? AND kind<>'backup'", (sid,))
    n = _get(nid)
    if not r or not n:
        ev.show("الملف أو القسم مش موجود.", kb([b("↩️ المكتبة", "ad", mk_token(ev.user_id), "lib:0")]))
        return
    if db.q1("SELECT 1 FROM lib_files WHERE node_id=? AND media_id=?", (nid, sid)):
        ev.answer("منشور هناك أصلاً ✅")
    else:
        pos = (db.q1("SELECT MAX(pos) FROM lib_files WHERE node_id=?", (nid,))[0] or 0) + 1
        db.ex("INSERT INTO lib_files(node_id,media_id,title,pos,downloads,created_at) VALUES(?,?,?,?,0,?)",
              (nid, sid, r["name"] or r["code"], pos, now()))
        ev.answer("اتنشر في المكتبة ✅")
    storage.file_screen(ctx, ev, sid)


def unpublish(ctx, ev, lfid):
    """فصل ملف من قسم = إلغاء نشره هناك (بيفضل في الأقسام التانية والأرشيف)."""
    r = db.q1("SELECT lf.*, m.code, m.name FROM lib_files lf JOIN media_store m ON m.id=lf.media_id WHERE lf.id=?",
              (lfid,))
    if not r:
        ev.answer("الملف مش موجود.")
        return
    db.ex("DELETE FROM lib_files WHERE id=?", (lfid,))
    ev.answer("اتفصل من القسم ✅")
    adm_node(ctx, ev, r["node_id"])


def node_new_for_publish(ctx, ev, sid):
    """قسم جديد على السريع من شاشة النشر — وبعده نكمل النشر جواه."""
    ctx.set_state(ev.user_id, "ad_libname", ev.chat_id, parent=0, publish=sid)
    ev.send("✍️ اكتب اسم القسم الجديد (وهنشر الملف جواه على طول):",
            kb([b("⬅️ إلغاء", "ad", mk_token(ev.user_id, {"f": sid}), "arcp:%d" % sid)]))
