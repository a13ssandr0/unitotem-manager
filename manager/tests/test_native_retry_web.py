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
    retry_obj.setProperty('jitter', False)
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
        assert wait(lambda: retry_obj.property('attempts') == 0, 5)       # the episode ends after the 2 s blank check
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


# ---- HTTP status errors and blank pages ----

FILLED = b'<html><body><p>filled</p></body></html>'
PAGES = {
    'empty': (b'<html><body></body></html>', True),
    'whitespace': (b'<html><body>  \n\t <div></div> \n </body></html>', True),
    'comment': (b'<html><body><!-- nothing --><script>var x = 1;</script><style>p{}</style></body></html>', True),
    'text': (b'<html><body>hello</body></html>', False),
    'canvas': (b'<html><body style="background:#000"><canvas width="50" height="50"></canvas></body></html>', False),
    'video': (b'<html><body><video style="width:100px;height:60px"></video></body></html>', False),
    'img': (b'<html><body><img width="20" height="20" src="data:image/gif;base64,R0lGODlhAQABAAAAACw="></body></html>', False),
    'iframe': (b'<html><body><iframe style="width:80px;height:40px" src="about:blank"></iframe></body></html>', False),
    'svg': (b'<html><body><svg width="30" height="30"><rect width="30" height="30"/></svg></body></html>', False),
    # fills its body 600 ms after load, before the 1200 ms settle time of the tests
    'spa-fast': (b'<html><body><script>setTimeout(function(){document.body.textContent="app"},600)</script></body></html>', False),
    # fills after the settle time: retried once, never again after it is filled
    'spa-slow': (b'<html><body><script>setTimeout(function(){document.body.textContent="app"},3000)</script></body></html>', True),
}


class Site(http.server.BaseHTTPRequestHandler):
    """Routes: /status-CODE[-RETRYAFTER] returns CODE (body when the path has `body`); /page/NAME the PAGES fixture; /flaky-CODE
    returns CODE for the first `fail` requests then FILLED; /blank-once is blank for the first request then FILLED."""
    fail = 2
    hits = {}

    def do_GET(self):
        path = self.path.split('?')[0]
        if 'favicon' in path:
            self.send_response(404)
            self.end_headers()
            return
        Site.hits[path] = Site.hits.get(path, 0) + 1
        code, body, extra = 200, FILLED, {}
        if path.startswith('/status-'):
            parts = path[8:].split('-')
            code = int(parts[0])
            body = b'<html><body>error body</body></html>' if 'body' in parts else b''
            if len(parts) > 1 and parts[1].isdigit():
                extra['Retry-After'] = parts[1]
        elif path.startswith('/page/'):
            body = PAGES[path[6:]][0]
        elif path.startswith('/flaky-'):
            if Site.hits[path] <= Site.fail:
                code, body = int(path[7:]), b''
        elif path == '/blank-once' and Site.hits[path] == 1:
            body = PAGES['empty'][0]
        self.send_response(code)
        self.send_header('Content-Type', 'text/html')
        self.send_header('Content-Length', str(len(body)))
        for k, v in extra.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def site():
    Site.hits = {}
    Site.fail = 2
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{server.server_address[1]}'
    server.shutdown()
    server.server_close()


class Harness:
    def __init__(self, first_ms=300, max_ms=1200, settle_ms=1200):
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
        self.blank = self.view.findChild(retry.BlankWatch, 'blankWatch')
        self.retry.setProperty('jitter', False)             # exact delays
        self.retry.setProperty('firstDelayMs', first_ms)
        self.retry.setProperty('maxDelayMs', max_ms)
        self.blank.setProperty('settleMs', settle_ms)
        self.t0 = time.monotonic()
        self.events, self.scheduled = [], []
        self.view.loaded.connect(lambda: self.events.append(('loaded', time.monotonic() - self.t0)))
        self.view.failed.connect(lambda r: self.events.append(('failed', r)))
        self.retry.retryScheduled.connect(lambda n, ms: self.scheduled.append((n, ms)))

    def open(self, url):
        QMetaObject.invokeMethod(self.view, 'open', Qt.DirectConnection, Q_ARG('QVariant', url))

    def failures(self):
        return [e[1] for e in self.events if e[0] == 'failed']

    def close(self):
        self.view.deleteLater()


@pytest.fixture
def harness(app):
    made = []

    def make(**kw):
        h = Harness(**kw)
        made.append(h)
        return h
    yield make
    for h in made:
        h.close()


@pytest.mark.parametrize('code', [500, 502, 503, 504])
@pytest.mark.parametrize('body', ['', '-body'])
def test_5xx_is_retried_until_it_succeeds(app, site, harness, code, body):
    h = harness()
    Site.fail = 3
    h.open(f'{site}/flaky-{code}')
    assert wait(lambda: any(e[0] == 'loaded' and Site.hits.get(f'/flaky-{code}', 0) >= 4 for e in h.events), 15), (h.events, Site.hits)
    assert [ms for _, ms in h.scheduled[:3]] == [300, 600, 1200]
    assert h.failures() == [f'http {code}']             # once per episode, the cause in the reason
    assert wait(lambda: h.retry.property('attempts') == 0, 5)      # the episode ends when the page is seen filled


@pytest.mark.parametrize('path', ['status-500-body', 'status-503'])
def test_5xx_reason_names_the_status(app, site, harness, path):
    h = harness()
    h.open(f'{site}/{path}')
    assert wait(lambda: len(h.scheduled) >= 2, 10)
    assert h.failures() == ['http ' + path[7:10]]


@pytest.mark.parametrize('code', [400, 401, 403, 404, 410])
@pytest.mark.parametrize('body', ['', '-body'])
def test_other_4xx_is_retried_slowly(app, site, harness, code, body):
    h = harness(first_ms=100)
    h.open(f'{site}/status-{code}{body}')
    assert wait(lambda: h.scheduled, 10)
    assert wait(lambda: False, 1.2) is False
    assert h.failures() == [f'http {code} (slow retry)']
    assert h.scheduled == [(1, 60000)]                   # first slow delay, not the 100 ms fast backoff
    assert Site.hits[f'/status-{code}{body}'] == 1       # nothing was requested again


def test_slow_4xx_page_appears_on_network_return(app, site, harness):
    class Net(retry.NetworkSource):
        def __init__(self):
            self.cbs = []

        def subscribe(self, cb):
            self.cbs.append(cb)

        def unsubscribe(self, cb):
            self.cbs.remove(cb)

    net = Net()
    retry.set_network_source(net)
    try:
        h = harness()
        Site.fail = 1
        h.open(f'{site}/flaky-404')
        assert wait(lambda: h.scheduled, 10)
        assert h.scheduled == [(1, 60000)]
        for cb in list(net.cbs):
            cb()
        assert wait(lambda: any(e[0] == 'loaded' for e in h.events), 10)
    finally:
        retry.set_network_source(None)


def test_408_is_retried(app, site, harness):
    h = harness()
    Site.fail = 1
    h.open(f'{site}/flaky-408')
    assert wait(lambda: any(e[0] == 'loaded' for e in h.events), 10)
    assert h.failures() == ['http 408'] and h.scheduled[0][1] == 300


def test_429_honours_retry_after(app, site, harness):
    h = harness(first_ms=200, max_ms=3000)
    h.open(f'{site}/status-429-1')
    assert wait(lambda: len(h.scheduled) >= 2, 10)
    assert [ms for _, ms in h.scheduled[:2]] == [1000, 1000]        # Retry-After 1 s; the 400 ms backoff is shorter
    assert h.failures() == ['http 429']


def test_429_retry_after_is_capped(app, site, harness):
    h = harness(first_ms=200, max_ms=1500)
    h.open(f'{site}/status-503-120')
    assert wait(lambda: h.scheduled, 10)
    assert h.scheduled[0][1] == 1500


@pytest.mark.parametrize('name', sorted(PAGES))
def test_blank_rule(app, site, harness, name):
    expected_blank = PAGES[name][1]
    h = harness(first_ms=60000)                      # a retry would not run within the test: only the verdict is measured
    h.open(f'{site}/page/{name}')
    assert wait(lambda: any(e[0] == 'loaded' for e in h.events), 10)
    if name == 'spa-slow':
        assert wait(lambda: h.failures(), 4)
    else:
        wait(lambda: h.failures(), 2.2)
    assert h.failures() == (['blank page'] if expected_blank else []), (name, h.events)
    assert bool(h.scheduled) == expected_blank
    if not expected_blank:
        assert h.retry.property('attempts') == 0


def test_blank_page_is_retried_until_filled(app, site, harness):
    h = harness(first_ms=300)
    h.open(f'{site}/blank-once')
    assert wait(lambda: Site.hits.get('/blank-once', 0) >= 2, 10), Site.hits
    assert wait(lambda: h.retry.property('attempts') == 0 and not h.retry.property('pending'), 6)
    assert h.failures() == ['blank page'] and [ms for _, ms in h.scheduled] == [300]
    assert wait(lambda: False, 1.5) is False and Site.hits['/blank-once'] == 2       # a filled page is never reloaded


def test_blank_backoff_doubles_and_failure_is_reported_once(app, site, harness):
    h = harness(first_ms=200, max_ms=800, settle_ms=300)
    h.open(f'{site}/page/empty')
    assert wait(lambda: len(h.scheduled) >= 4, 15), h.scheduled
    assert [ms for _, ms in h.scheduled[:4]] == [200, 400, 800, 800]
    assert [n for n, _ in h.scheduled[:4]] == [1, 2, 3, 4]
    assert h.failures() == ['blank page']


def test_new_show_stops_the_blank_check(app, site, harness):
    h = harness(first_ms=60000, settle_ms=800)
    h.open(f'{site}/page/empty')
    assert wait(lambda: any(e[0] == 'loaded' for e in h.events), 10)
    h.open(f'{site}/page/text')                       # a new Show before the settle time ends
    assert wait(lambda: False, 2.5) is False
    assert h.failures() == [] and h.scheduled == []


def test_inactive_page_is_probed_when_active(app, site, harness):
    h = harness(first_ms=60000, settle_ms=300)
    h.open(f'{site}/page/empty')
    assert wait(lambda: any(e[0] == 'loaded' for e in h.events), 10)
    h.view.setProperty('active', False)
    assert wait(lambda: False, 1.0) is False
    assert h.failures() == []                          # frozen: no verdict
    h.view.setProperty('active', True)
    assert wait(lambda: h.failures(), 5) == ['blank page']
