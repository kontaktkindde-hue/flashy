"""Flashy-Setup für Windows: Nutzungsbedingungen, Ordner, Entpacken, Startmenü."""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import threading
import webbrowser

HERE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from flashy import AUTHOR, DEVELOPER, DONATE_URL, WEBSITE, __version__, terms, webview2
from flashy.i18n import T, set_lang, get_lang
from flashy.uninstall_windows import KEY
from flashy.util import ps_quote

PAYLOAD = os.path.join(HERE, "payload")
FILES = ("Flashy.exe", "LICENSE.txt")
CHUNK = 256 * 1024

BG, PANEL, LINE, TEXT, MUTED = "#1b1d1f", "#141617", "#3a3f43", "#ececec", "#a7abae"
VOLT, INK, OK, ERR, BTN = "#ffd60a", "#17191b", "#4cc97f", "#f0605c", "#303437"


class SetupError(Exception):
    pass


def default_folder() -> str:
    return os.path.join(os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles", r"C:\Program Files"), "Flashy")


def check_folder(folder: str) -> str:
    folder = os.path.normpath((folder or "").strip().strip('"'))
    drive, rest = os.path.splitdrive(folder)
    if not drive or not os.path.isabs(folder) or folder.startswith("\\\\") or any(c in rest for c in '"%<>|?*&^:'):
        raise SetupError(T("Bitte einen gültigen Ordner wählen.", "Please choose a valid folder."))
    if os.path.basename(folder).lower() != "flashy":
        folder = os.path.join(folder, "Flashy")
    return folder


def unpack(folder: str, progress) -> int:
    total = sum(os.path.getsize(os.path.join(PAYLOAD, n)) for n in FILES)
    try:
        os.makedirs(folder, exist_ok=True)
        if shutil.disk_usage(folder).free < total * 2:
            raise SetupError(T("Auf dem Laufwerk ist zu wenig Platz.", "There is not enough space on the drive."))
        done = 0
        for name in FILES:
            target = os.path.join(folder, name)
            with open(os.path.join(PAYLOAD, name), "rb") as src, open(target + ".new", "wb") as dst:
                while block := src.read(CHUNK):
                    dst.write(block)
                    done += len(block)
                    progress(name, done / total)
            os.replace(target + ".new", target)
        with open(os.path.join(folder, terms.MARKER), "w", encoding="utf-8") as f:
            f.write(f"{terms.VERSION}\n\n{terms.text(get_lang())}")
    except PermissionError:
        raise SetupError(T("Flashy ist noch geöffnet oder der Ordner ist gesperrt. Bitte Flashy schließen und es noch einmal versuchen.",
                           "Flashy is still open or the folder is locked. Please close Flashy and try again."))
    except OSError as e:
        raise SetupError(T("Entpacken nicht möglich: {e}", "Could not unpack: {e}", e=e.strerror or e))
    return total


def register(folder: str, size: int):
    import winreg
    exe = os.path.join(folder, "Flashy.exe")
    values = {"DisplayName": "Flashy", "DisplayVersion": __version__, "Publisher": AUTHOR, "DisplayIcon": exe,
              "InstallLocation": folder, "URLInfoAbout": WEBSITE, "UninstallString": f'"{exe}" --uninstall',
              "QuietUninstallString": f'"{exe}" --uninstall --quiet'}
    with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, KEY, 0, winreg.KEY_WRITE | winreg.KEY_WOW64_64KEY) as k:
        for name, value in values.items():
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
        for name, value in (("EstimatedSize", size // 1024), ("NoModify", 1), ("NoRepair", 1)):
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, value)


def shortcuts(folder: str, desktop: bool):
    exe = ps_quote(os.path.join(folder, "Flashy.exe"))
    places = ["CommonPrograms"] + (["CommonDesktopDirectory"] if desktop else [])
    script = "$ErrorActionPreference='Stop';$s=New-Object -ComObject WScript.Shell;" + "".join(
        f"$l=$s.CreateShortcut((Join-Path ([Environment]::GetFolderPath('{p}')) 'Flashy.lnk'));"
        f"$l.TargetPath={exe};$l.WorkingDirectory=(Split-Path {exe});$l.Description='Flashy';$l.Save();" for p in places)
    shell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), r"System32\WindowsPowerShell\v1.0\powershell.exe")
    r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
                       capture_output=True, creationflags=0x08000000, stdin=subprocess.DEVNULL)
    if r.returncode:
        raise SetupError(T("Der Eintrag im Startmenü konnte nicht angelegt werden.", "Could not create the Start menu entry."))


def install(folder: str, desktop: bool, progress) -> str:
    folder = check_folder(folder)
    size = unpack(folder, progress)
    register(folder, size)
    shortcuts(folder, desktop)
    return folder


def launch(folder: str):
    exe = os.path.join(folder, "Flashy.exe")
    subprocess.Popen([exe], cwd=folder, env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}, close_fds=True)


class Setup:
    COLS, ROWS = 48, 5

    def __init__(self):
        import tkinter as tk
        self.tk = tk
        self.root = r = tk.Tk()
        self.s = r.winfo_fpixels("1i") / 96
        r.title(f"Flashy {__version__} Setup")
        r.configure(bg=BG)
        r.resizable(False, False)
        w, h = self.px(520), self.px(470)
        r.geometry(f"{w}x{h}+{(r.winfo_screenwidth() - w) // 2}+{max(0, (r.winfo_screenheight() - h) // 2 - self.px(20))}")
        try:
            r.iconbitmap(os.path.join(HERE, "flashy", "res", "flashy.ico"))
        except tk.TclError:
            pass
        r.protocol("WM_DELETE_WINDOW", self.quit)
        self.busy = False
        self.agree = tk.BooleanVar(r, False)
        self.desktop = tk.BooleanVar(r, True)
        self.start = tk.BooleanVar(r, True)
        self.folder = tk.StringVar(r, default_folder())
        self.head()
        self.body = tk.Frame(r, bg=BG)
        self.body.pack(fill="both", expand=True, padx=self.px(18), pady=(self.px(14), 0))
        self.foot = tk.Frame(r, bg=BG)
        self.foot.pack(fill="x", padx=self.px(18), pady=self.px(14))
        self.page_terms()

    def px(self, n):
        return round(n * self.s)

    def font(self, size=9, bold=False):
        return ("Segoe UI", size, "bold" if bold else "normal")

    def head(self):
        tk = self.tk
        bar = self.bar = tk.Frame(self.root, bg=VOLT, height=self.px(74))
        bar.pack(fill="x")
        bar.pack_propagate(False)
        self.logo = tk.PhotoImage(file=os.path.join(HERE, "flashy", "res", "flashy.png"))
        factor = max(1, round(self.logo.width() / self.px(44)))
        self.logo = self.logo.subsample(factor)
        tk.Label(bar, image=self.logo, bg=VOLT).pack(side="left", padx=(self.px(18), self.px(12)))
        box = tk.Frame(bar, bg=VOLT)
        box.pack(side="left")
        tk.Label(box, text=f"Flashy {__version__}", bg=VOLT, fg=INK, font=self.font(14, True)).pack(anchor="w")
        tk.Label(box, text=f"{AUTHOR} · {DEVELOPER}", bg=VOLT, fg=INK, font=self.font(9)).pack(anchor="w")

    def clear(self):
        for box in (self.body, self.foot):
            for w in box.winfo_children():
                w.destroy()

    def label(self, text, size=9, bold=False, color=TEXT, **pack):
        w = self.tk.Label(self.body, text=text, bg=BG, fg=color, font=self.font(size, bold), justify="left",
                          wraplength=self.px(480), anchor="w")
        w.pack(**{"anchor": "w", **pack})
        return w

    def button(self, text, command, primary=False, enabled=True, parent=None):
        bg, fg = (VOLT, INK) if primary else (BTN, TEXT)
        b = self.tk.Button(parent or self.foot, text=text, command=command, bg=bg, fg=fg, relief="flat", bd=0,
                           activebackground="#ffe14d" if primary else LINE, activeforeground=fg,
                           disabledforeground="#70767a", font=self.font(9, primary), padx=self.px(16), pady=self.px(5),
                           cursor="hand2")
        self.enable(b, enabled, bg)
        b.bind("<Return>", lambda e: b.invoke())
        return b

    def enable(self, b, on, bg=VOLT):
        b.configure(state="normal" if on else "disabled", bg=bg if on else BTN)

    def check(self, text, var, command=None, **pack):
        c = self.tk.Checkbutton(self.body, text=text, variable=var, command=command, bg=BG, fg=TEXT, selectcolor=PANEL,
                                activebackground=BG, activeforeground=TEXT, font=self.font(9), bd=0,
                                highlightthickness=0, cursor="hand2")
        c.pack(**{"anchor": "w", **pack})
        return c

    def page_terms(self):
        tk = self.tk
        self.clear()
        self.label(T("Nutzungsbedingungen", "Terms of use"), 11, True)
        self.label(T("Bitte lies sie, bevor Flashy entpackt wird.", "Please read them before Flashy is unpacked."), color=MUTED,
                   pady=(0, self.px(8)))
        frame = tk.Frame(self.body, bg=LINE, padx=1, pady=1)
        frame.pack(fill="both", expand=True)
        bar = tk.Scrollbar(frame)
        bar.pack(side="right", fill="y")
        text = tk.Text(frame, bg=PANEL, fg=MUTED, font=self.font(9), wrap="word", bd=0, height=8, padx=self.px(10),
                       pady=self.px(8), highlightthickness=0, yscrollcommand=bar.set)
        text.insert("1.0", terms.text(get_lang()))
        text.configure(state="disabled")
        text.pack(side="left", fill="both", expand=True)
        bar.configure(command=text.yview)
        self.check(T("Ich habe die Nutzungsbedingungen gelesen und bin einverstanden.", "I have read the terms of use and agree."),
                   self.agree, lambda: self.enable(self.next, self.agree.get()), pady=(self.px(10), 0))
        self.next = self.button(T("Weiter", "Next"), self.page_folder, True, self.agree.get())
        self.next.pack(side="right")
        self.button(T("Abbrechen", "Cancel"), self.quit).pack(side="right", padx=self.px(8))

    def page_folder(self, error=""):
        tk = self.tk
        self.clear()
        self.label(T("Wohin soll Flashy?", "Where should Flashy go?"), 11, True)
        self.label(T("Der vorgeschlagene Ordner passt für fast alle.", "The suggested folder is right for almost everyone."),
                   color=MUTED, pady=(0, self.px(8)))
        row = tk.Frame(self.body, bg=BG)
        row.pack(fill="x")
        tk.Entry(row, textvariable=self.folder, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat", font=self.font(10),
                 highlightthickness=1, highlightbackground=LINE, highlightcolor=VOLT).pack(side="left", fill="x", expand=True,
                                                                                           ipady=self.px(4))
        self.button(T("Ändern", "Change"), self.pick, parent=row).pack(side="left", padx=(self.px(8), 0))
        self.check(T("Symbol auf dem Desktop anlegen", "Create a desktop icon"), self.desktop, pady=(self.px(14), 0))
        if error:
            self.label(error, color=ERR, pady=(self.px(12), 0))
        self.button(T("Installieren", "Install"), self.run, True).pack(side="right")
        self.button(T("Zurück", "Back"), self.page_terms).pack(side="right", padx=self.px(8))

    def pick(self):
        from tkinter import filedialog
        chosen = filedialog.askdirectory(parent=self.root, initialdir=os.path.dirname(self.folder.get()))
        if chosen:
            try:
                self.folder.set(check_folder(chosen))
            except SetupError as e:
                self.page_folder(str(e))

    def run(self):
        try:
            folder = check_folder(self.folder.get())
        except SetupError as e:
            return self.page_folder(str(e))
        self.folder.set(folder)
        self.clear()
        self.busy = True
        self.state = ["", 0.0, None]
        self.label(T("Flashy wird entpackt", "Unpacking Flashy"), 11, True)
        self.info = self.label("", color=MUTED, pady=(0, self.px(10)))
        w = self.px(480)
        self.cell = w / self.COLS
        self.cells = self.tk.Canvas(self.body, width=w, height=round(self.cell * self.ROWS), bg=BG, highlightthickness=0)
        self.cells.pack(anchor="w")
        gap = max(1, self.px(2))
        self.boxes = [self.cells.create_rectangle(c * self.cell, r * self.cell, (c + 1) * self.cell - gap,
                                                  (r + 1) * self.cell - gap, fill=BTN, width=0)
                      for c in range(self.COLS) for r in range(self.ROWS)]
        self.shown = 0
        desktop = self.desktop.get()

        def progress(name, part):
            self.state[:2] = [name, part]

        def work():
            try:
                self.state[2] = ("ok", install(folder, desktop, progress))
            except SetupError as e:
                self.state[2] = ("error", str(e))
            except Exception as e:
                self.state[2] = ("error", f"{type(e).__name__}: {e}")
        threading.Thread(target=work, daemon=True).start()
        self.tick()

    def tick(self):
        name, part, result = self.state
        goal = round(part * len(self.boxes))
        step = min(goal, self.shown + 8)
        for i in range(self.shown, step):
            self.cells.itemconfigure(self.boxes[i], fill=VOLT)
        self.shown = step
        self.info.configure(text=f"{name}  {round(100 * step / len(self.boxes))} %")
        if result and (result[0] == "error" or step == len(self.boxes)):
            self.busy = False
            return self.page_folder(result[1]) if result[0] == "error" else self.after_unpack()
        self.root.after(25, self.tick)

    def after_unpack(self):
        self.page_done() if webview2.installed() else self.page_webview()

    def page_webview(self, error=""):
        self.clear()
        self.label(T("Ein Baustein von Microsoft fehlt noch", "One component from Microsoft is missing"), 11, True)
        self.label(T("Für das Fenster von Flashy braucht Windows die kostenlose „WebView2 Runtime“. Das Setup lädt sie direkt von Microsoft und prüft die Signatur. Dafür ist eine Internetverbindung nötig.",
                     "Flashy's window needs the free “WebView2 Runtime”. The setup downloads it directly from Microsoft and checks its signature. This needs an internet connection."),
                   color=MUTED, pady=(0, self.px(12)))
        if error:
            self.label(T("Das hat nicht geklappt ({e}). Prüfe die Internetverbindung und versuche es noch einmal.",
                         "That did not work ({e}). Check your internet connection and try again.", e=error), color=ERR)
        self.button(T("Laden und installieren", "Download and install"), self.get_webview, True).pack(side="right")
        self.button(T("Später", "Later"), self.page_done).pack(side="right", padx=self.px(8))

    def get_webview(self):
        self.clear()
        self.busy = True
        self.label(T("WebView2 wird installiert", "Installing WebView2"), 11, True)
        self.info = self.label("", color=MUTED)
        result = []
        threading.Thread(target=lambda: result.append(self.safe_webview()), daemon=True).start()

        def wait(n=0):
            if not result:
                self.info.configure(text=T("Das kann ein paar Minuten dauern", "This can take a few minutes") + " ." * (n % 4))
                return self.root.after(400, wait, n + 1)
            self.busy = False
            self.page_webview(result[0]) if result[0] else self.page_done()
        wait()

    @staticmethod
    def safe_webview():
        try:
            return webview2.install()
        except Exception as e:
            return type(e).__name__

    def page_done(self):
        self.clear()
        self.bar.configure(bg=OK)
        for w in [*self.bar.winfo_children(), *self.bar.winfo_children()[1].winfo_children()]:
            w.configure(bg=OK)
        self.label(T("Flashy ist installiert", "Flashy is installed"), 11, True)
        self.label(T("Du findest es im Startmenü. Entfernen kannst du es in den Windows-Einstellungen unter „Apps“.",
                     "You can find it in the Start menu. To remove it, open “Apps” in the Windows settings."), color=MUTED,
                   pady=(0, self.px(12)))
        self.check(T("Flashy jetzt starten", "Start Flashy now"), self.start)
        self.button(T("Fertig", "Finish"), self.finish, True).pack(side="right")
        self.button(T("Kaffee spendieren", "Buy me a coffee"), lambda: webbrowser.open(DONATE_URL)).pack(side="left")

    def finish(self):
        self.root.destroy()
        if self.start.get():
            launch(self.folder.get())

    def quit(self):
        if not self.busy:
            self.root.destroy()


def main() -> int:
    set_lang(None)
    if "/S" in sys.argv[1:]:
        try:
            install(default_folder(), False, lambda *a: None)
            return 0
        except (SetupError, OSError):
            return 1
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    Setup().root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
