#!/bin/sh
set -eu
PREFIX=${PREFIX:-/usr/local}
DESTDIR=${DESTDIR:-}
SRC=$(cd "$(dirname "$0")" && pwd)
POLICY=$DESTDIR/usr/share/polkit-1/actions/de.kindde.flashy.policy
deps=1; remove=0; yes=0
for a in "$@"; do
  case $a in
    --no-deps) deps=0 ;;
    --uninstall) remove=1 ;;
    --yes) yes=1 ;;
    *) echo "sudo ./install.sh [--yes] [--no-deps] [--uninstall]"; exit 1 ;;
  esac
done
if [ -z "$DESTDIR" ] && [ "$(id -u)" != 0 ]; then
  echo "Bitte mit Root-Rechten starten / please run as root: sudo ./install.sh" >&2; exit 1
fi

clean() {
  rm -rf "$DESTDIR$PREFIX/lib/flashy"
  rm -f "$DESTDIR$PREFIX/bin/flashy" "$DESTDIR$PREFIX/share/applications/de.kindde.flashy.desktop" \
        "$DESTDIR$PREFIX/share/metainfo/de.kindde.flashy.metainfo.xml"
  rm -f "$DESTDIR$PREFIX"/share/icons/hicolor/*/apps/flashy.*
}
if [ $remove = 1 ]; then
  clean; rm -f "$POLICY"
  echo "Flashy wurde entfernt / Flashy has been removed."; exit 0
fi

have() { command -v "$1" >/dev/null 2>&1; }
if [ $deps = 1 ]; then
  if have apt-get; then set -- apt-get install python3-gi python3-bottle gir1.2-gtk-3.0 gir1.2-webkit2-4.1 pkexec fdisk dosfstools ntfs-3g exfatprogs wimtools zstd
  elif have dnf; then set -- dnf install python3-gobject python3-bottle gtk3 webkit2gtk4.1 polkit util-linux dosfstools ntfsprogs exfatprogs wimlib-utils zstd
  elif have pacman; then set -- pacman -S --needed python-gobject python-bottle gtk3 webkit2gtk-4.1 polkit util-linux dosfstools ntfs-3g exfatprogs wimlib zstd
  elif have zypper; then set -- zypper install python3-gobject python3-bottle typelib-1_0-Gtk-3_0 typelib-1_0-WebKit2-4_1 polkit util-linux dosfstools ntfsprogs exfatprogs wimtools zstd
  elif have apk; then set -- apk add python3 py3-gobject3 py3-bottle gtk+3.0 webkit2gtk-4.1 polkit util-linux sfdisk dosfstools ntfs-3g-progs exfatprogs wimlib zstd
  elif have xbps-install; then set -- xbps-install python3-gobject python3-bottle gtk+3 libwebkit2gtk41 polkit util-linux dosfstools ntfs-3g exfatprogs wimlib zstd
  else set --; echo "Unbekannte Paketverwaltung. Benötigt: Python 3.8+, PyGObject, bottle, WebKit2GTK, polkit, sfdisk, dosfstools" >&2; fi
  if [ $yes = 1 ] && [ $# -gt 0 ]; then
    tool=$1; verb=$2; shift 2
    case $tool in
      apt-get|dnf|xbps-install) set -- "$tool" "$verb" -y "$@" ;;
      pacman) set -- "$tool" "$verb" --noconfirm "$@" ;;
      zypper) set -- "$tool" --non-interactive "$verb" "$@" ;;
      *) set -- "$tool" "$verb" "$@" ;;
    esac
  fi
  if [ $# -gt 0 ]; then
    echo "+ $*"
    if ! "$@"; then
      cmd=; pkgs=
      for w in "$@"; do
        case $w in apt-get|dnf|pacman|zypper|apk|xbps-install|install|add|-S|-y|--needed|--noconfirm|--non-interactive) cmd="$cmd $w" ;; *) pkgs="$pkgs $w" ;; esac
      done
      for p in $pkgs; do $cmd "$p" || echo "Nicht installiert: $p" >&2; done
    fi
  fi
fi

clean
( cd "$SRC/usr" && find bin lib share/applications share/icons share/metainfo -type f ! -name '*.pyc' ) | while read -r f; do
  mode=644; case $f in bin/flashy|lib/flashy/flashy-worker) mode=755 ;; esac
  mkdir -p "$DESTDIR$PREFIX/$(dirname "$f")"
  install -m $mode "$SRC/usr/$f" "$DESTDIR$PREFIX/$f"
done
sed -i "s#^Exec=.*#Exec=$PREFIX/bin/flashy#" "$DESTDIR$PREFIX/share/applications/de.kindde.flashy.desktop"
if mkdir -p "$(dirname "$POLICY")" 2>/dev/null && [ -w "$(dirname "$POLICY")" ]; then
  sed "s#/usr/lib/flashy/#$PREFIX/lib/flashy/#" "$SRC/usr/share/polkit-1/actions/de.kindde.flashy.policy" > "$POLICY"
  chmod 644 "$POLICY"
fi
if [ -z "$DESTDIR" ]; then
  have gtk-update-icon-cache && gtk-update-icon-cache -q "$PREFIX/share/icons/hicolor" 2>/dev/null || true
  have update-desktop-database && update-desktop-database -q "$PREFIX/share/applications" 2>/dev/null || true
  echo "Fertig. Flashy steht im Startmenü, im Terminal: flashy --help"
fi
