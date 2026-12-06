"""Automatic pane background of an image: mean colour of a 16x9 downsample, transparent pixels skipped.

Same algorithm as `applyDominantColour` in static/boot-screen.html."""
import os
import re
import threading
from typing import Optional

from PySide6.QtCore import Property, QFile, QObject, QSize, QTemporaryDir, QUrl, Qt, Signal, Slot
from PySide6.QtGui import QImage, QImageReader
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtQml import QmlElement, qmlEngine

QML_IMPORT_NAME = 'UniTotem.Native'
QML_IMPORT_MAJOR_VERSION = 1

SAMPLE_W, SAMPLE_H = 16, 9


def mean_colour_of_image(image: QImage) -> Optional[str]:
    """`#rrggbb` of the mean of the opaque pixels of a 16x9 downsample, None when the image is empty or fully transparent."""
    if image.isNull():
        return None
    small = image.convertToFormat(QImage.Format_ARGB32_Premultiplied).scaled(
        SAMPLE_W, SAMPLE_H, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).convertToFormat(QImage.Format_ARGB32)
    r = g = b = n = 0
    for y in range(SAMPLE_H):
        for x in range(SAMPLE_W):
            pixel = small.pixel(x, y)
            if not (pixel >> 24) & 0xFF:
                continue
            r += (pixel >> 16) & 0xFF
            g += (pixel >> 8) & 0xFF
            b += pixel & 0xFF
            n += 1
    if not n:
        return None
    return '#%02x%02x%02x' % (round(r / n), round(g / n), round(b / n))


def mean_colour(path: str) -> Optional[str]:
    """Mean colour of the image file (first frame of an animation, SVG at its default size); None when it cannot be read."""
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    return mean_colour_of_image(reader.read())


def probe(path: str) -> dict:
    """Header facts of an image file: natural size, whether it holds several frames, mean colour (None when unreadable)."""
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    size = reader.size()
    if not size.isValid():
        first = reader.read()
        size = first.size()
        reader = QImageReader(path)
    frames = reader.imageCount() if reader.supportsAnimation() else 1
    return {'width': size.width(), 'height': size.height(), 'animated': frames != 1,
            'colour': mean_colour(path) if size.isValid() else None}


MAX_DOWNLOAD = 256 * 1024 * 1024     # bytes accepted from a remote image
DOWNLOAD_TIMEOUT_MS = 60000


@QmlElement
class ImageProbe(QObject):
    """Facts of the image in `source` for ImageView. A local file is used as it is; a remote URL is downloaded once into a
    temporary file. `localSource` is the file URL to display (set as soon as it exists), `size` the natural size (header),
    `animated` whether it holds several frames, `colour` the mean colour (decoded off the GUI thread: "" until `ready`),
    `error` the reason when the image cannot be fetched or decoded."""

    changed = Signal()
    probed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._source = QUrl()
        self._reset()
        self._token = 0
        self._result = None
        self._dir = None
        self._reply = None
        self._own_nam = None
        self.probed.connect(self._apply, Qt.QueuedConnection)

    def _reset(self):
        self._local = QUrl()
        self._size = QSize()
        self._animated = False
        self._colour = ''
        self._ready = False
        self._error = ''

    def _get_source(self):
        return self._source

    def _set_source(self, url):
        if url == self._source:
            return
        self._source = url
        self._token += 1
        if self._reply is not None:
            self._reply.abort()
            self._reply = None
        self._reset()
        self._dir = None
        self.changed.emit()
        if url.isLocalFile():
            self._begin(url.toLocalFile())
        elif url.scheme() in ('http', 'https'):
            self._download(url)
        elif url.isValid() and not url.isEmpty():
            self._fail('unsupported image address')

    def _fail(self, reason: str):
        self._error = reason
        self._ready = True
        self.changed.emit()

    def _begin(self, path: str):
        """Read the header at once, decode for the colour in a thread."""
        self._local = QUrl.fromLocalFile(path)
        header = QImageReader(path)
        header.setAutoTransform(True)
        if header.size().isValid():
            self._size = header.size()
        self.changed.emit()
        threading.Thread(target=self._work, args=(path, self._token), daemon=True).start()

    def _work(self, path: str, token: int):
        self._result = (token, probe(path))
        self.probed.emit()

    @Slot()
    def _apply(self):
        token, info = self._result
        if token != self._token:
            return
        if info['width'] <= 0 or info['height'] <= 0:
            self._fail('cannot decode the image')
            return
        self._size = QSize(info['width'], info['height'])
        self._animated = info['animated']
        self._colour = info['colour'] or ''
        self._ready = True
        self.changed.emit()

    def _manager(self) -> QNetworkAccessManager:
        engine = qmlEngine(self)
        if engine is not None:
            return engine.networkAccessManager()
        if self._own_nam is None:
            self._own_nam = QNetworkAccessManager(self)
        return self._own_nam

    def _download(self, url: QUrl):
        self._dir = QTemporaryDir()
        suffix = os.path.splitext(url.path())[1].lower()
        name = 'image' + (suffix if re.fullmatch(r'\.[a-z0-9]{1,5}', suffix) else '')
        path = os.path.join(self._dir.path(), name)
        out = QFile(path)
        if not out.open(QFile.WriteOnly):
            self._fail('cannot store the image')
            return
        request = QNetworkRequest(url)
        request.setAttribute(QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.NoLessSafeRedirectPolicy)
        request.setTransferTimeout(DOWNLOAD_TIMEOUT_MS)
        reply = self._manager().get(request)
        self._reply = reply
        token = self._token

        def on_data():
            if token != self._token:
                return
            if out.size() + reply.bytesAvailable() > MAX_DOWNLOAD:
                reply.abort()
                return
            out.write(reply.readAll())

        def on_done():
            out.close()
            reply.deleteLater()
            if token != self._token:
                return
            self._reply = None
            if reply.error() != QNetworkReply.NoError:
                self._fail(reply.errorString() or 'download failed')
            else:
                self._begin(path)

        reply.readyRead.connect(on_data)
        reply.finished.connect(on_done)

    source = Property(QUrl, _get_source, _set_source, notify=changed)
    localSource = Property(QUrl, lambda self: self._local, notify=changed)
    size = Property(QSize, lambda self: self._size, notify=changed)
    animated = Property(bool, lambda self: self._animated, notify=changed)
    colour = Property(str, lambda self: self._colour, notify=changed)
    ready = Property(bool, lambda self: self._ready, notify=changed)
    error = Property(str, lambda self: self._error, notify=changed)
