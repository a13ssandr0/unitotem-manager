"""Two windows (two outputs) share one web profile: both show a web page, no crash. Offscreen Qt Quick software backend with
QtWebEngine; run this file alone (QtWebEngine is initialised before the application object)."""
import http.server
import os
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip('PySide6.QtWebEngineQuick')
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
os.environ.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--no-sandbox --disable-gpu')

from PySide6.QtCore import QCoreApplication, QUrl  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtQuick import QQuickView  # noqa: E402
from PySide6.QtWebEngineQuick import QtWebEngineQuick  # noqa: E402

_OWN_APP = None
if QCoreApplication.instance() is None:
    QtWebEngineQuick.initialize()
    _OWN_APP = QGuiApplication(['native-web-profile'])
from unitotem_viewer.native import stage, webengine  # noqa: E402

QML = Path(__file__).resolve().parents[1] / 'plugins/unitotem_viewer/native/qml'
RED, BLUE = (204, 51, 51), (26, 58, 106)
PAGES = {
    '/red': b'<body style="margin:0;background:#cc3333">red</body>',
    '/blue': b'<body style="margin:0;background:#1a3a6a">blue</body>',
}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGES.get(self.path.partition('?')[0])
        self.send_response(200 if body else 404)
        self.send_header('Content-Type', 'text/html')
        self.send_header('Content-Length', str(len(body or b'')))
        self.end_headers()
        self.wfile.write(body or b'')

    def log_message(self, *args):
        pass


@pytest.fixture(scope='module')
def app():
    if _OWN_APP is None:
        pytest.skip('QtWebEngine must be initialised before the application: run this file alone')
    return _OWN_APP


@pytest.fixture(scope='module')
def server():
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{srv.server_address[1]}'
    srv.shutdown()
    srv.server_close()


def settle(predicate, seconds=20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        _OWN_APP.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def centre(view):
    image = view.grabWindow()
    colour = image.pixelColor(image.width() // 2, image.height() // 2)
    return colour.red(), colour.green(), colour.blue()


def near(a, b, tol=12):
    return all(abs(x - y) < tol for x, y in zip(a, b))


def make_window(tmp_path, name):
    controller = stage.StageController(debug_port=0, uploads_dir=str(tmp_path), pdf_cache_dir=str(tmp_path / 'pdf'),
                                       profile_dir=str(tmp_path / 'profile'), cache_dir=str(tmp_path / 'cache'))
    view = QQuickView()
    view.setTitle(name)
    view.setResizeMode(QQuickView.SizeRootObjectToView)
    view.resize(320, 180)
    view.rootContext().setContextProperty('stage', controller)
    view.setSource(QUrl.fromLocalFile(str(QML / 'Stage.qml')))
    assert view.rootObject() is not None, view.errors()
    view.show()
    return controller, view


def test_two_windows_share_one_profile_and_show_web_pages(app, tmp_path, server):
    (c1, v1), (c2, v2) = make_window(tmp_path, 'one'), make_window(tmp_path, 'two')
    try:
        assert c1.webProfile is c2.webProfile or c1.webProfile == c2.webProfile
        assert webengine.shared_profile() is webengine.shared_profile('/nowhere', '/nowhere')
        payload = {'container': 1, 'fit': 0, 'bg_color': None, 'volume': 1.0, 'muted': False, 'zoom': 1.0,
                   'allow_pinch_zoom': False, 'idle': False}
        c1.showAsset(0, dict(payload, src=server + '/red'))
        c2.showAsset(0, dict(payload, src=server + '/blue'))
        assert settle(lambda: near(centre(v1), RED) and near(centre(v2), BLUE)), (centre(v1), centre(v2))
    finally:
        for view in (v1, v2):
            view.setSource(QUrl())
            view.close()
