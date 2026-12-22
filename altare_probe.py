# -*- coding: utf-8 -*-
"""2.7.1: فحص الاستضافة (قراءة بس) قبل الميزات الجاية: الويب، Telethon، ضغط PDF.

من البوت: الأمر /probe (للأدمن اللي معاه صلاحية «الأدمنز»). ومن الطرفية: python altare_probe.py
ما بيثبّتش حاجة، وما بيسيبش ملفات، وما بيطبعش التوكن ولا أي سر."""
import os
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import time

PACKAGES = (("telethon==1.46.0", False), ("cryptg==0.6.1", True), ("pikepdf==10.18.5", True), ("Pillow", True))
TG_DC = "149.154.167.51"          # مركز بيانات تليجرام 2 (MTProto)
WRITE_MB = 200


def _line(ok, name, value):
    mark = "✅" if ok else ("❌" if ok is False else "ℹ️")
    return "%s %s: %s" % (mark, name, value)


def _tcp(port):
    try:
        t = time.time()
        with socket.create_connection((TG_DC, port), timeout=8):
            return _line(True, "اتصال MTProto بورت %d" % port, "%.0f ms" % ((time.time() - t) * 1000))
    except OSError as e:
        return _line(False, "اتصال MTProto بورت %d" % port, type(e).__name__)


def _pip(spec, binary_only):
    """محاكاة تثبيت بس (--dry-run): هل فيه نسخة تنفع للسيرفر ده؟ مفيش حاجة بتتثبت."""
    cmd = [sys.executable, "-m", "pip", "install", "--dry-run", "--ignore-installed", "--no-deps",
           "--disable-pip-version-check", "-q"]
    if binary_only:
        cmd.append("--only-binary=:all:")
    try:
        r = subprocess.run(cmd + [spec], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        return _line(False, "pip " + spec, type(e).__name__)
    if r.returncode == 0:
        return _line(True, "pip " + spec, "متاحة")
    tail = (r.stderr or "").strip().splitlines()
    return _line(False, "pip " + spec, (tail[-1] if tail else "فشل")[:150])


def _write_speed(folder):
    free = shutil.disk_usage(folder).free
    if free < 1024 ** 3:
        return _line(None, "سرعة الكتابة", "اتعدّت (الفاضي أقل من 1GB)")
    chunk = os.urandom(1024 * 1024)
    try:
        with tempfile.NamedTemporaryFile(dir=folder, prefix="probe_") as f:      # بيتمسح لوحده
            t = time.time()
            for _ in range(WRITE_MB):
                f.write(chunk)
            f.flush()
            os.fsync(f.fileno())
            return _line(True, "سرعة الكتابة", "%.0f MB/s" % (WRITE_MB / max(time.time() - t, 0.001)))
    except OSError as e:
        return _line(False, "الكتابة على الديسك", type(e).__name__)


def run(web_port=None, public_url="", folder=".", net=True, pip=True, disk=True):
    out = []
    v = sys.version_info
    out.append(_line(v >= (3, 11), "Python", platform.python_version() + ("" if v >= (3, 11) else " (محتاجين 3.11+)")))
    m = platform.machine()
    out.append(_line(m.lower() in ("x86_64", "amd64"), "المعمارية", m))
    env = {k: os.environ.get(k) or "—" for k in ("PORT", "SERVER_PORT", "SERVER_IP")}
    out.append(_line(None, "متغيرات السيرفر", " · ".join("%s=%s" % kv for kv in env.items())))
    sp = os.environ.get("SERVER_PORT")
    out.append(_line(None if web_port is None else (not sp or str(web_port) == sp), "بورت الويب اللي البوت سامع عليه",
                     "%s%s" % (web_port or "الويب مش شغال",
                               " (بورت السيرفر %s: حط web_port بالقيمة دي)" % sp
                               if sp and web_port and str(web_port) != sp else "")))
    out.append(_line(public_url.startswith("https://"), "web_public_url", public_url or "فاضي"))
    try:
        r = subprocess.run([sys.executable, "-c", "print(1)"], capture_output=True, timeout=30)
        out.append(_line(r.returncode == 0, "تشغيل عملية فرعية", "شغال" if r.returncode == 0 else "فشل"))
    except (OSError, subprocess.SubprocessError) as e:
        out.append(_line(False, "تشغيل عملية فرعية", type(e).__name__))
    out.append(_line(os.path.exists("/proc/self/status"), "قراءة استهلاك الرام", "/proc"))
    mem = "؟"
    for p in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            with open(p) as f:
                s = f.read().strip()
            mem = "بدون حد" if s == "max" or int(s) > 1 << 50 else "%.0f MB" % (int(s) / 1048576.0)
            break
        except (OSError, ValueError):
            pass
    cores = os.cpu_count()
    try:
        with open("/sys/fs/cgroup/cpu.max") as f:
            q, per = f.read().split()
        if q != "max":
            cores = "%.2f" % (float(q) / float(per))
    except (OSError, ValueError):
        pass
    out.append(_line(None, "حد الرام / الكور", "%s / %s" % (mem, cores)))
    out.append(_line(None, "مساحة فاضية على الديسك", "%.1f GB" % (shutil.disk_usage(folder).free / 1024.0 ** 3)))
    if disk:
        out.append(_write_speed(folder))
    if net:
        out += [_tcp(443), _tcp(80)]
    if pip:
        out += [_pip(spec, b) for spec, b in PACKAGES]
    return "\n".join(out)


if __name__ == "__main__":
    print(run(folder=os.path.dirname(os.path.abspath(__file__))))
