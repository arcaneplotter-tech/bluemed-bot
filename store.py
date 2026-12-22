# -*- coding: utf-8 -*-
"""قاعدة بوت الملفات."""
import secrets
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS folders(id INTEGER PRIMARY KEY AUTOINCREMENT, parent INTEGER NOT NULL DEFAULT 0,
  name TEXT NOT NULL, hidden INTEGER NOT NULL DEFAULT 0, code TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS files(id INTEGER PRIMARY KEY AUTOINCREMENT, folder INTEGER NOT NULL DEFAULT 0,
  name TEXT NOT NULL, kind TEXT NOT NULL, file_id TEXT NOT NULL, unique_id TEXT, size INTEGER, mime TEXT,
  chat_id INTEGER, msg_id INTEGER, added_by INTEGER, created_at INTEGER, downloads INTEGER NOT NULL DEFAULT 0,
  code TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS links(token_hash TEXT PRIMARY KEY, file INTEGER NOT NULL, mode TEXT NOT NULL,
  expires_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS temp(file INTEGER PRIMARY KEY, path TEXT NOT NULL, size INTEGER, used_at INTEGER);
CREATE TABLE IF NOT EXISTS users(uid INTEGER PRIMARY KEY, name TEXT, seen INTEGER);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""


class Store(object):
    def __init__(self, path):
        self.c = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None, timeout=10)
        self.c.row_factory = sqlite3.Row
        self.c.execute("PRAGMA journal_mode=WAL")
        self.c.executescript(SCHEMA)
        self.lock = threading.RLock()

    def run(self, sql, args=()):
        with self.lock:
            return self.c.execute(sql, args)

    def all(self, sql, args=()):
        with self.lock:
            return self.c.execute(sql, args).fetchall()

    def one(self, sql, args=()):
        with self.lock:
            return self.c.execute(sql, args).fetchone()

    def get_int(self, key, default):
        r = self.one("SELECT value FROM settings WHERE key=?", (key,))
        try:
            return int(r["value"]) if r else default
        except ValueError:
            return default

    def set(self, key, value):
        self.run("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key, str(value)))

    def touch(self, uid, name):
        self.run("INSERT OR REPLACE INTO users(uid,name,seen) VALUES(?,?,?)", (uid, name, int(time.time())))

    def folder(self, fid):
        return self.one("SELECT * FROM folders WHERE id=?", (fid,)) if fid else None

    def file(self, fid):
        return self.one("SELECT * FROM files WHERE id=?", (fid,))

    def children(self, parent):
        return self.all("SELECT * FROM folders WHERE parent=? ORDER BY name", (parent,))

    def files(self, folder):
        return self.all("SELECT * FROM files WHERE folder=? ORDER BY name, id", (folder,))

    def subtree(self, fid):
        out, todo = {fid}, [fid]
        while todo:
            for d in self.children(todo.pop()):
                if d["id"] not in out:
                    out.add(d["id"])
                    todo.append(d["id"])
        return out

    def path(self, fid):
        names, seen = [], set()
        while fid and fid not in seen:
            seen.add(fid)
            d = self.folder(fid)
            if not d:
                break
            names.append(d["name"])
            fid = d["parent"]
        return " / ".join(reversed(names)) or "الرئيسية"

    def add_folder(self, parent, name):
        r = self.one("SELECT id FROM folders WHERE parent=? AND name=?", (parent, name))
        if r:
            return r["id"]
        return self.run("INSERT INTO folders(parent,name,code) VALUES(?,?,?)",
                        (parent, name, secrets.token_urlsafe(6))).lastrowid

    def add_file(self, folder, uid, f):
        return self.run("""INSERT INTO files(folder,name,kind,file_id,unique_id,size,mime,chat_id,msg_id,added_by,
                           created_at,code) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (folder, f["name"], f["kind"], f["file_id"], f["unique"], f["size"], f["mime"], f["chat_id"],
                         f["msg_id"], uid, int(time.time()), secrets.token_urlsafe(6))).lastrowid
