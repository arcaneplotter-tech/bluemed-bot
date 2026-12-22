# -*- coding: utf-8 -*-
"""الشغل التقيل في عملية فرعية: سطور JSON رايح جاي، مهلة، وحد رام (RSS)."""
import json
import logging
import os
import queue
import subprocess
import threading
import time


log = logging.getLogger("worker")


class WorkerError(Exception):
    pass


def rss_mb(pid):
    try:
        with open("/proc/%d/status" % pid) as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def _nice():
    try:
        os.nice(10)
    except (OSError, AttributeError):
        pass


class Proc(object):
    """عملية فرعية واحدة. طلب واحد في المرة (المنادي بيمسك قفله)."""

    def __init__(self, argv, env=None):
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  text=True, encoding="utf-8", env=env,
                                  preexec_fn=_nice if os.name == "posix" else None)
        self.q = queue.Queue()
        threading.Thread(target=self._read, name="worker-read", daemon=True).start()

    def _read(self):
        try:
            for line in self.p.stdout:
                self.q.put(line)
        except (OSError, ValueError):
            pass
        self.q.put(None)

    def alive(self):
        return self.p.poll() is None

    def send(self, obj):
        try:
            self.p.stdin.write(json.dumps(obj) + "\n")
            self.p.stdin.flush()
        except (OSError, ValueError):
            raise WorkerError("العملية الفرعية وقفت")

    def recv(self, timeout, max_rss=0):
        """أول سطر JSON. بيقتل العملية لو المهلة خلصت أو الرام عدّت الحد."""
        end = time.time() + timeout
        while True:
            try:
                line = self.q.get(timeout=0.2)
            except queue.Empty:
                if max_rss and rss_mb(self.p.pid) > max_rss:
                    self.kill()
                    raise WorkerError("الملف أتقل من إمكانيات السيرفر (الرام)")
                if time.time() > end:
                    self.kill()
                    raise WorkerError("العملية أخدت وقت أطول من المسموح")
                continue
            if line is None:
                self.kill()
                raise WorkerError("العملية الفرعية وقفت")
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                return obj

    def kill(self):
        try:
            self.p.kill()
            self.p.wait(5)
        except (OSError, subprocess.SubprocessError):
            pass
        for f in (self.p.stdin,):
            try:
                f.close()
            except (OSError, ValueError):
                pass
