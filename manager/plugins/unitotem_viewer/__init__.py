"""The local fullscreen windows: one frameless window per screen, each drawn by the native Qt viewer (default) or by CEF."""
import json
import os
import sys
import time

from loguru import logger

from api.commons import SHUTDOWN_EVENT
from utils.models.command_line import cmdargs
import utils.ready as ready
from utils.plugins import Plugin

_app = None
_quit_requested = False

OWN_QT_PYTHON = '/usr/lib/unitotem-qt/python'     # PySide6 of the own Qt build (unitotem-qt6); its libraries are found by RUNPATH


def use_own_qt(path: str = OWN_QT_PYTHON) -> bool:
    """Puts the own PySide6 ahead of Debian's on sys.path (Debian's has no QtWebEngineQuick) before anything imports it.
    Only for the native viewer and only when the package is installed; the CEF viewer keeps Debian's PySide6."""
    if selected_backend() != 'native' or not os.path.isdir(path):
        return False
    if not sys.path or sys.path[0] != path:
        sys.path.insert(0, path)
    return True


def selected_backend() -> str:
    """`native` (default) or `cef`: the environment variable UNITOTEM_VIEWER_BACKEND, else the node setting `viewer_backend` of
    viewer_settings.json. Anything else is `native`."""
    value = os.environ.get('UNITOTEM_VIEWER_BACKEND')
    if value is None:
        try:
            from utils.models.viewer import viewer_settings
            with open(viewer_settings._filepath()) as file:
                value = json.load(file).get('viewer_backend')
        except (OSError, ValueError, AttributeError, ImportError):
            value = None
    return 'cef' if value == 'cef' else 'native'


use_own_qt()


def run_gui(on_quit) -> bool:
    """Runs the windows on the main thread until the program ends. False when they cannot run at all (the Qt or CEF
    libraries are missing), in which case the server just carries on without a local display."""
    global _app
    native = selected_backend() == 'native'
    try:
        if native:
            from .native.app import NativeViewerApp as WebviewApp
            cef = True
        else:
            from .app import WebviewApp, cef
    except ImportError as exc:
        logger.warning('Viewer unavailable ({}), running without a local display', exc)
        ready.ready('no viewer')
        return False
    # app.py imports cefpython3 without failing and WebviewApp() raises ImportError later, outside this function's
    # import guard: check here so that a missing CEF takes the same fallback
    if cef is None or (native and not WebviewApp.available()):
        logger.warning('Viewer unavailable ({} is not installed), running without a local display',
                       'the native scene' if native else 'cefpython3')
        ready.ready('no viewer')
        return False

    # No display at all (a node with no monitor, a service with no access to a graphical session) is a supported,
    # permanent situation: keep running and wait for one to appear, since constructing WebviewApp with none aborts the
    # whole process natively (SIGABRT, uncatchable) rather than raising an exception.
    if not WebviewApp.display_available():
        logger.warning('No display reachable; running headless until one appears')
        ready.ready('no display')       # nothing will be drawn: do not hold the boot splash for it
        while not SHUTDOWN_EVENT.is_set() and not WebviewApp.display_available():
            time.sleep(5)
    if SHUTDOWN_EVENT.is_set():
        return True

    _app = WebviewApp(manager_url=f'wss://localhost:{cmdargs.port_secure}/remote', instance_id='local-webview')
    _app.qt_app.aboutToQuit.connect(lambda: on_quit(from_gui=True))   # Qt quit -> shutdown of the whole program
    if _quit_requested:                             # the stop arrived while the windows were being built: the loop ends at once
        _app.request_quit()
    logger.info('Starting the local viewer')
    _app.run()                                      # blocks until request_quit()
    if not _quit_requested:
        # Qt ends its loop by itself when the compositor goes away. That is not a clean exit: the service must fail so that
        # systemd starts it again on the new compositor
        raise RuntimeError('The display connection was lost')
    return True


def request_quit():
    global _quit_requested
    _quit_requested = True
    if _app is not None:
        _app.request_quit()


def bench_hook():
    """The benchmark runner of the native viewer (`start`, `abort`, `available`), None while there is no native viewer."""
    return getattr(_app, 'bench', None)


PLUGIN = Plugin(name='viewer', run_gui=run_gui, request_quit=request_quit, bench=bench_hook)
