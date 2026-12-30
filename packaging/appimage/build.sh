#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
root=$PWD
runtime=${1:?Aufruf: packaging/appimage/build.sh RUNTIME-DATEI}
sum=617aa77314d57c8b8e4fae9c3f0b35af7b30d5529cb69e98f64f92510ed98a46
[ "$(sha256sum < "$runtime" | cut -d' ' -f1)" = "$sum" ] || { echo "Die Runtime-Datei passt nicht." >&2; exit 1; }
V=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' usr/lib/flashy/flashy/__init__.py)
sys=/usr/lib/x86_64-linux-gnu
pix=${PIXBUF_FROM:-$(flatpak info --show-location org.freedesktop.Platform//25.08)/files}/lib/x86_64-linux-gnu
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
A=$T/Flashy.AppDir
umask 022
mkdir -p "$A/bin" "$A/lib/girepository-1.0" "$A/lib/gio" "$A/lib/pixbuf" "$A/lib/webkit2gtk-4.1" \
  "$A/glibc" "$A/shared" "$A/share/glib-2.0/schemas" "$A/share/licenses"

cp packaging/appimage/AppRun packaging/appimage/entry.py "$A/"
cp -r usr/lib/flashy "$A/flashy"
rm -f "$A/flashy/flashy-worker"
find "$A" -name __pycache__ -prune -exec rm -rf {} +
tar -C "$A" --owner=0 --group=0 --sort=name --mtime=@0 -cf - flashy | gzip -n9 > "$A/worker.tar.gz"
sed "s|^Exec=/usr/bin/|Exec=|" usr/share/applications/de.kindde.flashy.desktop > "$A/de.kindde.flashy.desktop"
cp usr/share/icons/hicolor/256x256/apps/flashy.png "$A/flashy.png"
ln -s flashy.png "$A/.DirIcon"
mkdir -p "$A/usr/share"
cp -r usr/share/metainfo "$A/usr/share/"

py=$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')
cp -L "/usr/bin/python$py" "$A/bin/python3"
cp -rL "/usr/lib/python$py" "$A/lib/python$py"
( cd "$A/lib/python$py" && rm -rf test idlelib tkinter turtledemo ensurepip config-* EXTERNALLY-MANAGED sitecustomize.py dist-packages lib2to3 pydoc_data
  rm -f lib-dynload/_tkinter* lib-dynload/_test* lib-dynload/_dbm* lib-dynload/_gdbm* lib-dynload/readline* )
mkdir -p "$A/flashy/vendor"
cp /usr/lib/python3/dist-packages/bottle.py "$A/flashy/vendor/"
cp -rL /usr/lib/python3/dist-packages/gi "$A/flashy/vendor/gi"
rm -f "$A/flashy/vendor/gi/"_gi_cairo*
find "$A/lib/python$py" "$A/flashy" -name __pycache__ -prune -exec rm -rf {} +

for t in Atk-1.0 GLib-2.0 GObject-2.0 GModule-2.0 Gio-2.0 GLibUnix-2.0 GioUnix-2.0 Gdk-3.0 GdkX11-3.0 GdkPixbuf-2.0 Gtk-3.0 \
  HarfBuzz-0.0 JavaScriptCore-4.1 Pango-1.0 Soup-3.0 WebKit2-4.1 cairo-1.0 freetype2-2.0 xlib-2.0; do
  f=$sys/girepository-1.0/$t.typelib
  [ -f "$f" ] || f=/usr/lib/girepository-1.0/$t.typelib
  [ ! -f "$f" ] || cp -L "$f" "$A/lib/girepository-1.0/"
done
cp -L "$sys/gio/modules/libdconfsettings.so" "$A/lib/gio/"
for p in WebKitWebProcess WebKitNetworkProcess WebKitGPUProcess; do
  cp packaging/appimage/webkit-process "$A/lib/webkit2gtk-4.1/$p"
  cp "$sys/webkit2gtk-4.1/$p" "$A/lib/webkit2gtk-4.1/$p.bin"
  chmod 755 "$A/lib/webkit2gtk-4.1/$p"
done
cp -r "$sys/webkit2gtk-4.1/injected-bundle" "$A/lib/webkit2gtk-4.1/"

cp -L "$pix/gdk-pixbuf-2.0/2.10.0/loaders/libpixbufloader_svg.so" "$A/lib/pixbuf/"
cat > "$A/lib/pixbuf/loaders.cache" <<'C'
"./lib/pixbuf/libpixbufloader_svg.so"
"svg" 6 "gdk-pixbuf" "Scalable Vector Graphics" "LGPL"
"image/svg+xml" "image/svg" "image/svg-xml" "image/vnd.adobe.svg+xml" "text/xml-svg" "image/svg+xml-compressed" ""
"svg" "svgz" "svg.gz" ""
" <svg" "*    " 100
" <!DOCTYPE svg" "*             " 100

C

{
  ldd "$A/bin/python3" "$A/lib/python$py/lib-dynload/"*.so "$A/flashy/vendor/gi/"*.so "$A/lib/gio/"*.so "$A/lib/webkit2gtk-4.1/"*.bin
  for l in libwebkit2gtk-4.1.so.0 libjavascriptcoregtk-4.1.so.0 libgtk-3.so.0 libsoup-3.0.so.0 libgirepository-2.0.so.0 libnss_files.so.2 libnss_dns.so.2; do
    [ ! -e "$sys/$l" ] || { echo "$l => $sys/$l (0)"; ldd "$sys/$l"; }
  done
} | awk '$2 == "=>" && $3 ~ /^\// {print $1, $3}' | sort -u > "$T/libs"
while read -r name path; do
  case $name in
    libglycin-*|libgdk_pixbuf-*) continue ;;
    libc.so.6|libm.so.6|libdl.so.2|libpthread.so.0|librt.so.1|libresolv.so.2|libutil.so.1|libanl.so.1|libnss_*|libmvec.so.1|ld-linux*) to=$A/glibc ;;
    libstdc++.so.6|libwayland-client.so.0|libwayland-server.so.0|libwayland-egl.so.1|libwayland-cursor.so.0|libxcb*|libX11*|libexpat.so.1|libz.so.1|libzstd.so.1|libdrm.so.2|libgbm.so.1|libffi.so.8|libudev.so.1|libEGL.so.1|libGL.so.1|libGLX.so.0|libGLESv2.so.2|libGLdispatch.so.0|libOpenGL.so.0)
      to=$A/shared/$name; mkdir -p "$to"; basename "$(readlink -f "$path")" > "$to/version" ;;
    libgcc_s.so.1) to=$A/shared/libstdc++.so.6; mkdir -p "$to" ;;
    libgallium*|libLLVM*) continue ;;
    *) to=$A/lib ;;
  esac
  cp -L "$path" "$to/$name"
done < "$T/libs"
cp -L "$sys/ld-linux-x86-64.so.2" "$A/glibc/"
ldd --version | sed -n '1s/.* //p' > "$A/glibc/version"
for l in libgdk_pixbuf-2.0.so.0 librsvg-2.so.2 libjpeg.so.62; do
  cp -L "$pix/$l" "$A/lib/"
done

python3 - "$A/lib/libwebkit2gtk-4.1.so.0" <<'P'
import sys
old = b"/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1"
new = b"lib/webkit2gtk-4.1"
new = b"./" * ((len(old) - len(new)) // 2) + new
assert len(new) == len(old)
data = open(sys.argv[1], "rb").read()
assert data.count(old) >= 2
open(sys.argv[1], "wb").write(data.replace(old, new))
P

for s in org.gtk.Settings.FileChooser org.gtk.Settings.ColorChooser org.gtk.Settings.EmojiChooser org.gtk.Settings.Debug \
  org.gnome.desktop.enums org.gnome.desktop.interface org.gnome.desktop.a11y org.gnome.desktop.a11y.interface org.gnome.desktop.wm.preferences \
  org.gnome.desktop.input-sources org.gnome.desktop.privacy org.gnome.desktop.sound; do
  for f in "/usr/share/glib-2.0/schemas/$s".*xml; do
    [ ! -f "$f" ] || cp "$f" "$A/share/glib-2.0/schemas/"
  done
done
glib-compile-schemas --strict "$A/share/glib-2.0/schemas"
rm -f "$A/share/glib-2.0/schemas/"*.xml

{ cut -d' ' -f2 "$T/libs"; echo "$sys/libwebkit2gtk-4.1.so.0"; echo "/usr/bin/python$py"; echo /usr/lib/python3/dist-packages/bottle.py; echo /usr/lib/python3/dist-packages/gi/__init__.py; } \
  | while read -r f; do dpkg -S "$(readlink -f "$f")" 2>/dev/null || true; done | cut -d: -f1 | sort -u | while read -r p; do
  [ ! -f "/usr/share/doc/$p/copyright" ] || cp -L "/usr/share/doc/$p/copyright" "$A/share/licenses/$p.txt"
done
mkdir "$A/share/mime"
cp /usr/share/mime/mime.cache "$A/share/mime/"
cp LICENSE "$A/share/licenses/Flashy.txt"
find "$A" -name '*.so*' -type f -exec chmod 644 {} +
chmod 755 "$A/AppRun" "$A/bin/python3" "$A/glibc/ld-linux-x86-64.so.2" "$A/lib/webkit2gtk-4.1/"*Process*
find "$A/lib" "$A/glibc" "$A/shared" "$A/bin" -type f \( -name '*.so*' -o -name '*.bin' -o -name python3 \) -exec strip --strip-unneeded {} + 2>/dev/null || true

mkdir -p "$root/dist"
out=$root/dist/Flashy-$V-x86_64.AppImage
mksquashfs "$A" "$T/fs" -root-owned -noappend -comp zstd -Xcompression-level 19 -b 1M -quiet -no-progress
cat "$runtime" "$T/fs" > "$out"
chmod 755 "$out"
[ -z "${KEEP:-}" ] || { rm -rf "$KEEP"; cp -a "$A" "$KEEP"; }
ls -l "$out"
