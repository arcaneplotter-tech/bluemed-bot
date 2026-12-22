# -*- coding: utf-8 -*-
"""إعدادات البوت والمسارات والحدود. التوكن يُقرأ من bot_config.json فقط."""
import getpass
import json
import os
import re
import sys
from pathlib import Path

VERSION = "3.0.0"
BRAND = os.environ.get("BLUEMED_BRAND") or "BLUE MED"   # 3.0: اسم البراند لكل بوت

BASE = Path(os.environ.get("BLUEMED_HOME") or Path(__file__).resolve().parent)
CONFIG_PATH = BASE / "bot_config.json"
DB_PATH = BASE / "bot_data.db"
MEDIA_DIR = BASE / "media"
BACKUP_DIR = BASE / "backups"
TMP_DIR = BASE / "tmp"
OFFSET_PATH = BASE / "tg_offset.json"

MAX_FILE_BYTES = 20 * 1024 * 1024      # حد الملف الوارد
MAX_PHOTO_BYTES = 10 * 1024 * 1024     # حد تليجرام للصور (sendPhoto)
MAX_BATCH_ROWS = 5000
MAX_SESSION_COUNT = 200
SEND_RATE = 22.0                       # رسالة/ثانية (أقل من 25)
WORKERS = int(os.environ.get("BLUEMED_WORKERS") or 4)
KEEP_LOCAL_BACKUPS = 3
KEEP_LOCAL_DB_ONLY = 7
MAX_PRIVATE_QUESTIONS = 400             # أقصى عدد أسئلة في البنك الخاص للطالب
STUDENT_FILE_BYTES = 5 * 1024 * 1024    # حد ملف الطالب
MAX_DEPTH = 8                          # أقصى عدد مستويات في التصنيف
UNDO_SECONDS = 3 * 3600                # مدة التراجع عن آخر عملية
PRUNE_MIN_AGE_DAYS = 7                 # العقدة الفاضية الأحدث من كده ماتتمسحش
SRS_INTERVALS = (1, 2, 3, 5, 7, 14, 30)  # أيام المراجعة المتباعدة حسب الصندوق

PERMS = ("upload", "reports", "broadcast", "backup", "progress", "admins")

_TOKEN_RE = re.compile(r"^\d{3,}:[A-Za-z0-9_-]{20,}$")


def _write_config(cfg):
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), "utf-8")
    try:
        os.chmod(str(CONFIG_PATH), 0o600)
    except OSError:
        pass


def load_config(force_setup=False):
    cfg = {}
    if CONFIG_PATH.exists():
        try:
            cfg = json.loads(CONFIG_PATH.read_text("utf-8"))
        except ValueError:
            raise SystemExit("bot_config.json مش JSON سليم. صلّحه أو امسحه.")
    token = str(cfg.get("token") or "").strip()
    if force_setup or not token:
        if not sys.stdin or not sys.stdin.isatty():
            raise SystemExit(
                "مفيش توكن في bot_config.json. افتح الملف وحط التوكن في الحقل token "
                "(أو شغّل: python surgery_bot.py --setup)")
        token = getpass.getpass("ألصق توكن البوت من BotFather (مش هيظهر): ").strip()
        cfg["token"] = token
        cfg.setdefault("allowed_user_ids", [])
        _write_config(cfg)
        print("اتحفظ التوكن في bot_config.json")
    if not _TOKEN_RE.match(token):
        raise SystemExit("شكل التوكن غلط. لازم يكون زي 123456:ABC... من BotFather.")
    ids = []
    for x in cfg.get("allowed_user_ids") or cfg.get("allowed") or []:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            pass
    cfg["token"] = token
    cfg["allowed_user_ids"] = ids
    cfg.setdefault("api_base", "https://api.telegram.org")
    # 2.6.0: جروب التخزين الرسمي (رقم سالب للسوبر جروب). 0 = الميزة مقفولة.
    try:
        cfg["storage_group_id"] = int(str(cfg.get("storage_group_id") or 0).strip())
    except ValueError:
        cfg["storage_group_id"] = 0
    # 2.6.0: صفحة «تقدمي» على الويب. web_port فاضي = متغير PORT أو 8080.
    cfg["web_enabled"] = bool(cfg.get("web_enabled", True))
    cfg["web_port"] = None if cfg.get("web_port") in (None, "") else int(cfg["web_port"])
    cfg["web_public_url"] = str(cfg.get("web_public_url") or "").strip().rstrip("/")
    cfg["web_host"] = str(cfg.get("web_host") or "0.0.0.0")
    cfg["web_trusted_proxy"] = str(cfg.get("web_trusted_proxy") or "").strip()
    cfg["web_allow_origin"] = str(cfg.get("web_allow_origin") or "").strip()
    # 3.0: تحت المشغّل المركزي الويب بيسمع داخلياً بس، والبورت العام عند الموزّع
    hub_port = os.environ.get("BLUEMED_WEB_PORT")
    if hub_port:
        cfg["web_port"], cfg["web_host"], cfg["web_trusted_proxy"] = int(hub_port), "127.0.0.1", "127.0.0.1"
    return cfg
