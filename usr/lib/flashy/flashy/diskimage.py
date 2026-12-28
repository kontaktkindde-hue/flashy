"""Disk-Abbilder: IMG/RAW, VHD (fest und dynamisch) und ZIP-Archive.

Alle werden 1:1 auf den Stick geschrieben (DD-Modus). Für VHD wird nur der Inhalt
der virtuellen Festplatte geschrieben – ohne die VHD-Verwaltungsdaten.
"""
from __future__ import annotations

import os
import struct
import time
import zipfile

SECTOR = 512
DISK_EXT = (".img", ".raw", ".bin", ".dd", ".vhd", ".zip", ".xz", ".gz", ".bz2", ".zst")
ESP_GUID = bytes.fromhex("28732ac11ff8d211ba4b00a0c93ec93b")
BIOS_BOOT_GUID = bytes.fromhex("4861682149646f6e744e656564454649")


class ImageError(Exception):
    """Abbild kann nicht gelesen werden; .code verweist auf einen Problemtext der Oberfläche."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def vhd_info(path: str) -> dict | None:
    """Liest die VHD-Fußzeile. None, wenn die Datei keine VHD ist."""
    size = os.path.getsize(path)
    if size < 512:
        return None
    with open(path, "rb") as f:
        f.seek(size - 512)
        footer = f.read(512)
        if footer[:8] != b"conectix":
            f.seek(0)
            footer = f.read(512)
            if footer[:8] != b"conectix":
                return None
        data_offset = struct.unpack_from(">Q", footer, 16)[0]
        virtual = struct.unpack_from(">Q", footer, 48)[0]
        disk_type = struct.unpack_from(">I", footer, 60)[0]
        info = {"virtual_size": virtual, "type": {2: "fixed", 3: "dynamic", 4: "differencing"}.get(disk_type, "unknown")}
        if info["type"] == "dynamic":
            f.seek(data_offset)
            hdr = f.read(1024)
            if hdr[:8] != b"cxsparse":
                raise ImageError("damaged")
            info["bat_offset"] = struct.unpack_from(">Q", hdr, 16)[0]
            info["bat_entries"] = struct.unpack_from(">I", hdr, 28)[0]
            info["block_size"] = struct.unpack_from(">I", hdr, 32)[0]
            if not info["block_size"] or info["block_size"] % SECTOR or info["bat_entries"] > 1 << 24:
                raise ImageError("damaged")
        return info


def vhd_footer(size: int) -> bytes:
    """Fußzeile, die ein rohes Abbild zu einer VHD fester Größe macht (für Hyper-V, VirtualBox, QEMU)."""
    total = min(size // SECTOR, 65535 * 16 * 255)
    if total >= 65535 * 16 * 63:
        spt, heads, cth = 255, 16, total // 255
    else:
        spt = 17
        cth = total // spt
        heads = max((cth + 1023) // 1024, 4)
        if cth >= heads * 1024 or heads > 16:
            spt, heads = 31, 16
            cth = total // spt
        if cth >= heads * 1024:
            spt, heads = 63, 16
            cth = total // spt
    stamp = max(0, int(time.time()) - 946684800)
    f = bytearray(struct.pack(">8sIIQI4sI4sQQHBBII16s", b"conectix", 2, 0x10000, 0xFFFFFFFFFFFFFFFF, stamp, b"flsh",
                              0x10000, b"Wi2k", size, size, cth // heads, heads, spt, 2, 0, os.urandom(16)))
    f += b"\0" * (512 - len(f))
    struct.pack_into(">I", f, 64, ~sum(f) & 0xFFFFFFFF)
    return bytes(f)


def _vhd_dynamic_reader(f, info: dict, chunk: int):
    """Liefert den Inhalt einer dynamischen VHD blockweise (nicht belegte Blöcke = Nullen)."""
    bs = info["block_size"]
    bitmap = ((bs // SECTOR + 7) // 8 + SECTOR - 1) // SECTOR * SECTOR
    f.seek(info["bat_offset"])
    bat = struct.unpack(f">{info['bat_entries']}I", f.read(4 * info["bat_entries"]))
    remaining = info["virtual_size"]
    for entry in bat:
        if remaining <= 0:
            break
        want = min(bs, remaining)
        if entry == 0xFFFFFFFF:
            done = 0
            while done < want:
                n = min(chunk, want - done)
                yield b"\x00" * n
                done += n
        else:
            f.seek(entry * SECTOR + bitmap)
            done = 0
            while done < want:
                b = f.read(min(chunk, want - done))
                if not b:
                    raise ImageError("damaged")
                yield b
                done += len(b)
        remaining -= want


def zip_member(path: str):
    """Wählt das Abbild im ZIP (größte .img/.iso/.raw/.bin-Datei)."""
    try:
        with zipfile.ZipFile(path) as z:
            cands = [i for i in z.infolist() if not i.is_dir()]
            prefer = [i for i in cands if i.filename.lower().endswith((".img", ".iso", ".raw", ".bin", ".dd"))]
            pick = max(prefer or cands, key=lambda i: i.file_size, default=None)
            if pick is None:
                raise ImageError("empty_archive")
            return pick.filename, pick.file_size
    except (zipfile.BadZipFile, OSError, EOFError) as e:
        raise ImageError("damaged") from e


def stream(path: str, kind: str, chunk: int, member: str | None = None, vhd: dict | None = None):
    """Liefert (daten, fortschritt_0_bis_1) – unabhängig vom Format."""
    if kind == "zip":
        with zipfile.ZipFile(path) as z, z.open(member) as s:
            total = max(z.getinfo(member).file_size, 1)
            done = 0
            while True:
                b = s.read(chunk)
                if not b:
                    break
                done += len(b)
                yield b, done / total
        return
    with open(path, "rb") as f:
        if kind == "vhd" and vhd and vhd["type"] == "dynamic":
            total, done = max(vhd["virtual_size"], 1), 0
            for b in _vhd_dynamic_reader(f, vhd, chunk):
                done += len(b)
                yield b, done / total
            return
        limit = vhd["virtual_size"] if kind == "vhd" and vhd else os.path.getsize(path)
        total, done = max(limit, 1), 0
        while done < limit:
            b = f.read(min(chunk, limit - done))
            if not b:
                break
            done += len(b)
            yield b, done / total


def head(path: str, kind: str, member: str | None = None, vhd: dict | None = None, size: int = 34 * SECTOR) -> bytes:
    out = bytearray()
    for b, _ in stream(path, kind, size, member, vhd):
        out += b
        if len(out) >= size:
            break
    return bytes(out[:size])


def boot_compat(data: bytes) -> dict:
    """Wertet MBR/GPT aus: BIOS-Bootcode vorhanden? EFI-Systempartition vorhanden?"""
    res = {"table": None, "bios": False, "uefi": False, "partitions": 0}
    if len(data) < 512 or data[510:512] != b"\x55\xaa":
        return res
    types = [data[446 + 16 * i + 4] for i in range(4)]
    res["partitions"] = sum(1 for t in types if t)
    has_code = any(data[:440])
    if 0xEE in types and len(data) >= 3 * SECTOR and data[SECTOR:SECTOR + 8] == b"EFI PART":
        res["table"] = "gpt"
        hdr = data[SECTOR:2 * SECTOR]
        ent_lba, n, esize = struct.unpack_from("<QII", hdr, 72)
        start = ent_lba * SECTOR
        for i in range(min(n, 128)):
            e = data[start + i * esize:start + i * esize + 16]
            if len(e) < 16:
                break
            if e == ESP_GUID:
                res["uefi"] = True
            elif e == BIOS_BOOT_GUID:
                res["bios"] = has_code
        res["partitions"] = sum(1 for i in range(min(n, 128))
                                if data[start + i * esize:start + i * esize + 16].strip(b"\x00"))
    else:
        res["table"] = "mbr"
        res["uefi"] = 0xEF in types
        res["bios"] = has_code and any(data[446 + 16 * i] == 0x80 for i in range(4))
    return res
