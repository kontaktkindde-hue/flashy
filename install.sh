#!/bin/sh
set -eu
umask 022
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
case $PREFIX in
  /*) ;;
  *) echo "PREFIX muss mit / beginnen / PREFIX must start with /" >&2; exit 1 ;;
esac
case $PREFIX in
  *[!A-Za-z0-9._/+-]*) echo "PREFIX enthält nicht erlaubte Zeichen / PREFIX contains unsupported characters: $PREFIX" >&2; exit 1 ;;
esac
if [ -z "$DESTDIR" ] && [ "$(id -u)" != 0 ]; then
  echo "Bitte mit Root-Rechten starten / please run as root: sudo ./install.sh" >&2; exit 1
fi

LIB=$DESTDIR$PREFIX/lib/flashy

have() { command -v "$1" >/dev/null 2>&1; }
packaged() {
  for p in "$POLICY" "$LIB/flashy-worker"; do
    [ -e "$p" ] || continue
    if have dpkg-query && dpkg-query -S "$p" >/dev/null 2>&1; then return 0; fi
    if have rpm && rpm -qf "$p" >/dev/null 2>&1; then return 0; fi
    if have pacman && pacman -Qqo "$p" >/dev/null 2>&1; then return 0; fi
  done
  return 1
}
if [ -z "$DESTDIR" ] && packaged; then
  echo "Flashy ist schon als Paket installiert. Bitte zuerst über die Paketverwaltung entfernen." >&2
  echo "Flashy is already installed as a package. Please remove it with your package manager first." >&2
  exit 1
fi

clean() {
  rm -rf "$LIB" "$LIB.new" "$LIB.old"
  rm -f "$DESTDIR$PREFIX/bin/flashy" "$DESTDIR$PREFIX/share/applications/de.kindde.flashy.desktop" \
        "$DESTDIR$PREFIX/share/metainfo/de.kindde.flashy.metainfo.xml"
  rm -f "$DESTDIR$PREFIX"/share/icons/hicolor/*/apps/flashy.*
}
if [ $remove = 1 ]; then
  clean; rm -f "$POLICY"
  echo "Flashy wurde entfernt / Flashy has been removed."; exit 0
fi

readable() {
  d=$1
  while [ -z "$DESTDIR" ] && [ "$d" != "$PREFIX" ] && [ "$d" != / ]; do
    [ "$(stat -c %u:%a "$d")" != 0:700 ] || chmod 755 "$d"
    d=$(dirname "$d")
  done
}
missing=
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
      for p in $pkgs; do $cmd "$p" || missing="$missing $p"; done
    fi
  fi
fi

rm -rf "$LIB.new" "$LIB.old"
LIST=$(mktemp)
( cd "$SRC/usr" && find bin lib share/applications share/icons share/metainfo -type f ! -name '*.pyc' ) > "$LIST"
trap 'rm -f "$LIST"; rm -rf "$LIB.new"' EXIT
for part in lib rest; do
  while read -r f; do
    case $f in lib/flashy/*) kind=lib; to=$LIB.new/${f#lib/flashy/} ;; *) kind=rest; to=$DESTDIR$PREFIX/$f ;; esac
    [ $kind = $part ] || continue
    mode=644; case $f in bin/flashy|lib/flashy/flashy-worker) mode=755 ;; esac
    mkdir -p "$(dirname "$to")"
    [ $kind = lib ] || readable "$(dirname "$to")"
    install -m $mode "$SRC/usr/$f" "$to"
  done < "$LIST"
  if [ $part = lib ]; then
    [ -x "$LIB.new/flashy-worker" ]
    [ ! -e "$LIB" ] || mv "$LIB" "$LIB.old"
    mv "$LIB.new" "$LIB"
    rm -rf "$LIB.old"
    readable "$(dirname "$LIB")"
  fi
done
sed -i "s#^Exec=.*#Exec=$PREFIX/bin/flashy#" "$DESTDIR$PREFIX/share/applications/de.kindde.flashy.desktop"
if mkdir -p "$(dirname "$POLICY")" 2>/dev/null && [ -w "$(dirname "$POLICY")" ]; then
  sed "s#/usr/lib/flashy/#$PREFIX/lib/flashy/#" "$SRC/usr/share/polkit-1/actions/de.kindde.flashy.policy" > "$POLICY"
  chmod 644 "$POLICY"
fi
if [ -z "$DESTDIR" ]; then
  have gtk-update-icon-cache && gtk-update-icon-cache -q "$PREFIX/share/icons/hicolor" 2>/dev/null || true
  have update-desktop-database && update-desktop-database -q "$PREFIX/share/applications" 2>/dev/null || true
  if [ -n "$missing" ]; then
    echo "Flashy ist installiert, aber diese Pakete fehlen / Flashy is installed, but these packages are missing:$missing" >&2
    exit 10
  fi
  echo "Fertig. Flashy steht im Startmenü, im Terminal: flashy --help"
fi
