# -*- coding: utf-8 -*-
"""أوامر البوت المركزي على بوت الملفات: python hubctl.py <settings|set|admins|addadmin|deladmin|init> ..."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import store  # noqa: E402

SETTINGS = (
    ("quota_mb", "مساحة المؤقت على السيرفر", 2048, ((1024, "1 جيجا"), (2048, "2 جيجا"), (5120, "5 جيجا"), (8192, "8 جيجا"))),
)


def main(argv):
    db = store.Store(Path(os.environ["BLUEMED_HOME"]) / "files.db")
    cmd = argv[0]
    if cmd == "settings":
        out = [dict(key=k, label=label, value=db.get_int(k, d), shown=dict(ch).get(db.get_int(k, d), db.get_int(k, d)),
                    presets=[list(c) for c in ch], help="", custom=False) for k, label, d, ch in SETTINGS]
    elif cmd == "set":
        ok = {k: [c[0] for c in ch] for k, _l, _d, ch in SETTINGS}
        if argv[1] not in ok or int(argv[2]) not in ok[argv[1]]:
            out = {"error": "قيمة غير صالحة"}
        else:
            db.set(argv[1], int(argv[2]))
            out = {}
    else:
        out = {}
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
