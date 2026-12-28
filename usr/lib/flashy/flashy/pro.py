"""Flashy Pro: Lizenzschlüssel prüfen und merken. Fragt nur beim Eintragen des Schlüssels einmal bei Gumroad nach."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

from . import PRO_PRODUCT_ID, PRO_URL
from .i18n import T
from .util import IS_WINDOWS

VERIFY_URL = "https://api.gumroad.com/v2/licenses/verify"


def available() -> bool:
    """Pro erscheint erst, wenn das Produkt im Laden eingetragen ist."""
    return bool(PRO_PRODUCT_ID and PRO_URL) and not IS_WINDOWS


def _path() -> str:
    uid = os.environ.get("SUDO_UID")
    if uid and uid.isdigit() and os.geteuid() == 0:
        import pwd
        try:
            return os.path.join(pwd.getpwuid(int(uid)).pw_dir, ".config", "Flashy", "pro.json")
        except KeyError:
            pass
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "Flashy", "pro.json")


def active() -> bool:
    if not available():
        return False
    try:
        with open(_path(), encoding="utf-8") as f:
            data = json.load(f)
        return bool(data.get("key")) and data.get("product") == PRO_PRODUCT_ID
    except (OSError, ValueError, AttributeError):
        return False


def _ask(key: str) -> dict:
    body = urllib.parse.urlencode({"product_id": PRO_PRODUCT_ID, "license_key": key}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(VERIFY_URL, body), timeout=15) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {"success": False}
        raise


def activate(key: str) -> tuple[bool, str]:
    key = str(key or "").strip()
    if not available():
        return False, T("Flashy Pro ist noch nicht verfügbar.", "Flashy Pro is not available yet.")
    if not key:
        return False, T("Bitte den Lizenzschlüssel eintragen.", "Please enter the license key.")
    try:
        res = _ask(key)
    except (OSError, ValueError):
        return False, T("Der Schlüssel konnte nicht geprüft werden. Bitte die Internetverbindung prüfen und erneut versuchen.",
                        "The key could not be checked. Please check your internet connection and try again.")
    buy = res.get("purchase") or {}
    if not res.get("success") or any(buy.get(k) for k in ("refunded", "disputed", "chargebacked")):
        return False, T("Dieser Schlüssel ist nicht gültig. Er steht in der E-Mail zum Kauf.",
                        "This key is not valid. You can find it in your purchase email.")
    path = _path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump({"key": key, "product": PRO_PRODUCT_ID}, f)
    except OSError as e:
        return False, T("Die Lizenz konnte nicht gespeichert werden: {e}", "The license could not be saved: {e}", e=e)
    return True, T("Flashy Pro ist freigeschaltet. Danke!", "Flashy Pro is unlocked. Thank you!")
