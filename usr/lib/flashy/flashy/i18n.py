"""Zweisprachigkeit im Python-Teil: T("deutsch {x}", "english {x}", x=1)."""
from __future__ import annotations

import locale
import os

_LANG = "de"


def system_lang() -> str:
    for var in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        v = os.environ.get(var)
        if v:
            return "de" if v.lower().startswith("de") else "en"
    try:
        if os.name == "nt":
            import ctypes
            lid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            return "de" if (lid & 0x3FF) == 0x07 else "en"
        loc = locale.getlocale()[0] or ""
        return "de" if loc.lower().startswith("de") else "en"
    except Exception:
        return "en"


def set_lang(lang: str | None):
    global _LANG
    _LANG = lang if lang in ("de", "en") else system_lang()


def get_lang() -> str:
    return _LANG


def T(de: str, en: str, **kw) -> str:
    s = de if _LANG == "de" else en
    return s.format(**kw) if kw else s
