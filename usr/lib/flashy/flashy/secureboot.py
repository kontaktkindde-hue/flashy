"""Prüft, ob das Startprogramm eines Abbilds auf der Secure-Boot-Sperrliste dieses PCs steht.

Es gibt drei Listen: Prüfsummen und Zertifikate in der UEFI-Variable „dbx“ sowie die
Mindestversionen für shim und GRUB in „SbatLevelRT“. Alle drei darf jeder Benutzer lesen.
"""
from __future__ import annotations

import hashlib
import os
import struct

EFIVARS = "/sys/firmware/efi/efivars"
DBX = "dbx-d719b2cb-3d3a-4596-a3bc-dad00e67656f"
SBAT = "SbatLevelRT-605dab50-e046-4300-abb6-3dd810dd8b23"
SIG_SHA256 = bytes.fromhex("2616c4c14c509240aca941f936934328")
SIG_X509 = bytes.fromhex("a159c0a5e494a74a87b5ab155c2bf072")


def _var(name: str) -> bytes:
    try:
        with open(os.path.join(EFIVARS, name), "rb") as f:
            return f.read()[4:]
    except OSError:
        return b""


def parse_siglist(data: bytes) -> tuple[set[bytes], list[bytes]]:
    """Zerlegt eine EFI_SIGNATURE_LIST in (gesperrte Prüfsummen, gesperrte Zertifikate)."""
    hashes, certs, pos = set(), [], 0
    while pos + 28 <= len(data):
        kind = data[pos:pos + 16]
        size, head, entry = struct.unpack_from("<III", data, pos + 16)
        if size < 28 or entry < 17 or pos + size > len(data):
            break
        for p in range(pos + 28 + head, pos + size - entry + 1, entry):
            value = data[p + 16:p + entry]
            if kind == SIG_SHA256:
                hashes.add(value)
            elif kind == SIG_X509:
                certs.append(value)
        pos += size
    return hashes, certs


def pe_parts(pe: bytes) -> tuple[bytes, bytes, bytes]:
    """(Authenticode-SHA-256, Signaturdaten, Inhalt der Sektion .sbat) einer EFI-Datei."""
    if pe[:2] != b"MZ":
        raise ValueError("no PE")
    nt = struct.unpack_from("<I", pe, 60)[0]
    if pe[nt:nt + 4] != b"PE\0\0":
        raise ValueError("no PE")
    sections, opt_size = struct.unpack_from("<H", pe, nt + 6)[0], struct.unpack_from("<H", pe, nt + 20)[0]
    opt = nt + 24
    dirs = opt + (112 if struct.unpack_from("<H", pe, opt)[0] == 0x20B else 96)
    sig_at, sig_len = struct.unpack_from("<II", pe, dirs + 32)
    if not sig_at or sig_at + sig_len > len(pe):
        sig_at, sig_len = len(pe), 0
    h = hashlib.sha256()
    for a, b in ((0, opt + 64), (opt + 68, dirs + 32), (dirs + 40, sig_at), (sig_at + sig_len, len(pe))):
        h.update(pe[a:b])
    if not sig_len and len(pe) % 8:
        h.update(b"\0" * (-len(pe) % 8))
    sbat = b""
    for i in range(sections):
        s = opt + opt_size + 40 * i
        if pe[s:s + 8].rstrip(b"\0") == b".sbat":
            vsize, _, rsize, raw = struct.unpack_from("<IIII", pe, s + 8)
            sbat = pe[raw:raw + min(vsize, rsize)]
    return h.digest(), pe[sig_at:sig_at + sig_len], sbat


def _generations(csv: bytes) -> dict[str, int]:
    out = {}
    for line in csv.rstrip(b"\0").decode("utf-8", "replace").splitlines():
        f = line.split(",")
        if len(f) >= 2 and f[1].strip().isdigit():
            out[f[0].strip()] = int(f[1])
    return out


def revoked(pe: bytes, dbx: bytes | None = None, level: bytes | None = None) -> str | None:
    """Grund der Sperre („hash“, „cert“, „sbat“) oder None. Ohne UEFI ist nichts gesperrt."""
    hashes, certs = parse_siglist(_var(DBX) if dbx is None else dbx)
    digest, sig, sbat = pe_parts(pe)
    if digest in hashes:
        return "hash"
    if sig and any(c in sig for c in certs):
        return "cert"
    need, have = _generations(_var(SBAT) if level is None else level), _generations(sbat)
    if any(have[k] < need[k] for k in have.keys() & need.keys()):
        return "sbat"
    return None
