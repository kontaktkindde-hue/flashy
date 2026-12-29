#!/bin/sh
set -eu
umask 022
cd "$(dirname "$0")"
export DEBIAN_FRONTEND=noninteractive
deb=$(ls flashy_*_all.deb)
if command -v apt-get >/dev/null 2>&1 && command -v dpkg >/dev/null 2>&1; then
  if [ "${1:-}" = --uninstall ]; then exec apt-get remove -y flashy; fi
  tmp=$(mktemp -d /tmp/flashy-deb.XXXXXX)
  trap 'rm -rf "$tmp"' EXIT
  chmod 755 "$tmp"
  cp "$deb" "$tmp/"
  chmod 644 "$tmp/$deb"
  apt-get install -y --reinstall --allow-downgrades "$tmp/$deb" || { apt-get update && apt-get install -y --reinstall --allow-downgrades "$tmp/$deb"; }
else
  exec sh ./install.sh --yes "$@"
fi
