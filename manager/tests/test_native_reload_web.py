"""WebView.qml reload(): the page is requested again from the server and shows the new content; a reload restarts the retry backoff
(QtWebEngine, offscreen). Needs PySide6 with WebEngine; run this file alone (QtWebEngine is initialised before the application object)."""
import http.server
import os
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip('PySide6.QtWebEngineQuick')
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--no-sandbox --disable-gpu')

from PySide6.QtCore import Q_ARG, QCoreApplication, QEventLoop, QMetaObject, QObject, Qt, QTimer, QUrl  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtQml import QQmlComponent, QQmlEngine  # noqa: E402
from PySide6.QtWebEngineQuick import QtWebEngineQuick  # noqa: E402

_OWN_APP = None
if QCoreApplication.instance() is None:
    QtWebEngineQuick.initialize()
    _OWN_APP = QGuiApplication(['native-reload-web'])
from unitotem_viewer.native import retry  # noqa: E402,F401

QML = Path(__file__).resolve().parents[1] / 'plugins/unitotem_viewer/native/qml/WebView.qml'


def wait(predicate, seconds):
    loop = QEventLoop()
    end = time.monotonic() + seconds
    timer = QTimer()
    timer.timeout.connect(lambda: loop.quit() if predicate() or time.monotonic() > end else None)
    timer.start(20)
    loop.exec()
    timer.stop()
    return predicate()


class Counter(http.server.BaseHTTPRequestHandler):
    """Every page answers with its request count in the title and body (`/counter` and `/flaky`); `status` is the answer code.
    The page is not cacheable (no validators, no Cache-Control), so a reload always reaches the server."""
    hits = {}
    status = 200
    delay = 0.0          # seconds the next answers wait before they are sent

    def do_GET(self):
        path = self.path.split('?')[0]
        if 'favicon' in path:
            self.send_response(404)
            self.end_headers()
            return
        Counter.hits[path] = Counter.hits.get(path, 0) + 1
        n = Counter.hits[path]
        body = f'<html><head><title>{n}</title></head><body><p>request {n}</p></body></html>'.encode()
        if Counter.delay:
            time.sleep(Counter.delay)
        self.send_response(Counter.status)
        self.send_header('Content-Type', 'text/html')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture(scope='module')
def app():
    a = _OWN_APP
    if a is None:
        pytest.skip('QtWebEngine must be initialised before the application: run this file alone')
    return a


@pytest.fixture
def server():
    Counter.hits = {}
    Counter.status = 200
    Counter.delay = 0.0
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Counter)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{srv.server_address[1]}'
    srv.shutdown()
    srv.server_close()


class Harness:
    def __init__(self, first_ms=300, max_ms=1200):
        self.engine = QQmlEngine()
        wrapper = (f'import QtQuick\nimport QtWebEngine\nimport "{QML.parent.as_uri()}"\n'
                   'WebView { profile: WebEngineProfile { offTheRecord: true } }\n')
        comp = self.comp = QQmlComponent(self.engine)
        comp.setData(wrapper.encode(), QUrl.fromLocalFile(str(QML.parent / 'wrapper.qml')))
        self.view = comp.create()
        assert self.view is not None, comp.errorString()
        self.view.setProperty('width', 400)
        self.view.setProperty('height', 300)
        self.retry = self.view.findChild(retry.LoadRetry, 'loadRetry')
        self.retry.setProperty('jitter', False)             # exact delays
        self.retry.setProperty('firstDelayMs', first_ms)
        self.retry.setProperty('maxDelayMs', max_ms)
        self.events, self.scheduled = [], []
        self.view.loaded.connect(lambda: self.events.append(('loaded', time.monotonic())))
        self.view.failed.connect(lambda r: self.events.append(('failed', r)))
        self.retry.retryScheduled.connect(lambda n, ms: self.scheduled.append((n, ms)))

    def open(self, url):
        QMetaObject.invokeMethod(self.view, 'open', Qt.DirectConnection, Q_ARG('QVariant', url))

    def reload(self):
        QMetaObject.invokeMethod(self.view, 'reload', Qt.DirectConnection)

    def loads(self):
        return sum(1 for e in self.events if e[0] == 'loaded')

    def failures(self):
        return [e[1] for e in self.events if e[0] == 'failed']

    def title(self):
        # the page's own title: the WebEngineView child of WebView.qml (its `view` alias has no Python converter)
        web = next(o for o in self.view.findChildren(QObject) if o.metaObject().className() == 'QQuickWebEngineView')
        return web.property('title')

    def close(self):
        self.view.deleteLater()


@pytest.fixture
def make_view(app):
    made = []

    def make(**kw):
        h = Harness(**kw)
        made.append(h)
        return h
    yield make
    for h in made:
        h.close()


def test_reload_fetches_the_page_again(app, server, make_view):
    h = make_view()
    h.open(f'{server}/counter')
    assert wait(lambda: h.loads() >= 1 and h.title() == '1', 10), (h.events, h.title())
    assert Counter.hits['/counter'] == 1
    h.reload()
    assert wait(lambda: Counter.hits.get('/counter', 0) >= 2, 5), Counter.hits   # the server sees a second GET of the same path
    assert wait(lambda: h.loads() >= 2 and h.title() == '2', 5), (h.events, h.title())   # and the page shows the new answer
    assert Counter.hits['/counter'] == 2
    assert h.failures() == [] and h.scheduled == []


def test_reload_restarts_the_retry_backoff(app, server, make_view):
    h = make_view(first_ms=300, max_ms=1200)
    Counter.status = 500
    h.open(f'{server}/flaky')
    assert wait(lambda: len(h.scheduled) >= 3, 15), h.scheduled
    assert [ms for _, ms in h.scheduled[:3]] == [300, 600, 1200]
    assert h.retry.property('attempts') > 0
    # a reload while the backoff is running: the reset is synchronous and cancels the pending retry
    before = len(h.scheduled)
    h.reload()
    assert h.retry.property('attempts') == 0 and not h.retry.property('pending')
    # the server still fails: the new episode starts again at the first delay, not at the 1200 ms the old one had reached
    assert wait(lambda: len(h.scheduled) > before, 5), h.scheduled
    assert h.scheduled[before] == (1, 300), h.scheduled
    assert h.failures() == ['http 500', 'http 500']                       # a new episode reports its failure again
    # the server recovers: the next retry loads the page and the episode ends with attempts back at 0
    Counter.status = 200
    assert wait(lambda: h.loads() >= 1, 10), (h.events, Counter.hits)
    assert wait(lambda: h.retry.property('attempts') == 0 and not h.retry.property('pending'), 6)
    assert h.title() == str(Counter.hits['/flaky'])
