"""Nur ein Flashy-Fenster: Ein zweiter Start holt das laufende Fenster nach vorn und beendet sich."""
from __future__ import annotations

import os
import socket
import sys
import threading

APP_KEY = "de.kindde.flashy"
_keep = []


def _linux(on_activate) -> bool:
    name = f"\0{APP_KEY}.{os.getuid()}"
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        srv.bind(name)
    except OSError:
        srv.close()
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
                c.settimeout(2)
                c.connect(name)
                c.sendall(b"show")
            return False
        except OSError:
            return True
    srv.listen(4)
    _keep.append(srv)

    def serve():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            with conn:
                conn.settimeout(2)
                try:
                    if conn.recv(16) == b"show":
                        on_activate()
                except OSError:
                    pass

    threading.Thread(target=serve, daemon=True).start()
    return True


def _windows(title: str, probe_only: bool) -> bool:
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    name = f"Local\\{APP_KEY}"
    if probe_only:
        k32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        k32.OpenMutexW.restype = wintypes.HANDLE
        handle = k32.OpenMutexW(0x00100000, False, name)
        err = ctypes.get_last_error()
        if handle:
            k32.CloseHandle(handle)
        elif err != 5:
            return True
    else:
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        k32.CreateMutexW.restype = wintypes.HANDLE
        handle = k32.CreateMutexW(None, False, name)
        err = ctypes.get_last_error()
        if handle and err != 183:
            _keep.append(handle)
            return True
        if not handle and err != 5:
            return True
    user32 = ctypes.WinDLL("user32")
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    hwnd = user32.FindWindowW(None, title)
    if hwnd:
        user32.ShowWindow(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
    return False


def acquire(title: str, on_activate=None, probe_only: bool = False) -> bool:
    """True = diese Instanz darf starten. False = es läuft schon eine (wurde nach vorn geholt)."""
    try:
        if os.name == "nt":
            return _windows(title, probe_only)
        if sys.platform.startswith("linux"):
            return _linux(on_activate)
    except Exception:
        return True
    return True
