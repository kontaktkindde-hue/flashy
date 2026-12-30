"""Flashy im Terminal – gleiche Technik wie die Oberfläche, auch ohne Desktop und per SSH nutzbar."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import sys

from . import PRO_URL, __version__, isoinfo, multi, pro, report
from .i18n import T, set_lang
from .job import get_platform, run_job
from .util import human_size


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="flashy", description=T(
        "Bootfähige USB-Sticks erstellen. Ohne Angaben startet die Oberfläche.",
        "Create bootable USB drives. Without arguments the window opens."))
    p.add_argument("--version", action="version", version=f"Flashy {__version__}")
    sub = p.add_subparsers(dest="cmd", metavar="BEFEHL" if T("de", "en") == "de" else "COMMAND")

    s = sub.add_parser("list", help=T("USB-Sticks und Speicherkarten anzeigen", "show USB drives and memory cards"))
    s.add_argument("--all", action="store_true", help=T("auch USB-Festplatten", "include USB hard disks"))
    s.add_argument("--json", action="store_true", help=T("Ausgabe als JSON", "print JSON"))

    s = sub.add_parser("info", help=T("Abbild prüfen: Startet es auf BIOS, UEFI, Secure Boot?",
                                      "check an image: does it boot on BIOS, UEFI, Secure Boot?"))
    s.add_argument("image")
    s.add_argument("--json", action="store_true", help=T("Ausgabe als JSON", "print JSON"))

    s = sub.add_parser("write", help=T("Abbild auf einen Stick schreiben (als root)", "write an image to a drive (as root)"))
    s.add_argument("image")
    s.add_argument("device", nargs="+", help=T("/dev/sdX, mit Flashy Pro auch mehrere", "/dev/sdX, several with Flashy Pro") if pro.available() else "/dev/sdX")
    s.add_argument("--report", metavar="HTML", help=T("Prüfbericht speichern (Pro)", "save a report (Pro)") if pro.available() else argparse.SUPPRESS)
    s.add_argument("--mode", choices=("auto", "dd", "iso"), default="auto")
    s.add_argument("--scheme", choices=("mbr", "gpt"), default="mbr", help=T("nur ISO-Modus", "ISO mode only"))
    s.add_argument("--target", choices=("both", "bios", "uefi"), default="both", help=T("nur ISO-Modus", "ISO mode only"))
    s.add_argument("--fs", choices=("fat32", "ntfs", "exfat"), default="fat32", help=T("nur ISO-Modus", "ISO mode only"))
    s.add_argument("--persistence", type=int, default=0, metavar="GB",
                   help=T("Platz für dauerhafte Änderungen (Ubuntu, Debian)", "space for persistent changes (Ubuntu, Debian)"))
    s.add_argument("--to-go", nargs="?", const="", metavar=T("EDITION", "EDITION"),
                   help=T("Windows To Go: Windows läuft direkt vom Laufwerk; Nummer oder Name der Edition",
                          "Windows To Go: Windows runs directly from the drive; number or name of the edition"))
    s.add_argument("--user", metavar="NAME", default="", help=T("lokales Konto für Windows To Go", "local account for Windows To Go"))
    s.add_argument("--internal-disks", action="store_true",
                   help=T("Windows To Go darf auf interne Festplatten zugreifen", "let Windows To Go access internal disks"))
    s.add_argument("--no-verify", action="store_true", help=T("nach dem Schreiben nicht prüfen", "skip verification"))
    s.add_argument("--eject", action="store_true", help=T("danach auswerfen", "eject afterwards"))
    s.add_argument("--all", action="store_true", help=T("auch USB-Festplatten erlauben", "allow USB hard disks"))
    s.add_argument("--yes", action="store_true", help=T("nicht nachfragen", "do not ask"))

    s = sub.add_parser("repair", help=T("Stick zurücksetzen (löscht alles)", "reset a drive (erases everything)"))
    s.add_argument("device", help="/dev/sdX")
    s.add_argument("--name", default="USB", help=T("neuer Name", "new name"))
    s.add_argument("--all", action="store_true", help=T("auch USB-Festplatten erlauben", "allow USB hard disks"))
    s.add_argument("--yes", action="store_true", help=T("nicht nachfragen", "do not ask"))
    if pro.available():
        s = sub.add_parser("pro", help=T("Flashy Pro freischalten oder Stand zeigen", "unlock Flashy Pro or show its state"))
        s.add_argument("key", nargs="?", help=T("Lizenzschlüssel", "license key"))
    return p


def main(argv: list[str]) -> int:
    set_lang(None)
    for out in (sys.stdout, sys.stderr):
        if hasattr(out, "reconfigure"):
            out.reconfigure(errors="replace")
    a = _parser().parse_args(argv)
    try:
        return {"list": _list, "info": _info, "write": _write, "repair": _repair, "pro": _pro}[a.cmd](a)
    except KeyboardInterrupt:
        return 130


def _err(msg: str) -> int:
    print(f"flashy: {msg}", file=sys.stderr)
    return 1


def _list(a) -> int:
    devices = get_platform().list_devices(a.all)
    if a.json:
        print(json.dumps(devices, ensure_ascii=False, indent=1))
        return 0
    if not devices:
        print(T("Kein USB-Stick gefunden.", "No USB drive found."))
    for d in devices:
        print(f"{d['path']:<14} {human_size(d['size']):>9}  {d['name']}  {', '.join(d['labels'])}".rstrip())
    return 0


def _analyze(path: str):
    if not os.path.isfile(path):
        return None, _err(T("Datei nicht gefunden: {p}", "File not found: {p}", p=path))
    try:
        return isoinfo.analyze(os.path.abspath(path)), 0
    except Exception as e:
        return None, _err(T("Abbild konnte nicht gelesen werden: {e}", "Could not read image: {e}", e=e))


def _info(a) -> int:
    info, rc = _analyze(a.image)
    if info is None:
        return rc
    if a.json:
        print(json.dumps(info, ensure_ascii=False, indent=1, default=str))
        return 0
    mark = {"yes": "✓", "ok": "✓", True: "✓", "warn": "!", False: "✕", "no": "✕", None: "–"}
    print(f"{info['name']}  {human_size(info['file_size'])}")
    if info["label"]:
        print(f"  Label       {info['label']}")
    c = info["compat"]
    for key, name in (("bios", "BIOS"), ("uefi", "UEFI"), ("secure_boot", "Secure Boot")):
        if key in c:
            print(f"  {name:<11} {mark.get(c[key], c[key])}")
    print(f"  {T('Modus', 'Mode'):<11} {info['recommended_mode'].upper()}")
    for k, e in enumerate(info["editions"]):
        print(f"  {'Windows To Go' if not k else '':<15} {e['index']:>2}  {e['name']}  {T('ab', 'from')} {human_size(e['need'])}")
    for p in info["problems"]:
        title, detail, fix = _problem_text(p["code"])
        print(f"  {'✕' if p['level'] == 'error' else '!'} {title}: {detail} {fix}".rstrip())
    return 1 if any(p["level"] == "error" for p in info["problems"]) else 0


def _problem_text(code: str) -> tuple[str, str, str]:
    """Dieselben Erklärungen wie in der Oberfläche (ui/i18n.js), damit sie nur an einer Stelle stehen."""
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "i18n.js"), encoding="utf-8") as f:
        de, en = f.read().split("\n  en: {", 1)
    part = T("de", "en") == "de" and de or en
    out = []
    for key in (f"p_{code}", f"p_{code}_d", f"p_{code}_f"):
        m = re.search(rf'\b{re.escape(key)}: "([^"]*)"', part)
        out.append(m.group(1) if m else "")
    return out[0] or code, out[1], out[2]


def _target(a, repair=False):
    """Prüft das angegebene Laufwerk und die Rechte."""
    path = os.path.realpath(a.device)
    good, damaged = get_platform().scan(a.all)
    found = good + ([d for d in damaged if d["problem"] == "ro"] if repair else [])
    dev = next((d for d in found if d["path"] == path), None)
    if dev is None:
        return None, _err(T("{p} ist kein USB-Stick und keine Speicherkarte, oder das Laufwerk gehört zum laufenden System.",
                            "{p} is not a USB drive or memory card, or it belongs to the running system.", p=a.device))
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        return None, _err(T("Zum Schreiben sind Root-Rechte nötig: sudo flashy {c} …",
                            "Writing needs root rights: sudo flashy {c} …", c=a.cmd))
    return dev, 0


def _confirm(a) -> int:
    if not a.yes:
        if not sys.stdin.isatty():
            return _err(T("Ohne Terminal bitte --yes angeben.", "Without a terminal please pass --yes."))
        word = T("ja", "yes")
        ask = T("Alle Daten auf diesem Laufwerk werden gelöscht. Weiter mit „ja“: ",
                "All data on this drive will be erased. Type “yes” to continue: ")
        try:
            answer = input(ask).strip().lower()
        except EOFError:
            answer = ""
        if answer != word:
            return _err(T("Abgebrochen, nichts wurde geändert.", "Cancelled, nothing was changed."))
    return 0


def _stop_on_signal() -> list:
    """Strg+C, kill und ein getrenntes SSH brechen sauber ab: aushängen und aufräumen statt sofort beenden."""
    stop = []
    for name in ("SIGINT", "SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: stop.append(1))
    return stop


def _run(opts: dict) -> int:
    stop = _stop_on_signal()
    return run_job(opts, _Printer(), lambda: bool(stop))


def _run_many(opts: dict, devs: list[dict], report_path: str | None) -> int:
    stop, last = _stop_on_signal(), {}
    show = _Printer()

    def emit(ev):
        if ev.get("type") == "drive" and ev.get("done"):
            state = T("fertig", "done") if ev["ok"] else ev["msg"]
            show._line(f"{devs[ev['index']]['path']}  {state}", True)
        elif ev.get("type") == "done":
            last.update(ev)
            show(ev)
        elif ev.get("type") == "progress":
            show(ev)

    rc = multi.run_multi({**opts, "action": "multi", "devices": devs}, emit, lambda: bool(stop))
    if report_path and last.get("summary"):
        try:
            with open(report_path, "w", encoding="utf-8") as f:
                f.write(report.build(last["summary"]))
            print(T("Prüfbericht: {p}", "Report: {p}", p=report_path))
        except OSError as e:
            return _err(str(e))
    return rc


def _repair(a) -> int:
    dev, rc = _target(a, repair=True)
    if dev is None:
        return rc
    print(f"{dev['path']}  {dev['name']}  {human_size(dev['size'])}")
    return _confirm(a) or _run({"action": "repair", "device": dev, "label": a.name})


def _pro(a) -> int:
    if a.key:
        ok, msg = pro.activate(a.key)
        print(msg) if ok else _err(msg)
        return 0 if ok else 1
    print(T("Flashy Pro ist freigeschaltet.", "Flashy Pro is unlocked.") if pro.active()
          else T("Flashy Pro ist nicht freigeschaltet. {u}", "Flashy Pro is not unlocked. {u}", u=PRO_URL).rstrip())
    return 0


def _edition(info: dict, wanted: str) -> dict | None:
    """Edition nach Nummer oder Name; ohne Angabe die einzige oder Windows Pro."""
    found = info["editions"]
    if not wanted:
        return found[0] if len(found) == 1 else next((e for e in found if e["name"].endswith(" Pro")), None)
    return next((e for e in found if wanted.lower() in (str(e["index"]), e["name"].lower())), None)


def _write(a) -> int:
    many = len(a.device) > 1 or bool(a.report)
    if many and not pro.available():
        return _err(T("Bitte nur einen Stick angeben.", "Please pass only one drive."))
    if many and not pro.active():
        return _err(T("Mehrere Sticks und der Prüfbericht gehören zu Flashy Pro. {u}",
                      "Several drives and the report are part of Flashy Pro. {u}", u=PRO_URL).rstrip())
    info, rc = _analyze(a.image)
    if info is None:
        return rc
    devs = []
    for path in dict.fromkeys(os.path.realpath(p) for p in a.device):
        dev, rc = _target(argparse.Namespace(**{**vars(a), "device": path}))
        if dev is None:
            return rc
        devs.append(dev)
    if len(devs) > multi.MAX_DRIVES:
        return _err(T("Höchstens {n} Sticks auf einmal.", "At most {n} drives at once.", n=multi.MAX_DRIVES))
    mode = a.mode if a.mode != "auto" else ("iso" if a.persistence else info["recommended_mode"])
    edition = None
    if a.to_go is not None:
        edition = _edition(info, a.to_go)
        if edition is None:
            return _err(T("Für Windows To Go bitte eine Edition angeben. „flashy info“ zeigt die Liste.",
                          "Please pass an edition for Windows To Go. “flashy info” shows the list."))
        mode = "wtg"
    if a.persistence < 0:
        return _err(T("Die Persistenz darf nicht negativ sein.", "Persistence must not be negative."))
    if a.persistence and (mode != "iso" or not info["persistence"]):
        return _err(T("Persistenz geht nur im ISO-Modus mit Ubuntu- oder Debian-Abbildern.",
                      "Persistence only works in ISO mode with Ubuntu or Debian images."))
    for dev in devs:
        print(f"{info['name']} → {dev['path']}  {dev['name']}  {human_size(dev['size'])}  ({edition['name'] + ', To Go' if edition else mode.upper()})")
    rc = _confirm(a)
    if rc:
        return rc
    opts = {"action": "flash", "device": devs[0], "image": info["path"], "image_info": info, "boot": "image",
            "write_mode": mode, "scheme": a.scheme, "target": a.target, "fs": a.fs, "cluster": None,
            "label": "Windows" if edition else info["label"] or "FLASHY", "edition": edition and edition["index"],
            "win": {"no_bitlocker": True, "bypass_online": True, "local_user": a.user, "offline_disks": not a.internal_disks} if edition else {}, "quick": True, "ext_label": False, "verify": not a.no_verify,
            "persistence_mb": a.persistence * 1024, "eject": a.eject}
    return _run_many(opts, devs, a.report) if many else _run(opts)


def notes(summary: dict) -> list[str]:
    """Was trotz Erfolg nicht geht, z. B. der Start auf alten BIOS-PCs."""
    found = [w for w in summary.get("warnings") or [] if w in ("wtg_no_uefi", "win7_efi_failed")]
    if summary.get("bios_boot") is False:
        found.append("bios")
    return [_problem_text("n_" + k)[1] for k in found]


class _Printer:
    """Schritte als Zeilen, Fortschritt in einer Zeile, die sich aktualisiert."""

    def __init__(self):
        self.tty = sys.stdout.isatty()
        self.open = False

    def _line(self, text: str, keep: bool):
        width = shutil.get_terminal_size().columns - 1
        sys.stdout.write(("\r\033[K" if self.tty else "") + (text[:width] if self.tty else text) + ("\n" if keep else ""))
        sys.stdout.flush()
        self.open = not keep

    def __call__(self, ev: dict):
        kind = ev.get("type")
        if kind == "log" and ev["msg"].startswith("» "):
            self._line(ev["msg"][2:], True)
        elif kind == "progress" and self.tty and ev["percent"]:
            text = f"  {ev['percent']:5.1f} %"
            if ev.get("speed"):
                text += f"  {human_size(ev['speed'])}/s"
            if ev.get("eta") is not None:
                text += T("  noch {s} s", "  {s} s left", s=int(ev["eta"]))
            self._line(text, False)
        elif kind == "done" and not ev["ok"]:
            if self.open:
                self._line("", True)
            _err(ev["msg"])
        elif kind == "done":
            for text in notes(ev.get("summary") or {}):
                self._line("! " + text, True)
