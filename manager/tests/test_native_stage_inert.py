"""The keyboard toggle of the stage follows the page's `data-inert` rule: hidden while every pane shows an idle page (No Assets,
Welcome) or the boot logo, visible as soon as a pane shows an image, PDF or web page. Offscreen Qt Quick software backend with
QtWebEngine; run this file alone (QtWebEngine is initialised before the application object)."""
import os
import time
from pathlib import Path

import pytest

pytest.importorskip('PySide6.QtWebEngineQuick')
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
os.environ.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--no-sandbox --disable-gpu')

from PySide6.QtCore import QCoreApplication, QObject, QUrl  # noqa: E402
from PySide6.QtGui import QGuiApplication, QImage  # noqa: E402
from PySide6.QtQuick import QQuickView  # noqa: E402
from PySide6.QtWebEngineQuick import QtWebEngineQuick  # noqa: E402

_OWN_APP = None
if QCoreApplication.instance() is None:
    QtWebEngineQuick.initialize()
    _OWN_APP = QGuiApplication(['native-stage-inert'])
from unitotem_viewer.native import stage  # noqa: E402

QML = Path(__file__).resolve().parents[1] / 'plugins/unitotem_viewer/native/qml'


@pytest.fixture(scope='module')
def app():
    if _OWN_APP is None:
        pytest.skip('QtWebEngine must be initialised before the application: run this file alone')
    return _OWN_APP


def settle(predicate, seconds=15.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        _OWN_APP.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


class Bench:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.controller = stage.StageController(debug_port=0, uploads_dir=str(tmp_path), pdf_cache_dir=str(tmp_path / 'pdf-cache'))
        self.view = QQuickView()
        self.view.setResizeMode(QQuickView.SizeRootObjectToView)
        self.view.resize(1280, 720)
        self.view.rootContext().setContextProperty('stage', self.controller)
        self.controller.setKeyboard({'enabled': True, 'button_position': 'bottom-right'})
        self.view.setSource(QUrl.fromLocalFile(str(QML / 'Stage.qml')))
        assert self.view.rootObject() is not None, self.view.errors()
        self.view.show()
        assert settle(lambda: self.toggle() is not None)

    def toggle(self):
        return self.view.rootObject().findChild(QObject, 'keyboardToggle')

    def root(self):
        return self.view.rootObject()

    def show(self, payload):
        self.controller.showAsset(0, payload)

    def close(self):
        self.view.setSource(QUrl())
        self.view.close()


@pytest.fixture
def bench(app, tmp_path):
    bench = Bench(tmp_path)
    yield bench
    bench.close()


def visible(bench):
    return bool(bench.toggle().property('visible'))


def make_png(path):
    image = QImage(64, 36, QImage.Format.Format_RGB32)
    image.fill(0x2060a0)
    assert image.save(str(path))
    return path


@pytest.mark.parametrize('payload', [
    {'idle': True, 'src': 'https://localhost/unitotem-no-assets', 'container': 'web'},
    {'idle': True, 'src': 'https://localhost/unitotem-first-boot', 'container': 'web'},
    {'container': 'boot'},
])
def test_toggle_hidden_on_idle_and_boot(bench, payload):
    bench.show(payload)
    assert settle(lambda: bench.root().property('panesInert') is True)
    assert settle(lambda: not visible(bench))


def test_toggle_visible_on_an_image(bench):
    path = make_png(bench.tmp / 'a.png')
    bench.show({'container': 'image', 'src': path.as_uri()})
    assert settle(lambda: visible(bench))
    assert bench.root().property('panesInert') is False


def test_toggle_follows_the_content_kind(bench):
    bench.show({'idle': True, 'src': 'https://localhost/unitotem-no-assets', 'container': 'web'})
    assert settle(lambda: not visible(bench))
    bench.show({'container': 'image', 'src': make_png(bench.tmp / 'b.png').as_uri()})
    assert settle(lambda: visible(bench))
    bench.show({'idle': True, 'src': 'https://localhost/unitotem-no-assets', 'container': 'web'})
    assert settle(lambda: not visible(bench))


@pytest.mark.parametrize('payload', [
    {'container': 'web', 'src': 'data:text/html,<body>x</body>'},
    {'container': 'pdf', 'src': 'file:///nonexistent.pdf'},
])
def test_toggle_visible_on_web_and_pdf(bench, payload):
    bench.show(payload)
    assert settle(lambda: bench.root().property('panesInert') is False)
    assert visible(bench)


def test_identify_label_uses_the_page_font(bench):
    bench.controller.identify({'name': 'HDMI-A-1', 'caption': 'Screen 1', 'ms': 5000})
    label = bench.root().findChild(QObject, 'identify')
    assert settle(lambda: label.property('visible') is True)
    assert label.property('family') == 'Noto Sans'
    assert label.property('name') == 'HDMI-A-1'
