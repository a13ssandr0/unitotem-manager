#!/bin/bash
# Runs in the build container. Builds one stage of the UniTotem Qt 6.12 packages and installs it into /usr/lib/unitotem-qt
# (a volume, so later stages and the packaging see it). Idempotent: a finished stage leaves $WORK/.done-STAGE.
# usage: build-qt.sh ARCH STAGE...   ARCH = amd64 (native) | arm64 (cross, needs the amd64 prefix as QT_HOST_PATH)
# stages: base shadertools declarative svg imageformats wayland multimedia webchannel positioning webengine
# env: SRC (sources), WORK (build trees), JOBS, PATCHES (default /patches: patch series per module, see patch_module)
set -eu
ARCH=${1:?arch}; shift
SRC=${SRC:-/src}; WORK=${WORK:-/work}; JOBS=${JOBS:-$(nproc)}; PATCHES=${PATCHES:-/patches}
PREFIX=/usr/lib/unitotem-qt
mkdir -p "$WORK"
COMMON=(-G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=$PREFIX -DQT_BUILD_EXAMPLES=OFF -DQT_BUILD_TESTS=OFF -DBUILD_WITH_PCH=OFF)
CROSS=()
if [ "$ARCH" = arm64 ]; then
  # GN and the other build-time tools run outside CMake: they need the target .pc search path in the environment too
  export PKG_CONFIG_LIBDIR=/usr/lib/aarch64-linux-gnu/pkgconfig:/usr/lib/pkgconfig:/usr/share/pkgconfig PKG_CONFIG_PATH=
  CROSS=(-DCMAKE_TOOLCHAIN_FILE=/toolchain-arm64.cmake -DQT_HOST_PATH=${QT_HOST_PATH:-/qt-host} -DQT_FEATURE_cross_compile=ON -DPKG_CONFIG_EXECUTABLE=/usr/bin/pkg-config -DQT_BUILD_INTERNALS_SKIP_PKG_CONFIG_ADJUSTMENT=ON)
fi
log() { echo "$(date +%F\ %T) [$ARCH] $*"; }
# patch_module MODULE: applies $PATCHES/MODULE/*.patch (p1, in name order) to $SRC/MODULE once. Idempotent: a patch that no longer
# applies forward but reverses cleanly counts as applied; anything else stops the build. $SRC/MODULE/.unitotem-patch-NAME marks a
# patch as applied.
patch_module() {
  local mod=$1 p src="$SRC/$1" mark
  for p in "$PATCHES/$mod"/*.patch; do
    [ -e "$p" ] || continue
    mark="$src/.unitotem-patch-$(basename "$p")"
    [ -f "$mark" ] && continue
    if patch -p1 -d "$src" --dry-run -s < "$p" > /dev/null 2>&1; then
      patch -p1 -d "$src" -s < "$p"; log "$mod: applied $(basename "$p")"
    elif patch -p1 -d "$src" -R --dry-run -s < "$p" > /dev/null 2>&1; then
      log "$mod: $(basename "$p") already applied"
    else
      log "$mod: $(basename "$p") does not apply"; exit 1
    fi
    touch "$mark"
  done
}
run() { # stage, source dir name, extra cmake args...
  local st=$1 mod=$2; shift 2
  # a stage with patches is rebuilt when the patch set changes: its .done file holds the patch set hash
  local stamp=""
  [ -d "$PATCHES/$mod" ] && stamp=$(cat "$PATCHES/$mod"/*.patch 2> /dev/null | sha256sum | cut -c1-16)
  if [ -f "$WORK/.done-$st" ] && { [ -z "$stamp" ] || [ "$(cat "$WORK/.done-$st")" = "$stamp" ]; }; then
    log "$st already built"; return
  fi
  patch_module "$mod"
  log "$st: configure"
  cmake -S "$SRC/$mod" -B "$WORK/$st" "${COMMON[@]}" "${CROSS[@]}" -DCMAKE_PREFIX_PATH=$PREFIX "$@"
  log "$st: build"
  cmake --build "$WORK/$st" --parallel "$JOBS"
  log "$st: install"
  cmake --install "$WORK/$st"
  echo "$stamp" > "$WORK/.done-$st"; log "$st done"
}
for s in "$@"; do
  case $s in
    base) run base qtbase -DFEATURE_xcb=OFF -DFEATURE_eglfs=OFF -DFEATURE_vulkan=OFF -DFEATURE_cups=ON -DFEATURE_sql=OFF \
            -DFEATURE_testlib=OFF -DFEATURE_system_zlib=ON -DFEATURE_system_png=ON -DFEATURE_system_jpeg=ON -DFEATURE_system_freetype=ON \
            -DFEATURE_system_harfbuzz=ON -DFEATURE_system_pcre2=ON -DFEATURE_system_doubleconversion=ON -DFEATURE_icu=ON \
            -DFEATURE_openssl_linked=ON -DFEATURE_dbus=ON -DFEATURE_wayland=ON -DINPUT_opengl=desktop ;;
    shadertools) run shadertools qtshadertools ;;
    declarative) run declarative qtdeclarative ;;
    svg) run svg qtsvg ;;
    imageformats) run imageformats qtimageformats ;;
    wayland) run wayland qtwayland ;;
    multimedia) run multimedia qtmultimedia -DFEATURE_ffmpeg=ON -DFEATURE_gstreamer=OFF -DFEATURE_pulseaudio=ON -DFEATURE_pipewire=ON \
                  -DFEATURE_vaapi=ON -DFEATURE_alsa=OFF ;;
    webchannel) run webchannel qtwebchannel ;;
    positioning) run positioning qtpositioning ;;
    webengine) run webengine qtwebengine -DFEATURE_qtwebengine_build=ON -DFEATURE_webengine_proprietary_codecs=ON \
                 -DFEATURE_webengine_system_ffmpeg=OFF -DFEATURE_webengine_webrtc=OFF -DFEATURE_webengine_spellchecker=OFF \
                 -DFEATURE_webengine_kerberos=OFF -DFEATURE_webengine_geolocation=OFF -DFEATURE_webengine_pepper_plugins=OFF \
                 -DFEATURE_webengine_printing_and_pdf=OFF -DFEATURE_webengine_extensions=OFF -DFEATURE_qtpdf_build=OFF \
                 -DFEATURE_qtwebengine_widgets_build=OFF -DFEATURE_webengine_ozone_x11=OFF ;;
    *) echo "unknown stage $s" >&2; exit 2 ;;
  esac
done
