# -*- coding: utf-8 -*-
"""يكشف تعارض مفاتيح أزرار الأدمن ("ad"): أي مفتاح اتسجّل مرتين بيخلّي زرار يروح لدالة غلط من غير أي خطأ.
التشغيل:  python check_action_keys.py   (لازم يطلع 0 تعارض)
اتكتب بعد ما زرار الأرشيف (sv) اتخطف من شاشة الإعدادات (settingsui)."""
import ast
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
FILES = ("admin.py", "adminx.py", "settingsui.py", "storage.py", "audio.py", "mybank.py", "importer.py")


# مفاتيح اتعرّفت في admin.py وadminx.py عن قصد (adminx له الأولوية، ونسخة admin.py قديمة ومش بتتنفّذ).
KNOWN_OVERRIDDEN = {"us", "uo"}


def collect():
    seen = {}
    for fn in FILES:
        p = os.path.join(ROOT, fn)
        if not os.path.exists(p):
            continue
        tree = ast.parse(open(p, encoding="utf-8").read())
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name.startswith("_a_"):
                seen.setdefault(node.name[3:], []).append("%s:%d" % (fn, node.lineno))
    return seen


if __name__ == "__main__":
    bad = {k: v for k, v in collect().items() if len(v) > 1 and k not in KNOWN_OVERRIDDEN}
    for k, v in sorted(bad.items()):
        print("تعارض على المفتاح %r: %s" % (k, ", ".join(v)))
    print("%d تعارض" % len(bad))
    sys.exit(1 if bad else 0)
