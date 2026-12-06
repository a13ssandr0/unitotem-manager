#!/bin/bash
# Copies the Qt packages made by run-package.sh from the build host into build/extra-debs/ARCH/ of the image build (the same
# directory as python3-cefpython3: stage 1 installs every .deb there, the package lock then records the exact versions).
# The packages are not committed: build/ is git-ignored. Commit unitotem/locks/*.lock after the image build that renews them.
# usage: publish-debs.sh VERSION [ARCH...]      e.g. publish-debs.sh 6.12.1-1~unitotem2 amd64 arm64
# env:   QT_BUILD_HOST (required, user@host of the build host), QT_OUT (default /nas/qt-build/out), EXTRA_DEBS (default <repo>/build/extra-debs)
set -eu
VER=${1:?version}; shift || true
ARCHS=${*:-amd64 arm64}
HOST=${QT_BUILD_HOST:?QT_BUILD_HOST (user@host) is not set}
OUT=${QT_OUT:-/nas/qt-build/out}
HERE=$(cd "$(dirname "$0")" && pwd)
DEST=${EXTRA_DEBS:-$(cd "$HERE/../../.." && pwd)/build/extra-debs}
[[ $VER =~ ^[0-9]+\.[0-9]+\.[0-9]+-[0-9]+~[a-z]+[0-9]+$ ]] || { echo "version '$VER' is not N.N.N-R~tagN" >&2; exit 2; }
export SSH_ASKPASS_REQUIRE=never; unset DISPLAY SSH_ASKPASS
SSH=(ssh -o BatchMode=yes -o ConnectTimeout=15)
for ARCH in $ARCHS; do
  case $ARCH in amd64|arm64) ;; *) echo "unknown architecture '$ARCH'" >&2; exit 2 ;; esac
  mkdir -p "$DEST/$ARCH"
  for PKG in unitotem-qt6 python3-unitotem-pyside6; do
    F=${PKG}_${VER}_${ARCH}.deb
    "${SSH[@]}" "$HOST" "test -s '$OUT/$F'" || { echo "$OUT/$F is missing on the build host (run-package.sh $ARCH $VER)" >&2; exit 1; }
    TMP=$DEST/$ARCH/.$F.part
    rsync -e "ssh -o BatchMode=yes" --no-g --no-o --no-p -- "$HOST:$OUT/$F" "$TMP"
    remote=$("${SSH[@]}" "$HOST" "sha256sum -- '$OUT/$F'" | cut -d' ' -f1)
    local_=$(sha256sum -- "$TMP" | cut -d' ' -f1)
    [ "$remote" = "$local_" ] || { rm -f -- "$TMP"; echo "$F: checksum differs after the copy" >&2; exit 1; }
    [ "$(dpkg-deb -f "$TMP" Package)" = "$PKG" ] && [ "$(dpkg-deb -f "$TMP" Version)" = "$VER" ] && [ "$(dpkg-deb -f "$TMP" Architecture)" = "$ARCH" ] \
      || { rm -f -- "$TMP"; echo "$F: control data does not match its name" >&2; exit 1; }
    mv -f -- "$TMP" "$DEST/$ARCH/$F"
    # older builds of the same package leave the directory (two versions would both be installed by stage 1)
    find "$DEST/$ARCH" -maxdepth 1 -name "${PKG}_*_${ARCH}.deb" ! -name "$F" -delete
    echo "$DEST/$ARCH/$F  sha256 $local_"
  done
done
echo "Next: image build (stage 1 re-reads build/extra-debs); the package lock is renewed by the build, commit unitotem/locks/*.lock afterwards. Nothing to git-add here."
