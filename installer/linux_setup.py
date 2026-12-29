"""Flashy-Setup für Linux: Nutzungsbedingungen, dann Installation über die Paketverwaltung."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "usr", "lib", "flashy"))
sys.dont_write_bytecode = True

from flashy import AUTHOR, DEVELOPER, DONATE_URL, __version__, terms
from flashy.i18n import T, get_lang, set_lang

INCOMPLETE = 10
ROOT_SCRIPT = """set -eu
umask 022
dir=$(mktemp -d /tmp/flashy-root.XXXXXX)
trap 'rm -rf "$dir"' EXIT
cp -- "$1" "$dir/data"
if [ "$(sha256sum < "$dir/data" | cut -d' ' -f1)" != "$2" ]; then
  echo "Die Setup-Dateien wurden verändert / The setup files were modified." >&2
  exit 1
fi
shift 2
mkdir "$dir/flashy"
tar -xzf "$dir/data" -C "$dir/flashy"
sh "$dir/flashy/root-step.sh" "$@"
"""

CSS = b"""
window { background: #1b1d1f; color: #ececec; }
.head { background: #ffd60a; padding: 14px 18px; }
.head.ok { background: #4cc97f; }
.head label { color: #17191b; }
.name { font-size: 19px; font-weight: 700; }
.title { font-size: 15px; font-weight: 700; color: #ececec; }
.sub { color: #a7abae; }
.err { color: #f0605c; }
label, checkbutton { color: #ececec; }
scrolledwindow { border: 1px solid #3a3f43; }
textview, textview text { background: #141617; color: #a7abae; }
button { background: #303437; color: #ececec; border: 1px solid #4a5055; border-radius: 4px; padding: 5px 16px; box-shadow: none; text-shadow: none; }
button:hover { background: #3b4044; }
button.main { background: #ffd60a; color: #17191b; border-color: #ffd60a; font-weight: 700; }
button.main:disabled { background: #303437; color: #70767a; border-color: #3a3f43; }
button label { color: #ececec; }
button.main label { color: #17191b; }
button.main:disabled label { color: #70767a; }
progressbar trough { background: #303437; border: 0; min-height: 8px; border-radius: 4px; }
progressbar progress { background: #ffd60a; border: 0; min-height: 8px; border-radius: 4px; }
"""


def remember_terms():
    from flashy import api
    api._save_settings({**api._load_settings(), "terms": terms.VERSION})


def option(name: str) -> str:
    args = sys.argv[1:]
    return args[args.index(name) + 1] if name in args[:-1] else ""


def root_command(prefer_sudo: bool = False) -> list[str]:
    """Root prüft und entpackt das Archiv selbst, in einen Ordner, den nur Root beschreiben kann."""
    step = ["/bin/sh", "-c", ROOT_SCRIPT, "flashy-setup", option("--data"), option("--sum")]
    if os.geteuid() == 0:
        return step
    if shutil.which("pkexec") and not (prefer_sudo and shutil.which("sudo")):
        return ["pkexec", *step]
    return ["sudo", *step]


def explain(code: int, output: list[str]) -> str:
    if code in (126, 127):
        return T("Ohne die Passwortabfrage kann Flashy nicht installiert werden.", "Flashy cannot be installed without the password prompt.")
    last = "\n".join(line for line in output if line.strip())[-600:]
    return T("Die Installation hat nicht geklappt:\n{o}", "The installation did not work:\n{o}", o=last)


def missing_packages(output: list[str]) -> str:
    found = [line.rsplit(":", 1)[1].strip() for line in output if line.startswith("Flashy ist installiert, aber") and ":" in line]
    return found[-1] if found else "?"


def launch():
    exe = next((p for p in ("/usr/bin/flashy", "/usr/local/bin/flashy") if os.path.exists(p)), None)
    if exe:
        subprocess.Popen([exe], cwd="/", start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)


def terminal() -> int:
    print(f"\nFlashy {__version__}  –  {AUTHOR}, {DEVELOPER}\n\n{terms.text(get_lang())}")
    try:
        answer = input(T("Einverstanden und installieren? [j/N] ", "Agree and install? [y/N] ")).strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer not in ("j", "ja", "y", "yes"):
        print(T("Abgebrochen, es wurde nichts installiert.", "Cancelled, nothing was installed."))
        return 1
    code = subprocess.run(root_command(prefer_sudo=True)).returncode
    if code == INCOMPLETE:
        remember_terms()
    if code == 0:
        remember_terms()
        print(T("\nFertig. Flashy steht im Startmenü.", "\nDone. Flashy is in your application menu."))
    return code


def window():
    import gi
    gi.require_version("Gdk", "3.0")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gdk, GLib, Gtk

    class Setup(Gtk.Window):
        def __init__(self):
            super().__init__(title=f"Flashy {__version__} Setup")
            self.set_default_size(520, 480)
            self.set_resizable(False)
            self.set_position(Gtk.WindowPosition.CENTER)
            self.busy = False
            self.agreed = False
            self.connect("delete-event", lambda *a: self.busy or Gtk.main_quit())
            try:
                self.set_icon_from_file(os.path.join(HERE, "usr/lib/flashy/flashy/res/flashy.png"))
            except GLib.Error:
                pass
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            self.add(box)
            self.head = Gtk.Box(spacing=12)
            self.head.get_style_context().add_class("head")
            icon = Gtk.Image.new_from_file(os.path.join(HERE, "usr/share/icons/hicolor/48x48/apps/flashy.png"))
            self.head.pack_start(icon, False, False, 0)
            names = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
            names.pack_start(self.text(f"Flashy {__version__}", "name"), False, False, 0)
            names.pack_start(self.text(f"{AUTHOR} · {DEVELOPER}"), False, False, 0)
            self.head.pack_start(names, False, False, 0)
            box.pack_start(self.head, False, False, 0)
            self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=18)
            box.pack_start(self.body, True, True, 0)
            self.foot = Gtk.Box(spacing=8, margin=18, margin_top=0)
            box.pack_start(self.foot, False, False, 0)
            self.page_terms()

        def text(self, value, style=None):
            w = Gtk.Label(label=value, xalign=0, wrap=True, max_width_chars=60, selectable=style == "err")
            if style:
                w.get_style_context().add_class(style)
            return w

        def clear(self):
            for part in (self.body, self.foot):
                for w in part.get_children():
                    w.destroy()

        def button(self, value, action, main=False, end=True):
            b = Gtk.Button(label=value)
            b.connect("clicked", lambda *_: action())
            if main:
                b.get_style_context().add_class("main")
            (self.foot.pack_end if end else self.foot.pack_start)(b, False, False, 0)
            return b

        def page_terms(self, error=""):
            self.clear()
            self.body.pack_start(self.text(T("Nutzungsbedingungen", "Terms of use"), "title"), False, False, 0)
            self.body.pack_start(self.text(T("Fehlende Programme kommen aus den Paketquellen deiner Distribution.",
                                             "Missing programs come from the package sources of your distribution."), "sub"), False, False, 0)
            view = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD, left_margin=10,
                                right_margin=10, top_margin=8, bottom_margin=8)
            view.get_buffer().set_text(terms.text(get_lang()))
            scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, overlay_scrolling=False)
            scroll.add(view)
            self.body.pack_start(scroll, True, True, 4)
            check = Gtk.CheckButton(label=T("Ich habe die Nutzungsbedingungen gelesen und bin einverstanden.",
                                            "I have read the terms of use and agree."), active=self.agreed)
            self.body.pack_start(check, False, False, 0)
            if error:
                self.body.pack_start(self.text(error, "err"), False, False, 0)
            go = self.button(T("Installieren", "Install"), self.run, True)
            go.set_sensitive(self.agreed)
            self.button(T("Abbrechen", "Cancel"), Gtk.main_quit)

            def toggled(c):
                self.agreed = c.get_active()
                go.set_sensitive(self.agreed)
            check.connect("toggled", toggled)
            self.show_all()

        def run(self):
            self.clear()
            self.busy = True
            self.body.pack_start(self.text(T("Flashy wird installiert", "Installing Flashy"), "title"), False, False, 0)
            self.info = self.text(T("Bitte das Passwort bestätigen.", "Please confirm the password."), "sub")
            self.body.pack_start(self.info, False, False, 0)
            self.bar = Gtk.ProgressBar()
            self.body.pack_start(self.bar, False, False, 8)
            self.show_all()
            GLib.timeout_add(90, self.pulse)

            def work():
                lines = []
                try:
                    p = subprocess.Popen(root_command(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT, text=True, errors="replace")
                    for line in p.stdout:
                        lines.append(line.rstrip())
                        if line.strip():
                            GLib.idle_add(self.info.set_text, line.strip()[:70])
                    code = p.wait()
                except OSError as e:
                    code, lines = 1, [str(e)]
                GLib.idle_add(self.finished, code, lines)
            threading.Thread(target=work, daemon=True).start()

        def pulse(self):
            if self.busy:
                self.bar.pulse()
            return self.busy

        def finished(self, code, lines):
            self.busy = False
            if code not in (0, INCOMPLETE):
                return self.page_terms(explain(code, lines))
            remember_terms()
            self.clear()
            self.head.get_style_context().add_class("ok")
            self.body.pack_start(self.text(T("Flashy ist installiert", "Flashy is installed"), "title"), False, False, 0)
            self.body.pack_start(self.text(T("Du findest es im Startmenü.", "You can find it in your application menu."), "sub"),
                                 False, False, 0)
            if code == INCOMPLETE:
                self.body.pack_start(self.text(T("Einige Pakete fehlen, deshalb gehen vielleicht nicht alle Funktionen:\n{o}",
                                                 "Some packages are missing, so some features may not work:\n{o}",
                                                 o=missing_packages(lines)), "err"), False, False, 0)
            start = Gtk.CheckButton(label=T("Flashy jetzt starten", "Start Flashy now"), active=True)
            self.body.pack_start(start, False, False, 8)

            def done():
                if start.get_active():
                    launch()
                Gtk.main_quit()
            self.button(T("Fertig", "Finish"), done, True)
            self.button(T("Kaffee spendieren", "Buy me a coffee"), lambda: webbrowser.open(DONATE_URL), end=False)
            self.show_all()

    ok = Gtk.init_check([])
    if not (ok[0] if isinstance(ok, tuple) else ok):
        raise RuntimeError("no display")
    css = Gtk.CssProvider()
    css.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, 800)
    setup = Setup()
    setup.set_keep_above(True)
    setup.present()
    GLib.timeout_add(1500, lambda: setup.set_keep_above(False))
    Gtk.main()


def main() -> int:
    set_lang(None)
    if "--uninstall" in sys.argv[1:]:
        return subprocess.run([*root_command(), "--uninstall"]).returncode
    if "--text" not in sys.argv[1:]:
        try:
            window()
            return 0
        except (ImportError, ValueError, RuntimeError):
            pass
    if not sys.stdin.isatty():
        return 3
    return terminal()


if __name__ == "__main__":
    sys.exit(main())
