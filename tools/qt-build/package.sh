#!/bin/bash
# Runs in the build container after the Qt and PySide stages. Makes two Debian packages from /usr/lib/unitotem-qt (and the PySide6 install root):
#   unitotem-qt6            runtime of Qt 6.12.1 and QtWebEngine 6.140 under /usr/lib/unitotem-qt (no headers, no tools)
#   python3-unitotem-pyside6  PySide6 and shiboken6 under /usr/lib/unitotem-qt/python (PYTHONPATH of the viewer)
# usage: package.sh ARCH VERSION OUTDIR   (VERSION e.g. 6.12.1-1~unitotem1)
set -eu
ARCH=${1:?arch}; VER=${2:?version}; OUT=${3:?outdir}
PREFIX=/usr/lib/unitotem-qt
WORK=${WORK:-/work}/pkg; rm -rf "$WORK"; mkdir -p "$WORK" "$OUT"
STRIP=strip; [ "$ARCH" = arm64 ] && STRIP=aarch64-linux-gnu-strip
SO_ROOT=$WORK/qt6/$PREFIX
mkdir -p "$SO_ROOT"
# runtime only: libraries, plugins, QML modules, WebEngine process and resources
for d in lib plugins qml libexec resources translations metatypes; do [ -d "$PREFIX/$d" ] && cp -a "$PREFIX/$d" "$SO_ROOT/"; done
rm -rf "$SO_ROOT"/lib/cmake "$SO_ROOT"/lib/pkgconfig "$SO_ROOT"/lib/metatypes "$SO_ROOT"/metatypes "$SO_ROOT"/lib/objects-* 2>/dev/null || true
find "$SO_ROOT" \( -name '*.a' -o -name '*.prl' -o -name '*.debug' \) -delete
# Trim what the kiosk viewer never loads: build and design tools, unused Quick Controls styles, the Wayland compositor API (the compositor is
# labwc), the GTK3, tslib and linuxfb plugins (same look and same dependencies on both architectures), the QML debugger and linter plugins, the
# WebEngine devtools frontend and every WebEngine locale but en-US (Chromium falls back to it)
T=$SO_ROOT
[ -d "$T/libexec" ] && find "$T/libexec" -mindepth 1 -maxdepth 1 ! -name QtWebEngineProcess -exec rm -rf -- {} +
for s in Material Universal FluentWinUI3 Imagine; do
  rm -rf -- "$T/qml/QtQuick/Controls/$s" "$T/qml/QtQuick/Controls/designer"
  rm -f -- "$T"/lib/libQt6QuickControls2${s}.so* "$T"/lib/libQt6QuickControls2${s}StyleImpl.so*
done
rm -rf -- "$T/qml/Qt/labs/StyleKit"; rm -f -- "$T"/lib/libQt6LabsStyleKit*.so*
rm -rf -- "$T/qml/QtWayland/Compositor" "$T/plugins/wayland-graphics-integration-server" "$T/plugins/qmltooling" "$T/plugins/qmllint"
rm -f -- "$T"/lib/libQt6WaylandCompositor*.so* "$T"/lib/libQt6WaylandEglCompositorHwIntegration.so*
rm -f -- "$T/plugins/platformthemes/libqgtk3.so" "$T/plugins/generic/libqtslibplugin.so" "$T/plugins/platforms/libqlinuxfb.so"
rm -f -- "$T/resources/qtwebengine_devtools_resources.pak"
[ -d "$T/translations/qtwebengine_locales" ] && find "$T/translations/qtwebengine_locales" -type f ! -name en-US.pak -delete
# every remaining QML module must find the QML modules and Qt libraries it names (a trim must not leave a dangling import)
( cd "$T/qml" && find . -name qmldir | while read -r q; do
    d=$(dirname "$q")
    sed -n 's/^\(import\|depends\) \([A-Za-z0-9_.]*\).*/\2/p' "$q" | while read -r m; do
      [ "$m" = QtQuickControls2 ] || [ -d "$m" ] || [ -d "$(echo "$m" | tr . /)" ] || echo "dangling import $m in $q"
    done
  done ) | sort -u > "$WORK/qml-check.txt"
[ ! -s "$WORK/qml-check.txt" ] || { cat "$WORK/qml-check.txt" >&2; echo "package.sh: a trimmed QML module is still imported" >&2; exit 1; }
ELFNEED=$(for f in $(find "$T" -type f -name '*.so*'); do file -b "$f" | grep -q ELF && readelf -d "$f" 2>/dev/null | sed -n 's/.*(NEEDED).*\[\(libQt6[^]]*\)\].*/\1/p'; done | sort -u)
for n in $ELFNEED; do [ -e "$T/lib/$n" ] || { echo "package.sh: $n is needed but was trimmed" >&2; exit 1; }; done
find "$SO_ROOT" -type f \( -name '*.so*' -o -perm -u+x \) -exec sh -c 'file -b "$1" | grep -q "ELF" && '$STRIP' --strip-unneeded "$1" 2>/dev/null || true' _ {} \;
PYR=$(find /work/pyside/root -maxdepth 8 -type d -name site-packages | head -1)
mkdir -p "$WORK/py/$PREFIX/python"
cp -a "$PYR"/PySide6 "$PYR"/shiboken6 "$WORK/py/$PREFIX/python/"
# generator inputs, headers, stubs, deployment scripts and metatypes are build-time only
for x in include typesystems glue scripts Qt/metatypes lib/cmake; do rm -rf -- "$WORK/py/$PREFIX/python/PySide6/$x"; done
rm -rf -- "$WORK/py/$PREFIX/python/shiboken6/include" "$WORK/py/$PREFIX/python/shiboken6_generator"
find "$WORK/py/$PREFIX/python" -name '*.pyi' -delete
find "$WORK/py" -type f -name '*.so*' -exec sh -c 'file -b "$1" | grep -q ELF && '$STRIP' --strip-unneeded "$1" 2>/dev/null || true' _ {} \;
# documentation: DEP-5 copyright, Chromium third-party notices, SPDX SBOM of every Qt module, the licence texts that Debian does not ship
HERE=$(cd "$(dirname "$0")" && pwd)
DOC=$WORK/qt6/usr/share/doc/unitotem-qt6; mkdir -p "$DOC/sbom" "$WORK/py/usr/share/doc/python3-unitotem-pyside6"
cp "$HERE/copyright.unitotem-qt6" "$DOC/copyright"
cp "$HERE/copyright.python3-unitotem-pyside6" "$WORK/py/usr/share/doc/python3-unitotem-pyside6/copyright"
python3 -I "$HERE/chromium-credits.py" /src/qtwebengine/src/3rdparty/chromium "$DOC/chromium-third-party.txt"
gzip -9n "$DOC/chromium-third-party.txt"
cp /src/qtwebengine/LICENSE.Chromium "$DOC/LICENSE.Chromium"
cp /src/qtwebengine/LICENSES/Qt-GPL-exception-1.0.txt "$DOC/Qt-GPL-exception-1.0"
for f in "$PREFIX"/sbom/*.spdx; do gzip -9n < "$f" > "$DOC/sbom/$(basename "$f").gz"; done
# Depends from the DT_NEEDED entries of every ELF file: each soname that is not inside the Qt tree is looked up in the multiarch library
# directories of the build container and mapped to the Debian package that owns it (works for the cross architecture too)
TRIPLET=x86_64-linux-gnu; READELF=readelf; [ "$ARCH" = arm64 ] && TRIPLET=aarch64-linux-gnu && READELF=aarch64-linux-gnu-readelf
mk_deps() { # tree...
  local tmp; tmp=$(mktemp -d)
  for t in "$@"; do find "$t" -type f \( -name '*.so*' -o -path '*/libexec/*' -o -path '*/bin/*' \) ; done | while read -r f; do
    file -b "$f" | grep -q ELF && $READELF -d "$f" 2>/dev/null | sed -n 's/.*(NEEDED).*\[\(.*\)\]/\1/p'
  done | sort -u > "$tmp/needed"
  for t in "$@"; do find "$t" -type f -name '*.so*' -printf '%f\n'; done | sort -u > "$tmp/own"
  comm -23 "$tmp/needed" "$tmp/own" | while read -r so; do
    for d in /usr/lib/$TRIPLET /lib/$TRIPLET; do
      if [ -e "$d/$so" ]; then
        real=$(readlink -f "$d/$so"); dpkg-query -S "$d/$so" 2>/dev/null | head -1 | cut -d: -f1 || true
        break
      fi
    done
  done | sort -u | grep -vE '^(libc6|libgcc-s1|libstdc\+\+6|libc6-dev)$' | sed 's/:arm64$//' | tr '\n' ',' | sed 's/,$//; s/,/, /g'
  echo " libc6, libgcc-s1, libstdc++6" | sed 's/^/, /' | tr -d '\n'
  rm -rf "$tmp"
}
QD=$(mk_deps "$WORK/qt6" | sed "s/^, //"); PD=$(mk_deps "$WORK/py" "$WORK/qt6" | sed "s/^, //")
mkctl() { # dir name desc depends
  mkdir -p "$1/DEBIAN"
  cat > "$1/DEBIAN/control" <<C
Package: $2
Version: $VER
Architecture: $ARCH
Maintainer: UniTotem <noreply@invalid>
Section: libs
Priority: optional
Installed-Size: $(du -sk "$1" | cut -f1)
Depends: $4
Description: $3
 Built from the Qt $VER sources for UniTotem; installed under $PREFIX so it lives next to the distribution Qt.
C
}
mkctl "$WORK/qt6" unitotem-qt6 "Qt 6.12 and QtWebEngine 6.140 runtime for the UniTotem viewer" "$QD"
mkctl "$WORK/py" python3-unitotem-pyside6 "PySide6 6.12 for the UniTotem viewer" "unitotem-qt6 (= $VER), python3 (>= 3.13)${PD:+, $PD}"
dpkg-deb --root-owner-group -Zxz -z6 --build "$WORK/qt6" "$OUT/unitotem-qt6_${VER}_${ARCH}.deb"
dpkg-deb --root-owner-group -Zxz -z6 --build "$WORK/py" "$OUT/python3-unitotem-pyside6_${VER}_${ARCH}.deb"
ls -l "$OUT"/*.deb
