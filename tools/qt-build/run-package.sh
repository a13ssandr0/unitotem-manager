#!/bin/bash
# Host side: makes the Debian packages of one architecture (package.sh) into $QT_ROOT/out.
# usage: run-package.sh ARCH VERSION     e.g. run-package.sh amd64 6.12.1-1~unitotem1
set -eu
ROOT=${QT_ROOT:-/nas/qt-build}; ARCH=${1:?arch}; VER=${2:?version}; HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$ROOT/out"; docker rm -f unitotem-pkg-$ARCH >/dev/null 2>&1 || true
docker run --rm --name unitotem-pkg-$ARCH -v $ROOT/work-$ARCH:/work -v $ROOT/prefix-$ARCH:/usr/lib/unitotem-qt -v $ROOT/out:/out \
  -v $ROOT/src/qtwebengine:/src/qtwebengine:ro -v $HERE:/qt-build-tools:ro unitotem-qt-build-$ARCH /qt-build-tools/package.sh "$ARCH" "$VER" /out
