#!/bin/bash
# Host side (build server). Builds the container image and runs build-qt.sh detached under systemd.
# usage: run.sh ARCH STAGE...      env: QT_ROOT (default /nas/qt-build), QT_TAG (suffix of the unit and container names, for a second tree)
# Layout: $QT_ROOT/{src,work-ARCH,prefix-ARCH,logs,tools}; log $QT_ROOT/logs/ARCH-run.log; sentinel $QT_ROOT/logs/ARCH-run.done|failed
set -eu
ROOT=${QT_ROOT:-/nas/qt-build}; ARCH=${1:?arch}; shift; TAG=${QT_TAG:-}
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$ROOT"/{src,work-$ARCH,prefix-$ARCH,logs}
rm -f "$ROOT/logs/$ARCH-run.done" "$ROOT/logs/$ARCH-run.failed"
cat > "$ROOT/logs/$ARCH-inner.sh" <<INNER
#!/bin/bash
set -u
cd $HERE
DF=Dockerfile; [ "$ARCH" = arm64 ] && DF=Dockerfile.arm64
docker build -q -t unitotem-qt-build-$ARCH -f $HERE/\$DF $HERE > $ROOT/logs/docker-build-$ARCH.log 2>&1 || { touch $ROOT/logs/$ARCH-run.failed; exit 1; }
EXTRA=""
[ "$ARCH" = arm64 ] && EXTRA="-v $ROOT/prefix-amd64:/qt-host:ro -v $HERE/toolchain-arm64.cmake:/toolchain-arm64.cmake:ro"
docker run --rm --name unitotem-qt-$ARCH$TAG -v $HERE/patches:/patches:ro -v $ROOT/src:/src -v $ROOT/work-$ARCH:/work -v $ROOT/prefix-$ARCH:/usr/lib/unitotem-qt \
  -v $HERE/build-qt.sh:/build-qt.sh:ro \$EXTRA unitotem-qt-build-$ARCH /build-qt.sh $ARCH $* >> $ROOT/logs/$ARCH-run.log 2>&1 \
  && touch $ROOT/logs/$ARCH-run.done || touch $ROOT/logs/$ARCH-run.failed
INNER
chmod +x "$ROOT/logs/$ARCH-inner.sh"
sudo -n systemd-run --unit=qt-build-$ARCH$TAG --collect -p Nice=-5 "$ROOT/logs/$ARCH-inner.sh"
echo "started qt-build-$ARCH$TAG: log $ROOT/logs/$ARCH-run.log"
