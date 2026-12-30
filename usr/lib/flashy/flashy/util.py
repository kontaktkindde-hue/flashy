"""Gemeinsame Hilfsfunktionen: Prozessaufrufe, Größenformatierung, Abbruch, Logging."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time

IS_WINDOWS = os.name == "nt"
IS_LINUX = sys.platform.startswith("linux")
FLATPAK_INFO = "/.flatpak-info"
IN_FLATPAK = IS_LINUX and os.path.exists(FLATPAK_INFO)
APPDIR = os.environ.get("FLASHY_APPDIR", "") if IS_LINUX else ""

MiB = 1024 * 1024
GiB = 1024 * MiB
FAT32_MAX_FILE = 4 * GiB - 1


class Cancelled(Exception):
    """Wird geworfen, wenn der Nutzer den Vorgang abbricht."""


class JobError(Exception):
    """Fehler mit verständlicher Meldung für die Oberfläche."""


class Interrupted(BaseException):
    """Der Schreibprozess hat ein Beendigungssignal bekommen (Abmelden, Herunterfahren, kill)."""

    def __init__(self, signum: int):
        super().__init__(signum)
        self.signum = signum


DEVICE_GONE_MARKERS = ("input/output error", "eingabe-/ausgabefehler", "no such device", "kein passendes gerät",
                       "no medium found", "kein medium gefunden", "no such device or address")


def device_gone_message(detail: str = "") -> str:
    from .i18n import T
    return T("Der USB-Stick antwortet nicht mehr{d}. Bitte den Stick abziehen, kurz warten und an einem anderen "
             "USB-Anschluss wieder einstecken – am besten direkt am PC, nicht an einem Hub oder der Gehäusefront. "
             "Dann erneut versuchen. Passiert das wieder, ist der Stick wahrscheinlich defekt oder gefälscht: "
             "„Defekte Blöcke suchen“ zeigt das.",
             "The USB drive stopped responding{d}. Please unplug it, wait a moment and plug it into a different "
             "USB port – ideally directly on the PC, not a hub or the front panel. Then try again. If it happens "
             "again, the drive is probably faulty or fake: “Check for bad blocks” will show that.",
             d=f" ({detail})" if detail else "")


def human_size(n: int | float, binary: bool = True) -> str:
    if n is None:
        return "–"
    base = 1024 if binary else 1000
    units = ["B", "KB", "MB", "GB", "TB"]
    v = float(n)
    from .i18n import get_lang
    for u in units:
        if v < base or u == units[-1]:
            txt = f"{v:.0f}" if u == "B" else f"{v:.1f}"
            return f"{txt.replace('.', ',') if get_lang() == 'de' else txt} {u}"
        v /= base
    return f"{v:.1f} TB"


_HOST_WHICH: dict = {}


def which(name: str) -> str | None:
    if not IN_FLATPAK:
        return shutil.which(name)
    if name not in _HOST_WHICH:
        try:
            r = subprocess.run(["flatpak-spawn", "--host", "sh", "-c", 'command -v "$1"', "sh", name],
                               capture_output=True, text=True, timeout=10)
            out = r.stdout.strip()
            _HOST_WHICH[name] = out if r.returncode == 0 and out.startswith("/") else None
        except (OSError, subprocess.TimeoutExpired):
            _HOST_WHICH[name] = None
    return _HOST_WHICH[name]


_PKG = {
    "gui": ("python3-gi python3-bottle gir1.2-webkit2-4.1", "python3-gobject python3-bottle webkit2gtk4.1",
            "python-gobject python-bottle webkit2gtk-4.1", "python3-gobject python3-bottle typelib-1_0-WebKit2-4_1",
            "py3-gobject3 py3-bottle webkit2gtk-4.1", "python3-gobject python3-bottle libwebkit2gtk41",
            "dev-python/pygobject dev-python/bottle net-libs/webkit-gtk:4.1"),
    "ntfs": ("ntfs-3g", "ntfsprogs", "ntfs-3g", "ntfsprogs", "ntfs-3g-progs", "ntfs-3g", "sys-fs/ntfs3g"),
    "exfat": ("exfatprogs",) * 6 + ("sys-fs/exfatprogs",),
    "ext": ("e2fsprogs",) * 6 + ("sys-fs/e2fsprogs",),
    "wim": ("wimtools", "wimlib-utils", "wimlib", "wimtools", "wimlib", "wimlib", "app-arch/wimlib"),
    "part": ("fdisk", "util-linux", "util-linux", "util-linux", "sfdisk", "util-linux", "sys-apps/util-linux"),
}
_MANAGERS = (("apt", "sudo apt install"), ("dnf", "sudo dnf install"), ("pacman", "sudo pacman -S"),
             ("zypper", "sudo zypper install"), ("apk", "sudo apk add"), ("xbps-install", "sudo xbps-install"),
             ("emerge", "sudo emerge"))


def install_hint(what: str) -> str:
    """Passender Installationsbefehl für die laufende Distribution, z. B. 'sudo dnf install wimlib-utils'."""
    for i, (tool, cmd) in enumerate(_MANAGERS):
        if which(tool):
            return f"{cmd} {_PKG[what][i]}"
    return _PKG[what][0]


def host_file(path: str) -> str:
    """Liest eine Systemdatei; im Flatpak vom System statt aus dem Sandkasten."""
    if IN_FLATPAK:
        return run(["cat", path], check=False).stdout
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def host_cmd(cmd: list, env: dict | None = None) -> list:
    """Im Flatpak: Befehl auf dem System statt im Sandkasten ausführen."""
    if not IN_FLATPAK:
        return list(cmd)
    extra = [f"--env={k}={v}" for k, v in (env or {}).items() if os.environ.get(k) != v]
    return ["flatpak-spawn", "--host", *extra, *cmd]


def flatpak_paths() -> tuple[str, str]:
    """(Programmordner auf dem System, gemeinsamer Ordner für Auftragsdateien) im Flatpak."""
    app_path = ""
    with open(FLATPAK_INFO, encoding="utf-8") as f:
        section = ""
        for line in f:
            line = line.strip()
            if line.startswith("["):
                section = line
            elif section == "[Instance]" and line.startswith("app-path="):
                app_path = line.split("=", 1)[1]
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    shared = os.path.join(runtime, "app", os.environ.get("FLATPAK_ID", "de.kindde.Flashy"))
    os.makedirs(shared, exist_ok=True)
    return app_path, shared


def win_exe(name: str, sub: str = "") -> str:
    """Vollständiger Pfad zu einem Windows-Systemprogramm.

    Läuft Flashy als 32-Bit-Programm auf 64-Bit-Windows, leitet Windows System32 auf
    SysWOW64 um – dort fehlen z. B. diskpart und die 64-Bit-DISM. "Sysnative" umgeht das.
    """
    windir = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
    folders = (["Sysnative"] if os.environ.get("PROCESSOR_ARCHITEW6432") else []) + ["System32"]
    for folder in folders:
        cand = os.path.join(windir, folder, sub, name)
        if os.path.exists(cand):
            return cand
    return name


def _decode(data) -> str:
    """Windows-Programme wie diskpart antworten in der alten DOS-Kodierung statt in UTF-8."""
    if not data:
        return ""
    if isinstance(data, str):
        return data
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("oem" if IS_WINDOWS else "utf-8", errors="replace")
    return text.replace("\r\n", "\n")


def run(cmd, *, check=True, input_text=None, timeout=None, log=None, env=None) -> subprocess.CompletedProcess:
    """Führt einen Befehl aus und gibt das Ergebnis zurück (Text, ohne Konsolenfenster unter Windows)."""
    if log:
        log("$ " + (cmd if isinstance(cmd, str) else " ".join(str(c) for c in cmd)))
    kwargs = {}
    if IS_WINDOWS:
        kwargs["creationflags"] = 0x08000000
    from .i18n import T
    name = cmd if isinstance(cmd, str) else os.path.basename(str(cmd[0]))
    if IN_FLATPAK and not isinstance(cmd, str):
        cmd, env = host_cmd(cmd, env), None
    try:
        proc = subprocess.run(
            cmd,
            input=input_text.encode("utf-8") if isinstance(input_text, str) else input_text,
            capture_output=True,
            timeout=timeout,
            env=env,
            check=False,
            **kwargs,
        )
    except FileNotFoundError as e:
        raise JobError(T("Programm nicht gefunden: {n}. Bitte installieren.", "Program not found: {n}. Please install it.",
                         n=name)) from e
    except subprocess.TimeoutExpired as e:
        raise JobError(T("Zeitüberschreitung bei: {n}", "Timed out: {n}", n=name)) from e
    proc.stdout, proc.stderr = _decode(proc.stdout), _decode(proc.stderr)
    if log:
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        if out:
            log(out[-2000:])
        if err:
            log(err[-2000:])
    if check and proc.returncode != 0:
        if any(m in ((proc.stderr or "") + (proc.stdout or "")).lower() for m in DEVICE_GONE_MARKERS):
            raise JobError(device_gone_message(name))
        msg = (proc.stderr or proc.stdout or "").strip().splitlines()
        tail = msg[-1] if msg else f"exit {proc.returncode}"
        raise JobError(T("Befehl fehlgeschlagen ({n}): {t}", "Command failed ({n}): {t}", n=name, t=tail))
    return proc


def stream(cmd, on_line, *, check_cancel=lambda: None, log=None) -> None:
    """Führt einen langen Befehl aus und reicht jede Ausgabezeile sofort weiter (auch solche, die mit \\r enden)."""
    if log:
        log("$ " + " ".join(str(c) for c in cmd))
    from .i18n import T
    name = os.path.basename(str(cmd[0]))
    kwargs = {"creationflags": 0x08000000} if IS_WINDOWS else {}
    try:
        proc = subprocess.Popen(host_cmd(cmd), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, bufsize=0, **kwargs)
    except FileNotFoundError as e:
        raise JobError(T("Programm nicht gefunden: {n}. Bitte installieren.", "Program not found: {n}. Please install it.",
                         n=name)) from e
    tail, buf = [], b""
    try:
        while True:
            chunk = proc.stdout.read(4096)
            check_cancel()
            buf += chunk or b"\n"
            *lines, buf = re.split(rb"[\r\n]+", buf)
            for raw in lines:
                line = _decode(raw).strip()
                if line and not on_line(line):
                    tail = (tail + [line])[-30:]
            if not chunk:
                break
        code = proc.wait()
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    finally:
        proc.stdout.close()
    if log and tail:
        log("\n".join(tail)[-2000:])
    if code != 0:
        if any(m in "\n".join(tail).lower() for m in DEVICE_GONE_MARKERS):
            raise JobError(device_gone_message(name))
        raise JobError(T("Befehl fehlgeschlagen ({n}): {t}", "Command failed ({n}): {t}", n=name,
                         t=tail[-1] if tail else f"exit {code}"))


def ps_quote(text) -> str:
    """Text als Zeichenkette für PowerShell. Dort beenden auch typografische Anführungszeichen (‘ ’ ‚ ‛) die Zeichenkette:
    Ohne Verdoppeln könnte der Name eines Abbilds Befehle ausführen."""
    return "'" + re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", str(text)) + "'"


def lies_on_drive(path: str, dev: dict) -> bool:
    """Liegt die Datei (oder der Ordner) auf diesem Laufwerk?"""
    real = os.path.normcase(os.path.realpath(path))
    for m in dev.get("mounts") or []:
        mp = os.path.normcase(os.path.realpath(m + "\\" if m.endswith(":") else m))
        if real == mp or real.startswith(mp.rstrip("\\/") + os.sep):
            return True
    if IS_LINUX and dev.get("path"):
        try:
            n = os.stat(real).st_dev
            node = os.path.realpath(f"/sys/dev/block/{os.major(n)}:{os.minor(n)}")
        except OSError:
            return False
        return os.path.basename(os.path.realpath(dev["path"])) in node.split("/")
    return False


def powershell(script: str, *, check=True, log=None, timeout=None) -> subprocess.CompletedProcess:
    script = ("[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
              "$ProgressPreference = 'SilentlyContinue'; " + script)
    return run(
        [win_exe("powershell.exe", r"WindowsPowerShell\v1.0"), "-NoProfile", "-NonInteractive",
         "-ExecutionPolicy", "Bypass", "-Command", script],
        check=check,
        log=log,
        timeout=timeout,
    )


class Progress:
    """Fortschritts-Zustand eines Auftrags; wird von der Oberfläche abgefragt."""

    def __init__(self, emit=None):
        self.emit = emit
        self.cancel_check = lambda: False
        self._last_emit = 0.0
        self.step = ""
        self.percent = 0.0
        self.speed = 0.0
        self.eta = None

    def log(self, msg: str):
        if self.emit:
            self.emit({"type": "log", "msg": msg, "t": time.time()})

    def set_step(self, step: str, percent: float | None = None):
        self.step = step
        if percent is not None:
            self.percent = percent
        self.speed = 0.0
        self.eta = None
        self.log("» " + step)
        self._push(force=True)

    def update(self, percent: float, speed: float | None = None, eta: float | None = None):
        self.percent = max(0.0, min(100.0, percent))
        if speed is not None:
            self.speed = speed
        self.eta = eta
        self._push()

    def check(self):
        if self.cancel_check():
            raise Cancelled()

    def _push(self, force=False):
        now = time.time()
        if not force and now - self._last_emit < 0.15:
            return
        self._last_emit = now
        if self.emit:
            self.emit({
                "type": "progress",
                "step": self.step,
                "percent": round(self.percent, 2),
                "speed": self.speed,
                "eta": self.eta,
            })


class RateMeter:
    """Berechnet Geschwindigkeit und Restzeit über ein gleitendes Fenster."""

    def __init__(self, total: int):
        self.total = max(total, 1)
        self.start = time.time()
        self.samples: list[tuple[float, int]] = [(self.start, 0)]

    def add(self, done: int):
        now = time.time()
        self.samples.append((now, done))
        while len(self.samples) > 2 and now - self.samples[0][0] > 4:
            self.samples.pop(0)
        t0, d0 = self.samples[0]
        dt = now - t0
        speed = (done - d0) / dt if dt > 0 else 0.0
        eta = (self.total - done) / speed if speed > 0 else None
        return speed, eta
