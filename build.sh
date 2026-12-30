#!/bin/sh
set -eu
cd "$(dirname "$0")"
V=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' usr/lib/flashy/flashy/__init__.py)
for f in DEBIAN/control packaging/flashy.spec packaging/PKGBUILD usr/share/metainfo/de.kindde.flashy.metainfo.xml CHANGELOG.md; do
  grep -q "$V" "$f" || { echo "Version $V fehlt in $f" >&2; exit 1; }
done
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
rm -rf dist; mkdir dist

mkdir "$T/deb"
cp -r DEBIAN usr "$T/deb/"
find "$T/deb" -name __pycache__ -prune -exec rm -rf {} +
cp CHANGELOG.md "$T/deb/usr/share/doc/flashy/"
find "$T/deb" -type d -exec chmod 755 {} +
find "$T/deb" -type f -exec chmod 644 {} +
chmod 755 "$T/deb/DEBIAN/postinst" "$T/deb/DEBIAN/prerm" "$T/deb/usr/bin/flashy" "$T/deb/usr/lib/flashy/flashy-worker"
sed -i "s/^Installed-Size:.*/Installed-Size: $(du -sk "$T/deb/usr" | cut -f1)/" "$T/deb/DEBIAN/control"
dpkg-deb --root-owner-group -Zxz -b "$T/deb" "dist/flashy_${V}_all.deb" >/dev/null

mkdir "$T/zip"
cp "dist/flashy_${V}_all.deb" LICENSE "$T/zip/"
sed "s/@V@/$V/g" packaging/LIESMICH.txt > "$T/zip/LIESMICH-README.txt"
( cd "$T/zip" && python3 -m zipfile -c "$OLDPWD/dist/flashy-$V-linux.zip" "flashy_${V}_all.deb" LIESMICH-README.txt LICENSE )

mkdir "$T/run"
cp -r usr install.sh LICENSE installer/linux_setup.py installer/root-step.sh "dist/flashy_${V}_all.deb" "$T/run/"
find "$T/run" -name __pycache__ -prune -exec rm -rf {} +
tar -C "$T/run" --owner=0 --group=0 --sort=name -czf "$T/data" .
sed "s/@LINES@/$(($(wc -l < installer/header.sh) + 1))/; s/@SUM@/$(sha256sum "$T/data" | cut -d' ' -f1)/" installer/header.sh > "dist/Flashy-Setup-$V.run"
cat "$T/data" >> "dist/Flashy-Setup-$V.run"
chmod 755 "dist/Flashy-Setup-$V.run"

mkdir "$T/flashy-$V"
cp -r usr DEBIAN packaging installer tests docs install.sh build.sh Build-Windows.ps1 README.md README.de.md CHANGELOG.md SECURITY.md LICENSE "$T/flashy-$V/"
find "$T/flashy-$V" -name __pycache__ -prune -exec rm -rf {} +
tar -C "$T" --owner=0 --group=0 --sort=name -czf "dist/flashy-$V.tar.gz" "flashy-$V"
[ ! -f build-windows/dist/Flashy.exe ] || cp build-windows/dist/Flashy.exe "dist/Flashy-$V-portable.exe"
[ ! -f build-windows/dist/Flashy-Setup.exe ] || cp build-windows/dist/Flashy-Setup.exe "dist/Flashy-Setup-$V.exe"
[ -z "${APPIMAGE_RUNTIME:-}" ] || sh packaging/appimage/build.sh "$APPIMAGE_RUNTIME"
( cd dist && sha256sum [Ff]lashy* > SHA256SUMS && ls -l )
