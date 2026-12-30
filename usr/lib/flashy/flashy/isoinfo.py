"""Analyse von ISO- und Disk-Images ohne Einhängen und ohne Fremdbibliotheken.

Unterstützt: ISO9660 (+Joliet), El Torito (BIOS/UEFI), ISOHybrid-Erkennung,
UDF (Windows-Installationsmedien) sowie rohe/komprimierte Disk-Images.
"""
from __future__ import annotations

import bz2
import gzip
import io
import lzma
import os
import shutil
import struct
import subprocess
from zlib import error as zlib_error

from . import diskimage, secureboot

SECTOR = 2048
MAX_DIR_BYTES = 16 * 1024 * 1024
PARSE_ERRORS = (struct.error, IndexError, ValueError, UnicodeDecodeError, OverflowError)

COMPRESSED_EXT = {".xz": "xz", ".gz": "gzip", ".bz2": "bzip2"}
RAW_EXT = {".img", ".raw", ".bin", ".dd", ".vhd"}


class _Iso9660:
    def __init__(self, f):
        self.f = f
        self.pvd = None
        self.joliet = None
        self.boot_catalog = None
        self.udf = False
        self._scan_descriptors()

    def _read(self, lba, count=1):
        self.f.seek(lba * SECTOR)
        return self.f.read(count * SECTOR)

    def _scan_descriptors(self):
        lba = 16
        while lba < 16 + 64:
            d = self._read(lba)
            if len(d) < SECTOR:
                break
            ident = d[1:6]
            if ident == b"CD001":
                vtype = d[0]
                if vtype == 0 and d[7:30].startswith(b"EL TORITO SPECIFICATION"):
                    self.boot_catalog = struct.unpack_from("<I", d, 71)[0]
                elif vtype == 1 and self.pvd is None:
                    self.pvd = d
                elif vtype == 2 and d[88:91] in (b"%/@", b"%/C", b"%/E"):
                    self.joliet = d
                elif vtype == 255:
                    pass
            elif ident in (b"NSR02", b"NSR03"):
                self.udf = True
            elif ident in (b"BEA01", b"TEA01", b"BOOT2", b"CDW02"):
                pass
            elif d[:16].strip(b"\x00") == b"":
                break
            lba += 1

    @property
    def valid(self):
        return self.pvd is not None

    def volume_id(self):
        pvd = self.pvd[40:72].decode("ascii", "replace").strip(" \x00") if self.pvd else ""
        jol = ""
        if self.joliet:
            try:
                jol = self.joliet[40:72].decode("utf-16-be").strip(" \x00")
            except UnicodeDecodeError:
                jol = ""
        return pvd if len(pvd) >= len(jol) else jol

    def volume_size(self):
        return struct.unpack_from("<I", self.pvd, 80)[0] * SECTOR if self.pvd else 0

    def _susp(self, rec: bytes, nlen: int):
        """Liefert die SUSP-/Rock-Ridge-Einträge eines Verzeichniseintrags (inkl. CE-Fortsetzungen)."""
        start = 33 + nlen + (0 if nlen % 2 else 1)
        areas = [rec[start:]]
        out = []
        hops = 0
        while areas and hops < 8:
            area = areas.pop(0)
            pos = 0
            while pos + 4 <= len(area):
                sig, ln = area[pos:pos + 2], area[pos + 2]
                if ln < 4 or pos + ln > len(area):
                    break
                body = area[pos + 4:pos + ln]
                if sig == b"CE" and len(body) >= 24:
                    blk, off, cel = (struct.unpack_from("<I", body, k)[0] for k in (0, 8, 16))
                    if cel and off + cel <= SECTOR * 4:
                        areas.append(self._read(blk, 4)[off:off + cel])
                        hops += 1
                elif sig == b"ST":
                    break
                else:
                    out.append((sig, body))
                pos += ln
        return out

    def _has_rock_ridge(self) -> bool:
        if self.pvd is None:
            return False
        root = self.pvd[156:156 + 34]
        lba = struct.unpack_from("<I", root, 2)[0]
        data = self._read(lba, 1)
        if not data or data[0] < 34:
            return False
        rec = data[:data[0]]
        items = self._susp(rec, rec[32])
        return any(sig in (b"SP", b"RR", b"NM", b"PX") for sig, _ in items)

    def entries(self, limit=40000):
        """Liefert (pfad, größe, ist_ordner, extents, ist_link) für alle Einträge.

        extents = [(byte_offset, länge), ...] – Dateien über 4 GB bestehen aus mehreren Teilen.
        Namensquelle: Rock Ridge (lange Linux-Namen) > Joliet > ISO9660 (8.3).
        """
        rr = self._has_rock_ridge()
        desc = self.pvd if (rr or not self.joliet) else self.joliet
        joliet = desc is self.joliet
        root = desc[156:156 + 34]
        stack = [("", struct.unpack_from("<I", root, 2)[0], struct.unpack_from("<I", root, 10)[0])]
        seen = set()
        count = 0
        while stack:
            path, lba, size = stack.pop()
            if lba in seen:
                continue
            seen.add(lba)
            size = min(size, MAX_DIR_BYTES)
            data = self._read(lba, (size + SECTOR - 1) // SECTOR)
            pos = 0
            items: dict = {}
            order: list = []
            while pos < len(data):
                ln = data[pos]
                if ln == 0:
                    pos = (pos // SECTOR + 1) * SECTOR
                    continue
                rec = data[pos:pos + ln]
                pos += ln
                if len(rec) < 34:
                    continue
                ext = struct.unpack_from("<I", rec, 2)[0]
                dlen = struct.unpack_from("<I", rec, 10)[0]
                flags = rec[25]
                nlen = rec[32]
                raw = rec[33:33 + nlen]
                if raw in (b"\x00", b"\x01"):
                    continue
                is_dir = bool(flags & 2)
                is_link = hidden = False
                name = None
                if rr:
                    nm = b""
                    for sig, body in self._susp(rec, nlen):
                        if sig == b"NM" and body and not (body[0] & 0x06):
                            nm += body[1:]
                        elif sig == b"SL":
                            is_link = True
                        elif sig == b"RE":
                            hidden = True
                        elif sig == b"CL" and len(body) >= 4:
                            ext = struct.unpack_from("<I", body, 0)[0]
                            is_dir = True
                            first = self._read(ext, 1)
                            dlen = struct.unpack_from("<I", first, 10)[0] if len(first) >= 18 else SECTOR
                    if nm:
                        name = nm.decode("utf-8", "replace")
                if hidden:
                    continue
                if name is None:
                    if joliet:
                        name = raw.decode("utf-16-be", "replace")
                    else:
                        name = raw.decode("ascii", "replace")
                        if not is_dir:
                            name = name.split(";")[0].rstrip(".")
                if not name or name in (".", "..") or "/" in name or "\\" in name:
                    continue
                full = f"{path}/{name}"
                if full in items:
                    items[full][1] += dlen
                    items[full][3].append((ext * SECTOR, dlen))
                else:
                    items[full] = [full, dlen, is_dir, [(ext * SECTOR, dlen)], is_link]
                    order.append(full)
            for full in order:
                p_, sz, is_dir, extents, is_link = items[full]
                count += 1
                if count > limit:
                    return
                yield p_, sz, is_dir, extents, is_link
                if is_dir and not is_link:
                    stack.append((p_, extents[0][0] // SECTOR, extents[0][1]))

    def walk(self, limit=40000):
        """Liefert (pfad, größe, ist_ordner) für alle Einträge."""
        for p_, sz, is_dir, _ext, _link in self.entries(limit):
            yield p_, sz, is_dir

    def boot_info(self):
        """Gibt (bios_boot, efi_boot) aus dem El-Torito-Katalog zurück."""
        if self.boot_catalog is None:
            return False, False
        d = self._read(self.boot_catalog)
        bios = efi = False
        if d[0] != 1:
            return False, False
        platform = d[1]
        if d[32] == 0x88:
            if platform == 0xEF:
                efi = True
            else:
                bios = True
        pos = 64
        while pos + 32 <= len(d):
            hdr = d[pos]
            if hdr not in (0x90, 0x91):
                break
            plat = d[pos + 1]
            n = struct.unpack_from("<H", d, pos + 2)[0]
            pos += 32
            for _ in range(n):
                if pos + 32 > len(d):
                    break
                if d[pos] == 0x88:
                    if plat == 0xEF:
                        efi = True
                    elif plat == 0:
                        bios = True
                pos += 32
            if hdr == 0x91:
                break
        return bios, efi


class _Udf:
    def __init__(self, f):
        self.f = f
        self.part_start = None
        self.root_icb = None
        self.label = ""
        try:
            self._init()
        except PARSE_ERRORS:
            self.root_icb = None

    def _read(self, lba, count=1):
        self.f.seek(lba * SECTOR)
        return self.f.read(count * SECTOR)

    @staticmethod
    def _dstring(b):
        if not b:
            return ""
        ln = b[-1]
        body = b[:ln] if 0 < ln < len(b) else b
        return _Udf._cs0(body)

    @staticmethod
    def _cs0(b):
        if not b:
            return ""
        comp = b[0]
        if comp == 8:
            return b[1:].decode("latin-1").rstrip("\x00")
        if comp == 16:
            return b[1:len(b) - ((len(b) - 1) % 2)].decode("utf-16-be", "replace").rstrip("\x00")
        return b.decode("latin-1", "replace").rstrip("\x00")

    def _init(self):
        anchor = self._read(256)
        if struct.unpack_from("<H", anchor, 0)[0] != 2:
            return
        vds_len, vds_loc = struct.unpack_from("<II", anchor, 16)
        fsd_lb = None
        for i in range(max(1, vds_len // SECTOR)):
            d = self._read(vds_loc + i)
            tag = struct.unpack_from("<H", d, 0)[0]
            if tag == 5:
                self.part_start = struct.unpack_from("<I", d, 188)[0]
            elif tag == 6:
                self.label = self._dstring(d[84:84 + 128])
                fsd_lb = struct.unpack_from("<I", d, 248 + 4)[0]
            elif tag == 8:
                break
        if self.part_start is None or fsd_lb is None:
            return
        fsd = self._read(self.part_start + fsd_lb)
        if struct.unpack_from("<H", fsd, 0)[0] != 256:
            return
        self.root_icb = struct.unpack_from("<I", fsd, 400 + 4)[0]

    @property
    def valid(self):
        return self.root_icb is not None

    def _file_entry(self, lb):
        d = self._read(self.part_start + lb)
        tag = struct.unpack_from("<H", d, 0)[0]
        if tag == 261:
            info_len = struct.unpack_from("<Q", d, 56)[0]
            l_ea, l_ad = struct.unpack_from("<II", d, 168)
            ad_off = 176 + l_ea
        elif tag == 266:
            info_len = struct.unpack_from("<Q", d, 56)[0]
            l_ea, l_ad = struct.unpack_from("<II", d, 208)
            ad_off = 216 + l_ea
        else:
            return None
        flags = struct.unpack_from("<H", d, 16 + 18)[0]
        ftype = d[16 + 11]
        ad_type = flags & 7
        return d, info_len, ad_off, l_ad, ad_type, ftype

    def _read_data(self, lb, max_bytes=MAX_DIR_BYTES):
        fe = self._file_entry(lb)
        if not fe:
            return b""
        d, info_len, ad_off, l_ad, ad_type, _ = fe
        want = min(info_len, max_bytes)
        if ad_type == 3:
            return d[ad_off:ad_off + want]
        out = bytearray()
        pos = ad_off
        step = 8 if ad_type == 0 else 16
        while pos + step <= ad_off + l_ad and len(out) < want:
            ln, loc = struct.unpack_from("<II", d, pos)
            ln &= 0x3FFFFFFF
            if ln == 0:
                break
            ln = min(ln, want - len(out))
            secs = (ln + SECTOR - 1) // SECTOR
            out += self._read(self.part_start + loc, secs)[:ln]
            pos += step
        return bytes(out[:want])

    def file_extents(self, lb):
        """Datenbereiche einer Datei: [(byte_offset | None, länge, inline_bytes | None), ...]."""
        fe = self._file_entry(lb)
        if not fe:
            return 0, []
        d, info_len, ad_off, l_ad, ad_type, _ = fe
        if ad_type == 3:
            return info_len, [(None, info_len, bytes(d[ad_off:ad_off + info_len]))]
        out, remaining, hops = [], info_len, 0
        step = 8 if ad_type == 0 else 16
        block, pos, end = d, ad_off, ad_off + l_ad
        while remaining > 0 and hops < 64:
            if pos + step > end:
                break
            raw_len, loc = struct.unpack_from("<II", block, pos)
            kind, ln = raw_len >> 30, raw_len & 0x3FFFFFFF
            pos += step
            if ln == 0:
                break
            if kind == 3:
                block = self._read(self.part_start + loc, 1)
                pos, end, hops = 16 + 8, 16 + 8 + struct.unpack_from("<I", block, 16 + 4)[0], hops + 1
                continue
            ln = min(ln, remaining)
            out.append(((self.part_start + loc) * SECTOR if kind == 0 else None, ln, None))
            remaining -= ln
        return info_len, out

    def entries(self, limit=40000):
        """Wie _Iso9660.entries – Pfad, Größe, Ordner, Datenbereiche, Verknüpfung."""
        for full, size, is_dir, icb in self._walk_icb(limit):
            ext = [] if is_dir else self.file_extents(icb)[1]
            yield full, size, is_dir, ext, False

    def walk(self, limit=40000):
        for full, size, is_dir, _icb in self._walk_icb(limit):
            yield full, size, is_dir

    def _walk_icb(self, limit=40000):
        stack = [("", self.root_icb)]
        seen = set()
        count = 0
        while stack:
            path, lb = stack.pop()
            if lb in seen:
                continue
            seen.add(lb)
            data = self._read_data(lb)
            pos = 0
            while pos + 38 <= len(data):
                if struct.unpack_from("<H", data, pos)[0] != 257:
                    break
                chars = data[pos + 18]
                l_fi = data[pos + 19]
                icb_lb = struct.unpack_from("<I", data, pos + 20 + 4)[0]
                l_iu = struct.unpack_from("<H", data, pos + 36)[0]
                name_b = data[pos + 38 + l_iu: pos + 38 + l_iu + l_fi]
                total = 38 + l_iu + l_fi
                pos += (total + 3) & ~3
                if chars & 0x08:
                    continue
                if chars & 0x04:
                    continue
                name = self._cs0(name_b)
                if not name or name in (".", "..") or "/" in name or "\\" in name:
                    continue
                is_dir = bool(chars & 0x02)
                full = f"{path}/{name}"
                fe = self._file_entry(icb_lb)
                size = fe[1] if fe else 0
                count += 1
                if count > limit:
                    return
                yield full, size, is_dir, icb_lb
                if is_dir:
                    stack.append((full, icb_lb))

    def read_file(self, wanted: str, max_bytes=256 * 1024):
        parts = [p.lower() for p in wanted.strip("/").split("/")]
        lb = self.root_icb
        for part in parts:
            data = self._read_data(lb)
            pos = 0
            found = None
            while pos + 38 <= len(data):
                if struct.unpack_from("<H", data, pos)[0] != 257:
                    break
                chars = data[pos + 18]
                l_fi = data[pos + 19]
                icb_lb = struct.unpack_from("<I", data, pos + 24)[0]
                l_iu = struct.unpack_from("<H", data, pos + 36)[0]
                name = self._cs0(data[pos + 38 + l_iu: pos + 38 + l_iu + l_fi])
                pos += (38 + l_iu + l_fi + 3) & ~3
                if not chars & 0x08 and name.lower() == part:
                    found = icb_lb
                    break
            if found is None:
                return None
            lb = found
        return self._read_data(lb, max_bytes)


def _detect_compression(path: str):
    with open(path, "rb") as f:
        head = f.read(8)
    if head.startswith(b"\xfd7zXZ\x00"):
        return "xz"
    if head.startswith(b"\x1f\x8b"):
        return "gzip"
    if head.startswith(b"BZh"):
        return "bzip2"
    if head.startswith(b"\x28\xb5\x2f\xfd"):
        return "zstd"
    return None


class _ZstdPipe:
    """Entpackt über das Programm „zstd“ (für Python-Versionen ohne eingebautes zstd, also vor 3.14)."""

    def __init__(self, raw):
        self.raw = raw
        self.p = subprocess.Popen(["zstd", "-dcq"], stdin=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def read(self, n=-1):
        b = self.p.stdout.read(n)
        if not b and self.p.wait() != 0:
            raise EOFError("zstd")
        return b

    def close(self):
        self.p.stdout.close()
        self.p.kill()
        self.p.wait()
        self.raw.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _zstd_module():
    try:
        from compression import zstd
        return zstd
    except ImportError:
        return None


def can_zstd() -> bool:
    return _zstd_module() is not None or bool(shutil.which("zstd"))


def _open_zstd(raw):
    mod = _zstd_module()
    return mod.open(raw, "rb") if mod else _ZstdPipe(raw)


def open_image_stream(path: str, compression: str | None):
    if compression == "xz":
        return lzma.open(path, "rb")
    if compression == "gzip":
        return gzip.open(path, "rb")
    if compression == "bzip2":
        return bz2.open(path, "rb")
    if compression == "zstd" and can_zstd():
        return _open_zstd(open(path, "rb"))
    return open(path, "rb")


def _mbr_info(sector0: bytes):
    if len(sector0) < 512 or sector0[510:512] != b"\x55\xaa":
        return False, None
    parts = []
    for i in range(4):
        e = sector0[446 + 16 * i: 446 + 16 * (i + 1)]
        ptype = e[4]
        if ptype:
            parts.append(ptype)
    if not parts:
        return False, None
    return True, ("gpt" if 0xEE in parts else "mbr")


def _classify_linux(paths: set[str], label: str):
    lbl = label.lower()
    hints = [
        ("/casper", "Ubuntu-basiert (casper)"),
        ("/live/filesystem.squashfs", "Debian Live"),
        ("/liveos", "Fedora / RHEL-basiert"),
        ("/arch", "Arch Linux-basiert"),
        ("/boot/x86_64/loader", "openSUSE"),
        ("/images/pxeboot", "Fedora / RHEL-Installer"),
        ("/install.amd", "Debian-Installer"),
        ("/sysresccd", "SystemRescue"),
        ("/manjaro", "Manjaro"),
        ("/antix", "antiX / MX Linux"),
        ("/live", "Live-System"),
    ]
    for prefix, name in hints:
        if any(p == prefix or p.startswith(prefix + "/") for p in paths):
            return name
    for key, name in (("ubuntu", "Ubuntu"), ("mint", "Linux Mint"), ("fedora", "Fedora"),
                      ("debian", "Debian"), ("arch", "Arch Linux"), ("manjaro", "Manjaro"),
                      ("pop", "Pop!_OS"), ("kali", "Kali Linux"), ("opensuse", "openSUSE")):
        if key in lbl:
            return name
    return None


def analyze(path: str) -> dict:
    """Analysiert eine Image-Datei und gibt eine Beschreibung + Empfehlungen zurück."""
    info = {
        "path": path,
        "name": os.path.basename(path),
        "file_size": os.path.getsize(path),
        "kind": "unknown",
        "compression": None,
        "label": "",
        "is_iso": False,
        "is_windows": False,
        "is_linux": False,
        "distro": None,
        "hybrid": False,
        "hybrid_table": None,
        "bios_boot": False,
        "efi_boot": False,
        "has_efi_dir": False,
        "efi_archs": [],
        "syslinux": False,
        "grub": False,
        "persistence": None,
        "large_files": [],
        "install_wim": None,
        "editions": [],
        "image_size": None,
        "file_count": 0,
        "recommended_mode": "dd",
        "notes": [],
        "win_arch": None,
        "win7_efi": False,
        "xp": False,
        "shim": False,
        "incomplete": False,
        "image_format": "iso",
        "size_exact": False,
        "damaged": False,
        "problems": [],
        "compat": {},
    }

    ext = os.path.splitext(path)[1].lower()
    if not info["file_size"]:
        info["kind"] = "disk"
        info["problems"].append({"code": "damaged", "level": "error"})
        _compat(info)
        return info
    if ext == ".vhdx":
        info["kind"] = "disk"
        info["problems"].append({"code": "vhdx", "level": "error"})
        _compat(info)
        return info
    try:
        vhd = diskimage.vhd_info(path) if ext in (".vhd", ".img", ".raw", ".bin", "") else None
        if vhd or ext == ".zip":
            if vhd:
                if vhd["type"] not in ("fixed", "dynamic"):
                    raise diskimage.ImageError("vhd_diff")
                info.update(compression="vhd", vhd=vhd, image_size=vhd["virtual_size"], image_format="vhd")
            else:
                member, size = diskimage.zip_member(path)
                info.update(compression="zip", zip_member=member, image_size=size, image_format="zip")
            info.update(kind="disk", size_exact=True, recommended_mode="dd")
            fmt = "vhd" if vhd else "zip"
            head = diskimage.head(path, fmt, info.get("zip_member"), vhd)
            _disk_compat(info, head)
            return info
    except diskimage.ImageError as e:
        info["kind"] = "disk"
        info["problems"].append({"code": e.code, "level": "error"})
        _compat(info)
        return info

    comp = _detect_compression(path)
    if comp:
        info["compression"] = comp
        info["kind"] = "compressed"
        info["recommended_mode"] = "dd"
        info["notes"].append(f"{comp}-komprimiertes Disk-Image – wird beim Schreiben entpackt.")
        info["image_format"] = comp
        try:
            with open_image_stream(path, comp) as s:
                head = s.read(34 * 512)
            info["hybrid"], info["hybrid_table"] = _mbr_info(head[:512])
            _disk_compat(info, head)
        except Exception:
            info["problems"].append({"code": "damaged", "level": "error"})
            _compat(info)
        if comp == "zstd" and not can_zstd():
            info["problems"].append({"code": "zstd", "level": "error"})
            _compat(info)
        return info

    with open(path, "rb") as f:
        sector0 = f.read(512)
        info["hybrid"], info["hybrid_table"] = _mbr_info(sector0)
        try:
            iso = _Iso9660(f)
        except PARSE_ERRORS:
            info["kind"] = "disk"
            info["problems"].append({"code": "not_iso", "level": "error"})
            _compat(info)
            return info

        if not iso.valid:
            info["kind"] = "disk"
            info["image_size"] = info["file_size"]
            info["size_exact"] = True
            info["image_format"] = "raw"
            info["recommended_mode"] = "dd"
            f.seek(0)
            head = f.read(34 * 512)
            if ext == ".iso" and not info["hybrid"]:
                info["problems"].append({"code": "not_iso", "level": "error"})
                _compat(info)
            else:
                _disk_compat(info, head)
            return info

        info["kind"] = "iso"
        info["is_iso"] = True
        info["label"] = iso.volume_id()
        info["image_size"] = iso.volume_size()
        try:
            info["bios_boot"], info["efi_boot"] = iso.boot_info()
        except PARSE_ERRORS:
            info["damaged"] = True
        if info["image_size"] and info["file_size"] < info["image_size"]:
            info["incomplete"] = True

        entries = _collect(iso.walk(), info)
        udf = None
        if iso.udf and len([e for e in entries if not e[2]]) <= 3:
            udf = _Udf(f)
            if udf.valid:
                entries = _collect(udf.walk(), info)
                if udf.label and not info["label"]:
                    info["label"] = udf.label

        paths = {}
        for p, size, is_dir in entries:
            paths[p.lower()] = (size, is_dir)
        info["file_count"] = sum(1 for v in paths.values() if not v[1])
        keys = set(paths)

        info["large_files"] = [
            {"path": p, "size": s} for p, (s, d) in paths.items() if not d and s > 4 * 1024 ** 3 - 1
        ]
        info["has_efi_dir"] = "/efi/boot" in keys
        for arch, fname in (("x64", "bootx64.efi"), ("ia32", "bootia32.efi"),
                            ("arm64", "bootaa64.efi"), ("arm", "bootarm.efi"),
                            ("riscv64", "bootriscv64.efi")):
            if f"/efi/boot/{fname}" in keys:
                info["efi_archs"].append(arch)
        if info["efi_archs"]:
            info["efi_boot"] = True

        info["syslinux"] = any(k.startswith(("/isolinux/", "/syslinux/", "/boot/isolinux/", "/boot/syslinux/"))
                               and k.endswith(("isolinux.bin", "syslinux.cfg", "isolinux.cfg")) for k in keys)
        info["grub"] = any(k.startswith(("/boot/grub", "/efi/boot/grub")) for k in keys)

        win_markers = ("/sources/install.wim", "/sources/install.esd", "/sources/install.swm", "/sources/boot.wim")
        if "/bootmgr" in keys and any(m in keys for m in win_markers):
            info["is_windows"] = True
            for m in win_markers[:3]:
                if m in keys:
                    info["install_wim"] = {"path": m, "size": paths[m][0]}
                    break
            info["recommended_mode"] = "iso"
            raw = None
            if udf is not None and udf.valid:
                try:
                    raw = udf.read_file("/sources/idwbinfo.txt", 4096)
                except PARSE_ERRORS:
                    raw = None
            if raw:
                txt = raw.decode("utf-16", "ignore") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("latin-1")
                for line in txt.splitlines():
                    if line.lower().startswith("buildarch="):
                        info["win_arch"] = {"amd64": "x64", "x86": "x86", "arm64": "arm64"}.get(
                            line.split("=", 1)[1].strip().lower(), line.split("=", 1)[1].strip())
            if not info["win_arch"]:
                info["win_arch"] = ("x64" if "x64" in info["efi_archs"] else "arm64" if "arm64" in info["efi_archs"]
                                    else "x86" if "ia32" in info["efi_archs"] else
                                    ("x64" if "x64" in info["label"].lower() else "x86" if "x86" in info["label"].lower() else None))
            if ("x64" not in info["efi_archs"] and "/efi/microsoft/boot" in keys and "/sources/boot.wim" in keys
                    and info["win_arch"] in ("x64", None)):
                info["win7_efi"] = True
                info["win_arch"] = "x64"
        elif any(k in keys for k in ("/i386/txtsetup.sif", "/amd64/txtsetup.sif", "/ia64/txtsetup.sif")):
            info["is_windows"] = True
            info["xp"] = True
        else:
            info["distro"] = _classify_linux(keys, info["label"])
            info["is_linux"] = bool(info["distro"] or info["syslinux"] or info["grub"])
            if "/casper" in keys:
                info["persistence"] = "casper"
            elif "/live" in keys and any(k.startswith("/live/filesystem") for k in keys):
                info["persistence"] = "debian"
            info["recommended_mode"] = "dd" if info["hybrid"] else "iso"
            info["shim"] = "x64" in info["efi_archs"] and any(
                k in keys for k in ("/efi/boot/mmx64.efi", "/efi/boot/grubx64.efi"))

        if info["is_windows"] and not info["xp"]:
            info["notes"].append("Windows-Installationsmedium erkannt.")
            wim = info["install_wim"]
            if wim and wim["size"] > 4 * 1024 ** 3 - 1:
                info["notes"].append("install.wim ist größer als 4 GB – wird für FAT32 automatisch aufgeteilt.")
        elif info["is_linux"]:
            info["notes"].append(f"Linux-Medium erkannt{': ' + info['distro'] if info['distro'] else ''}.")
            if info["hybrid"]:
                info["notes"].append("ISOHybrid – DD-Modus empfohlen (maximale Kompatibilität).")
        if not info["bios_boot"] and not info["efi_boot"]:
            info["notes"].append("Keine Bootinformationen gefunden – Medium ist evtl. nicht bootfähig.")
        info["revoked"] = _revoked(path, keys)
    _compat(info)
    if info["install_wim"] and not info["incomplete"]:
        from . import wtg
        info["editions"] = wtg.editions(path)
    return info


def _revoked(path: str, keys: set) -> str | None:
    """Prüft die Startprogramme im ISO gegen die Secure-Boot-Sperrliste dieses PCs."""
    want = {"efi/boot/bootx64.efi", "efi/boot/grubx64.efi"}
    if not any("/" + w in keys for w in want):
        return None
    try:
        with open(path, "rb") as f:
            for p, size, is_dir, extents, _ in open_reader(f).entries(200000):
                if p.lstrip("/").lower() in want and not is_dir and size < 32 * 1024 * 1024:
                    out = io.BytesIO()
                    copy_extents(f, out, extents, size, lambda n: None)
                    reason = secureboot.revoked(out.getvalue())
                    if reason:
                        return reason
    except (OSError, EOFError) + PARSE_ERRORS:
        pass
    return None


def _collect(gen, info: dict) -> list:
    """Liest Verzeichniseinträge; bei beschädigten Strukturen bleibt das bisher Gelesene erhalten."""
    out = []
    try:
        for e in gen:
            out.append(e)
    except PARSE_ERRORS:
        info["damaged"] = True
    return out


def _disk_compat(info: dict, head: bytes):
    """Startprüfung für Disk-Abbilder (IMG, VHD, ZIP …) anhand der Partitionstabelle im Abbild."""
    bc = diskimage.boot_compat(head)
    info["disk_compat"] = bc
    info["hybrid"] = bc["table"] is not None
    if not (bc["bios"] or bc["uefi"]):
        info["problems"].append({"code": "disk_generic", "level": "info"})
    _compat(info)


def _compat(info: dict):
    """Bewertet, wo das Medium starten wird, und sammelt Probleme mit Codes für die Oberfläche."""
    P = info["problems"]
    archs = info["efi_archs"]
    if info["incomplete"]:
        P.append({"code": "incomplete", "level": "error"})
    elif info.get("damaged"):
        P.append({"code": "damaged", "level": "error"})
    if info["xp"]:
        P.append({"code": "xp", "level": "error"})
    if info["kind"] == "iso" and not info["bios_boot"] and not info["efi_boot"] and not info["hybrid"]:
        P.append({"code": "no_boot", "level": "error"})
    arch = info["win_arch"] or (archs[0] if archs else ("x64" if info["is_linux"] else None))
    if "x64" in archs:
        arch = "x64"
    info["arch"] = arch
    if arch in ("arm64", "arm"):
        P.append({"code": "arm", "level": "warn"})
    elif arch in ("ia32", "x86"):
        P.append({"code": "x86", "level": "warn"})
    if info["win7_efi"]:
        P.append({"code": "win7", "level": "info"})
    if info["is_windows"] and not info["xp"] and info["install_wim"] is None:
        P.append({"code": "no_install_wim", "level": "warn"})
    uefi_x64 = "x64" in archs or info["win7_efi"]
    bios = bool(info["bios_boot"] or (info["is_windows"] and not info["xp"] and arch != "arm64"))
    if info["kind"] != "iso":
        dc = info.get("disk_compat") or {}
        bios, uefi_x64 = bool(dc.get("bios")), bool(dc.get("uefi"))
    secure = None
    if info["is_windows"] and uefi_x64 and not info["win7_efi"]:
        secure = True
    elif info["is_linux"] and info["shim"]:
        secure = True
    elif uefi_x64:
        secure = False
    if info.get("revoked") and secure:
        secure = False
        P.append({"code": "revoked", "level": "warn"})
    info["compat"] = {"bios": bios, "uefi": uefi_x64, "secure_boot": secure, "arch": arch,
                      "ok": not any(p["level"] == "error" for p in P)}


def iter_image_bytes(path: str, compression: str | None, chunk: int, info: dict | None = None):
    """Liefert (daten, fortschritt_in_bytes_der_quelldatei) – für alle Abbildarten."""
    if compression in ("vhd", "zip"):
        info = info or {}
        size = os.path.getsize(path)
        for b, frac in diskimage.stream(path, compression, chunk, info.get("zip_member"), info.get("vhd")):
            yield b, int(frac * size)
        return
    raw = open(path, "rb")
    s = None
    try:
        if compression == "xz":
            s = lzma.open(raw, "rb")
        elif compression == "gzip":
            s = gzip.open(raw, "rb")
        elif compression == "bzip2":
            s = bz2.open(raw, "rb")
        elif compression == "zstd":
            s = _open_zstd(raw)
        else:
            s = raw
        while True:
            b = s.read(chunk)
            if not b:
                break
            yield b, os.lseek(raw.fileno(), 0, os.SEEK_CUR) if compression == "zstd" else raw.tell()
    finally:
        if s is not None and s is not raw:
            s.close()
        raw.close()


def open_reader(f):
    """Wählt die passende Dateiliste: UDF bei Windows-Medien, sonst ISO9660 (Rock Ridge/Joliet)."""
    iso = _Iso9660(f)
    if not iso.valid:
        raise ValueError("no ISO9660")
    if iso.udf:
        files = [e for e in iso.walk(200) if not e[2]]
        if len(files) <= 3:
            udf = _Udf(f)
            if udf.valid:
                return udf
    return iso


def list_files(path: str):
    """[(relativer_pfad, größe, ist_ordner, extents, ist_link)] – für den Entpacker."""
    with open(path, "rb") as f:
        return [(p.lstrip("/"), s, d, e, l) for p, s, d, e, l in open_reader(f).entries(200000)]


def copy_extents(src, dst, extents, size, on_bytes, chunk=4 * 1024 * 1024):
    """Kopiert eine Datei anhand ihrer Datenbereiche; on_bytes(n) meldet den Fortschritt."""
    left = size
    for ext in extents:
        off, ln = ext[0], ext[1]
        inline = ext[2] if len(ext) > 2 else None
        ln = min(ln, left)
        if inline is not None:
            dst.write(inline[:ln]); on_bytes(ln)
        elif off is None:
            done = 0
            while done < ln:
                n = min(chunk, ln - done)
                dst.write(b"\x00" * n); done += n; on_bytes(n)
        else:
            src.seek(off)
            done = 0
            while done < ln:
                b = src.read(min(chunk, ln - done))
                if not b:
                    raise EOFError("ISO endet zu früh")
                dst.write(b); done += len(b); on_bytes(len(b))
        left -= ln
        if left <= 0:
            break
    if left > 0:
        raise EOFError("ISO unvollständig")

