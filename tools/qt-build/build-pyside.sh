#!/bin/bash
# Runs in the build container, after the Qt stages. Builds PySide6 6.12.1 against /usr/lib/unitotem-qt and installs it into
# /usr/lib/unitotem-qt/python (PYTHONPATH of the viewer). usage: build-pyside.sh ARCH [MODULES]   MODULES = comma list of Qt modules
# env: SRC (sources), WORK, JOBS
set -eu
ARCH=${1:?arch}; MODS=${2:-Core,Gui,Widgets,Network,DBus,OpenGL,Qml,Quick,QuickWidgets,Svg,Multimedia,WebChannel,Positioning,PrintSupport,WebEngineCore,WebEngineQuick}
SRCDIR=${SRC:-/src}/pyside; WORK=${WORK:-/work}/pyside; JOBS=${JOBS:-$(nproc)}
PREFIX=/usr/lib/unitotem-qt
mkdir -p "$WORK"
# setup.py writes its build/ and dist/ trees into the source directory: build from a copy
[ -d "$WORK/src" ] || cp -a "$SRCDIR" "$WORK/src"
cd "$WORK/src"
python3 -m venv --system-site-packages "$WORK/venv"
. "$WORK/venv/bin/activate"
pip install -q -r requirements.txt 2>&1 | tail -2
export LLVM_INSTALL_DIR=$(llvm-config --prefix 2>/dev/null || echo /usr/lib/llvm-19)
echo "llvm: $LLVM_INSTALL_DIR"
if [ "$ARCH" = arm64 ]; then
  # Cross build (documented in the PySide6 sources, "Cross compiling PySide"): the host shiboken generator is built from the amd64 Qt
  # (/qt-host), the bindings against the arm64 Qt in $PREFIX and the arm64 Python headers unpacked from the Debian packages (the abi3
  # modules do not link libpython). The wheel is unpacked into $WORK/root/site-packages for package.sh.
  apt-get update -qq >/dev/null 2>&1
  PYT=$WORK/pytarget; rm -rf "$PYT"; mkdir -p "$PYT" /tmp/pydeb; ( cd /tmp/pydeb && for p in libpython3.13-dev libpython3.13 libpython3.13-stdlib python3.13-dev; do
      apt-get download "$p:arm64" >/dev/null 2>&1 && dpkg -x "$p"_*_arm64.deb "$PYT" || echo "no $p:arm64"; done )
  export PKG_CONFIG_LIBDIR=/usr/lib/aarch64-linux-gnu/pkgconfig:/usr/lib/pkgconfig:/usr/share/pkgconfig PKG_CONFIG_PATH=
  # pyconfig.h of Debian's Python includes <aarch64-linux-gnu/python3.13/pyconfig.h> from the multiarch include directory of the target
  export CPLUS_INCLUDE_PATH=$PYT/usr/include C_INCLUDE_PATH=$PYT/usr/include
  python3 setup.py bdist_wheel --parallel="$JOBS" --skip-docs --limited-api=yes --no-qt-tools --module-subset="$MODS" \
    --cmake-toolchain-file=/toolchain-arm64.cmake --qt-host-path=/qt-host --qt-target-path=$PREFIX --python-target-path="$PYT/usr" \
    --plat-name=linux_aarch64 2>&1 | tail -40
  rm -rf "$WORK/root"; mkdir -p "$WORK/root/site-packages"
  for w in dist/*.whl; do python3 -c "import zipfile,sys; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" "$w" "$WORK/root/site-packages"; done
  ls "$WORK/root/site-packages"
  exit 0
fi
python3 setup.py build --qtpaths=$PREFIX/bin/qtpaths6 --parallel="$JOBS" --skip-docs --limited-api=yes \
  --module-subset="$MODS" --no-qt-tools 2>&1 | tail -40
python3 setup.py install --qtpaths=$PREFIX/bin/qtpaths6 --skip-docs --limited-api=yes --module-subset="$MODS" \
  --no-qt-tools --root="$WORK/root" 2>&1 | tail -10
find "$WORK/root" -maxdepth 6 -name "PySide6" -o -maxdepth 6 -name "shiboken6" | head
