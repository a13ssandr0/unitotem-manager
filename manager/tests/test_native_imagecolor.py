"""Native viewer image helpers: the automatic background colour and the probe that feeds ImageView."""
import functools
import http.server
import os
import sys
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).parent.parent))

QtGui = pytest.importorskip('PySide6.QtGui')
from PySide6.QtCore import QCoreApplication, QUrl  # noqa: E402

from plugins.unitotem_viewer.native import imagecolor  # noqa: E402


@pytest.fixture(scope='module')
def app():
    return QCoreApplication.instance() or QCoreApplication([])


def save(path, width, height, fill, fmt='PNG'):
    image = QtGui.QImage(width, height, QtGui.QImage.Format_ARGB32)
    image.fill(fill)
    assert image.save(str(path), fmt)
    return str(path)


def wait_for(app, condition, seconds=10):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    return condition()


def test_solid_colour(tmp_path):
    assert imagecolor.mean_colour(save(tmp_path / 'a.png', 320, 180, QtGui.QColor(10, 120, 250))) == '#0a78fa'


def test_transparent_pixels_are_skipped(tmp_path):
    image = QtGui.QImage(160, 90, QtGui.QImage.Format_ARGB32)
    image.fill(QtGui.QColor(0, 0, 0, 0))
    painter = QtGui.QPainter(image)
    painter.fillRect(0, 0, 80, 90, QtGui.QColor(200, 100, 0))      # left half opaque, right half transparent
    painter.end()
    path = tmp_path / 'half.png'
    assert image.save(str(path))
    assert imagecolor.mean_colour(str(path)) == '#c86400'


def test_fully_transparent_and_unreadable_give_none(tmp_path):
    assert imagecolor.mean_colour(save(tmp_path / 't.png', 64, 36, QtGui.QColor(5, 5, 5, 0))) is None
    broken = tmp_path / 'broken.png'
    broken.write_bytes(b'not an image')
    assert imagecolor.mean_colour(str(broken)) is None
    assert imagecolor.mean_colour(str(tmp_path / 'missing.png')) is None


def test_mean_of_two_halves(tmp_path):
    image = QtGui.QImage(160, 90, QtGui.QImage.Format_RGB32)
    image.fill(QtGui.QColor(255, 255, 255))
    painter = QtGui.QPainter(image)
    painter.fillRect(0, 0, 80, 90, QtGui.QColor(0, 0, 0))
    painter.end()
    path = tmp_path / 'bw.png'
    image.save(str(path))
    value = int(imagecolor.mean_colour(str(path))[1:3], 16)
    assert abs(value - 128) <= 2


def test_probe_local_file(app, tmp_path):
    probe = imagecolor.ImageProbe()
    path = save(tmp_path / 'p.png', 400, 200, QtGui.QColor(50, 60, 70))
    probe.setProperty('source', QUrl.fromLocalFile(path))
    assert probe.property('size').width() == 400                    # header facts are available at once
    assert wait_for(app, lambda: probe.property('ready'))
    assert probe.property('colour') == '#323c46'
    assert probe.property('animated') is False
    assert probe.property('error') == ''


def test_probe_unreadable_reports_error(app, tmp_path):
    bad = tmp_path / 'bad.png'
    bad.write_bytes(b'\x00' * 64)
    probe = imagecolor.ImageProbe()
    probe.setProperty('source', QUrl.fromLocalFile(str(bad)))
    assert wait_for(app, lambda: probe.property('ready'))
    assert probe.property('error') == 'cannot decode the image'


GIF_FRAME = bytes.fromhex('21f904000a000000' '2c00000000010001' '0000' '0202440100')


def test_probe_animated_gif(app, tmp_path):
    header = b'GIF89a' + bytes.fromhex('01000100800000') + bytes.fromhex('000000ffffff')
    gif = tmp_path / 'a.gif'
    gif.write_bytes(header + GIF_FRAME + GIF_FRAME + b';')
    probe = imagecolor.ImageProbe()
    probe.setProperty('source', QUrl.fromLocalFile(str(gif)))
    assert wait_for(app, lambda: probe.property('ready'))
    assert probe.property('error') == ''
    assert probe.property('animated') is True
    single = tmp_path / 's.gif'
    single.write_bytes(header + GIF_FRAME + b';')
    probe.setProperty('source', QUrl.fromLocalFile(str(single)))
    assert wait_for(app, lambda: probe.property('ready') and not probe.property('animated'))


def serve(directory):
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(directory))
    handler.log_message = lambda *a, **k: None
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_probe_remote_image_is_downloaded_once(app, tmp_path):
    save(tmp_path / 'remote.png', 64, 36, QtGui.QColor(1, 2, 3))
    server = serve(tmp_path)
    try:
        probe = imagecolor.ImageProbe()
        probe.setProperty('source', QUrl(f'http://127.0.0.1:{server.server_port}/remote.png'))
        assert wait_for(app, lambda: probe.property('ready'))
        assert probe.property('error') == ''
        assert probe.property('colour') == '#010203'
        local = probe.property('localSource')
        assert local.isLocalFile() and local.toLocalFile().endswith('.png')
        assert Path(local.toLocalFile()).is_file()
    finally:
        server.shutdown()


def test_probe_remote_missing_reports_error(app, tmp_path):
    server = serve(tmp_path)
    try:
        probe = imagecolor.ImageProbe()
        probe.setProperty('source', QUrl(f'http://127.0.0.1:{server.server_port}/none.png'))
        assert wait_for(app, lambda: probe.property('ready'))
        assert probe.property('error') != ''
    finally:
        server.shutdown()


def test_probe_rejects_other_schemes(app):
    probe = imagecolor.ImageProbe()
    probe.setProperty('source', QUrl('ftp://192.0.2.1/x.png'))
    assert probe.property('error') == 'unsupported image address'
