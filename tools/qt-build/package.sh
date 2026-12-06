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
find "$SO_ROOT" -type f \( -name '*.so*' -o -perm -u+x \) -exec sh -c 'file -b "$1" | grep -q "ELF" && '$STRIP' --strip-unneeded "$1" 2>/dev/null || true' _ {} \;
PYR=$(find /work/pyside/root -maxdepth 8 -type d -name site-packages | head -1)
mkdir -p "$WORK/py/$PREFIX/python"
cp -a "$PYR"/PySide6 "$PYR"/shiboken6 "$WORK/py/$PREFIX/python/"
find "$WORK/py" -type f -name '*.so*' -exec sh -c 'file -b "$1" | grep -q ELF && '$STRIP' --strip-unneeded "$1" 2>/dev/null || true' _ {} \;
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
mkdir -p "$WORK/qt6/usr/share/doc/unitotem-qt6"
printf 'Qt is available under the LGPL-3.0, GPL-2.0 and GPL-3.0 licences; QtWebEngine bundles Chromium (BSD-3-Clause and others).\nSources: https://download.qt.io/official_releases/qt/6.12/6.12.1/ and https://download.qt.io/official_releases/qtwebengine/6.140/6.140.0/\n' > "$WORK/qt6/usr/share/doc/unitotem-qt6/copyright"
dpkg-deb --root-owner-group -Zxz -z6 --build "$WORK/qt6" "$OUT/unitotem-qt6_${VER}_${ARCH}.deb"
dpkg-deb --root-owner-group -Zxz -z6 --build "$WORK/py" "$OUT/python3-unitotem-pyside6_${VER}_${ARCH}.deb"
ls -l "$OUT"/*.deb
