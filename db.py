# -*- coding: utf-8 -*-
"""SQLite (WAL). اتصال لكل خيط. SQL صريح بـ ? فقط."""
import sqlite3
import threading
from contextlib import contextmanager

import config
from util import now

SCHEMA_VERSION = 215          # نفس رقم 2.9 عشان نسخها تترجع هنا

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  user_id INTEGER PRIMARY KEY, first_name TEXT, username TEXT,
  first_seen INTEGER, last_seen INTEGER, blocked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS admins(user_id INTEGER PRIMARY KEY, granted_by INTEGER, created_at INTEGER);
CREATE TABLE IF NOT EXISTS admin_perms(user_id INTEGER NOT NULL, perm TEXT NOT NULL, PRIMARY KEY(user_id, perm));
CREATE TABLE IF NOT EXISTS user_settings(user_id INTEGER PRIMARY KEY, solve_all INTEGER);
CREATE TABLE IF NOT EXISTS questions(
  id TEXT PRIMARY KEY, type TEXT NOT NULL, prompt TEXT NOT NULL, explanation TEXT NOT NULL DEFAULT '',
  choices TEXT NOT NULL DEFAULT '[]', accepted TEXT NOT NULL DEFAULT '[]', tags TEXT NOT NULL DEFAULT '[]',
  needs_image INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 0,
  module TEXT NOT NULL, section TEXT NOT NULL, lecture TEXT NOT NULL,
  lecture_kind TEXT NOT NULL DEFAULT 'theory', search_text TEXT NOT NULL DEFAULT '',
  batch_id INTEGER, created_at INTEGER, updated_at INTEGER);
CREATE TABLE IF NOT EXISTS question_images(
  question_id TEXT PRIMARY KEY, path TEXT NOT NULL, sha256 TEXT, file_id TEXT, file_unique_id TEXT);
CREATE TABLE IF NOT EXISTS sessions(
  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, chat_id INTEGER NOT NULL, scope TEXT NOT NULL,
  mode TEXT NOT NULL, total INTEGER NOT NULL, pos INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'open', tag TEXT, created_at INTEGER, closed_at INTEGER);
CREATE TABLE IF NOT EXISTS session_items(
  session_id TEXT NOT NULL, position INTEGER NOT NULL, question_id TEXT NOT NULL,
  PRIMARY KEY(session_id, position)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS answers(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, question_id TEXT NOT NULL,
  session_id TEXT NOT NULL, payload TEXT NOT NULL, answered_at INTEGER NOT NULL,
  UNIQUE(session_id, question_id));
CREATE TABLE IF NOT EXISTS pending_choices(
  session_id TEXT NOT NULL, question_id TEXT NOT NULL, payload TEXT NOT NULL,
  PRIMARY KEY(session_id, question_id));
CREATE TABLE IF NOT EXISTS stars(
  user_id INTEGER NOT NULL, question_id TEXT NOT NULL, created_at INTEGER,
  PRIMARY KEY(user_id, question_id));
CREATE TABLE IF NOT EXISTS reports(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, question_id TEXT NOT NULL,
  note TEXT, created_at INTEGER, status TEXT NOT NULL DEFAULT 'open', closed_at INTEGER, closed_by INTEGER);
CREATE TABLE IF NOT EXISTS import_batches(
  id INTEGER PRIMARY KEY AUTOINCREMENT, admin_id INTEGER, source_name TEXT, created_at INTEGER,
  status TEXT NOT NULL, total INTEGER DEFAULT 0, valid_count INTEGER DEFAULT 0,
  invalid_count INTEGER DEFAULT 0, written INTEGER DEFAULT 0, note TEXT, committed_at INTEGER);
CREATE TABLE IF NOT EXISTS import_rows(
  batch_id INTEGER NOT NULL, row_no INTEGER NOT NULL, valid INTEGER NOT NULL, error TEXT, data TEXT,
  PRIMARY KEY(batch_id, row_no));
CREATE TABLE IF NOT EXISTS callback_tokens(
  token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, session_id TEXT, qid TEXT, data TEXT,
  expires_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS setting_overrides(
  user_id INTEGER NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY(user_id, key));
CREATE TABLE IF NOT EXISTS broadcasts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, admin_id INTEGER, text TEXT, audience TEXT, status TEXT,
  total INTEGER DEFAULT 0, sent INTEGER DEFAULT 0, failed INTEGER DEFAULT 0, blocked INTEGER DEFAULT 0,
  created_at INTEGER, finished_at INTEGER);
CREATE TABLE IF NOT EXISTS nodes(
  id INTEGER PRIMARY KEY AUTOINCREMENT, parent_id INTEGER NOT NULL DEFAULT 0, name TEXT NOT NULL,
  ppath TEXT NOT NULL DEFAULT '', code TEXT UNIQUE, created_at INTEGER,
  UNIQUE(parent_id, name));
CREATE TABLE IF NOT EXISTS srs(
  user_id INTEGER NOT NULL, question_id TEXT NOT NULL, box INTEGER NOT NULL DEFAULT 0,
  due_day INTEGER NOT NULL, last_ok INTEGER NOT NULL DEFAULT 0, seen_at INTEGER,
  PRIMARY KEY(user_id, question_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS qstats(
  question_id TEXT PRIMARY KEY, n INTEGER NOT NULL DEFAULT 0, ok INTEGER NOT NULL DEFAULT 0,
  dist TEXT NOT NULL DEFAULT '{}') WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS user_stats(
  user_id INTEGER PRIMARY KEY, streak INTEGER NOT NULL DEFAULT 0, best INTEGER NOT NULL DEFAULT 0,
  last_day INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS daily_stats(
  day INTEGER NOT NULL, user_id INTEGER NOT NULL, answers INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(day, user_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS quizzes(
  id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, title TEXT NOT NULL, admin_id INTEGER,
  qids TEXT NOT NULL DEFAULT '[]', shuffle_q INTEGER NOT NULL DEFAULT 1, shuffle_c INTEGER NOT NULL DEFAULT 0,
  feedback TEXT NOT NULL DEFAULT 'end', status TEXT NOT NULL DEFAULT 'open', scope_desc TEXT,
  created_at INTEGER);
CREATE TABLE IF NOT EXISTS quiz_attempts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, quiz_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
  attempt_no INTEGER NOT NULL, session_id TEXT, score INTEGER NOT NULL DEFAULT 0,
  answered INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0, duration INTEGER NOT NULL DEFAULT 0,
  finished_at INTEGER, UNIQUE(quiz_id, user_id, attempt_no));
CREATE TABLE IF NOT EXISTS quiz_results(
  attempt_id INTEGER NOT NULL, question_id TEXT NOT NULL, ok INTEGER NOT NULL,
  PRIMARY KEY(attempt_id, question_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS undo_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, admin_id INTEGER, label TEXT NOT NULL, created_at INTEGER NOT NULL,
  snapshot TEXT NOT NULL, undone INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS pdf_cache(
  key TEXT PRIMARY KEY, file_id TEXT, n INTEGER NOT NULL DEFAULT 0, size INTEGER, created_at INTEGER,
  last_used INTEGER, title TEXT);
CREATE TABLE IF NOT EXISTS question_audio(
  question_id TEXT PRIMARY KEY, path TEXT NOT NULL, sha256 TEXT, file_id TEXT, file_unique_id TEXT,
  link_code TEXT UNIQUE, added_by INTEGER, created_at INTEGER);
CREATE TABLE IF NOT EXISTS web_sessions(
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created_at INTEGER NOT NULL,
  last_used INTEGER, expires_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS web_link_codes(
  code_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS store_topics(
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT UNIQUE, thread_id INTEGER UNIQUE, name TEXT NOT NULL, created_at INTEGER);
CREATE TABLE IF NOT EXISTS media_store(
  id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, kind TEXT, topic_id INTEGER, message_id INTEGER,
  file_id TEXT, file_unique_id TEXT, name TEXT, size INTEGER, mime TEXT, duration INTEGER, width INTEGER, height INTEGER,
  caption TEXT, admin_id INTEGER, created_at INTEGER, chat_id INTEGER, link TEXT);
CREATE TABLE IF NOT EXISTS share_links(
  code TEXT PRIMARY KEY, kind TEXT NOT NULL, file_ids TEXT NOT NULL, title TEXT, created_by INTEGER,
  created_at INTEGER, expires_at INTEGER, max_uses INTEGER, revoked INTEGER NOT NULL DEFAULT 0,
  uses INTEGER NOT NULL DEFAULT 0, audience TEXT NOT NULL DEFAULT 'all', protect INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS share_opens(
  id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, user_id INTEGER, opened_at INTEGER);
CREATE TABLE IF NOT EXISTS lib_nodes(
  id INTEGER PRIMARY KEY AUTOINCREMENT, parent_id INTEGER NOT NULL DEFAULT 0, name TEXT NOT NULL,
  pos INTEGER NOT NULL DEFAULT 0, code TEXT UNIQUE, created_at INTEGER);
CREATE TABLE IF NOT EXISTS lib_files(
  id INTEGER PRIMARY KEY AUTOINCREMENT, node_id INTEGER NOT NULL, media_id INTEGER NOT NULL,
  title TEXT, pos INTEGER NOT NULL DEFAULT 0, downloads INTEGER NOT NULL DEFAULT 0, created_at INTEGER,
  UNIQUE(node_id, media_id));
CREATE TABLE IF NOT EXISTS profile_questions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, label_ar TEXT NOT NULL, kind TEXT NOT NULL, options TEXT NOT NULL DEFAULT '[]',
  lo INTEGER, hi INTEGER, required INTEGER NOT NULL DEFAULT 1, active INTEGER NOT NULL DEFAULT 1,
  pos INTEGER NOT NULL DEFAULT 0, created_at INTEGER, reask_at INTEGER);
CREATE TABLE IF NOT EXISTS profile_answers(
  user_id INTEGER NOT NULL, question_id INTEGER NOT NULL, value TEXT, skipped INTEGER NOT NULL DEFAULT 0,
  updated_at INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(user_id, question_id));
CREATE INDEX IF NOT EXISTS ix_q_act_mod ON questions(active, module, section, lecture);
CREATE INDEX IF NOT EXISTS ix_q_act ON questions(active);
CREATE INDEX IF NOT EXISTS ix_a_user_time ON answers(user_id, answered_at);
CREATE INDEX IF NOT EXISTS ix_a_user_q ON answers(user_id, question_id);
CREATE INDEX IF NOT EXISTS ix_a_q ON answers(question_id);
CREATE INDEX IF NOT EXISTS ix_stars_user ON stars(user_id);
CREATE INDEX IF NOT EXISTS ix_rep_status ON reports(status);
CREATE INDEX IF NOT EXISTS ix_tok_sess ON callback_tokens(session_id);
CREATE INDEX IF NOT EXISTS ix_tok_exp ON callback_tokens(expires_at);
"""

DEFAULT_SETTINGS = {"answer_ttl_days": "7", "backup_every_hours": "24",
                    "solve_all_enabled": "1", "last_backup_at": "0",
                    "flood_events": "25", "flood_window": "10", "flood_mute": "30",
                    "weekly_report": "1", "last_weekly_at": "0", "reminders_enabled": "1",
                    "min_rank_pct": "5"}

# أعمدة جديدة على جداول قديمة (تُضاف بأمان لو مش موجودة، فالتحديث فوق قاعدة قديمة شغال)
ADD_COLUMNS = [
    ("questions", "path", "TEXT NOT NULL DEFAULT '[]'"),
    ("questions", "node_id", "INTEGER NOT NULL DEFAULT 0"),
    ("questions", "shuffle_ok", "INTEGER NOT NULL DEFAULT 0"),
    ("questions", "dup_key", "TEXT NOT NULL DEFAULT ''"),
    ("questions", "owner_id", "INTEGER NOT NULL DEFAULT 0"),   # 0 = البنك العام، رقم الطالب = بنك خاص، -1 = أسئلة اختبار بس
    ("nodes", "owner_id", "INTEGER NOT NULL DEFAULT 0"),
    ("users", "banned", "INTEGER NOT NULL DEFAULT 0"),
    ("import_batches", "owner_id", "INTEGER NOT NULL DEFAULT 0"),
    ("import_batches", "root", "TEXT"),
    ("sessions", "msg_id", "INTEGER"),
    ("sessions", "img_msg", "INTEGER"),
    ("sessions", "audio_msg", "INTEGER"),     # 2.6.0: رسالة صوت السؤال
    ("sessions", "quiz_id", "INTEGER"),
    ("sessions", "feedback", "TEXT NOT NULL DEFAULT 'instant'"),
    ("sessions", "updated_at", "INTEGER"),
    ("sessions", "finalized", "INTEGER NOT NULL DEFAULT 0"),
    ("session_items", "perm", "TEXT"),
    ("user_settings", "show_name", "INTEGER"),
    ("user_settings", "remind", "INTEGER NOT NULL DEFAULT 0"),
    ("user_settings", "remind_hour", "INTEGER NOT NULL DEFAULT 20"),
    ("user_settings", "last_remind_day", "INTEGER NOT NULL DEFAULT 0"),
    # 2.7.0
    ("media_store", "chat_id", "INTEGER"),
    ("media_store", "link", "TEXT"),
    ("user_settings", "lang", "TEXT"),   # 2.7.0: NULL = يتبع الإعداد العام default_lang
]
POST_INDEXES = """
CREATE INDEX IF NOT EXISTS ix_q_node ON questions(node_id, active);
CREATE INDEX IF NOT EXISTS ix_q_owner ON questions(owner_id, active);
CREATE INDEX IF NOT EXISTS ix_q_dup ON questions(dup_key);
CREATE INDEX IF NOT EXISTS ix_nodes_parent ON nodes(parent_id);
CREATE INDEX IF NOT EXISTS ix_srs_due ON srs(user_id, due_day);
CREATE INDEX IF NOT EXISTS ix_qa_user ON quiz_attempts(user_id);
CREATE INDEX IF NOT EXISTS ix_sess_user ON sessions(user_id, status);
CREATE INDEX IF NOT EXISTS ix_libn_parent ON lib_nodes(parent_id);
CREATE INDEX IF NOT EXISTS ix_libf_node ON lib_files(node_id);
CREATE INDEX IF NOT EXISTS ix_libf_media ON lib_files(media_id);
CREATE TRIGGER IF NOT EXISTS trg_nodes_code_ins BEFORE INSERT ON nodes
  WHEN NEW.code IS NULL OR NEW.code=''
  BEGIN SELECT RAISE(ABORT, 'nodes.code required'); END;
CREATE TRIGGER IF NOT EXISTS trg_nodes_code_upd BEFORE UPDATE OF code ON nodes
  WHEN NEW.code IS NULL OR NEW.code=''
  BEGIN SELECT RAISE(ABORT, 'nodes.code required'); END;
"""


class RWLock:
    """قفل قراءة/كتابة: المعالجات العادية shared، واستيراد النسخة exclusive."""

    def __init__(self):
        self._c = threading.Condition()
        self._readers = 0
        self._writer = False
        self._wwait = 0
        self._tl = threading.local()

    @contextmanager
    def shared(self):
        depth = getattr(self._tl, "d", 0)
        if depth:
            self._tl.d = depth + 1
            try:
                yield
            finally:
                self._tl.d -= 1
            return
        with self._c:
            while self._writer or self._wwait:
                self._c.wait()
            self._readers += 1
        self._tl.d = 1
        try:
            yield
        finally:
            self._tl.d = 0
            with self._c:
                self._readers -= 1
                self._c.notify_all()

    @contextmanager
    def exclusive(self):
        with self._c:
            self._wwait += 1
            while self._writer or self._readers:
                self._c.wait()
            self._wwait -= 1
            self._writer = True
        try:
            yield
        finally:
            with self._c:
                self._writer = False
                self._c.notify_all()


LOCK = RWLock()
shared = LOCK.shared
exclusive = LOCK.exclusive

_local = threading.local()
_conns = []
_reg_lock = threading.Lock()
_gen = 0


def conn():
    c = getattr(_local, "c", None)
    if c is None or getattr(_local, "g", -1) != _gen:
        c = sqlite3.connect(str(config.DB_PATH), timeout=5, isolation_level=None,
                            check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.execute("PRAGMA busy_timeout=5000")
        c.execute("PRAGMA foreign_keys=ON")
        with _reg_lock:
            _conns.append(c)
        _local.c = c
        _local.g = _gen
    return c


def close_all():
    """يُستدعى فقط تحت exclusive()."""
    global _gen
    with _reg_lock:
        for c in _conns:
            try:
                c.close()
            except sqlite3.Error:
                pass
        _conns.clear()
        _gen += 1


@contextmanager
def tx():
    """معاملة واحدة. لو اتنادت جوه معاملة تانية بتنضم ليها (الفشل يرجّع الكل)."""
    c = conn()
    depth = getattr(_local, "txd", 0)
    if depth:
        _local.txd = depth + 1
        try:
            yield c
        finally:
            _local.txd -= 1
        return
    c.execute("BEGIN IMMEDIATE")
    _local.txd = 1
    try:
        yield c
        c.execute("COMMIT")
    except BaseException:
        try:
            c.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        _local.txd = 0


def q1(sql, args=()):
    return conn().execute(sql, args).fetchone()


def qa(sql, args=()):
    return conn().execute(sql, args).fetchall()


def ex(sql, args=()):
    return conn().execute(sql, args)


def init():
    for d in (config.BASE, config.MEDIA_DIR, config.BACKUP_DIR, config.TMP_DIR):
        d.mkdir(parents=True, exist_ok=True)
    c = conn()
    c.executescript(SCHEMA)
    for tbl, col, decl in ADD_COLUMNS:
        have = {r[1] for r in c.execute("PRAGMA table_info(%s)" % tbl).fetchall()}
        if col not in have:
            c.execute("ALTER TABLE %s ADD COLUMN %s %s" % (tbl, col, decl))
    import tree
    tree.repair(c, links=False)       # يصلّح code/ppath قبل الفهارس (الأسئلة القديمة بتتحول بعدها)
    c.executescript(POST_INDEXES)
    for k, v in DEFAULT_SETTINGS.items():
        c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (k, v))
    c.execute("PRAGMA user_version=%d" % SCHEMA_VERSION)
    tree.backfill()
    tree.repair(c)
    from plugins import registry
    registry.init_schema()


def get_setting(key, default=None):
    r = q1("SELECT value FROM settings WHERE key=?", (key,))
    return r["value"] if r else default


def get_int(key, default=0):
    try:
        return int(get_setting(key, default))
    except (TypeError, ValueError):
        return default


def set_setting(key, value):
    ex("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key, str(value)))


def touch_user(uid, first_name, username):
    t = now()
    ex("""INSERT INTO users(user_id, first_name, username, first_seen, last_seen, blocked)
          VALUES(?,?,?,?,?,0)
          ON CONFLICT(user_id) DO UPDATE SET first_name=excluded.first_name,
          username=excluded.username, last_seen=excluded.last_seen, blocked=0""",
       (uid, first_name or "", username or "", t, t))


def user_allowed(cfg, uid):
    """نفس قاعدة البوت والويب: الأدمن دايماً، الموقوف لأ، ولو فيه قايمة مسموح لازم يبقى فيها."""
    if is_admin(uid):
        return True
    r = q1("SELECT banned FROM users WHERE user_id=?", (uid,))
    if r and r["banned"]:
        return False
    ids = cfg.get("allowed_user_ids") or []
    return not ids or uid in ids


def is_admin(uid):
    return q1("SELECT 1 FROM admins WHERE user_id=?", (uid,)) is not None


def has_perm(uid, perm):
    return q1("SELECT 1 FROM admin_perms WHERE user_id=? AND perm=?", (uid, perm)) is not None
