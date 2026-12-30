"""JavaScript-API für die Oberfläche (pywebview js_api)."""
from __future__ import annotations

import hashlib
import json
import os
import platform as pyplatform
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from collections import deque

from . import APP_NAME, AUTHOR, DEVELOPER, DONATE_URL, PRO_PRICE, PRO_URL, WEBSITE, __version__, diskimage, hashing, isoinfo, multi, pro, report, terms
from .i18n import T, set_lang, system_lang
from .job import get_platform, interrupted_message, recheck_device, run_job
from .util import APPDIR, IN_FLATPAK, IS_WINDOWS, Interrupted, JobError, flatpak_paths, lies_on_drive, which

BACKUP_EXT = ("img", "vhd", "iso")
MIN_HEIGHT = 390

DEFAULT_SETTINGS = {
    "lang": "auto",
    "linux_mode": "ask",
    "verify": True,
    "eject": False,
    "show_hdd": False,
    "last_dir": "",
    "company": "",
    "terms": 0,
}


def is_admin() -> bool:
    if IS_WINDOWS:
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return os.geteuid() == 0


def worker_command(job_file: str) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--worker", job_file]
    if APPDIR:
        return [os.path.join(APPDIR, "AppRun"), "--worker", job_file]
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    helper = os.path.join(root, "flashy-worker")
    if os.name != "nt" and os.access(helper, os.X_OK) and os.stat(helper).st_uid == 0:
        return [helper, job_file]
    return [sys.executable, os.path.join(root, "run.py"), "--worker", job_file]


APPIMAGE_ROOT_SCRIPT = """set -eu
umask 022
dir=$(mktemp -d /tmp/flashy-root.XXXXXX)
trap 'rm -rf "$dir"' EXIT
cp -- "$1" "$dir/data"
if [ "$(sha256sum < "$dir/data" | cut -d' ' -f1)" != "$2" ]; then
  echo "Die Programmdateien wurden verändert / The program files were modified." >&2
  exit 1
fi
tar -xzf "$dir/data" -C "$dir"
rc=0
"$3" -I -B "$dir/flashy/run.py" --worker "$4" || rc=$?
exit "$rc"
"""


def appimage_launch(python: str) -> tuple:
    """Root kann nicht in das eingehängte AppImage sehen: Programm kopieren, prüfen und in einem Root-Ordner starten."""
    tmpdir = tempfile.mkdtemp(prefix="flashy-job-")
    data = os.path.join(tmpdir, "worker.tar.gz")
    shutil.copyfile(os.path.join(APPDIR, "worker.tar.gz"), data)
    with open(data, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    return tmpdir, ["pkexec", "/bin/sh", "-c", APPIMAGE_ROOT_SCRIPT, "flashy", data, digest, python]


class Api:
    def __init__(self):
        self._window = None
        self._plat = get_platform()
        self._events: deque = deque()
        self._lock = threading.Lock()
        self._running = False
        self._cancel_file = None
        self._cancel_flag = False
        self._proc = None
        self._hash = {"running": False, "percent": 0, "result": None, "cancel": False}
        self._settings = {**DEFAULT_SETTINGS, **_load_settings()}
        set_lang(self._lang())

    def _lang(self):
        return self._settings["lang"] if self._settings["lang"] in ("de", "en") else system_lang()

    def get_platform(self):
        return {
            "os": self._plat.name,
            "os_pretty": f"{pyplatform.system()} {pyplatform.release()}",
            "admin": is_admin(),
            "elevate_via": None if (IS_WINDOWS or is_admin()) else ("pkexec" if which("pkexec") else None),
            "supports_fs": list(self._plat.supports_fs),
            "version": __version__,
            "app": APP_NAME, "author": AUTHOR, "developer": DEVELOPER, "website": WEBSITE,
            "donate": DONATE_URL,
            "pro": {"available": pro.available(), "active": pro.active(), "url": PRO_URL, "price": PRO_PRICE},
            "persistence": not IS_WINDOWS,
            "can_split_wim": bool(getattr(self._plat, "can_split_wim", lambda: True)()),
            "wtg_missing": self._plat.wtg_missing(),
            "lang": self._lang(),
            "settings": dict(self._settings),
            "terms": None if terms.accepted(self._settings) else terms.text(self._lang()),
        }

    def set_setting(self, key, value):
        if key not in DEFAULT_SETTINGS:
            return False
        self._settings[key] = value
        _save_settings(self._settings)
        if key == "lang":
            set_lang(self._lang())
        return True

    def accept_terms(self):
        return self.set_setting("terms", terms.VERSION)

    def list_devices(self, show_hdd=False):
        try:
            if hasattr(self._plat, "scan"):
                devices, damaged = self._plat.scan(bool(show_hdd))
            else:
                devices, damaged = self._plat.list_devices(bool(show_hdd)), []
            return {"ok": True, "devices": devices, "damaged": damaged}
        except Exception as e:
            return {"ok": False, "msg": str(e), "devices": []}

    def list_optical(self):
        fn = getattr(self._plat, "list_optical", None)
        return {"devices": fn() if fn else []}

    def close(self):
        if not self._running:
            self._window.destroy()

    def fit(self, delta):
        """Fenster nach unten vergrößern/verkleinern, damit alles ohne Scrollen sichtbar ist."""
        try:
            delta = int(delta)
            win = self._window
            height = int(win.height) + delta
            cap = 10 ** 5
            try:
                import webview
                cap = min(int(s.height) for s in webview.screens) - 60
            except Exception:
                pass
            height = max(MIN_HEIGHT, min(height, cap))
            if height != int(win.height):
                win.resize(int(win.width), height)
                keep = getattr(self._plat, "keep_on_screen", None)
                if keep:
                    keep(win.native.Handle.ToInt64())
            return True
        except Exception:
            return False

    def pick_image(self):
        disk = "*.img;*.IMG;*.raw;*.bin;*.vhd;*.VHD;*.zip;*.ZIP;*.xz;*.gz;*.bz2;*.zst"
        types = (T("ISO Abbilder (*.iso;*.ISO;*.Iso)", "ISO images (*.iso;*.ISO;*.Iso)"),
                 T(f"Disk Abbilder ({disk})", f"Disk images ({disk})"),
                 T(f"Alle Abbilder (*.iso;*.ISO;{disk})", f"All images (*.iso;*.ISO;{disk})"))
        start_dir = self._settings.get("last_dir") or ""
        if not os.path.isdir(start_dir):
            start_dir = _default_dir()
        res = self._window.create_file_dialog(_dialog_kind("OPEN"), directory=start_dir,
                                             allow_multiple=False, file_types=types)
        if not res:
            return None
        path = res[0] if isinstance(res, (list, tuple)) else res
        if not str(path).lower().endswith((".iso", ".vhdx") + diskimage.DISK_EXT):
            return {"ok": False, "msg": T("Bitte eine ISO-Datei oder ein Disk-Abbild (IMG, VHD, ZIP) auswählen.",
                                          "Please select an ISO file or a disk image (IMG, VHD, ZIP).")}
        self.set_setting("last_dir", os.path.dirname(path))
        return self.analyze(path)

    def analyze(self, path):
        try:
            return {"ok": True, "info": isoinfo.analyze(path)}
        except Exception as e:
            return {"ok": False, "msg": T("Abbild konnte nicht gelesen werden: {e}", "Could not read image: {e}", e=e)}

    def pick_backup_target(self, dev_name, ext="img"):
        ext = ext if ext in BACKUP_EXT else "img"
        name = "".join(c if c.isalnum() or c in "-_" else "_" for c in (dev_name or "usb"))[:40]
        fname = f"{name}_{time.strftime('%Y-%m-%d')}.{ext}"
        start_dir = self._settings.get("last_dir") or ""
        if not os.path.isdir(start_dir):
            start_dir = _default_dir()
        res = self._window.create_file_dialog(_dialog_kind("SAVE"), directory=start_dir, save_filename=fname)
        if not res:
            return None
        path = res[0] if isinstance(res, (list, tuple)) else res
        if not path.lower().endswith("." + ext):
            path += "." + ext
        return path

    def open_url(self, url):
        if isinstance(url, str) and url.startswith("https://"):
            webbrowser.open(url)

    def save_log(self, text):
        res = self._window.create_file_dialog(_dialog_kind("SAVE"), directory=_default_dir(), save_filename="flashy.log")
        if not res:
            return False
        path = res[0] if isinstance(res, (list, tuple)) else res
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        except OSError:
            return False
        return True

    def activate_pro(self, key):
        ok, msg = pro.activate(key)
        return {"ok": ok, "msg": msg}

    def save_report(self, summary):
        name = f"flashy_{time.strftime('%Y-%m-%d_%H-%M')}.html"
        res = self._window.create_file_dialog(_dialog_kind("SAVE"), directory=_default_dir(), save_filename=name)
        if not res:
            return None
        path = res[0] if isinstance(res, (list, tuple)) else res
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(report.build(summary, self._settings.get("company") or ""))
        except (OSError, KeyError, TypeError) as e:
            return {"ok": False, "msg": str(e)}
        return {"ok": True, "path": path}

    def start_checksum(self, path):
        self._hash["cancel"] = True
        h = self._hash = {"running": True, "percent": 0, "result": None, "cancel": False}

        def work():
            try:
                h["result"] = hashing.compute(path, on_progress=lambda pc: h.__setitem__("percent", pc),
                                              cancel=lambda: h["cancel"])
            except OSError as e:
                h["error"] = str(e)
            finally:
                h["running"] = False

        threading.Thread(target=work, daemon=True).start()
        return True

    def poll_checksum(self):
        h = self._hash
        return {"running": h["running"], "percent": round(h["percent"], 1), "result": h["result"], "error": h.get("error")}

    def cancel_checksum(self):
        self._hash["cancel"] = True

    def start(self, opts):
        with self._lock:
            if self._running:
                return {"ok": False, "msg": T("Es läuft bereits ein Vorgang.", "An operation is already running.")}
            self._running = True
            self._events.clear()
            self._cancel_flag = False
            self._cancel_file = None
        try:
            return self._start(opts)
        except Exception as e:
            self._running = False
            return {"ok": False, "msg": str(e)}

    def _start(self, opts):
        if not isinstance(opts, dict):
            self._running = False
            return {"ok": False, "msg": "invalid"}
        action = opts.get("action")
        if action == "multi":
            opts["devices"] = check_drives(self._plat, opts.get("devices"))
            fresh = None
        else:
            fresh = recheck_device(self._plat, opts.get("device") or {}, action == "repair")
            opts["device"] = fresh
        if action not in ("flash", "backup", "repair", "multi"):
            self._running = False
            return {"ok": False, "msg": "invalid"}
        if action == "backup":
            err = _check_backup_path(opts.get("backup_path"), fresh)
            if err:
                self._running = False
                return {"ok": False, "msg": err}
        opts["lang"] = self._lang()
        try:
            opts["locale"] = self._plat.host_locale()
        except Exception:
            pass
        if opts.get("image"):
            if not os.path.isfile(opts["image"]):
                self._running = False
                return {"ok": False, "msg": T("Die ISO-Datei wurde nicht gefunden: {p}", "ISO file not found: {p}", p=opts["image"])}
            opts["image_info"] = isoinfo.analyze(opts["image"])
        if hasattr(os, "getuid"):
            opts["uid"], opts["gid"] = os.getuid(), os.getgid()

        if IS_WINDOWS or is_admin():
            threading.Thread(target=self._run_inproc, args=(opts,), daemon=True).start()
            return {"ok": True}

        if not which("pkexec"):
            self._running = False
            return {"ok": False, "msg": T("Root-Rechte nötig: bitte Flashy mit 'sudo' starten oder polkit (pkexec) installieren.",
                                          "Root rights required: please start Flashy with 'sudo' or install polkit (pkexec).")}
        try:
            tmpdir, cmd = self._worker_launch()
        except JobError as e:
            self._running = False
            return {"ok": False, "msg": str(e)}
        self._cancel_file = os.path.join(tmpdir, "cancel")
        opts["cancel_file"] = self._cancel_file
        if self._cancel_flag:
            shutil.rmtree(tmpdir, ignore_errors=True)
            self._emit({"type": "done", "ok": False, "cancelled": True, "msg": T("Vorgang abgebrochen.", "Operation cancelled.")})
            return {"ok": True}
        job_file = os.path.join(tmpdir, "job.json")
        with open(job_file, "w", encoding="utf-8") as f:
            json.dump(opts, f)
        try:
            self._proc = subprocess.Popen([*cmd, job_file], stdout=subprocess.PIPE,
                                          stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                          errors="replace", bufsize=1)
        except OSError as e:
            self._running = False
            shutil.rmtree(tmpdir, ignore_errors=True)
            return {"ok": False, "msg": T("Start mit Root-Rechten fehlgeschlagen: {e}", "Starting with root rights failed: {e}", e=e)}
        threading.Thread(target=self._read_worker, args=(tmpdir,), daemon=True).start()
        return {"ok": True}

    @staticmethod
    def _worker_launch():
        """Ordner für die Auftragsdatei und Startbefehl (ohne Auftragsdatei) für den Root-Prozess."""
        if APPDIR:
            py = which("python3")
            if not py:
                raise JobError(T("Für das Schreiben braucht Flashy „python3“ auf dem System.",
                                 "To write drives, Flashy needs “python3” on the system."))
            return appimage_launch(py)
        if not IN_FLATPAK:
            cmd = worker_command("")[:-1]
            return tempfile.mkdtemp(prefix="flashy-job-"), ["pkexec", *cmd]
        app_path, shared = flatpak_paths()
        py = which("python3")
        if not py or not app_path:
            raise JobError(T("Für das Schreiben braucht Flashy „python3“ auf dem System (außerhalb von Flatpak).",
                             "To write drives, Flashy needs “python3” on the system (outside of Flatpak)."))
        cmd = ["flatpak-spawn", "--host", "pkexec", py, "-I", os.path.join(app_path, "lib", "flashy", "run.py"), "--worker"]
        return tempfile.mkdtemp(prefix="flashy-job-", dir=shared), cmd

    def _emit(self, ev):
        self._events.append(ev)
        if ev.get("type") == "done":
            self._running = False

    def _run_inproc(self, opts):
        (multi.run_multi if opts.get("action") == "multi" else run_job)(opts, self._emit, lambda: self._cancel_flag)

    def _read_worker(self, tmpdir):
        got_done = False
        for line in self._proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                ev = None
            if not isinstance(ev, dict):
                ev = {"type": "log", "msg": line}
            if ev.get("type") == "done":
                got_done = True
            self._emit(ev)
        rc = self._proc.wait()
        if not got_done:
            if rc in (126, 127):
                msg = T("Die Root-Rechte wurden nicht erteilt.", "Root rights were not granted.")
            elif rc < 0:
                msg = interrupted_message(-rc)
            else:
                msg = T("Der Schreibvorgang wurde unerwartet beendet (Code {c}). Details stehen im Protokoll.",
                        "The write process ended unexpectedly (code {c}). See the log for details.", c=rc)
            self._emit({"type": "done", "ok": False, "msg": msg})
        shutil.rmtree(tmpdir, ignore_errors=True)

    def poll(self):
        evs = []
        while self._events:
            evs.append(self._events.popleft())
        return {"running": self._running, "events": evs}

    def cancel(self):
        self._cancel_flag = True
        if self._cancel_file:
            try:
                open(self._cancel_file, "w").close()
            except OSError:
                pass
        return True


def _settings_path() -> str:
    if IS_WINDOWS:
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "Flashy", "settings.json")


def _load_settings() -> dict:
    try:
        with open(_settings_path(), encoding="utf-8") as f:
            data = json.load(f)
        return {k: v for k, v in data.items() if k in DEFAULT_SETTINGS and type(v) is type(DEFAULT_SETTINGS[k])}
    except (OSError, ValueError, AttributeError):
        return {}


def _save_settings(data: dict):
    path = _settings_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".new", "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(path + ".new", path)
    except OSError:
        pass


def check_drives(plat, wanted) -> list[dict]:
    """Auswahl für mehrere Sticks: Lizenz, Anzahl, keiner doppelt, alle noch dieselben."""
    if not pro.active():
        raise JobError(T("Mehrere Sticks gleichzeitig gehören zu Flashy Pro.", "Writing several drives at once is part of Flashy Pro."))
    drives = [recheck_device(plat, d) for d in wanted or []]
    if not drives or len({d["path"] for d in drives}) != len(drives) or any(d.get("optical") for d in drives):
        raise JobError(T("Bitte die Sticks erneut auswählen.", "Please select the drives again."))
    if len(drives) > multi.MAX_DRIVES:
        raise JobError(T("Höchstens {n} Sticks auf einmal.", "At most {n} drives at once.", n=multi.MAX_DRIVES))
    return drives


def _check_backup_path(path, dev: dict) -> str | None:
    """Zieldatei für ein Backup prüfen: gültiger Ordner und nicht auf dem Stick selbst."""
    if not isinstance(path, str) or not path.lower().endswith(tuple("." + e for e in BACKUP_EXT)):
        return T("Bitte eine Zieldatei mit der Endung .img, .vhd oder .iso wählen.",
                 "Please choose a target file ending in .img, .vhd or .iso.")
    folder = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(folder) or path.startswith(("/dev/", "\\\\.\\")):
        return T("Der Zielordner existiert nicht.", "The target folder does not exist.")
    if lies_on_drive(folder, dev):
        return T("Die Sicherung kann nicht auf dem Stick selbst gespeichert werden.",
                 "The backup cannot be saved on the drive itself.")
    return None


def _dialog_kind(kind: str):
    """Dateidialog-Typ für alte (OPEN_DIALOG) und neue (FileDialog.OPEN) pywebview-Versionen."""
    import webview
    fd = getattr(webview, "FileDialog", None)
    if fd is not None and hasattr(fd, kind):
        return getattr(fd, kind)
    return getattr(webview, f"{kind}_DIALOG")


def _default_dir() -> str:
    for name in ("Downloads", "Download"):
        p = os.path.join(os.path.expanduser("~"), name)
        if os.path.isdir(p):
            return p
    return os.path.expanduser("~")


def worker_main(job_file: str) -> int:
    """Wird mit Root-Rechten gestartet (pkexec). Kommuniziert über JSON-Zeilen auf stdout."""
    with open(job_file, encoding="utf-8") as f:
        opts = json.load(f)
    cancel_file = opts.get("cancel_file")

    def emit(ev):
        try:
            sys.stdout.write(json.dumps(ev) + "\n")
            sys.stdout.flush()
        except (OSError, ValueError, RuntimeError):
            pass

    import signal

    def on_signal(signum, _frame):
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            signal.signal(sig, signal.SIG_IGN)
        emit({"type": "log", "msg": f"Signal {signum}"})
        raise Interrupted(signum)

    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, on_signal)
    if hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_IGN)
    job = multi.run_multi if opts.get("action") == "multi" else run_job
    return job(opts, emit, lambda: bool(cancel_file and os.path.exists(cancel_file)))
