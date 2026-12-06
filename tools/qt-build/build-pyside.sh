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
  echo "arm64 PySide6 is built by the cross procedure in the README of tools/qt-build" >&2; exit 2
fi
python3 setup.py build --qtpaths=$PREFIX/bin/qtpaths6 --parallel="$JOBS" --skip-docs --limited-api=yes \
  --module-subset="$MODS" --no-qt-tools 2>&1 | tail -40
python3 setup.py install --qtpaths=$PREFIX/bin/qtpaths6 --skip-docs --limited-api=yes --module-subset="$MODS" \
  --no-qt-tools --root="$WORK/root" 2>&1 | tail -10
find "$WORK/root" -maxdepth 6 -name "PySide6" -o -maxdepth 6 -name "shiboken6" | head
