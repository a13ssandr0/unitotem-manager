"""Pure geometry and rules of the native stage: window layout (area, pane tree), ticker placement, zoom, touch shield.

Ported from the page of the earlier viewer (`sanitizeArea`, `sanitizeTree`, `layoutRects`, the screensaver shield) and
`manager/utils/models/layout.py`. No Qt here: everything is plain data and pure functions, driven by a clock when needed.
Nothing here throws on bad input: a layout comes from a file, a web page or another machine, and a screen must stay usable.
"""
from __future__ import annotations

import math
import re
from typing import Optional

MAX_LEAVES = 8          # panes in one window
MAX_DEPTH = 4           # splits on the longest path from the root to a pane
MIN_AREA = 5.0          # smallest width / height of the content rectangle, percent of the window
RATIO_MIN, RATIO_MAX = 0.1, 0.9
DEFAULT_MARGIN = 'rgb(0,0,0)'
ZOOM_MIN, ZOOM_MAX = 0.25, 5.0
WEB_LOAD_MS = 10000     # longest wait for a web page to load before it is shown anyway
SHIELD_GRACE_S = 0.4    # the shield outlives the touch that ended the screensaver by this long
SHIELD_LIMIT_S = 1.5    # ... and never longer than this, however long a finger stays down

_MARGIN_RE = re.compile(r'(#[0-9a-fA-F]{3,8}|rgba?\([0-9 ,.%]{5,40}\))')

Rect = tuple[float, float, float, float]


def number(value, default: float) -> float:
    """A finite number from whatever was sent, else `default` (JavaScript `num()` of the page: null and '' are not numbers)."""
    if isinstance(value, bool) or value is None or value == '':
        return default
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if math.isfinite(result) else default


def clamp(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))


def clamp_zoom(value) -> float:
    """Zoom of a web page, 0.25..5; anything that is not a number is 1."""
    return clamp(number(value, 1.0), ZOOM_MIN, ZOOM_MAX)


def sanitize_area(area) -> dict:
    """The content rectangle (percent of the window) clamped to at least 5 % each way and inside the window, and a plain margin colour."""
    area = area if isinstance(area, dict) else {}
    width = clamp(number(area.get('width'), 100), MIN_AREA, 100)
    height = clamp(number(area.get('height'), 100), MIN_AREA, 100)
    colour = area.get('margin_color')
    colour = colour.strip() if isinstance(colour, str) and _MARGIN_RE.fullmatch(colour.strip()) else DEFAULT_MARGIN
    return {'left': clamp(number(area.get('left'), 0), 0, 100 - width), 'top': clamp(number(area.get('top'), 0), 0, 100 - height),
            'width': width, 'height': height, 'margin_color': colour}


def sanitize_tree(tree) -> Optional[dict]:
    """The pane tree as it should be, or None if it is not one (duplicate ids, more than 8 panes, deeper than 4 splits, bad nodes)."""
    seen: set[int] = set()

    def walk(node, depth):
        if not isinstance(node, dict) or depth > MAX_DEPTH or len(seen) > MAX_LEAVES:
            return None
        kind = node.get('kind')
        if kind == 'leaf':
            ident = node.get('id')
            if isinstance(ident, float) and ident.is_integer():       # a number that went through QML or JSON as a double
                ident = int(ident)
            if isinstance(ident, bool) or not isinstance(ident, int) or ident < 1 or ident in seen:
                return None
            seen.add(ident)
            return {'kind': 'leaf', 'id': ident}
        if kind != 'split' or node.get('dir') not in ('h', 'v'):
            return None
        first, second = walk(node.get('a'), depth + 1), walk(node.get('b'), depth + 1)
        if first is None or second is None:
            return None
        return {'kind': 'split', 'dir': node['dir'], 'ratio': clamp(number(node.get('ratio'), 0.5), RATIO_MIN, RATIO_MAX),
                'a': first, 'b': second}

    clean = walk(tree, 0)
    return clean if clean is not None and len(seen) <= MAX_LEAVES else None


def layout_rects(node, x: float = 0.0, y: float = 0.0, w: float = 100.0, h: float = 100.0,
                 out: Optional[dict] = None) -> dict[int, Rect]:
    """Leaf id -> (left, top, width, height), percent of the panes' box, in tree order."""
    out = {} if out is None else out
    if node['kind'] == 'leaf':
        out[node['id']] = (x, y, w, h)
    elif node['dir'] == 'h':
        wa = w * node['ratio']
        layout_rects(node['a'], x, y, wa, h, out)
        layout_rects(node['b'], x + wa, y, w - wa, h, out)
    else:
        ha = h * node['ratio']
        layout_rects(node['a'], x, y, w, ha, out)
        layout_rects(node['b'], x, y + ha, w, h - ha, out)
    return out


def snap(position: float, size: float) -> tuple[int, int]:
    """Pixel position and size of an edge pair: both edges rounded to the nearest pixel (half up), as Chromium snaps a layout box when
    painting, so neighbouring panes never leave a gap or overlap and the geometry equals the page's."""
    start = math.floor(position + 0.5)
    return start, math.floor(position + size + 0.5) - start


def pixel_rect(rect: Rect, width: float, height: float, origin: tuple[float, float] = (0.0, 0.0)) -> tuple[int, int, int, int]:
    """A percent rectangle of a box of `width` x `height` pixels at pixel `origin`, snapped to pixels: (x, y, w, h)."""
    x, w = snap(origin[0] + rect[0] * width / 100, rect[2] * width / 100)
    y, h = snap(origin[1] + rect[1] * height / 100, rect[3] * height / 100)
    return x, y, w, h


def ticker_geometry(mode: str, position: str, bar: float, width: float, height: float) -> tuple[Rect, Rect]:
    """(panes box, ticker box) inside the content area of `width` x `height` pixels, as (x, y, w, h) pixels.

    mode 'off' | 'overlay' (over the panes) | 'reserve' (the panes make room); position 'top' | 'bottom'; `bar` is the bar height in
    pixels (0 when nothing is selected and no clock is shown: the ticker has no box). Same rules as the CSS of `#area`."""
    bar = clamp(number(bar, 0), 0, height)
    if mode not in ('overlay', 'reserve') or bar <= 0:
        return (0.0, 0.0, width, height), (0.0, 0.0, 0.0, 0.0)
    top = position == 'top'
    ticker = (0.0, 0.0 if top else height - bar, width, bar)
    if mode == 'overlay':
        return (0.0, 0.0, width, height), ticker
    return (0.0, bar if top else 0.0, width, height - bar), ticker


def pane_pixels(rect: Rect, area: dict, mode: str, position: str, bar: float,
                width: float, height: float) -> tuple[int, int, int, int]:
    """The pixel rectangle of a pane in the window: `rect` is its percent rectangle of the panes' box (`layout_rects`), `area` the sanitised
    content rectangle, the ticker as in `ticker_geometry`. Both edges of every box are snapped, never a size alone."""
    ax, ay = area['left'] * width / 100, area['top'] * height / 100
    aw, ah = area['width'] * width / 100, area['height'] * height / 100
    (bx, by, bw, bh), _ = ticker_geometry(mode, position, bar, aw, ah)
    return pixel_rect(rect, bw, bh, (ax + bx, ay + by))


def ticker_pixels(area: dict, mode: str, position: str, bar: float, width: float, height: float) -> tuple[int, int, int, int]:
    """The pixel rectangle of the ticker bar in the window (zero size when it has none)."""
    ax, ay = area['left'] * width / 100, area['top'] * height / 100
    aw, ah = area['width'] * width / 100, area['height'] * height / 100
    _, (tx, ty, tw, th) = ticker_geometry(mode, position, bar, aw, ah)
    x, w = snap(ax + tx, tw)
    y, h = snap(ay + ty, th)
    return x, y, w, h


_FUNC_RE = re.compile(r'(rgba?)\(([^)]*)\)')


def css_to_qt_color(value: str) -> str:
    """A margin colour (`#rgb`, `#rgba`, `#rrggbb`, `#rrggbbaa`, `rgb()`, `rgba()`) as a Qt colour string (`#rrggbb` or `#aarrggbb`)."""
    value = (value or '').strip()
    if value.startswith('#'):
        digits = value[1:]
        if len(digits) in (3, 4):
            digits = ''.join(c * 2 for c in digits)
        if len(digits) == 6 and re.fullmatch(r'[0-9a-fA-F]{6}', digits):
            return '#' + digits.lower()
        if len(digits) == 8 and re.fullmatch(r'[0-9a-fA-F]{8}', digits):
            return f'#{digits[6:]}{digits[:6]}'.lower()      # CSS #rrggbbaa -> Qt #aarrggbb
        return '#000000'
    match = _FUNC_RE.fullmatch(value)
    if not match:
        return '#000000'
    parts = [p.strip() for p in match.group(2).split(',')]
    if len(parts) not in (3, 4):
        return '#000000'

    def channel(text: str) -> int:
        percent = text.endswith('%')
        raw = number(text[:-1] if percent else text, 0.0)
        return math.floor(clamp(raw * 255 / 100 if percent else raw, 0, 255) + 0.5)

    red, green, blue = (channel(p) for p in parts[:3])
    alpha = 255
    if len(parts) == 4:
        text = parts[3]
        raw = number(text[:-1], 1.0) / 100 if text.endswith('%') else number(text, 1.0)
        alpha = math.floor(clamp(raw, 0, 1) * 255 + 0.5)
    return f'#{red:02x}{green:02x}{blue:02x}' if alpha == 255 else f'#{alpha:02x}{red:02x}{green:02x}{blue:02x}'


class Shield:
    """The screensaver of an interactive window and the shield that swallows the touch ending it (port of `applySaver`, `showSaver`,
    `onShield` of the page). Driven by a clock the caller supplies (seconds, any monotonic origin): nothing here sleeps.

    `on`: a home page is the base layer and the playlist is an overlay hidden until the window has been idle; `up`: the
    overlay (screensaver) is showing. While it is up the shield covers the window; the first touch ends it and is swallowed, and the
    shield stays 400 ms after the last event of that touch (1.5 s at most, however long a finger stays down)."""

    def __init__(self):
        self.on = False
        self.up = False
        self.home_url = ''
        self._grace = False
        self._until = 0.0
        self._limit = 0.0

    def configure(self, enabled: bool, home_url: str) -> None:
        """`applySaver`: enabled with a home page turns the layer on (screensaver down); otherwise everything is off."""
        if enabled and home_url:
            self.on, self.up, self.home_url = True, False, home_url
        else:
            self.on = self.up = self._grace = False
            self.home_url = ''

    def show(self, something_to_play: bool) -> bool:
        """`showSaver`: raises the screensaver when it is on and idle and some pane has something to play. Returns whether it is up now."""
        if not self.on or self.up or not something_to_play:
            return False
        self.up = True
        return True

    def stage_visible(self) -> bool:
        """Whether the playlist may play: without a home page it always may, with one only under the screensaver."""
        return not self.on or self.up

    def active(self, now: float) -> bool:
        """Whether the shield covers the window now."""
        self.expire(now)
        return self.up or self._grace

    def event(self, ends: bool, now: float) -> bool:
        """Something touched the shield (or a key was pressed). `ends`: a press, which ends the screensaver. Returns True when this
        event dismissed it (the caller reports `dismissed` to the manager). The event never goes further."""
        self.expire(now)
        dismissed = False
        if self.up and ends:
            self.up = False
            self._grace = True
            self._limit = now + SHIELD_LIMIT_S
            dismissed = True
        if self._grace:
            self._until = min(now + SHIELD_GRACE_S, self._limit)
        return dismissed

    def expire(self, now: float) -> None:
        if self._grace and now >= min(self._until, self._limit):
            self._grace = False

    def next_deadline(self) -> Optional[float]:
        return min(self._until, self._limit) if self._grace else None
