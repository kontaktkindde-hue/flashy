"""Startet Flashy aus dem AppImage.

Programme des Systems (lsblk, pkexec, Browser …) bekommen die ursprüngliche Umgebung,
nur das Fenster selbst nutzt die mitgelieferten Bibliotheken.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ORIGINAL = {k: v for k, v in os.environ.items()
            if k not in ("FLASHY_APPDIR", "FLASHY_LD", "FLASHY_LIBS")}


class HostPopen(subprocess.Popen):
    def __init__(self, *args, **kwargs):
        if len(args) < 11 and kwargs.get("env") is None:
            kwargs["env"] = ORIGINAL
        if len(args) < 10 and kwargs.get("cwd") is None:
            kwargs["cwd"] = "/"
        super().__init__(*args, **kwargs)


def prepare_window():
    share = os.path.join(HERE, "share")
    os.environ.update({
        "GI_TYPELIB_PATH": os.path.join(HERE, "lib", "girepository-1.0"),
        "GSETTINGS_SCHEMA_DIR": os.path.join(share, "glib-2.0", "schemas"),
        "GIO_MODULE_DIR": os.path.join(HERE, "lib", "gio"),
        "GTK_EXE_PREFIX": HERE,
        "GDK_PIXBUF_MODULE_FILE": os.path.join(HERE, "lib", "pixbuf", "loaders.cache"),
        "XDG_DATA_DIRS": (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share") + ":" + share,
    })
    for name in ("GTK_MODULES", "GTK_PATH", "GTK_IM_MODULE", "GTK_IM_MODULE_FILE", "GIO_EXTRA_MODULES", "LD_PRELOAD", "LD_LIBRARY_PATH"):
        os.environ.pop(name, None)
    os.chdir(HERE)


def main():
    app = os.path.join(HERE, "flashy")
    subprocess.Popen = HostPopen
    if len(sys.argv) == 1:
        prepare_window()
    sys.path.insert(0, app)
    sys.argv[0] = os.path.join(app, "run.py")
    import run
    run.main()


main()
