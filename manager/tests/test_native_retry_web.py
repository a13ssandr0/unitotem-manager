"""WebView.qml retries a page whose server is down: the page loads by itself soon after the server comes up (QtWebEngine, offscreen).
Needs PySide6 with WebEngine; run this file alone (QtWebEngine is initialised before the application object)."""
import http.server
import os
import socket
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip('PySide6.QtWebEngineQuick')
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--no-sandbox --disable-gpu')

from PySide6.QtCore import Q_ARG, QCoreApplication, QEventLoop, QMetaObject, Qt, QTimer, QUrl  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtQml import QQmlComponent, QQmlEngine  # noqa: E402
from PySide6.QtWebEngineQuick import QtWebEngineQuick  # noqa: E402

_OWN_APP = None
if QCoreApplication.instance() is None:
    QtWebEngineQuick.initialize()
    _OWN_APP = QGuiApplication(['native-retry-web'])
from unitotem_viewer.native import retry  # noqa: E402,F401

QML = Path(__file__).resolve().parents[1] / 'plugins/unitotem_viewer/native/qml/WebView.qml'


class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b'<html><body>retry-ok</body></html>'
        self.send_response(200)
        self.send_header('Content-Type', 'text/html')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def wait(predicate, seconds):
    loop = QEventLoop()
    end = time.monotonic() + seconds
    timer = QTimer()
    timer.timeout.connect(lambda: loop.quit() if predicate() or time.monotonic() > end else None)
    timer.start(20)
    loop.exec()
    timer.stop()
    return predicate()


@pytest.fixture(scope='module')
def app():
    a = _OWN_APP
    if a is None:
        pytest.skip('QtWebEngine must be initialised before the application: run this file alone')
    return a


def test_page_loads_after_server_comes_up(app):
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
    sock.close()
    engine = QQmlEngine()
    wrapper = (f'import QtQuick\nimport QtWebEngine\nimport "{QML.parent.as_uri()}"\n'
               'WebView { profile: WebEngineProfile { offTheRecord: true } }\n')
    comp = QQmlComponent(engine)
    comp.setData(wrapper.encode(), QUrl.fromLocalFile(str(QML.parent / 'wrapper.qml')))
    view = comp.create()
    assert view is not None, comp.errorString()
    events = []
    view.loaded.connect(lambda: events.append(('loaded', time.monotonic())))
    view.failed.connect(lambda reason: events.append(('failed', time.monotonic())))
    view.setProperty('width', 400)
    view.setProperty('height', 300)
    retry_obj = view.findChild(retry.LoadRetry, 'loadRetry')
    assert retry_obj is not None
    retry_obj.setProperty('firstDelayMs', 300)      # short first delay: the test only needs the doubling to start
    retry_obj.setProperty('maxDelayMs', 1000)
    scheduled = []
    retry_obj.retryScheduled.connect(lambda n, ms: scheduled.append((n, ms, time.monotonic())))
    QMetaObject.invokeMethod(view, 'open', Qt.DirectConnection, Q_ARG('QVariant', f'http://127.0.0.1:{port}/'))
    assert wait(lambda: len(scheduled) >= 3, 15), scheduled
    assert [ms for _, ms, _ in scheduled[:3]] == [300, 600, 1000]
    assert [e[0] for e in events] == ['failed']       # reported once per episode
    server = http.server.ThreadingHTTPServer(('127.0.0.1', port), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    up = time.monotonic()
    try:
        assert wait(lambda: any(e[0] == 'loaded' for e in events), 10), events
        delay = next(t for k, t in events if k == 'loaded') - up
        print(f'server up -> page loaded after {delay:.2f} s')
        assert delay < 3
        assert not retry_obj.property('pending')
        assert retry_obj.property('attempts') == 0
    finally:
        server.shutdown()
        server.server_close()
        view.deleteLater()


def test_network_up_retries_at_once(app):
    class Net(retry.NetworkSource):
        def __init__(self):
            self.cbs = []

        def subscribe(self, cb):
            self.cbs.append(cb)

        def unsubscribe(self, cb):
            self.cbs.remove(cb)

    net = Net()
    retry.set_network_source(net)
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
    sock.close()
    engine = QQmlEngine()
    wrapper = (f'import QtQuick\nimport QtWebEngine\nimport "{QML.parent.as_uri()}"\n'
               'WebView { profile: WebEngineProfile { offTheRecord: true } }\n')
    comp = QQmlComponent(engine)
    comp.setData(wrapper.encode(), QUrl.fromLocalFile(str(QML.parent / 'wrapper.qml')))
    view = comp.create()
    loaded = []
    view.loaded.connect(lambda: loaded.append(time.monotonic()))
    view.setProperty('width', 400)
    view.setProperty('height', 300)
    obj = view.findChild(retry.LoadRetry, 'loadRetry')
    obj.setProperty('firstDelayMs', 20000)          # the timer alone would not retry within the test
    QMetaObject.invokeMethod(view, 'open', Qt.DirectConnection, Q_ARG('QVariant', f'http://127.0.0.1:{port}/'))
    server = None
    try:
        assert wait(lambda: obj.property('pending'), 10)
        server = http.server.ThreadingHTTPServer(('127.0.0.1', port), Page)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        assert wait(lambda: False, 1.5) is False and not loaded
        up = time.monotonic()
        for cb in list(net.cbs):
            cb()
        assert wait(lambda: loaded, 10)
        print(f'network up -> page loaded after {loaded[0] - up:.2f} s')
        assert loaded[0] - up < 3
    finally:
        retry.set_network_source(None)
        if server:
            server.shutdown()
            server.server_close()
        view.deleteLater()
