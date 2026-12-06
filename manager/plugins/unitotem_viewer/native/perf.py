"""Frame counter for measurements. attach(window) counts the frames a QQuickWindow presents (frameSwapped) and appends
one line per interval to the file named by UNITOTEM_NATIVE_PERF: `<unix time> <window id> <frames per second>`.
Product code never calls it; a test wires it in with install_import_hook() from a sitecustomize module."""
import importlib.abc
import importlib.util
import os
import sys
import time

INTERVAL_S = 5.0


class FrameCounter:
    def __init__(self, window, path, wid):
        self._path, self._wid, self._n, self._t = path, wid, 0, time.monotonic()
        window.frameSwapped.connect(self._swapped)

    def _swapped(self):
        self._n += 1
        now = time.monotonic()
        if now - self._t >= INTERVAL_S:
            with open(self._path, 'a', encoding='utf-8') as f:
                f.write(f'{time.time():.1f} {self._wid} {self._n / (now - self._t):.2f}\n')
            self._n, self._t = 0, now


def attach(window):
    """Starts counting the frames of a window; returns the counter (keep a reference) or None without the env variable."""
    path = os.environ.get('UNITOTEM_NATIVE_PERF')
    return FrameCounter(window, path, id(window) % 1000) if path else None


def _wrap(module):
    cls = module.QQuickView
    init = cls.__init__

    def patched(self, *args, **kwargs):
        init(self, *args, **kwargs)
        self._perf_counter = attach(self)
    cls.__init__ = patched


class _Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name != 'PySide6.QtQuick':
            return None
        sys.meta_path.remove(self)
        try:
            spec = importlib.util.find_spec(name)
        finally:
            sys.meta_path.insert(0, self)
        if spec is None or spec.loader is None:
            return spec
        exec_module = spec.loader.exec_module

        def run(module):
            exec_module(module)
            _wrap(module)
        spec.loader.exec_module = run
        return spec


def install_import_hook():
    """Wraps QQuickView so every view counts its frames; call before PySide6.QtQuick is imported."""
    if os.environ.get('UNITOTEM_NATIVE_PERF'):
        sys.meta_path.insert(0, _Finder())
