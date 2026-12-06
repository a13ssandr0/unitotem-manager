#!/bin/bash
# Downloads and verifies the Qt 6.12.1 module sources, QtWebEngine 6.140.0 and PySide6 6.12.1 (md5sums.txt of the same directory; PySide has none).
# usage: fetch-sources.sh DIR    (idempotent; keeps the tarballs, unpacks into DIR/<module>)
set -eu
D=${1:?usage: fetch-sources.sh DIR}
Q=https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules
mkdir -p "$D/tar"
get() { # url file
  [ -f "$D/tar/$2" ] || curl -fsSL -o "$D/tar/$2" "$1/$2"
}
check() { # url file
  sums=$(curl -fsSL "$1/md5sums.txt" | grep -F " $2" | head -1 | cut -d' ' -f1)
  [ -n "$sums" ] && [ "$(md5sum "$D/tar/$2" | cut -d' ' -f1)" = "$sums" ] || { echo "md5 mismatch or missing sum: $2" >&2; exit 1; }
}
for m in qtbase qtshadertools qtdeclarative qtsvg qtwayland qtmultimedia qtwebchannel qtpositioning qtimageformats; do
  f=$m-everywhere-src-6.12.1.tar.xz; get $Q $f; check $Q $f
  [ -d "$D/$m" ] || { mkdir -p "$D/$m"; tar -xJf "$D/tar/$f" -C "$D/$m" --strip-components=1; }
done
W=https://download.qt.io/official_releases/qtwebengine/6.140/6.140.0/src
f=qtwebengine-everywhere-src-6.140.0.tar.xz; get $W $f; check $W $f
[ -d "$D/qtwebengine" ] || { mkdir -p "$D/qtwebengine"; tar -xJf "$D/tar/$f" -C "$D/qtwebengine" --strip-components=1; }
P=https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src
f=pyside-setup-everywhere-src-6.12.1.tar.xz; get $P $f
# the PySide directory publishes no checksum file: the transfer is HTTPS; the hash is recorded for the logs
echo "sha256 $f $(sha256sum "$D/tar/$f" | cut -d' ' -f1)"
[ -d "$D/pyside" ] || { mkdir -p "$D/pyside"; tar -xJf "$D/tar/$f" -C "$D/pyside" --strip-components=1; }
echo "sources ready in $D"
