# -*- coding: utf-8 -*-
"""نسخ احتياطي zip (قاعدة + media + manifest، بدون التوكن) واستيراده بأمان."""
import json
import logging
import os
import secrets
import shutil
import sqlite3
import time
import zipfile
import hashlib
import re
from pathlib import Path

import config
import db
import tree
from util import now

log = logging.getLogger("backup")
MAX_UNCOMPRESSED = 900 * 1024 * 1024


class BackupError(Exception):
    pass


def list_local():
    return sorted(config.BACKUP_DIR.glob("bluemed-backup-*.zip"))


PART_RE = re.compile(r"^(?P<base>.+\.zip)\.part(?P<n>\d{2,3})-of-(?P<m>\d{2,3})$")


def part_size():
    import settings
    return max(1, min(int(settings.get("backup_part_mb")), 19)) * 1048576


def split_plan(p, part_bytes=None):
    """يرجع [(اسم الجزء, offset, length)] للملف p. جزء واحد لو الحجم داخل الحد."""
    size = p.stat().st_size
    ps = part_bytes or part_size()
    n = max(1, -(-size // ps))
    if n == 1:
        return [(p.name, 0, size)]
    return [("%s.part%02d-of-%02d" % (p.name, i + 1, n), i * ps, min(ps, size - i * ps)) for i in range(n)]


def read_part(p, off, ln):
    with open(p, "rb") as f:
        f.seek(off)
        return f.read(ln)


def parts_dir(base):
    return config.TMP_DIR / "restore_parts" / hashlib.sha1(base.encode()).hexdigest()[:12]


def add_part(name, data):
    """يحفظ جزء. يرجع (base, have, total, joined_bytes|None)."""
    m = PART_RE.match(name or "")
    if not m:
        raise BackupError("اسم الجزء مش مفهوم: %s" % name)
    base, n, tot = m.group("base"), int(m.group("n")), int(m.group("m"))
    if n < 1 or n > tot or tot > 200:
        raise BackupError("ترقيم الأجزاء غلط")
    d = parts_dir(base)
    d.mkdir(parents=True, exist_ok=True)
    (d / ("%03d-of-%03d" % (n, tot))).write_bytes(data)
    have = sorted(int(x.name[:3]) for x in d.iterdir() if x.name.endswith("-of-%03d" % tot))
    if len(have) < tot:
        return base, have, tot, None
    buf = b"".join((d / ("%03d-of-%03d" % (i, tot))).read_bytes() for i in range(1, tot + 1))
    shutil.rmtree(d, ignore_errors=True)
    return base, have, tot, buf


def clear_parts():
    shutil.rmtree(config.TMP_DIR / "restore_parts", ignore_errors=True)


def _prune():
    full = [p for p in list_local() if not p.name.endswith("-db.zip")]
    only = [p for p in list_local() if p.name.endswith("-db.zip")]
    import settings
    kf, kd = settings.get("keep_full_backups"), settings.get("keep_db_backups")
    for p in full[:-kf] + only[:-kd]:
        try:
            p.unlink()
        except OSError:
            pass


def create(full=True):
    """full=True: القاعدة + الصور. full=False (م7): القاعدة بس، مضغوطة، صغيرة وبتتبعت لتليجرام."""
    ts = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    config.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    config.TMP_DIR.mkdir(parents=True, exist_ok=True)
    snap = config.TMP_DIR / ("snap-%s.db" % ts)
    dst = sqlite3.connect(str(snap))
    try:
        db.conn().backup(dst)   # نسخة متسقة حتى مع وضع WAL
    finally:
        dst.close()
    if not full:
        # ضغط النسخة نفسها (مش القاعدة الحية): الصفحات الفاضية بتتشال
        try:
            c = sqlite3.connect(str(snap))
            c.isolation_level = None
            c.execute("VACUUM")
            c.close()
        except sqlite3.Error:
            pass
    media = [p for p in config.MEDIA_DIR.rglob("*") if p.is_file()] if (full and config.MEDIA_DIR.exists()) else []
    nq = db.q1("SELECT COUNT(*) FROM questions")[0]
    manifest = {"version": config.VERSION, "created_utc": ts, "questions": nq, "files": len(media)}
    if not full:
        manifest["db_only"] = True
    out = config.BACKUP_DIR / ("bluemed-backup-%s%s.zip" % (ts, "" if full else "-db"))
    part = out.with_suffix(".part")
    with zipfile.ZipFile(str(part), "w", zipfile.ZIP_DEFLATED) as z:
        z.write(str(snap), "bot_data.db")
        for f in media:
            z.write(str(f), "media/" + f.relative_to(config.MEDIA_DIR).as_posix())
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    os.replace(str(part), str(out))
    snap.unlink()
    db.set_setting("last_backup_at", now())
    if full:
        db.set_setting("last_full_backup_at", now())
    _prune()
    return out


def _safe_name(n):
    if not n or n.startswith("/") or "\\" in n or ".." in n.split("/") or ":" in n.split("/")[0]:
        return False
    return n in ("bot_data.db", "manifest.json") or n.startswith("media/")


def _stage_maintenance(c):
    """فحص وتصليح الشجرة جوه نسخة المعاينة (مش القاعدة الحالية). يرجع نص بالتصليحات
    أو يرفع BackupError بتقرير عربي لو النسخة مش قابلة للتصليح."""
    c.row_factory = sqlite3.Row
    c.isolation_level = None
    tbls = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "nodes" not in tbls or "questions" not in tbls:
        return "النسخة قديمة (من غير شجرة تصنيف)، هتترقّى وتتحوّل تلقائياً بعد الاستيراد."
    if not {"code", "ppath", "owner_id"} <= tree._cols(c, "nodes") or not {"node_id", "owner_id", "path"} <= tree._cols(c, "questions"):
        return "النسخة من إصدار أقدم، هتترقّى تلقائياً بعد الاستيراد وهتتفحص الشجرة بعدها."
    before = tree.verify(c)
    rep = tree.repair(c)
    after = tree.verify(c)
    if after:
        raise BackupError("النسخة مرفوضة لأن الشجرة فيها مشاكل مش بتتصلّح تلقائياً: " + "؛ ".join(after) +
                          ". القاعدة الحالية ماتلمستش.")
    if not before:
        return ""
    parts = []
    if rep["codes"]:
        parts.append("%d عقدة من غير code (اتولّدلها code جديد)" % rep["codes"])
    if rep["ppath"]:
        parts.append("%d عقدة اتصلّح مسارها الداخلي" % rep["ppath"])
    if rep["reattached"]:
        parts.append("%d عقدة أبوها مفقود اتنقلت للجذر" % rep["reattached"])
    if rep["relinked"]:
        parts.append("%d سؤال اتربط بعقدة من المسار بتاعه" % rep["relinked"])
    return "هتتصلّح تلقائياً: " + "؛ ".join(parts or before)


def stage_restore(data):
    """يفك النسخة في مجلد مؤقت ويتحقق منها. يرجع معلومات المعاينة."""
    import io
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise BackupError("الملف مش zip سليم")
    infos = z.infolist()
    total = 0
    for i in infos:
        if i.filename.endswith("/"):
            continue
        if not _safe_name(i.filename):
            raise BackupError("النسخة فيها مسار مش مسموح: %s" % i.filename[:60])
        total += i.file_size
    names = {i.filename for i in infos}
    if "bot_data.db" not in names or "manifest.json" not in names:
        raise BackupError("النسخة ناقصة (لازم bot_data.db و manifest.json)")
    if total > MAX_UNCOMPRESSED:
        raise BackupError("النسخة بعد الفك أكبر من المسموح")
    free = shutil.disk_usage(str(config.BASE)).free
    if total + 50 * 1024 * 1024 > free:
        raise BackupError("مفيش مساحة كفاية على القرص للاستيراد")
    try:
        man = json.loads(z.read("manifest.json").decode("utf-8"))
    except ValueError:
        raise BackupError("manifest.json تالف")
    ver = str(man.get("version", ""))
    if not ver.startswith(("2.", "3.")):
        raise BackupError("إصدار النسخة (%s) مش متوافق" % ver)
    d = config.TMP_DIR / ("restore-" + secrets.token_hex(4))
    d.mkdir(parents=True)
    try:
        root = d.resolve()
        for i in infos:
            if i.filename.endswith("/"):
                continue
            target = (d / i.filename).resolve()
            if root not in target.parents:
                raise BackupError("مسار مرفوض")
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(i) as src, open(str(target), "wb") as dst:
                shutil.copyfileobj(src, dst)
        c = sqlite3.connect(str(d / "bot_data.db"))
        try:
            if c.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise BackupError("قاعدة البيانات في النسخة تالفة")
            if not 200 <= c.execute("PRAGMA user_version").fetchone()[0] <= db.SCHEMA_VERSION:
                raise BackupError("إصدار قاعدة البيانات في النسخة مش متوافق")
            nq = c.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
            fixes = _stage_maintenance(c)
        except sqlite3.Error:
            raise BackupError("قاعدة البيانات في النسخة مش سليمة")
        finally:
            c.close()
    except BaseException:
        shutil.rmtree(str(d), ignore_errors=True)
        raise
    imgs = sum(1 for n in names if n.startswith("media/") and not n.endswith("/"))
    return {"dir": str(d), "version": ver, "created": str(man.get("created_utc", "?")),
            "questions": nq, "images": imgs, "fixes": fixes, "db_only": bool(man.get("db_only"))}


def discard_stage(d):
    if d and Path(d).parent == config.TMP_DIR:
        shutil.rmtree(d, ignore_errors=True)


def prev_exists():
    return (config.BASE / "bot_data.db.prev").exists() or (config.BASE / "media.prev").exists()


def delete_prev():
    (config.BASE / "bot_data.db.prev").unlink() if (config.BASE / "bot_data.db.prev").exists() else None
    shutil.rmtree(str(config.BASE / "media.prev"), ignore_errors=True)


def apply_restore(d):
    d = Path(d)
    if d.parent != config.TMP_DIR or not (d / "bot_data.db").exists():
        raise BackupError("المعاينة انتهت. ابعت النسخة تاني.")
    if prev_exists():
        raise BackupError("فيه نسخة سابقة لسه موجودة. احذفها الأول.")
    db_new, media_new = d / "bot_data.db", d / "media"
    try:
        db_only = bool(json.loads((d / "manifest.json").read_text("utf-8")).get("db_only"))
    except (OSError, ValueError):
        db_only = False
    if not db_only and not media_new.exists():
        media_new.mkdir()
    prev_db, prev_media = config.BASE / "bot_data.db.prev", config.BASE / "media.prev"
    done = []
    with db.exclusive():
        try:
            try:
                db.conn().execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            db.close_all()
            for suffix in ("-wal", "-shm"):
                p = Path(str(config.DB_PATH) + suffix)
                if p.exists():
                    p.unlink()
            if config.DB_PATH.exists():
                os.replace(str(config.DB_PATH), str(prev_db))
                done.append("db")
            if not db_only and config.MEDIA_DIR.exists():
                os.replace(str(config.MEDIA_DIR), str(prev_media))
                done.append("media")
            os.replace(str(db_new), str(config.DB_PATH))
            done.append("newdb")
            if not db_only:
                os.replace(str(media_new), str(config.MEDIA_DIR))
            db.init()
            if db.q1("SELECT COUNT(*) FROM questions") is None:
                raise BackupError("فشل التحقق بعد الاستيراد")
            probs = tree.verify()
            if probs:
                raise BackupError("الشجرة بعد الاستيراد فيها مشاكل (%s)" % "؛ ".join(probs))
        except BaseException as e:
            db.close_all()
            if "newdb" in done and config.DB_PATH.exists():
                os.replace(str(config.DB_PATH), str(db_new))
            if "db" in done:
                os.replace(str(prev_db), str(config.DB_PATH))
            if "media" in done:
                if config.MEDIA_DIR.exists():
                    shutil.rmtree(str(config.MEDIA_DIR), ignore_errors=True)
                os.replace(str(prev_media), str(config.MEDIA_DIR))
            config.MEDIA_DIR.mkdir(exist_ok=True)
            db.init()
            raise BackupError(str(e)) if not isinstance(e, BackupError) else e
    shutil.rmtree(str(d), ignore_errors=True)


def recover_prev():
    """م8: لو البوت اتقتل في نص الاستعادة (القاعدة الحالية ناقصة و.prev موجودة) نرجّع القديمة
    قبل db.init() عشان ما تتعملش قاعدة فاضية. بترجع رسالة للأدمن أو None."""
    prev_db, prev_media = config.BASE / "bot_data.db.prev", config.BASE / "media.prev"
    if config.DB_PATH.exists() or not prev_db.exists():
        return None
    os.replace(str(prev_db), str(config.DB_PATH))
    if prev_media.exists():
        if config.MEDIA_DIR.exists():
            try:
                config.MEDIA_DIR.rmdir()          # فاضي بس
            except OSError:
                return "⚠️ رجّعت القاعدة القديمة بعد استعادة اتقطعت، لكن مجلد الصور فيه ملفات فمالمستش media.prev. راجعه."
        os.replace(str(prev_media), str(config.MEDIA_DIR))
    return "⚠️ البوت اتقفل في نص استعادة نسخة احتياطية، فرجّعت القاعدة والصور القديمة تلقائياً. اعمل الاستعادة تاني لو لسه عايزها."


def auto_loop(ctx, on_created):
    ctx.stop.wait(60)
    while not ctx.stop.is_set():
        try:
            with db.shared():
                hrs = db.get_int("backup_every_hours", 24)
                last = db.get_int("last_backup_at", 0)
                if hrs > 0 and now() - last >= hrs * 3600:
                    p = create(full=False)          # م7: يومياً قاعدة بس (صغيرة) وبتتبعت
                    log.info("auto backup (db only): %s", p.name)
                    on_created(p)
                    if now() - db.get_int("last_full_backup_at", 0) >= 7 * 86400:
                        pf = create(full=True)      # أسبوعياً كاملة، محلية لو كبيرة
                        log.info("weekly full backup: %s (%d MB)", pf.name, pf.stat().st_size // 1048576)
                        on_created(pf)          # بتتقسم لأجزاء لو كبيرة
        except Exception:
            log.exception("auto backup failed")
        ctx.stop.wait(900)
