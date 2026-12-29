#!/bin/sh
set -eu
umask 077
tmp=$(mktemp -d "${TMPDIR:-/tmp}/flashy-setup.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
trap 'exit 130' INT TERM HUP
tail -n +@LINES@ "$0" > "$tmp/data"
sum=$(sha256sum "$tmp/data" | cut -d' ' -f1)
if [ "$sum" != "@SUM@" ]; then
  echo "Die Datei ist beschädigt, bitte neu laden / The file is damaged, please download it again." >&2
  exit 1
fi
mkdir "$tmp/flashy"
tar -xzf "$tmp/data" -C "$tmp/flashy"
if ! command -v python3 >/dev/null 2>&1; then
  echo "Flashy braucht Python 3 / Flashy needs Python 3." >&2
  exit 1
fi
rc=0
python3 "$tmp/flashy/linux_setup.py" --data "$tmp/data" --sum "$sum" "$@" || rc=$?
if [ "$rc" = 3 ]; then
  for t in x-terminal-emulator konsole gnome-terminal kgx xfce4-terminal xterm; do
    if command -v "$t" >/dev/null 2>&1; then
      case $t in
        gnome-terminal) set -- --wait -- ;;
        kgx) set -- -- ;;
        *) set -- -e ;;
      esac
      rc=0
      "$t" "$@" python3 "$tmp/flashy/linux_setup.py" --data "$tmp/data" --sum "$sum" --text || rc=$?
      break
    fi
  done
fi
exit "$rc"
