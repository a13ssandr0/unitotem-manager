#!/bin/bash
# Host side: builds PySide6 (build-pyside.sh) for amd64 in the build container, detached, after the Qt stages.
# usage: run-pyside.sh ARCH [MODULES]       log $QT_ROOT/logs/pyside-amd64.log (ends with "EXIT n")
set -eu
ROOT=${QT_ROOT:-/nas/qt-build}; ARCH=${1:?arch}; HERE=$(cd "$(dirname "$0")" && pwd)
EXTRA=""
[ "$ARCH" = arm64 ] && EXTRA="-v $ROOT/prefix-amd64:/qt-host:ro -v $HERE/toolchain-arm64.cmake:/toolchain-arm64.cmake:ro"
MODS=${2:-}
cat > "$ROOT/logs/pyside-$ARCH-inner.sh" <<INNER
#!/bin/bash
docker rm -f unitotem-pyside-$ARCH >/dev/null 2>&1
docker run --rm --name unitotem-pyside-$ARCH -v $ROOT/src:/src -v $ROOT/work-$ARCH:/work -v $ROOT/prefix-$ARCH:/usr/lib/unitotem-qt \
  -v $HERE/build-pyside.sh:/build-pyside.sh:ro $EXTRA unitotem-qt-build-$ARCH /build-pyside.sh $ARCH $MODS > $ROOT/logs/pyside-$ARCH.log 2>&1
echo EXIT \$? >> $ROOT/logs/pyside-$ARCH.log
INNER
chmod +x "$ROOT/logs/pyside-$ARCH-inner.sh"
sudo -n systemd-run --unit=qt-pyside-$ARCH --collect "$ROOT/logs/pyside-$ARCH-inner.sh"
