"""WebView2 Runtime von Microsoft: erkennen und auf Wunsch nachinstallieren (nur Windows)."""
from __future__ import annotations

import os
import subprocess
import tempfile
import urllib.request

from .i18n import T

GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
PAGE = "https://developer.microsoft.com/microsoft-edge/webview2"
BOOTSTRAPPER = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
MAX_SIZE = 20 * 1024 * 1024


def reg_value(root, path, name):
    import winreg
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(root, path, 0, winreg.KEY_READ | view) as k:
                return winreg.QueryValueEx(k, name)[0]
        except OSError:
            continue
    return None


def installed() -> bool:
    import winreg
    path = rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{GUID}"
    return any(reg_value(root, path, "pv") not in (None, "", "0.0.0.0")
               for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER))


def signed_by_microsoft(path: str) -> bool:
    shell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), r"System32\WindowsPowerShell\v1.0\powershell.exe")
    script = ("$s=Get-AuthenticodeSignature -LiteralPath $env:FLASHY_CHECK;"
              "if($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -match '(^|, )O=Microsoft Corporation(,|$)'){exit 0};exit 1")
    r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
                       env={**os.environ, "FLASHY_CHECK": path}, stdin=subprocess.DEVNULL, capture_output=True,
                       creationflags=0x08000000)
    return r.returncode == 0


def install() -> str:
    """Lädt das kleine Installationsprogramm von Microsoft, prüft die Signatur und führt es aus. Leer heißt: hat geklappt."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        exe = os.path.join(tmp, "MicrosoftEdgeWebview2Setup.exe")
        try:
            with urllib.request.urlopen(BOOTSTRAPPER, timeout=30) as r:
                data = r.read(MAX_SIZE + 1)
        except OSError:
            return T("keine Verbindung zu Microsoft", "no connection to Microsoft")
        if len(data) > MAX_SIZE:
            return T("unerwartete Dateigröße", "unexpected file size")
        with open(exe, "wb") as f:
            f.write(data)
        if not signed_by_microsoft(exe):
            return T("Signatur ungültig", "invalid signature")
        try:
            code = subprocess.run([exe, "/silent", "/install"], timeout=900).returncode
        except (OSError, subprocess.TimeoutExpired) as e:
            return str(e)
    return "" if installed() else f"code {code}"
