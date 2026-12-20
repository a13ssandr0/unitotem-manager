"""Pane.qml replaces the asset on screen only when the next one has its first frame: no blank frame between two assets
(image, web page, any order; QtWebEngine and the Qt Quick software backend, offscreen). Needs PySide6 with WebEngine; run this
file alone (QtWebEngine is initialised before the application object)."""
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

from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, QTimer, QUrl  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtQuick import QQuickView  # noqa: E402
from PySide6.QtWebEngineQuick import QtWebEngineQuick  # noqa: E402

_OWN_APP = None
if QCoreApplication.instance() is None:
    QtWebEngineQuick.initialize()
    _OWN_APP = QGuiApplication(['native-swap'])
from unitotem_viewer.native import imagecolor, stage, textitem  # noqa: E402,F401

QML = Path(__file__).resolve().parents[1] / 'plugins/unitotem_viewer/native/qml'
OLD = (204, 51, 51)
NEW = (26, 58, 106)
PAGES = {
    '/old': b'<body style="margin:0;background:#cc3333;color:#fff;font:40px sans-serif"><div id=c></div>'
            b'<script>setInterval(()=>c.textContent=Date.now(),50)</script>',
    '/new': b'<body style="margin:0;background:#1a3a6a;color:#fff;font:40px sans-serif">NEW</body>',
    '/heavy': b'<body style="margin:0;background:#1a3a6a;color:#fff;font:40px sans-serif">NEW' + b'<div><span>x</span></div>' * 60000,
}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path, _, query = self.path.partition('?')
        if query.startswith('d='):
            time.sleep(int(query[2:]) / 1000)
        body = PAGES.get(path)
        self.send_response(200 if body else 404)
        self.send_header('Content-Type', 'text/html')
        self.send_header('Content-Length', str(len(body or b'')))
        self.end_headers()
        try:
            self.wfile.write(body or b'')
        except OSError:
            pass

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


def wait(predicate, seconds):
    loop = QEventLoop()
    end = time.monotonic() + seconds
    timer = QTimer()
    timer.timeout.connect(lambda: loop.quit() if predicate() or time.monotonic() > end else None)
    timer.start(5)
    loop.exec()
    timer.stop()
    return predicate()


def classify(image):
    small = image.scaled(16, 9)
    mean = [0, 0, 0]
    for y in range(9):
        for x in range(16):
            colour = small.pixelColor(x, y)
            mean = [mean[0] + colour.red(), mean[1] + colour.green(), mean[2] + colour.blue()]
    mean = [v / 144 for v in mean]
    near = lambda ref, tol: all(abs(mean[i] - ref[i]) < tol for i in range(3))   # noqa: E731
    return 'old' if near(OLD, 40) else 'new' if near(NEW, 12) else 'other'


class Bench:
    """A pane in an offscreen window; `frames` lists the class of every presented frame."""

    def __init__(self, tmp_path):
        self.uploads = tmp_path
        self.controller = stage.StageController(debug_port=0, uploads_dir=str(tmp_path), pdf_cache_dir=str(tmp_path / 'pdf'))
        wrapper = tmp_path / 'wrapper.qml'
        wrapper.write_text(f'import QtQuick\nimport QtWebEngine\nimport "{QML.as_uri()}"\n'
                           'Pane { id: pane; paneId: 1; objectName: "pane"; property var spare: WebEngineProfile { offTheRecord: true }\n'
                           '  webProfile: spare }\n')
        self.view = QQuickView()
        self.view.rootContext().setContextProperty('stage', self.controller)
        self.view.setResizeMode(QQuickView.SizeRootObjectToView)
        self.view.resize(320, 180)
        self.view.setSource(QUrl.fromLocalFile(str(wrapper)))
        assert self.view.rootObject() is not None, self.view.errors()
        self.view.show()
        self.frames = []
        self._grabbing = False
        self.view.frameSwapped.connect(self._swap)
        self.t0 = time.monotonic()
        self.loaded = []
        self.controller.paneLoaded.connect(lambda pane, url: self.loaded.append((time.monotonic() - self.t0, url)))

    def _swap(self):
        if self._grabbing:
            return
        self._grabbing = True
        try:
            self.frames.append((time.monotonic() - self.t0, classify(self.view.grabWindow())))
        finally:
            self._grabbing = False

    def show(self, src, container):
        self.controller.showAsset(0, {'src': src, 'container': container, 'fit': 0, 'bg_color': None, 'volume': 1.0, 'muted': False,
                                      'zoom': 1.0, 'allow_pinch_zoom': False, 'idle': False})

    def image(self, name):
        self.show(f'https://localhost/uploaded/{name}', 2)

    def web(self, url):
        self.show(url, 1)

    def last(self):
        return self.frames[-1][1] if self.frames else None

    def settle(self, cls, seconds):
        return wait(lambda: self.last() == cls, seconds)

    def mark(self):
        self.frames.clear()
        self.t0 = time.monotonic()
        self.loaded.clear()

    def sequence(self):
        runs = []
        for _, cls in self.frames:
            if not runs or runs[-1] != cls:
                runs.append(cls)
        return runs

    def close(self):
        self.view.setSource(QUrl())
        self.view.close()


@pytest.fixture()
def bench(app, tmp_path):
    from PIL import Image
    Image.new('RGB', (1600, 900), OLD).save(tmp_path / 'old.png')
    Image.new('RGB', (1600, 900), NEW).save(tmp_path / 'new.png')
    b = Bench(tmp_path)
    yield b
    b.close()


def test_image_to_image_has_no_blank_frame(bench):
    bench.image('old.png')
    assert bench.settle('old', 5)
    bench.mark()
    bench.image('new.png')
    assert bench.settle('new', 5)
    assert bench.sequence() in (['old', 'new'], ['new'])


def test_image_to_page_keeps_the_image_until_the_page_has_painted(bench, server):
    bench.image('old.png')
    assert bench.settle('old', 5)
    bench.mark()
    bench.web(server + '/new?d=1200')
    assert bench.settle('new', 20)
    assert bench.sequence() == ['old', 'new'], bench.frames
    first_new = next(t for t, cls in bench.frames if cls == 'new')
    assert first_new >= 1.2


def test_heavy_page_to_image_and_back_never_blank(bench, server):
    bench.web(server + '/old')
    assert bench.settle('old', 20)
    bench.mark()
    bench.web(server + '/heavy')
    assert bench.settle('new', 30)
    assert 'other' not in bench.sequence(), bench.frames
    bench.mark()
    bench.image('old.png')
    assert bench.settle('old', 10)
    assert 'other' not in bench.sequence(), bench.frames


def test_page_to_page_and_same_address(bench, server):
    bench.web(server + '/old')
    assert bench.settle('old', 20)
    bench.mark()
    bench.web(server + '/new?d=800')
    assert bench.settle('new', 20)
    assert bench.sequence() == ['old', 'new'], bench.frames
    bench.mark()
    bench.web(server + '/new?d=800')      # the same address again: a fresh load, the page stays on screen meanwhile
    assert wait(lambda: len(bench.loaded) > 0, 20)
    assert 'other' not in bench.sequence(), bench.frames


def test_a_page_that_never_answers_is_shown_after_the_reveal_timeout(bench, server):
    bench.image('old.png')
    assert bench.settle('old', 5)
    bench.view.rootObject().setProperty('revealTimeoutMs', 1500)
    bench.mark()
    bench.web(server + '/new?d=6000')
    assert wait(lambda: bench.last() not in (None, 'old'), 10)
    first_change = next(t for t, cls in bench.frames if cls != 'old')
    assert 1.3 <= first_change <= 4, bench.frames


def show_idle(bench):
    bench.controller.setIdle('no_assets', {'version': '1.2.3', 'ip': '192.0.2.7'}, '192.0.2.7', 0, 1)
    bench.controller.showAsset(0, {'src': '', 'container': None, 'fit': 0, 'bg_color': None, 'volume': 1.0, 'muted': False,
                                   'zoom': 1.0, 'allow_pinch_zoom': False, 'idle': True})


def test_image_to_idle_is_revealed_at_once_not_by_the_reveal_timeout(bench):
    bench.image('old.png')
    assert bench.settle('old', 5)
    bench.mark()
    show_idle(bench)
    assert wait(lambda: bench.last() not in (None, 'old'), 2), bench.frames     # the reveal timeout is 10 s
    pane = bench.view.rootObject()
    assert pane.property('kind') == 'idle'
    scene = pane.findChild(QObject, "scene")
    assert scene is not None
    assert scene.property('item').property('address') == '192.0.2.7'
    assert scene.property('item').property('sysinfo')['version'] == '1.2.3'


def test_page_to_idle_is_revealed_at_once_not_by_the_reveal_timeout(bench, server):
    bench.web(server + '/old')
    assert bench.settle('old', 20)
    bench.mark()
    show_idle(bench)
    assert wait(lambda: bench.last() not in (None, 'old'), 2), bench.frames
    assert bench.view.rootObject().property('kind') == 'idle'
