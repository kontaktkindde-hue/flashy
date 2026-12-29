"""Windows To Go: Windows läuft direkt vom USB-Laufwerk.

Aufbau wie beim Original von Microsoft: vorn eine kleine FAT32-Partition mit den Startdateien, dahinter
Windows auf NTFS. Unter Windows richten DISM und bcdboot das ein, unter Linux wimlib und dieser Baustein.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import struct
import uuid
import xml.etree.ElementTree as ET

from . import hive, isoinfo
from .i18n import T
from .util import GiB, MiB, JobError, RateMeter

BOOT_SIZE = 512 * MiB
RESERVE = 6 * GiB
MIN_BUILD = 9200
ARCHS = {"0": "x86", "5": "arm", "9": "x64", "12": "arm64"}
EFI_NAMES = {"x86": "bootia32.efi", "x64": "bootx64.efi", "arm64": "bootaa64.efi"}
IMAGES = ("/sources/install.wim", "/sources/install.esd")


class _Extents:
    """Liest beliebige Stellen einer Datei, die in der ISO liegt."""

    def __init__(self, f, extents, size):
        self.f, self.extents, self.size = f, extents, size

    def read(self, off: int, n: int) -> bytes:
        out, pos = b"", 0
        for ext in self.extents:
            start, ln = ext[0], ext[1]
            if off < pos + ln and n > 0:
                skip = off - pos
                take = min(n, ln - skip)
                if len(ext) > 2 and ext[2] is not None:
                    part = ext[2][skip:skip + take]
                elif start is None:
                    part = b"\0" * take
                else:
                    self.f.seek(start + skip)
                    part = self.f.read(take)
                out += part
                off += take
                n -= take
            pos += ln
        return out


def parse_wim(read) -> list[dict]:
    """Editionen aus dem Inhaltsverzeichnis einer install.wim oder install.esd."""
    head = read(0, 208)
    if len(head) < 208 or head[:8] != b"MSWIM\0\0\0":
        return []
    raw, off, size = struct.unpack_from("<QQQ", head, 72)
    if raw >> 56 & 4 or not 0 < size <= 64 * MiB:
        return []
    try:
        root = ET.fromstring(read(off, size).decode("utf-16"))
    except (ET.ParseError, UnicodeError):
        return []
    out = []
    for img in root.iter("IMAGE"):
        def num(path):
            txt = (img.findtext(path) or "").strip()
            return int(txt) if txt.isdigit() else 0
        try:
            size = num("TOTALBYTES") - num("HARDLINKBYTES")
            index = int(img.get("INDEX") or 0)
        except ValueError:
            continue
        if not index or img.find("WINDOWS") is None or (img.findtext("WINDOWS/INSTALLATIONTYPE") or "") == "WindowsPE":
            continue
        out.append({"index": index, "name": (img.findtext("DISPLAYNAME") or img.findtext("NAME") or str(index)).strip(),
                    "size": max(size, 0), "build": num("WINDOWS/VERSION/BUILD"),
                    "arch": ARCHS.get((img.findtext("WINDOWS/ARCH") or "").strip()),
                    "lang": (img.findtext("WINDOWS/LANGUAGES/DEFAULT") or "en-US").strip()})
    return out


def editions(iso: str) -> list[dict]:
    """Windows-Editionen in einer ISO, die sich für Windows To Go eignen (ab Windows 8)."""
    try:
        for rel, size, is_dir, extents, _link in isoinfo.list_files(iso):
            if not is_dir and "/" + rel.lower() in IMAGES:
                with open(iso, "rb") as f:
                    found = parse_wim(_Extents(f, extents, size).read)
                return [{**e, "need": space_needed(e)} for e in found if e["build"] >= MIN_BUILD and e["arch"] in EFI_NAMES]
    except (OSError, ValueError, struct.error, *isoinfo.PARSE_ERRORS):
        pass
    return []


def space_needed(edition: dict) -> int:
    return edition["size"] + BOOT_SIZE + RESERVE


BOOTMGR = "{9dea862c-5cdd-4e70-acc1-f32b344d4795}"
GLOBAL = "{7ea2e1ac-2e61-4728-aaa3-896d9d0a9f0e}"
LOADERS = "{6efb52bf-1766-41db-a6b3-0ee5eff72bd7}"
DEBUG = "{4636856e-540f-4170-a130-a84776f4c654}"
EMS = "{0ce4991b-e6b3-4b16-b23c-5e0d9250e5d9}"
BADMEM = "{5189b25c-5558-4bf2-bca4-289b11bd29e2}"
HYPERV = "{7ff607e0-4395-11db-b0de-0800200c9a66}"


def read_disk(read) -> dict:
    """Kennung des Laufwerks und seiner Partitionen, so wie der Windows-Startmanager sie braucht."""
    mbr = read(0, 512)
    if mbr[510:512] != b"\x55\xaa":
        raise JobError(T("Die neue Partitionstabelle ist nicht lesbar.", "The new partition table cannot be read."))
    if mbr[450] != 0xEE:
        parts = [struct.unpack_from("<I", mbr, 454 + 16 * i)[0] for i in range(4)]
        return {"style": 1, "disk": mbr[440:444].ljust(16, b"\0"),
                "parts": [struct.pack("<QQ", lba * 512, 0) for lba in parts if lba]}
    for sector in (512, 4096):
        head = read(sector, 512)
        if head[:8] == b"EFI PART":
            lba, count, size = struct.unpack_from("<QII", head, 72)
            table = read(lba * sector, min(count, 8) * size)
            rows = [table[i * size:(i + 1) * size] for i in range(min(count, 8))]
            return {"style": 0, "disk": head[56:72], "parts": [r[16:32] for r in rows if any(r[:16])]}
    raise JobError(T("Die neue Partitionstabelle ist nicht lesbar.", "The new partition table cannot be read."))


def device_element(disk: dict, part: int) -> bytes:
    return (bytes(16) + struct.pack("<IIII", 6, 0, 0x48, 0) + disk["parts"][part]
            + struct.pack("<II", 0, disk["style"]) + disk["disk"] + bytes(16))


def bcd(disk: dict, name: str, lang: str, efi: bool, loader_id: str | None = None) -> bytes:
    """Startkonfiguration mit genau einem Eintrag: Windows auf der zweiten Partition."""
    loader = "{%s}" % (loader_id or uuid.uuid1())

    def sz(t):
        return hive.REG_SZ, (t + "\0").encode("utf-16-le")

    def ids(*g):
        return hive.REG_MULTI_SZ, ("\0".join(g) + "\0\0").encode("utf-16-le")

    def num(v):
        return hive.REG_BINARY, struct.pack("<Q", v)

    def flag(v):
        return hive.REG_BINARY, bytes([v])

    def dev(part):
        return hive.REG_BINARY, device_element(disk, part)

    def dword(v):
        return hive.REG_DWORD, struct.pack("<I", v)

    objects = {
        BOOTMGR: (0x10100002, {
            "11000001": dev(0), **({"12000002": sz(r"\EFI\Microsoft\Boot\bootmgfw.efi")} if efi else {}),
            "12000004": sz("Windows Boot Manager"), "12000005": sz(lang), "14000006": ids(GLOBAL),
            "23000003": sz(loader), "24000001": ids(loader), "25000004": num(5)}),
        loader: (0x10200003, {
            "11000001": dev(1), "12000002": sz(r"\Windows\system32\winload." + ("efi" if efi else "exe")),
            "12000004": sz(name), "12000005": sz(lang), "14000006": ids(LOADERS), "16000009": flag(0),
            "16000060": flag(1), "17000077": num(0x15000075), "21000001": dev(1), "22000002": sz(r"\Windows"),
            "25000020": num(0), "250000c2": num(1)}),
        GLOBAL: (0x20100000, {"14000006": ids(DEBUG, EMS, BADMEM)}),
        LOADERS: (0x20200003, {"14000006": ids(GLOBAL, HYPERV)}),
        DEBUG: (0x20100000, {"15000011": num(4)}),
        EMS: (0x20100000, {"16000020": flag(0)}),
        BADMEM: (0x20100000, {}),
        HYPERV: (0x20200003, {"250000f3": num(0), "250000f4": num(1), "250000f5": num(115200)}),
    }
    return hive.build({"keys": {
        "Description": {"values": {"KeyName": sz("BCD00000000"), "System": dword(1), "TreatAsSystem": dword(1)}},
        "Objects": {"keys": {guid: {"keys": {
            "Description": {"values": {"Type": dword(kind)}},
            "Elements": {"keys": {e: {"values": {"Element": v}} for e, v in elements.items()}},
        }} for guid, (kind, elements) in objects.items()}},
    }})


def _find(root: str, *parts: str) -> str | None:
    cur = root
    for part in parts:
        try:
            cur = next(os.path.join(cur, e) for e in os.listdir(cur) if e.lower() == part.lower())
        except (StopIteration, OSError):
            return None
    return cur


def _copy(src: str, dst: str):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(src, dst)


def _copy_dir(src: str, dst: str):
    for base, _dirs, files in os.walk(src):
        for fn in files:
            _copy(os.path.join(base, fn), os.path.join(dst, os.path.relpath(base, src), fn))


def write_boot_files(win: str, boot: str, disk: dict, edition: dict, efi: bool, bios: bool, log) -> dict:
    """Kopiert den Startmanager aus dem entpackten Windows und legt die Startkonfiguration an."""
    src = _find(win, "Windows", "Boot")
    if not src:
        raise JobError(T("In diesem Windows-Abbild fehlen die Startdateien.", "This Windows image has no boot files."))
    done = {"efi": False, "bios": False}
    extras = [(_find(src, "Fonts"), "Fonts"), (_find(src, "Resources"), "Resources")]
    manager = _find(src, "EFI", "bootmgfw.efi")
    if efi and manager:
        dst = os.path.join(boot, "EFI", "Microsoft", "Boot")
        _copy_dir(os.path.dirname(manager), dst)
        for path, name in extras:
            if path:
                _copy_dir(path, os.path.join(dst, name))
        _copy(manager, os.path.join(boot, "EFI", "Boot", EFI_NAMES[edition["arch"]]))
        with open(os.path.join(dst, "BCD"), "wb") as f:
            f.write(bcd(disk, edition["name"], edition["lang"], True))
        done["efi"] = True
    pcat = _find(src, "PCAT", "bootmgr")
    if bios and pcat and _find(win, "Windows", "System32", "winload.exe"):
        dst = os.path.join(boot, "Boot")
        _copy_dir(os.path.dirname(pcat), dst)
        for path, name in extras:
            if path:
                _copy_dir(path, os.path.join(dst, name))
        for fn in ("bootmgr", "bootnxt"):
            path = _find(dst, fn)
            if path:
                os.replace(path, os.path.join(boot, fn if fn == "bootmgr" else "BOOTNXT"))
        with open(os.path.join(dst, "BCD"), "wb") as f:
            f.write(bcd(disk, edition["name"], edition["lang"], False))
        done["bios"] = True
    if not any(done.values()):
        raise JobError(T("In diesem Windows-Abbild fehlen die Startdateien.", "This Windows image has no boot files."))
    log(T("Startdateien geschrieben: {a}", "Boot files written: {a}", a=", ".join(k.upper() for k, v in done.items() if v)))
    return done


def protect_internal_disks(win: str, log) -> bool:
    """Interne Festplatten bleiben in Windows offline, bis man sie selbst einschaltet (SanPolicy 4)."""
    system = _find(win, "Windows", "System32", "config", "SYSTEM")
    try:
        with open(system, "rb") as f:
            def read(off, n):
                f.seek(off)
                return f.read(n)
            current = hive.find_value(read, ["Select"], "Current")[3]
        hive.set_dword(system, [f"ControlSet{current:03}", "Services", "partmgr", "Parameters"], "SanPolicy", 4)
    except (OSError, TypeError, KeyError, struct.error, hive.HiveError) as e:
        log(T("Die Einstellung für interne Festplatten ließ sich nicht setzen: {e}",
              "The setting for internal disks could not be applied: {e}", e=repr(e)))
        return False
    log(T("Interne Festplatten bleiben in Windows To Go ausgeschaltet.", "Internal disks stay offline in Windows To Go."))
    return True


def write_unattend(win: str, xml: str):
    panther = _find(win, "Windows", "Panther") or os.path.join(_find(win, "Windows") or win, "Panther")
    os.makedirs(panther, exist_ok=True)
    with open(os.path.join(panther, "unattend.xml"), "w", encoding="utf-8") as f:
        f.write(xml)


_LINE = re.compile(r'^(Full Path|Link Group ID|Hash|Uncompressed size)\s+= (.*)$')


def parse_listing(lines):
    """Aus „wimlib-imagex dir --detailed“: (Pfad, Größe, SHA-1) je Dateiinhalt; feste Links nur einmal."""
    path = group = digest = None
    seen = set()
    reparse = False
    for line in lines:
        if "REPARSE_POINT is set" in line:
            reparse = True
            continue
        if line.lstrip().startswith(("Named data stream", "Data stream", "Reparse point stream")):
            path = None
            continue
        m = _LINE.match(line.rstrip("\r\n"))
        if not m:
            continue
        key, val = m.groups()
        if key == "Full Path":
            path, group, digest, reparse = val.strip()[1:-1], None, None, False
        elif key == "Link Group ID":
            group = val.strip()
        elif key == "Hash" and path is not None:
            digest = val.strip()[-40:]
        elif key == "Uncompressed size" and path is not None and digest:
            size = int(val.split()[0])
            fresh = not group or not int(group, 16) or group not in seen
            if group:
                seen.add(group)
            if fresh and not reparse and digest.strip("0"):
                yield path, size, digest
            path = None


def verify_files(root: str, wanted: list, progress, forget):
    """Liest jede Datei vom Laufwerk zurück und vergleicht sie mit der Prüfsumme aus dem Abbild."""
    total = sum(size for _, size, _ in wanted)
    meter, done = RateMeter(total), 0
    for path, _size, digest in wanted:
        h = hashlib.sha1()
        try:
            with open(root + path, "rb") as f:
                forget(f)
                while True:
                    progress.check()
                    b = f.read(4 * MiB)
                    if not b:
                        break
                    h.update(b)
                    done += len(b)
                    speed, eta = meter.add(done)
                    progress.update(done * 100.0 / max(total, 1), speed, eta)
        except FileNotFoundError:
            h = None
        if h is None or h.hexdigest() != digest:
            raise JobError(T("Überprüfung fehlgeschlagen: {p} wurde nicht richtig geschrieben. Das Laufwerk ist "
                             "möglicherweise defekt.",
                             "Verification failed: {p} was not written correctly. The drive may be faulty.",
                             p=os.path.basename(path)))
    return len(wanted)
