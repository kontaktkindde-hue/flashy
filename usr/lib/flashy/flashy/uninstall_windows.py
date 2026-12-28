"""Entfernt eine mit Flashy-Setup installierte Fassung unter Windows."""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys

from .i18n import T, set_lang

KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Flashy"
FILES = ("Flashy.exe", "terms.txt", "LICENSE.txt")


def shortcuts() -> list[str]:
    programs = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"),
                            r"Microsoft\Windows\Start Menu\Programs\Flashy.lnk")
    desktop = os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), r"Desktop\Flashy.lnk")
    return [programs, desktop]


def cleanup_command(folder: str) -> str:
    dels = " & ".join(f'del /f /q "{os.path.join(folder, n)}"' for n in FILES)
    return f'for /l %i in (1,1,20) do @if exist "{folder}" (ping -n 2 127.0.0.1 >nul & {dels} & rmdir "{folder}")'


def main(quiet: bool = False) -> int:
    import winreg
    set_lang(None)
    box = ctypes.windll.user32.MessageBoxW
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            folder = winreg.QueryValueEx(k, "InstallLocation")[0]
    except OSError:
        if not quiet:
            box(None, T("Flashy ist hier nicht installiert.", "Flashy is not installed here."), "Flashy", 0x40)
        return 1
    if not quiet and box(None, T("Flashy von diesem Computer entfernen?", "Remove Flashy from this computer?"),
                         "Flashy", 0x24) != 6:
        return 2
    for path in shortcuts():
        try:
            os.remove(path)
        except OSError:
            pass
    winreg.DeleteKeyEx(winreg.HKEY_LOCAL_MACHINE, KEY, winreg.KEY_WOW64_64KEY, 0)
    if not quiet:
        box(None, T("Flashy wurde entfernt.", "Flashy has been removed."), "Flashy", 0x40)
    cmd = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "cmd.exe")
    subprocess.Popen(f'"{cmd}" /d /s /c "{cleanup_command(folder)}"', cwd=os.path.dirname(cmd),
                     creationflags=0x08000000, close_fds=True)
    return 0


if __name__ == "__main__":
    sys.exit(main("--quiet" in sys.argv))
