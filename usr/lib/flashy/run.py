#!/usr/bin/env python3
"""Flashy – bootfähige USB-Laufwerke erstellen. Von KindDE.de.

  python run.py                 Oberfläche starten
  python run.py list|info|write Bedienung im Terminal (Linux)
  python run.py --worker JOB    (intern) Schreibauftrag mit Root-Rechten ausführen
"""
import os
import sys
import threading

_ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _ROOT)
_VENDOR = os.path.join(_ROOT, "vendor")
if os.path.isdir(_VENDOR):
    sys.path[:0] = [_VENDOR, os.path.join(_VENDOR, "py38" if sys.version_info < (3, 9) else "py39")]

DOTNET_URL = "https://support.microsoft.com/help/4503548"


def _ui_dir():
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "flashy", "ui")


def _msgbox(text, title="Flashy", yes_no=False):
    """Einfaches Windows-Meldungsfenster (funktioniert ohne Oberfläche). Gibt True bei 'Ja' zurück."""
    import ctypes
    flags = 0x10 | (0x4 if yes_no else 0x0)
    return ctypes.windll.user32.MessageBoxW(None, text, title, flags) == 6


def _elevate_windows():
    """Startet sich unter Windows mit Administratorrechten neu (UAC). Gibt True zurück, wenn neu gestartet."""
    import ctypes
    if ctypes.windll.shell32.IsUserAnAdmin():
        return False
    script = [] if getattr(sys, "frozen", False) else [os.path.abspath(__file__)]
    params = " ".join(f'"{a}"' for a in [*script, *sys.argv[1:]])
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1)
    if rc > 32:
        return True
    from flashy.i18n import T, set_lang
    set_lang(None)
    _msgbox(T("Flashy braucht Administratorrechte, um USB-Sticks zu beschreiben. Bitte Flashy erneut starten "
              "und die Abfrage mit „Ja“ bestätigen.",
              "Flashy needs administrator rights to write USB drives. Please start Flashy again and confirm the prompt."))
    sys.exit(1)


def _check_windows_runtime():
    """Prüft WebView2 und .NET Framework (nötig ab Windows 7) und hilft beim Nachinstallieren."""
    import webbrowser
    import winreg
    from flashy import webview2
    from flashy.i18n import T, set_lang
    set_lang(None)
    if not webview2.installed():
        if not _msgbox(T("Für das Fenster von Flashy fehlt die „WebView2 Runtime“ von Microsoft (kostenlos).\n\n"
                         "Jetzt von Microsoft laden und installieren? Das kann ein paar Minuten dauern, dann startet Flashy.",
                         "Flashy's window needs the “WebView2 Runtime” from Microsoft (free).\n\n"
                         "Download and install it from Microsoft now? It can take a few minutes, then Flashy starts."), yes_no=True):
            sys.exit(1)
        problem = webview2.install()
        if problem:
            if _msgbox(T("Das hat nicht geklappt ({p}). Download-Seite von Microsoft öffnen?",
                         "That did not work ({p}). Open Microsoft's download page?", p=problem), yes_no=True):
                webbrowser.open(webview2.PAGE)
            sys.exit(1)
    release = webview2.reg_value(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full", "Release")
    if not isinstance(release, int) or release < 461808:
        if _msgbox(T("Flashy braucht das „.NET Framework 4.7.2“ oder neuer (kostenlos von Microsoft, ab Windows 7 SP1).\n\n"
                     "Download-Seite jetzt öffnen?",
                     "Flashy needs “.NET Framework 4.7.2” or newer (free from Microsoft, Windows 7 SP1 and later).\n\n"
                     "Open the download page now?"), yes_no=True):
            webbrowser.open(DOTNET_URL)
        sys.exit(1)


def _set_linux_app_id():
    """Damit das Fenster zum Startmenü-Eintrag gehört (eigenes Icon, kein zweites Symbol im Dock)."""
    if not sys.platform.startswith("linux"):
        return
    app_id = os.environ.get("FLATPAK_ID") or "de.kindde.flashy"
    try:
        import gi
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, GLib
        GLib.set_prgname(app_id)
        GLib.set_application_name("Flashy")
        Gdk.set_program_class(app_id)
    except (ImportError, ValueError, AttributeError):
        pass


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "--worker":
        from flashy.api import worker_main
        sys.exit(worker_main(sys.argv[2]))

    if os.name == "nt" and "--uninstall" in sys.argv[1:]:
        if _elevate_windows():
            return
        from flashy import uninstall_windows
        sys.exit(uninstall_windows.main("--quiet" in sys.argv))

    if len(sys.argv) > 1 and os.name != "nt":
        from flashy import cli
        sys.exit(cli.main(sys.argv[1:]))

    from flashy import __version__, single
    title = f"Flashy {__version__}"
    if os.name == "nt":
        if not single.acquire(title, probe_only=True):
            return
        if _elevate_windows():
            return
        _check_windows_runtime()
    _set_linux_app_id()

    try:
        import webview
    except ImportError as e:
        from flashy.util import install_hint
        hint = install_hint("gui") if os.path.isdir(_VENDOR) else "pip install pywebview==5.4"
        msg = f"Flashy kann nicht starten / cannot start: {e}\n  {hint}"
        print(msg, file=sys.stderr)
        if sys.platform.startswith("linux") and not sys.stderr.isatty():
            import shutil
            import subprocess
            for cmd in (["zenity", "--error", "--title=Flashy", f"--text={msg}"],
                        ["kdialog", "--title", "Flashy", "--error", msg],
                        ["notify-send", "Flashy", msg]):
                if shutil.which(cmd[0]):
                    subprocess.run(cmd, check=False)
                    break
        sys.exit(1)

    from flashy.api import Api
    holder = {}

    def bring_to_front():
        w = holder.get("window")
        if w is None:
            return
        try:
            w.restore()
            w.show()
            w.on_top = True
            w.on_top = False
        except Exception:
            pass

    if not single.acquire(title, bring_to_front):
        return
    api = Api()
    window = webview.create_window(
        title,
        url=os.path.join(_ui_dir(), "index.html"),
        js_api=api,
        width=440,
        height=480,
        min_size=(400, 390),
        resizable=True,
        background_color="#1b1d1f",
    )
    api._window = window
    holder["window"] = window

    def closing():
        if not api._running:
            return True
        threading.Thread(target=window.evaluate_js, args=("closeBlocked()",), daemon=True).start()
        return False
    window.events.closing += closing
    icon = os.path.join(os.path.dirname(_ui_dir()), "res", "flashy.png")
    kwargs = {"gui": "edgechromium"} if os.name == "nt" else {}
    try:
        webview.start(icon=icon, **kwargs)
    except TypeError:
        webview.start(**kwargs)


if __name__ == "__main__":
    main()
