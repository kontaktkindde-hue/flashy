"""Prüfsummen (MD5, SHA-1, SHA-256, SHA-512) in einem einzigen Lesedurchgang."""
from __future__ import annotations

import hashlib
import os

ALGOS = ("md5", "sha1", "sha256", "sha512")


def compute(path: str, on_progress=None, cancel=lambda: False, chunk=4 * 1024 * 1024) -> dict:
    hashers = {a: hashlib.new(a) for a in ALGOS}
    total = os.path.getsize(path)
    done = 0
    with open(path, "rb") as f:
        while True:
            if cancel():
                return {}
            b = f.read(chunk)
            if not b:
                break
            for h in hashers.values():
                h.update(b)
            done += len(b)
            if on_progress:
                on_progress(done * 100.0 / max(total, 1))
    return {a: h.hexdigest() for a, h in hashers.items()}
