"""Eigener FAT32-Formatierer – auch für Laufwerke > 32 GB.

Windows erlaubt FAT32 nur bis 32 GB; dieser Formatierer schreibt die
Dateisystemstrukturen direkt auf das Gerät und hat keine Größengrenze
(bis 2 TB bei 512-Byte-Sektoren).
"""
from __future__ import annotations

import os
import random
import struct
import time

from .i18n import T
from .util import IS_WINDOWS, GiB, JobError

SECTOR = 512


def default_cluster(size: int) -> int:
    if size <= 260 * 1024 * 1024:
        return 512
    if size <= 8 * GiB:
        return 4096
    if size <= 16 * GiB:
        return 8192
    if size <= 32 * GiB:
        return 16384
    return 32768


def _label11(label: str) -> bytes:
    allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 !#$%&'()-@^_`{}~")
    clean = "".join(c for c in label.upper() if c in allowed)[:11]
    return (clean or "NO NAME").ljust(11).encode("ascii")


def format_fat32(device, offset: int, size: int, label: str,
                 cluster_size: int | None = None, log=print, hidden_sectors: int | None = None) -> None:
    """device: Gerätepfad oder bereits geöffneter Dateideskriptor (int, wird nicht geschlossen)."""
    cluster_size = cluster_size or default_cluster(size)
    spc = cluster_size // SECTOR
    if spc < 1 or spc > 128 or spc & (spc - 1):
        raise JobError(T("Ungültige Clustergröße {c}.", "Invalid cluster size {c}.", c=cluster_size))
    total = size // SECTOR
    if total >= 2 ** 32:
        raise JobError(T("FAT32 unterstützt maximal 2 TB.", "FAT32 supports at most 2 TB."))
    reserved = 32
    nfats = 2
    tmp1 = total - reserved
    tmp2 = (256 * spc + nfats) // 2
    fatsz = (tmp1 + tmp2 - 1) // tmp2
    data_sectors = total - reserved - nfats * fatsz
    clusters = data_sectors // spc
    if clusters < 65525:
        raise JobError(T("Partition zu klein für FAT32 mit dieser Clustergröße – bitte kleinere Cluster wählen.", "Partition too small for FAT32 with this cluster size – choose a smaller cluster size."))
    if clusters >= 0x0FFFFFF5:
        raise JobError(T("Zu viele Cluster – bitte eine größere Clustergröße wählen.", "Too many clusters – choose a larger cluster size."))

    vol_id = random.getrandbits(32) ^ int(time.time())
    lab = _label11(label)

    bs = bytearray(SECTOR)
    bs[0:3] = b"\xEB\x58\x90"
    bs[3:11] = b"MSWIN4.1"
    struct.pack_into("<HBHBHHBHHHII", bs, 11,
                     SECTOR, spc, reserved, nfats, 0, 0, 0xF8, 0, 63, 255,
                     hidden_sectors if hidden_sectors is not None else offset // SECTOR, total)
    struct.pack_into("<IHHIHH", bs, 36, fatsz, 0, 0, 2, 1, 6)
    struct.pack_into("<BBBI", bs, 64, 0x80, 0, 0x29, vol_id)
    bs[71:82] = lab
    bs[82:90] = b"FAT32   "
    msg = b"\r\nKein Systemdatentraeger. Bitte entfernen.\r\n\x00"
    code = bytes([0x0E, 0x1F, 0xBE, 0x77, 0x7C, 0xAC, 0x22, 0xC0, 0x74, 0x0B, 0x56, 0xB4, 0x0E,
                  0xBB, 0x07, 0x00, 0xCD, 0x10, 0x5E, 0xEB, 0xF0, 0xF4, 0xEB, 0xFD])
    bs[90:90 + len(code)] = code
    bs[0x77:0x77 + len(msg)] = msg
    bs[510:512] = b"\x55\xAA"

    fsinfo = bytearray(SECTOR)
    struct.pack_into("<I", fsinfo, 0, 0x41615252)
    struct.pack_into("<III", fsinfo, 484, 0x61417272, clusters - 1, 3)
    struct.pack_into("<I", fsinfo, 508, 0xAA550000)

    third = bytearray(SECTOR)
    third[510:512] = b"\x55\xAA"

    own = not isinstance(device, int)
    fd = os.open(device, os.O_RDWR | (os.O_BINARY if IS_WINDOWS else 0)) if own else device
    try:
        def wr(pos, data):
            os.lseek(fd, offset + pos, os.SEEK_SET)
            view = memoryview(bytes(data))
            while view:
                n = os.write(fd, view)
                view = view[n:]

        log(f"FAT32: {clusters} Cluster à {cluster_size} B, FAT-Größe {fatsz} Sektoren")
        wr(0, b"\x00" * (reserved * SECTOR))
        wr(0, bs)
        wr(SECTOR, fsinfo)
        wr(2 * SECTOR, third)
        wr(6 * SECTOR, bs)
        wr(7 * SECTOR, fsinfo)
        wr(8 * SECTOR, third)

        first = struct.pack("<III", 0x0FFFFFF8, 0x0FFFFFFF, 0x0FFFFFFF)
        fat_bytes = fatsz * SECTOR
        zero = b"\x00" * (1024 * 1024)
        for n in range(nfats):
            start = (reserved + n * fatsz) * SECTOR
            pos = 0
            while pos < fat_bytes:
                ln = min(len(zero), fat_bytes - pos)
                wr(start + pos, zero[:ln])
                pos += ln
            wr(start, first + b"\x00" * (SECTOR - len(first)))

        root = bytearray(cluster_size)
        root[0:11] = lab
        root[11] = 0x08
        now = time.localtime()
        t = (now.tm_hour << 11) | (now.tm_min << 5) | (now.tm_sec // 2)
        d = ((now.tm_year - 1980) << 9) | (now.tm_mon << 5) | now.tm_mday
        struct.pack_into("<HH", root, 22, t, d)
        data_start = (reserved + nfats * fatsz) * SECTOR
        wr(data_start, root)
        try:
            os.fsync(fd)
        except OSError:
            pass
    finally:
        if own:
            os.close(fd)
