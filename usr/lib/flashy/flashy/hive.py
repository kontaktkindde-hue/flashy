"""Windows-Registrierungsdateien: eine neue schreiben (BCD) und einen vorhandenen Zahlenwert ändern (SYSTEM)."""
from __future__ import annotations

import struct

BASE = 4096
NONE = 0xFFFFFFFF
REG_SZ, REG_BINARY, REG_DWORD, REG_MULTI_SZ = 1, 3, 4, 7
SECURITY = bytes.fromhex(
    "0100048048000000580000000000000014000000"
    "0200340002000000" "000218003f000f0001020000000000052000000020020000" "000214003f000f00010100000000000512000000"
    "01020000000000052000000020020000" "010100000000000512000000")


class HiveError(ValueError):
    pass


def _checksum(head) -> int:
    x = 0
    for (v,) in struct.iter_unpack("<I", bytes(head[:508])):
        x ^= v
    return 0xFFFFFFFE if x == NONE else x or 1


class _Builder:
    def __init__(self):
        self.cells = bytearray()

    def add(self, data: bytes) -> int:
        """Legt eine Zelle an. Keine Zelle ragt über das Ende ihres 4-KB-Blocks (der hat vorn 32 Byte Kopf)."""
        size = (len(data) + 4 + 7) // 8 * 8
        if size > 4096 - 32:
            raise HiveError("cell too large")
        pos = len(self.cells)
        if pos % 4096 == 0:
            self._block()
        elif 4096 - pos % 4096 < size:
            self._fill()
            self._block()
        off = len(self.cells)
        self.cells += struct.pack("<i", -size) + data.ljust(size - 4, b"\0")
        return off

    def _block(self):
        self.cells += struct.pack("<4sIIQQI", b"hbin", len(self.cells), 4096, 0, 0, 0)

    def _fill(self):
        left = -len(self.cells) % 4096
        if left:
            self.cells += struct.pack("<i", left) + b"\0" * (left - 4)


def build(tree: dict, stamp: int = 0x01DB000000000000) -> bytes:
    """tree = {"values": {name: (typ, bytes)}, "keys": {name: tree}} → fertige Datei."""
    b = _Builder()
    root = b.add(b"\0" * (76 + 14))
    sk = b.add(b"\0" * (20 + len(SECURITY)))
    count = [0]

    def put(off, data):
        b.cells[off + 4:off + 4 + len(data)] = data

    def key(name, node, parent, off=None):
        raw = name.encode("latin-1")
        off = b.add(b"\0" * (76 + len(raw))) if off is None else off
        count[0] += 1
        values, vals = node.get("values", {}), []
        for vname, (kind, data) in values.items():
            vn = vname.encode("latin-1")
            if len(data) <= 4:
                ref, size = struct.unpack("<I", data.ljust(4, b"\0"))[0], len(data) | 0x80000000
            else:
                ref, size = b.add(data), len(data)
            vals.append(b.add(struct.pack("<2sHIIIHH", b"vk", len(vn), size, ref, kind, 1, 0) + vn))
        vlist = b.add(struct.pack(f"<{len(vals)}I", *vals)) if vals else NONE
        keys = sorted(node.get("keys", {}).items(), key=lambda kv: kv[0].upper())
        subs = [(key(n, sub, off), n) for n, sub in keys]
        klist = NONE
        if subs:
            body = struct.pack("<2sH", b"lf", len(subs))
            for o, n in subs:
                body += struct.pack("<I4s", o, n[:4].encode("latin-1"))
            klist = b.add(body)
        put(off, struct.pack("<2sHQIIIIIIIIIIIIIIIHH", b"nk", 0x20 | (0x0C if parent is None else 0), stamp, 0,
                             parent if parent is not None else 0, len(subs), 0, klist, NONE, len(vals), vlist, sk, NONE,
                             max((len(n) * 2 for _, n in subs), default=0), 0,
                             max((len(n) * 2 for n in values), default=0),
                             max((len(d) for _, d in values.values()), default=0), 0, len(raw), 0) + raw)
        return off

    key("NewStoreRoot", tree, None, root)
    put(sk, struct.pack("<2sHIIII", b"sk", 0, sk, sk, count[0], len(SECURITY)) + SECURITY)
    b._fill()
    head = bytearray(4096)
    struct.pack_into("<4sIIQIIIIIII", head, 0, b"regf", 1, 1, stamp, 1, 3, 0, 1, root, len(b.cells), 1)
    struct.pack_into("<I", head, 508, _checksum(head))
    return bytes(head + b.cells)


def find_value(read, path: list[str], name: str) -> tuple[int, int, int, int]:
    """(Dateistelle des Datenfelds, Typ, Länge, Datenfeld) eines Werts. read(stelle, länge) liefert Bytes."""
    head = read(0, 512)
    if head[:4] != b"regf":
        raise HiveError("not a hive")

    def cell(off):
        size = struct.unpack("<i", read(BASE + off, 4))[0]
        if size >= 0 or size < -(1 << 24):
            raise HiveError("bad cell")
        return read(BASE + off + 4, -size - 4)

    def children(off):
        d = cell(off)
        sig, n = struct.unpack_from("<2sH", d)
        if sig == b"ri":
            for o in struct.unpack_from(f"<{n}I", d, 4):
                yield from children(o)
        elif sig in (b"lf", b"lh"):
            yield from struct.unpack_from(f"<{2 * n}I", d, 4)[::2]
        elif sig == b"li":
            yield from struct.unpack_from(f"<{n}I", d, 4)
        else:
            raise HiveError("bad list")

    def text(raw, latin):
        return raw.decode("latin-1" if latin else "utf-16-le", "replace").lower()

    nk = cell(struct.unpack_from("<I", head, 36)[0])
    for part in path:
        subs, lst = struct.unpack_from("<I", nk, 20)[0], struct.unpack_from("<I", nk, 28)[0]
        for o in children(lst) if subs else ():
            sub = cell(o)
            flags, ln = struct.unpack_from("<H", sub, 2)[0], struct.unpack_from("<H", sub, 72)[0]
            if text(sub[76:76 + ln], flags & 0x20) == part.lower():
                nk = sub
                break
        else:
            raise KeyError(part)
    n, lst = struct.unpack_from("<II", nk, 36)
    for o in struct.unpack_from(f"<{n}I", cell(lst)) if n else ():
        vk = cell(o)
        ln, size, data, kind, flags = struct.unpack_from("<HIIIH", vk, 2)
        if text(vk[20:20 + ln], flags & 1) == name.lower():
            return BASE + o + 4 + 8, kind, size, data
    raise KeyError(name)


def set_dword(path: str, key: list[str], name: str, value: int) -> int:
    """Ändert eine vorhandene Zahl an Ort und Stelle, der Aufbau der Datei bleibt gleich. Gibt den alten Wert zurück."""
    with open(path, "r+b") as f:
        def read(off, n):
            f.seek(off)
            d = f.read(n)
            if len(d) != n:
                raise HiveError("truncated")
            return d
        try:
            pos, kind, size, old = find_value(read, key, name)
        except struct.error as e:
            raise HiveError(str(e)) from e
        if kind != REG_DWORD or size != 0x80000004:
            raise HiveError("not a number")
        f.seek(pos)
        f.write(struct.pack("<I", value))
        return old
