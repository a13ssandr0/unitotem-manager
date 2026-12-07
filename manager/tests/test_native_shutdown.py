"""The shutdown of the native viewer ends the process cleanly: with a web page showing, `NativeViewerApp.shutdown()` deletes the
windows, then the shared web profile, and the interpreter exits with status 0. Without that order the profile was destroyed first and
the exit crashed in `QQuickWebEngineView::setProfile` (SIGSEGV). The scene runs in a subprocess so a crash shows as its exit code."""
import http.server
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

pytest.importorskip('PySide6.QtWebEngineQuick')

HERE = Path(__file__).resolve()
PLUGINS = HERE.parents[1] / 'plugins'
PAYLOAD = {'container': 1, 'fit': 0, 'bg_color': None, 'volume': 1.0, 'muted': False, 'zoom': 1.0, 'allow_pinch_zoom': False,
           'idle': False}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b'<body style="margin:0;background:#cc3333">page</body>'
        self.send_response(200)
        self.send_header('Content-Type', 'text/html')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def child(tmp: str, url: str, windows: int):
    """Runs in the subprocess: `windows` windows on a web page, then the app's own shutdown, then the interpreter's exit."""
    import time
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWebEngineQuick import QtWebEngineQuick
    QtWebEngineQuick.initialize()
    qt_app = QGuiApplication(['native-shutdown'])
    from unitotem_viewer.native import app as app_mod, stage, webengine
    from unitotem_viewer.native.windows import NativeWindow

    class Quiet:
        def call_soon(self, *args):
            pass

        def drop(self, *args):
            pass

    def make_stage(window_id):
        return stage.StageController(debug_port=0, uploads_dir=tmp, pdf_cache_dir=tmp + '/pdf', profile_dir=tmp + '/profile',
                                     cache_dir=tmp + '/cache')

    app = object.__new__(app_mod.NativeViewerApp)
    app.qt_app, app.client, app._saver = qt_app, Quiet(), Quiet()
    app._splashes, app._screen_windows, app.windows = {}, {}, {}
    app._turn_seq, app._text_focus, app._keyboard_wanted = {}, {}, {}
    from PySide6.QtCore import QTimer
    app._geometry_timer = QTimer()
    for index in range(windows):
        win = NativeWindow(index, qt_app.screens()[0], make_stage, lambda _w: None, lambda: None, lambda _w: None)
        app.windows[index] = win
        win.show()
        win.stage.showAsset(0, dict(PAYLOAD, src=url))
    end = time.monotonic() + 20
    while time.monotonic() < end:
        qt_app.processEvents()
        image = next(iter(app.windows.values())).view.grabWindow()
        colour = image.pixelColor(image.width() // 2, image.height() // 2)
        if colour.red() > 180 and colour.green() < 80:
            break
        time.sleep(0.02)
    else:
        print('page never drawn')
        sys.exit(3)
    app.shutdown()
    if app.windows or webengine._shared:
        print('windows or profile left')
        sys.exit(4)
    QCoreApplication.processEvents()


@pytest.mark.parametrize('windows', [1, 2])
def test_shutdown_with_web_page_exits_cleanly(tmp_path, windows):
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = dict(os.environ, QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software', QT_FONT_DPI='96',
               QTWEBENGINE_CHROMIUM_FLAGS='--no-sandbox --disable-gpu', QTWEBENGINE_DISABLE_SANDBOX='1',
               PYTHONPATH=os.pathsep.join([str(PLUGINS), str(HERE.parents[1]), *sys.path]))
    try:
        for attempt in range(3):       # a crash at exit is intermittent: a few runs, every one must be clean
            run = subprocess.run([sys.executable, '-X', 'faulthandler', str(HERE), str(tmp_path),
                                  f'http://127.0.0.1:{server.server_address[1]}/', str(windows)],
                                 env=env, capture_output=True, text=True, timeout=120)
            assert run.returncode == 0, (attempt, run.returncode, run.stdout[-500:], run.stderr[-1500:])
    finally:
        server.shutdown()
        server.server_close()


if __name__ == '__main__':
    arguments, sys.argv = sys.argv[1:], sys.argv[:1]       # the command line model of the manager parses sys.argv on import
    child(arguments[0], arguments[1], int(arguments[2]))
