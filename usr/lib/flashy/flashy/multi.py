"""Mehrere Sticks gleichzeitig beschreiben. Jeder Stick bekommt einen eigenen Prozess:
Fällt einer aus, schreiben die anderen weiter."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from .i18n import T, set_lang
from .util import Interrupted

MAX_DRIVES = 16


def _command(job_file: str) -> list[str]:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return [sys.executable, "-I", os.path.join(root, "run.py"), "--worker", job_file]


class _Drive:
    def __init__(self, index: int, dev: dict, opts: dict, folder: str, emit):
        self.i, self.dev, self.emit = index, dev, emit
        self.percent, self.result = 0.0, None
        job = {**opts, "action": "flash", "device": dev}
        job.pop("devices", None)
        path = os.path.join(folder, f"{index}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(job, f)
        self.proc = subprocess.Popen(_command(path), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     encoding="utf-8", errors="replace", start_new_session=True)
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self):
        for line in self.proc.stdout:
            try:
                ev = json.loads(line)
                kind = ev.get("type")
            except (ValueError, AttributeError):
                ev, kind = {"msg": line.strip()}, "log"
            if kind == "progress":
                self.percent = ev.get("percent") or 0
                self.emit({**ev, "type": "drive", "index": self.i})
            elif kind == "done":
                self.result = ev
            elif ev.get("msg"):
                self.emit({"type": "log", "msg": f"[{self.dev['path']}] {ev['msg']}"})
        rc = self.proc.wait()
        if self.result is None:
            self.result = {"ok": False, "msg": T("Der Schreibvorgang wurde unerwartet beendet (Code {c}).",
                                                 "The write process ended unexpectedly (code {c}).", c=rc)}
        self.emit({"type": "drive", "index": self.i, "percent": 100 if self.result.get("ok") else self.percent,
                   "done": True, "ok": bool(self.result.get("ok")), "cancelled": bool(self.result.get("cancelled")),
                   "msg": self.result.get("msg") or ""})


def _sha256(path: str, stop) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while not stop():
            block = f.read(4 << 20)
            if not block:
                return h.hexdigest()
            h.update(block)
    return ""


def run_multi(opts: dict, emit, cancel_check) -> int:
    """Einstiegspunkt im Root-Prozess. Meldet je Stick „drive“-Ereignisse und am Ende ein „done“ mit allen Ergebnissen."""
    set_lang(opts.get("lang"))
    lock = threading.Lock()

    def say(ev):
        with lock:
            emit(ev)

    folder = tempfile.mkdtemp(prefix="flashy-multi-")
    cancel_file = os.path.join(folder, "cancel")
    started, t0, drives, broken = time.strftime("%Y-%m-%d %H:%M"), time.time(), [], False
    image, sums = opts.get("image"), {}

    def stop_all():
        open(cancel_file, "w").close()

    def checksum():
        try:
            sums["image"] = _sha256(image, lambda: os.path.exists(cancel_file) or not os.path.isdir(folder))
        except OSError as e:
            say({"type": "log", "msg": repr(e)})

    try:
        hasher = threading.Thread(target=checksum, daemon=True)
        try:
            for i, dev in enumerate(opts["devices"]):
                drives.append(_Drive(i, dev, {**opts, "cancel_file": cancel_file}, folder, say))
            if image:
                hasher.start()
            while any(d.thread.is_alive() for d in drives):
                if cancel_check() and not os.path.exists(cancel_file):
                    stop_all()
                say({"type": "progress", "percent": sum(d.percent for d in drives) / len(drives)})
                time.sleep(0.3)
        except (Interrupted, OSError) as e:
            broken = True
            say({"type": "log", "msg": repr(e)})
            stop_all()
            for d in drives:
                d.thread.join(60)
        if image and hasher.ident:
            hasher.join()
        results = [{"path": d.dev["path"], "name": d.dev.get("name") or "", "model": d.dev.get("model") or "",
                    "serial": d.dev.get("serial") or "", "size": d.dev["size"], "ok": bool((d.result or {}).get("ok")),
                    "msg": (d.result or {}).get("msg") or "", "cancelled": bool((d.result or {}).get("cancelled")),
                    "summary": (d.result or {}).get("summary") or {}} for d in drives]
        good = sum(r["ok"] for r in results)
        ok = good == len(opts["devices"])
        done = {"type": "done", "ok": ok, "summary": {
            "mode": "multi", "started": started, "seconds": round(time.time() - t0, 1), "results": results,
            "image": os.path.basename(image or ""), "image_sha256": sums.get("image", "")}}
        if not ok:
            done["cancelled"] = not broken and os.path.exists(cancel_file)
            done["msg"] = T("{g} von {n} Sticks sind fertig, {b} nicht.", "{g} of {n} drives are done, {b} are not.",
                            g=good, n=len(opts["devices"]), b=len(opts["devices"]) - good)
        say(done)
        return 0 if ok else 1
    finally:
        shutil.rmtree(folder, ignore_errors=True)
