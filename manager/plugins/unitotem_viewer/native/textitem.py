"""VectorText: text drawn as scaled vector outlines, the way the CSS pages of the CEF viewer draw it.

Qt Quick text rounds a font's pixel size to an integer and places the glyphs on the pixel grid, while the pages size their text
in fractional viewport units (`3.5vw`). Here the outline is built once at a large integer size (no hinting), scaled to the
fractional size and filled with anti-aliasing, so glyph shapes, advances and kerning are the font's own at the real size.
The baseline of a line box follows Blink's rule: ascent and descent are rounded to whole pixels, the half-leading is floored,
and the baseline lands on a whole pixel (`lineTop` + `lineHeight`). Measured against the CEF page, a "No Assets" scene reaches
SSIM 0.9989 (plain coverage, no hinting, no gamma curve; quarter-pixel glyph positions, a coverage gamma and snapping the
x-height to the pixel grid were tried and gave no gain or lost).

Registered for QML as `UniTotem.Native 1.0`: `import UniTotem.Native 1.0`, then `VectorText { text: "..."; pixelSizeF: 19.2 }`.
Blur is not done here: a MultiEffect over the item does it.
"""
import math
import os
from pathlib import Path

from PySide6.QtCore import Property, QObject, QPointF, QRectF, Qt, Signal, Slot
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF, QImage, QPainter, QPainterPath, QTransform
from PySide6.QtQml import QmlElement
from PySide6.QtQuick import QQuickPaintedItem

QML_IMPORT_NAME = 'UniTotem.Native'
QML_IMPORT_MAJOR_VERSION = 1

OUTLINE_SIZE = 256          # pixel size the outline is built at (a large integer: scaling it is exact enough, no hinting)
MIN_SIZE = 0.5              # pixel size limits: the item never gets an absurd raster
MAX_SIZE = 4096.0
MAX_TEXT = 4096             # characters; anything longer is cut
SMALL_PX = 24.0             # below this size text is drawn as hinted glyphs at a whole pixel size (crisp stems), not as outlines
_registered: dict = {}      # font file -> family name

# FreeType 2.7+ runs TrueType hinting with interpreter v40, which leaves vertical stems unhinted (a 1.2 px stem straddles two
# pixel columns). v35 hints both axes, so stems of small text land on whole pixels. FreeType reads the variable once, when Qt
# first loads a font; it is set at import and removed after the first hinted layout so child processes (QtWebEngine) do not inherit it.
_FT_SET_BY_US = 'FREETYPE_PROPERTIES' not in os.environ
if _FT_SET_BY_US:
    os.environ['FREETYPE_PROPERTIES'] = 'truetype:interpreter-version=35'


def release_freetype_env():
    """Removes FREETYPE_PROPERTIES again when this module set it (FreeType has read it by the first font engine)."""
    global _FT_SET_BY_US
    if _FT_SET_BY_US:
        os.environ.pop('FREETYPE_PROPERTIES', None)
        _FT_SET_BY_US = False


def register_font(path: str) -> str:
    """The family name of a font file added to the application (once per file); '' when it cannot be loaded."""
    key = str(path)
    if key not in _registered:
        font_id = QFontDatabase.addApplicationFont(key) if Path(key).is_file() else -1
        families = QFontDatabase.applicationFontFamilies(font_id) if font_id >= 0 else []
        _registered[key] = families[0] if families else ''
    return _registered[key]


def round_half_up(value: float) -> int:
    return math.floor(value + 0.5)


def line_baseline(top: float, line_height: float, ascent: int, descent: int) -> int:
    """Blink's baseline of a line box: whole-pixel ascent and descent, floored half-leading, rounded to a whole pixel."""
    return round_half_up(top + math.floor((line_height - (ascent + descent)) / 2) + ascent)


def is_small(size: float, shadow: float = 0.0) -> bool:
    """Whether a text of this pixel size is drawn as hinted glyphs (a shadow copy always uses the outline)."""
    return size < SMALL_PX and shadow <= 0


def whole_size(size: float) -> int:
    """The whole pixel size hinted text uses for a fractional size."""
    return max(1, round_half_up(size))


def hinted_font(family: str, bold: bool, size: float, spacing: float = 0.0) -> QFont:
    """The font of hinted text: whole pixel size, full hinting, kerning; `spacing` in pixels at `size`."""
    px = whole_size(size)
    font = QFont(family)
    font.setPixelSize(px)
    font.setBold(bold)
    if bold:
        font.setVariableAxis(QFont.Tag('wght'), 700.0)
    font.setHintingPreference(QFont.HintingPreference.PreferFullHinting)
    font.setKerning(True)
    if spacing:
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing * px / size)
    return font


class _Outline:
    """The outline of one string at OUTLINE_SIZE and the font's unscaled metrics (cached)."""
    __slots__ = ('path', 'advance', 'ascent', 'descent')

    def __init__(self, family: str, bold: bool, text: str, spacing_em: float):
        font = QFont(family)
        font.setPixelSize(OUTLINE_SIZE)
        font.setBold(bold)
        if bold:
            # a variable font registered from a file may expose only its Regular instance (the own Qt build): ask for the weight axis
            font.setVariableAxis(QFont.Tag('wght'), 700.0)
        font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        font.setKerning(True)
        if spacing_em:
            font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing_em * OUTLINE_SIZE)
        self.path = QPainterPath()
        self.path.addText(0, 0, font, text)
        metrics = QFontMetricsF(font)
        self.advance = metrics.horizontalAdvance(text) / OUTLINE_SIZE
        self.ascent = metrics.ascent() / OUTLINE_SIZE
        self.descent = metrics.descent() / OUTLINE_SIZE


_outlines: dict = {}


def _outline(family: str, bold: bool, text: str, spacing_em: float) -> _Outline:
    key = (family, bold, text, round(spacing_em, 4))
    found = _outlines.get(key)
    if found is None:
        if len(_outlines) > 512:
            _outlines.clear()
        found = _outlines[key] = _Outline(family, bold, text, spacing_em)
    return found


@QmlElement
class VectorText(QQuickPaintedItem):
    """Text as scaled outlines. The item is as wide as the advance and as high as ascent plus descent (whole pixels, grown to the
    outline's bounds, so accents are not cut); `baselineOffset` is the whole-pixel distance from the top to the baseline.

    Placement, all optional: `textX` sets x so the text origin is at that real coordinate (the fractional part is drawn inside the
    item, the item itself stays on a whole pixel); `lineTop` + `lineHeight` set y from a CSS line box (Blink's baseline rule);
    `baselineY` sets y from a real baseline coordinate (rounded to a whole pixel)."""

    textChanged = Signal()
    pixelSizeFChanged = Signal()
    colorChanged = Signal()
    boldChanged = Signal()
    letterSpacingChanged = Signal()
    familyChanged = Signal()
    fontFileChanged = Signal()
    shadowBlurChanged = Signal()
    textXChanged = Signal()
    baselineYChanged = Signal()
    lineTopChanged = Signal()
    lineHeightChanged = Signal()
    metricsChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = ''
        self._size = 16.0
        self._color = QColor('white')
        self._bold = False
        self._spacing = 0.0
        self._family = 'DejaVu Sans'
        self._font_file = ''
        self._shadow = 0.0
        self._pad = 0
        self._text_x = math.nan
        self._baseline_y = math.nan
        self._line_top = math.nan
        self._line_height = 0.0
        self._frac_x = 0.0
        self._base = 0              # whole-pixel baseline inside the item
        self._advance = 0.0
        self._ascent = 0
        self._descent = 0
        self._outline = None
        self._hinted = False
        self.setAntialiasing(True)
        self._relayout()

    # ---- properties
    def _get_text(self):
        return self._text

    def _set_text(self, value):
        value = str(value)[:MAX_TEXT]
        if value != self._text:
            self._text = value
            self.textChanged.emit()
            self._relayout()

    text = Property(str, _get_text, _set_text, notify=textChanged)

    def _get_size(self):
        return self._size

    def _set_size(self, value):
        value = min(MAX_SIZE, max(MIN_SIZE, float(value)))
        if value != self._size:
            self._size = value
            self.pixelSizeFChanged.emit()
            self._relayout()

    pixelSizeF = Property(float, _get_size, _set_size, notify=pixelSizeFChanged)

    def _get_color(self):
        return self._color

    def _set_color(self, value):
        value = QColor(value)
        if value != self._color:
            self._color = value
            self.colorChanged.emit()
            self.update()

    color = Property(QColor, _get_color, _set_color, notify=colorChanged)

    def _get_bold(self):
        return self._bold

    def _set_bold(self, value):
        if bool(value) != self._bold:
            self._bold = bool(value)
            self.boldChanged.emit()
            self._relayout()

    bold = Property(bool, _get_bold, _set_bold, notify=boldChanged)

    def _get_spacing(self):
        return self._spacing

    def _set_spacing(self, value):
        value = min(self._size * 4, max(-self._size, float(value)))
        if value != self._spacing:
            self._spacing = value
            self.letterSpacingChanged.emit()
            self._relayout()

    letterSpacing = Property(float, _get_spacing, _set_spacing, notify=letterSpacingChanged)

    def _get_family(self):
        return self._family

    def _set_family(self, value):
        if str(value) != self._family:
            self._family = str(value)
            self.familyChanged.emit()
            self._relayout()

    family = Property(str, _get_family, _set_family, notify=familyChanged)

    def _get_font_file(self):
        return self._font_file

    def _set_font_file(self, value):
        """A font file (path or file: URL) added to the application; its family replaces `family`."""
        value = str(value)
        if value.startswith('file://'):
            value = value[7:]
        if value != self._font_file:
            self._font_file = value
            family = register_font(value) if value else ''
            if family:
                self._family = family
                self.familyChanged.emit()
            self.fontFileChanged.emit()
            self._relayout()

    fontFile = Property(str, _get_font_file, _set_font_file, notify=fontFileChanged)

    def _get_shadow(self):
        return self._shadow

    def _set_shadow(self, value):
        value = min(64.0, max(0.0, float(value)))
        if value != self._shadow:
            self._shadow = value
            self.shadowBlurChanged.emit()
            self._relayout()

    shadowBlur = Property(float, _get_shadow, _set_shadow, notify=shadowBlurChanged)

    def _get_text_x(self):
        return self._text_x

    def _set_text_x(self, value):
        value = float(value)
        if not (value == self._text_x or (math.isnan(value) and math.isnan(self._text_x))):
            self._text_x = value
            self.textXChanged.emit()
            self._relayout()

    textX = Property(float, _get_text_x, _set_text_x, notify=textXChanged)

    def _get_baseline_y(self):
        return self._baseline_y

    def _set_baseline_y(self, value):
        value = float(value)
        if not (value == self._baseline_y or (math.isnan(value) and math.isnan(self._baseline_y))):
            self._baseline_y = value
            self.baselineYChanged.emit()
            self._relayout()

    baselineY = Property(float, _get_baseline_y, _set_baseline_y, notify=baselineYChanged)

    def _get_line_top(self):
        return self._line_top

    def _set_line_top(self, value):
        value = float(value)
        if not (value == self._line_top or (math.isnan(value) and math.isnan(self._line_top))):
            self._line_top = value
            self.lineTopChanged.emit()
            self._relayout()

    lineTop = Property(float, _get_line_top, _set_line_top, notify=lineTopChanged)

    def _get_line_height(self):
        return self._line_height

    def _set_line_height(self, value):
        value = max(0.0, float(value))
        if value != self._line_height:
            self._line_height = value
            self.lineHeightChanged.emit()
            self._relayout()

    lineHeight = Property(float, _get_line_height, _set_line_height, notify=lineHeightChanged)

    def _get_advance(self):
        return self._advance

    advance = Property(float, _get_advance, notify=metricsChanged)

    def _get_ascent(self):
        return self._ascent

    ascent = Property(int, _get_ascent, notify=metricsChanged)

    def _get_descent(self):
        return self._descent

    descent = Property(int, _get_descent, notify=metricsChanged)

    # ---- layout and painting
    def _relayout(self):
        outline = _outline(self._family, self._bold, self._text, self._spacing / self._size)
        self._outline = outline
        self._hinted = is_small(self._size, self._shadow)
        k = whole_size(self._size) if self._hinted else self._size
        if self._hinted:
            advance = QFontMetricsF(hinted_font(self._family, self._bold, self._size, self._spacing)).horizontalAdvance(self._text)
            release_freetype_env()
        else:
            advance = outline.advance * k
        ascent = round_half_up(outline.ascent * k)
        descent = round_half_up(outline.descent * k)
        bounds = outline.path.boundingRect()
        pad = math.ceil(3 * self._shadow)       # room for the blur of a shadow copy
        self._pad = pad
        above = pad + (max(ascent, math.ceil(-bounds.top() * k / OUTLINE_SIZE)) if bounds.isValid() else ascent)
        below = pad + (max(descent, math.ceil(bounds.bottom() * k / OUTLINE_SIZE)) if bounds.isValid() else descent)
        frac = 0.0
        if math.isfinite(self._text_x):
            if self._hinted:                    # glyphs sit on whole pixels
                self.setX(round_half_up(self._text_x) - pad)
            else:
                frac = self._text_x - math.floor(self._text_x)
                self.setX(math.floor(self._text_x) - pad)
        self._frac_x = frac
        width = math.ceil(advance + frac + 2) + 2 * pad
        if (advance, ascent, descent) != (self._advance, self._ascent, self._descent):
            self._advance, self._ascent, self._descent = advance, ascent, descent
            self.metricsChanged.emit()
        self._base = above
        self.setBaselineOffset(above)
        self.setImplicitWidth(width)
        self.setImplicitHeight(above + below)
        if self.width() != width or self.height() != above + below:
            self.setWidth(width)
            self.setHeight(above + below)
        if self._line_height > 0 and math.isfinite(self._line_top):
            self.setY(line_baseline(self._line_top, self._line_height, ascent, descent) - above)
        elif math.isfinite(self._baseline_y):
            self.setY(round_half_up(self._baseline_y) - above)
        self.update()

    def paint(self, painter: QPainter):
        outline = self._outline
        if outline is None or not self._text:
            return
        if self._hinted:
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            painter.setFont(hinted_font(self._family, self._bold, self._size, self._spacing))
            painter.setPen(self._color)
            painter.drawText(QPointF(self._pad, self._base), self._text)
            return
        transform = QTransform()
        transform.translate(self._frac_x + self._pad, self._base)
        # the outline is in OUTLINE_SIZE pixels: scale it to the target size
        transform.scale(self._size / OUTLINE_SIZE, self._size / OUTLINE_SIZE)
        if self._shadow > 0:
            self._paint_shadow(painter, transform)
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._color)
        painter.setTransform(transform)
        painter.drawPath(outline.path)

    def _paint_shadow(self, painter: QPainter, transform: QTransform):
        """Only the blurred copy of the text (CSS `text-shadow: 0 0 Npx`, N = twice the gaussian sigma), in `color`. The mask is
        blurred once with Pillow; the caller animates `opacity`, which costs nothing per frame."""
        from PIL import Image, ImageFilter
        width, height = max(1, int(self.width())), max(1, int(self.height()))
        mask = QImage(width, height, QImage.Format.Format_Grayscale8)
        mask.fill(0)
        inner = QPainter(mask)
        inner.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        inner.setPen(Qt.PenStyle.NoPen)
        inner.setBrush(QColor(255, 255, 255))
        inner.setTransform(transform)
        inner.drawPath(self._outline.path)
        inner.end()
        gray = Image.frombuffer('L', (width, height), bytes(mask.constBits()), 'raw', 'L', mask.bytesPerLine(), 1)
        alpha = gray.filter(ImageFilter.GaussianBlur(self._shadow))
        colored = Image.new('RGBA', (width, height), (self._color.red(), self._color.green(), self._color.blue(), 0))
        colored.putalpha(alpha)
        picture = QImage(colored.tobytes(), width, height, 4 * width, QImage.Format.Format_RGBA8888).copy()
        painter.drawImage(0, 0, picture)


@QmlElement
class RingItem(QQuickPaintedItem):
    """A ring of `ringWidth` pixels inside the item's square, `color` all round except the bottom quarter, which is `accent`
    (a CSS `border` of a circle with a different `border-bottom-color`: the colours meet on the diagonals). Turned with `rotation`."""

    colorChanged = Signal()
    accentChanged = Signal()
    ringWidthChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._color = QColor('white')
        self._accent = QColor('#FF3D00')
        self._ring = 1.0
        self.setAntialiasing(True)

    def _get_color(self):
        return self._color

    def _set_color(self, value):
        value = QColor(value)
        if value != self._color:
            self._color = value
            self.colorChanged.emit()
            self.update()

    color = Property(QColor, _get_color, _set_color, notify=colorChanged)

    def _get_accent(self):
        return self._accent

    def _set_accent(self, value):
        value = QColor(value)
        if value != self._accent:
            self._accent = value
            self.accentChanged.emit()
            self.update()

    accent = Property(QColor, _get_accent, _set_accent, notify=accentChanged)

    def _get_ring(self):
        return self._ring

    def _set_ring(self, value):
        value = max(0.0, float(value))
        if value != self._ring:
            self._ring = value
            self.ringWidthChanged.emit()
            self.update()

    ringWidth = Property(float, _get_ring, _set_ring, notify=ringWidthChanged)

    def paint(self, painter: QPainter):
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(0)
        ring = QPainterPath()
        ring.addEllipse(QRectF(0, 0, w, h))
        inner = QPainterPath()
        inner.addEllipse(QRectF(self._ring, self._ring, w - 2 * self._ring, h - 2 * self._ring))
        ring = ring.subtracted(inner)
        painter.fillPath(ring, self._color)
        wedge = QPainterPath()
        wedge.moveTo(w / 2, h / 2)
        wedge.lineTo(w / 2 - w, h / 2 + h)
        wedge.lineTo(w / 2 + w, h / 2 + h)
        wedge.closeSubpath()
        painter.fillPath(ring.intersected(wedge), self._accent)


@QmlElement
class TextMetrics(QObject):
    """Measures strings for layout code in QML (`TextMetrics { id: metrics }`, then `metrics.advance(text, family, bold, size)`):
    the same outlines and rounding VectorText draws with."""

    @Slot(str, str, bool, float, result=float)
    def advance(self, text, family, bold, size):
        size = min(MAX_SIZE, max(MIN_SIZE, size))
        text = str(text)[:MAX_TEXT]
        if is_small(size):
            width = QFontMetricsF(hinted_font(family, bold, size)).horizontalAdvance(text)
            release_freetype_env()
            return width
        return _outline(family, bold, text, 0.0).advance * size

    @Slot(str, bool, float, result=int)
    def ascent(self, family, bold, size):
        size = min(MAX_SIZE, max(MIN_SIZE, size))
        return round_half_up(_outline(family, bold, 'x', 0.0).ascent * (whole_size(size) if is_small(size) else size))

    @Slot(str, bool, float, result=int)
    def descent(self, family, bold, size):
        size = min(MAX_SIZE, max(MIN_SIZE, size))
        return round_half_up(_outline(family, bold, 'x', 0.0).descent * (whole_size(size) if is_small(size) else size))

    @Slot(str, result=str)
    def registerFont(self, path):
        """Adds a font file (path or file: URL) to the application; returns its family name ('' when it cannot be loaded)."""
        return register_font(path[7:] if path.startswith('file://') else path)


__all__ = ['release_freetype_env', 'is_small', 'whole_size', 'hinted_font', 'VectorText', 'RingItem', 'TextMetrics', 'register_font', 'line_baseline', 'round_half_up']
