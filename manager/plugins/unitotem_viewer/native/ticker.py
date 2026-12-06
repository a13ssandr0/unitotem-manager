"""RSS bar of the native viewer: the logic of `webui/src/ticker-core.js` (template language, time formats, selection,
geometry) in Python, the page layout of the crawl and the renderer that draws pages and the clock.

- `parse_template(text)` / `render_item(parsed, item, locale)`: Rich-style markup plus `{field:spec}` fields. Feed text is
  only ever put into a segment as text: it is never parsed as markup. Colours are validated, never passed through.
- `format_time(dt, spec, locale)`: LDML patterns (`HH:mm`) or strftime ones (`%H:%M`), names from the locale's CLDR data (QLocale).
- `select_items`, `next_expiry`, `resume_index`: which headlines the bar shows, when that can change, where a lane goes on.
- `font_px`, `bar_height`, `effective_rows`: geometry, the same rules and rounding as the page.
- `TickerEngine` (QML type `TickerEngine`, module `UniTotem.Native 1.0`): plans the crawl (pages chained in one stream, a
  linear function of time), renders pages and the clock into QImage tiles drawn by `TickerTile`; `qml/Ticker.qml` moves them.
"""
from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import (Property, QAbstractListModel, QDateTime, QLocale, QModelIndex, QObject, QRectF, QRunnable, Qt,
                            QThreadPool, QTimer, Signal, Slot)
from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QFont, QGlyphRun, QImage, QPainter, QRawFont, QTextLayout, QTransform
from PySide6.QtQml import QmlElement
from PySide6.QtQuick import QQuickItem, QSGSimpleTextureNode, QSGTexture

from .textitem import OUTLINE_SIZE, _Outline, line_baseline, register_font, round_half_up

QML_IMPORT_NAME = 'UniTotem.Native'
QML_IMPORT_MAJOR_VERSION = 1

# ── colours ──────────────────────────────────────────────────────────────────

# The 16 colours of the standard terminal palette, xterm's order: what color(0)..color(15) mean. Plain names are CSS's,
# only the bright_* names come from this table.
_ANSI16 = ['#000000', '#800000', '#008000', '#808000', '#000080', '#800080', '#008080', '#c0c0c0',
           '#808080', '#ff0000', '#00ff00', '#ffff00', '#0000ff', '#ff00ff', '#00ffff', '#ffffff']
_ANSI_NAMES = ['black', 'red', 'green', 'yellow', 'blue', 'magenta', 'cyan', 'white']
_BRIGHT = {f'bright_{n}': _ANSI16[8 + i] for i, n in enumerate(_ANSI_NAMES)}

_CSS_NAMES = frozenset((
    'black white red green blue yellow cyan magenta aliceblue antiquewhite aqua aquamarine azure beige bisque '
    'blanchedalmond blueviolet brown burlywood cadetblue chartreuse chocolate coral cornflowerblue cornsilk crimson '
    'darkblue darkcyan darkgoldenrod darkgray darkgreen darkgrey darkkhaki darkmagenta darkolivegreen darkorange '
    'darkorchid darkred darksalmon darkseagreen darkslateblue darkslategray darkslategrey darkturquoise darkviolet '
    'deeppink deepskyblue dimgray dimgrey dodgerblue firebrick floralwhite forestgreen fuchsia gainsboro ghostwhite '
    'gold goldenrod gray grey greenyellow honeydew hotpink indianred indigo ivory khaki lavender lavenderblush '
    'lawngreen lemonchiffon lightblue lightcoral lightcyan lightgoldenrodyellow lightgray lightgreen lightgrey '
    'lightpink lightsalmon lightseagreen lightskyblue lightslategray lightslategrey lightsteelblue lightyellow lime '
    'limegreen linen maroon mediumaquamarine mediumblue mediumorchid mediumpurple mediumseagreen mediumslateblue '
    'mediumspringgreen mediumturquoise mediumvioletred midnightblue mintcream mistyrose moccasin navajowhite navy '
    'oldlace olive olivedrab orange orangered orchid palegoldenrod palegreen paleturquoise palevioletred papayawhip '
    'peachpuff peru pink plum powderblue purple rebeccapurple rosybrown royalblue saddlebrown salmon sandybrown '
    'seagreen seashell sienna silver skyblue slateblue slategray slategrey snow springgreen steelblue tan teal '
    'thistle tomato turquoise violet wheat whitesmoke yellowgreen transparent').split())

_XTERM_LEVELS = (0, 95, 135, 175, 215, 255)

_HEX_RE = re.compile(r'#(?:[0-9a-f]{3}|[0-9a-f]{6})', re.ASCII)
_RGB_RE = re.compile(r'rgb\(\s*([0-9]{1,3})\s*,\s*([0-9]{1,3})\s*,\s*([0-9]{1,3})\s*\)', re.ASCII)
_COLOR_N_RE = re.compile(r'color\(\s*([0-9]{1,3})\s*\)', re.ASCII)


def parse_color(word: str) -> Optional[str]:
    """The CSS colour for a Rich colour word, or None when it is not one (only a hex colour, rgb() or a CSS name)."""
    w = word.strip().lower()
    if w in _BRIGHT:
        return _BRIGHT[w]
    if w in _CSS_NAMES:
        return w
    if _HEX_RE.fullmatch(w):
        return w
    m = _RGB_RE.fullmatch(w)
    if m and all(int(g) <= 255 for g in m.groups()):
        return f'rgb({int(m[1])},{int(m[2])},{int(m[3])})'
    m = _COLOR_N_RE.fullmatch(w)
    if m and int(m[1]) <= 255:
        n = int(m[1])
        if n < 16:
            return _ANSI16[n]
        if n >= 232:
            g = 8 + (n - 232) * 10
            return f'rgb({g},{g},{g})'
        c = n - 16
        return f'rgb({_XTERM_LEVELS[c // 36]},{_XTERM_LEVELS[(c // 6) % 6]},{_XTERM_LEVELS[c % 6]})'
    return None


_NUM = r'([+-]?[0-9]*\.?[0-9]+)'
_FN_RE = re.compile(r'(rgba?|hsla?)\(\s*([^()]*?)\s*\)', re.ASCII | re.IGNORECASE)


def _hue(h: float, s: float, light: float) -> tuple[float, float, float]:
    h = (h % 360) / 360

    def chan(p: float, q: float, t: float) -> float:
        t %= 1
        if t < 1 / 6:
            return p + (q - p) * 6 * t
        if t < 1 / 2:
            return q
        if t < 2 / 3:
            return p + (q - p) * (2 / 3 - t) * 6
        return p

    q = light * (1 + s) if light < 0.5 else light + s - light * s
    p = 2 * light - q
    return chan(p, q, h + 1 / 3), chan(p, q, h), chan(p, q, h - 1 / 3)


def css_rgba(value: str) -> tuple[int, int, int, float]:
    """A CSS colour as (r, g, b, alpha 0..1): hex (3, 4, 6, 8 digits), rgb/rgba/hsl/hsla with commas or spaces, names.
    Anything else is transparent black: the manager refuses such colours before they get here."""
    v = value.strip().lower()
    if v.startswith('#') and re.fullmatch(r'#[0-9a-f]+', v, re.ASCII) and len(v) in (4, 5, 7, 9):
        h = v[1:]
        if len(h) in (3, 4):
            h = ''.join(c * 2 for c in h)
        a = int(h[6:8], 16) / 255 if len(h) == 8 else 1.0
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a
    m = _FN_RE.fullmatch(v)
    if m:
        kind, body = m[1], m[2]
        parts = [p for p in re.split(r'[\s,/]+', body) if p]
        if len(parts) in (3, 4):
            def num(p: str, scale: float) -> float:
                try:
                    return float(p[:-1]) / 100 * scale if p.endswith('%') else float(p)
                except ValueError:
                    return 0.0
            alpha = max(0.0, min(1.0, num(parts[3], 1.0))) if len(parts) == 4 else 1.0
            if kind.startswith('rgb'):
                c = [max(0, min(255, round(num(p, 255)))) for p in parts[:3]]
                return c[0], c[1], c[2], alpha
            hue = float(parts[0].removesuffix('deg')) if re.fullmatch(r'[+-]?[0-9.]+(deg)?', parts[0]) else 0.0
            s = max(0.0, min(1.0, num(parts[1], 100) / 100))
            light = max(0.0, min(1.0, num(parts[2], 100) / 100))
            r, g, b = _hue(hue, s, light)
            return round(r * 255), round(g * 255), round(b * 255), alpha
    if v in _CSS_NAMES:
        if v == 'transparent':
            return 0, 0, 0, 0.0
        if v == 'rebeccapurple':   # CSS Color 4, missing from Qt's SVG name table
            return 102, 51, 153, 1.0
        c = QColor(v)
        if c.isValid():
            return c.red(), c.green(), c.blue(), 1.0
    return 0, 0, 0, 0.0


# ── styles ───────────────────────────────────────────────────────────────────

_FLAGS = {
    'bold': 'bold', 'b': 'bold', 'dim': 'dim', 'd': 'dim', 'italic': 'italic', 'i': 'italic', 'underline': 'underline',
    'u': 'underline', 'strike': 'strike', 's': 'strike', 'strikethrough': 'strike', 'reverse': 'reverse',
    'r': 'reverse', 'overline': 'overline', 'o': 'overline',
}


class MarkupError(Exception):
    """A template the language does not accept; the message says what is wrong and where."""


def _parse_style(text: str) -> dict:
    """`bold red on blue` -> {bold: True, color: 'red', bg: 'blue'}; MarkupError on a word it does not know."""
    words = text.strip().split()
    style: dict = {}
    i = 0
    while i < len(words):
        word = words[i].lower()
        if word == 'not':
            i += 1
            flag = _FLAGS.get((words[i] if i < len(words) else '').lower())
            if not flag:
                raise MarkupError(f'"not" must be followed by a style such as bold (in [{text}])')
            style[flag] = False
        elif word == 'on':
            i += 1
            given = words[i] if i < len(words) else ''
            color = parse_color(given)
            if not color:
                raise MarkupError(f'unknown background colour "{given}" (in [{text}])')
            style['bg'] = color
        elif word in _FLAGS:
            style[_FLAGS[word]] = True
        else:
            color = parse_color(word)
            if not color:
                raise MarkupError(f'unknown style or colour "{words[i]}" (in [{text}])')
            style['color'] = color
        i += 1
    return style


def _merge_style(base: dict, add: dict) -> dict:
    """Style of a nested tag over the style outside it ('not bold' switches a flag off)."""
    out = dict(base)
    for k, v in add.items():
        if v is False:
            out.pop(k, None)
        else:
            out[k] = v
    return out


# ── text format specs of the fields ([[fill]<|>|^][width][.precision]) ──────

@dataclass(frozen=True)
class TextSpec:
    fill: str
    align: str
    width: int
    precision: Optional[int]


_SPEC_RE = re.compile(r'(?:(.)?([<>^]))?([0-9]+)?(?:\.([0-9]+))?s?', re.DOTALL)


def _parse_text_spec(spec: Optional[str]) -> Optional[TextSpec]:
    if not spec:
        return None
    m = _SPEC_RE.fullmatch(spec)
    if not m:
        raise MarkupError(f'invalid format spec "{spec}" (use [[fill]<|>|^][width][.precision], e.g. ">12" or ".80")')
    width = int(m[3]) if m[3] else 0
    precision = int(m[4]) if m[4] else None
    if width > 500 or (precision is not None and precision > 500):
        raise MarkupError(f'the format spec "{spec}" is too large')
    return TextSpec(m[1] if m[1] is not None else ' ', m[2] or '<', width, precision)


def _apply_text_spec(text: str, spec: Optional[TextSpec]) -> str:
    if not spec:
        return text
    chars = list(text)
    if spec.precision is not None and len(chars) > spec.precision:
        chars = chars[:spec.precision - 1] + ['…'] if spec.precision > 1 else chars[:spec.precision]
    pad = spec.width - len(chars)
    if pad > 0:
        fill = spec.fill
        if spec.align == '>':
            chars = list(fill * pad) + chars
        elif spec.align == '^':
            chars = list(fill * (pad // 2)) + chars + list(fill * (pad - pad // 2))
        else:
            chars = chars + list(fill * pad)
    return ''.join(chars)


_TITLE_RE = re.compile(r'(^|[\s\-"\'(“])([^\W\d_])')


def _title(t: str) -> str:
    return _TITLE_RE.sub(lambda m: m[1] + m[2].upper(), t.lower())


_CONVERSIONS: dict[str, Callable[[str], str]] = {
    's': lambda t: t,
    'u': lambda t: t.upper(),
    'l': lambda t: t.lower(),
    't': _title,
    'c': lambda t: t[:1].upper() + t[1:] if t else t,
}


# ── time ─────────────────────────────────────────────────────────────────────

_locale_cache: dict[str, QLocale] = {}
_default_locale = ''


def set_default_locale(tag: str) -> None:
    """The language of the viewer (SetLanguage): used when a bar has no locale of its own."""
    global _default_locale
    _default_locale = tag or ''


def qlocale(tag: str = '') -> QLocale:
    """QLocale of a BCP 47 tag; an unknown tag gives the viewer's locale, like Intl does."""
    tag = tag or _default_locale
    loc = _locale_cache.get(tag)
    if loc is None:
        loc = QLocale(tag) if tag else QLocale.system()
        if tag and loc.language() == QLocale.Language.C and tag.lower() not in ('c', 'und'):
            loc = QLocale.system()
        _locale_cache[tag] = loc
    return loc


def _month(loc: QLocale, d: datetime, n: int, context: bool = False) -> str:
    kind = (QLocale.FormatType.ShortFormat if n == 3 else QLocale.FormatType.LongFormat if n == 4
            else QLocale.FormatType.NarrowFormat)
    return loc.monthName(d.month, kind) if context else loc.standaloneMonthName(d.month, kind)


def _weekday(loc: QLocale, d: datetime, n: int, context: bool = False) -> str:
    kind = (QLocale.FormatType.ShortFormat if n <= 3 or n == 6 else QLocale.FormatType.LongFormat if n == 4
            else QLocale.FormatType.NarrowFormat)
    dow = d.isoweekday()
    return loc.dayName(dow, kind) if context else loc.standaloneDayName(dow, kind)


def _day_period(loc: QLocale, d: datetime) -> str:
    return loc.amText() if d.hour < 12 else loc.pmText()


def _p2(n: int) -> str:
    return f'{n:02d}'


def _pad(n: int, width: int) -> str:
    return str(n) if width == 1 else _p2(n)


# one LDML field letter run -> value; `ctx` selects the format forms of month and weekday names used inside a full date
_LDML: dict[str, Callable[[datetime, int, QLocale, bool], str]] = {
    'y': lambda d, n, loc, ctx: _p2(d.year % 100) if n == 2 else str(d.year).zfill(4 if n == 4 else 1),
    'M': lambda d, n, loc, ctx: (str(d.month) if n == 1 else _p2(d.month) if n == 2 else _month(loc, d, n, ctx)),
    'd': lambda d, n, loc, ctx: _pad(d.day, n),
    'E': lambda d, n, loc, ctx: _weekday(loc, d, n, ctx),
    'a': lambda d, n, loc, ctx: _day_period(loc, d),
    'H': lambda d, n, loc, ctx: _pad(d.hour, n),
    'h': lambda d, n, loc, ctx: _pad(d.hour % 12 or 12, n),
    'K': lambda d, n, loc, ctx: _pad(d.hour % 12, n),
    'k': lambda d, n, loc, ctx: _pad(d.hour or 24, n),
    'm': lambda d, n, loc, ctx: _pad(d.minute, n),
    's': lambda d, n, loc, ctx: _pad(d.second, n),
}
_LDML['L'] = _LDML['M']
_MAX_RUN = {'y': 4, 'M': 5, 'L': 5, 'd': 2, 'E': 6, 'a': 1, 'H': 2, 'h': 2, 'K': 2, 'k': 2, 'm': 2, 's': 2}

# a part is a literal string, a callable (strftime) or (letter, run length)
_Part = Any


def _compile_ldml(spec: str) -> list[_Part]:
    parts: list[_Part] = []
    i = 0
    while i < len(spec):
        ch = spec[i]
        if ch == "'":
            if spec[i + 1:i + 2] == "'":
                parts.append("'")
                i += 2
                continue
            j = i + 1
            lit = ''
            while True:
                if j >= len(spec):
                    raise MarkupError(f'unterminated quote in the time format "{spec}"')
                if spec[j] == "'":
                    if spec[j + 1:j + 2] == "'":
                        lit += "'"
                        j += 1
                    else:
                        break
                else:
                    lit += spec[j]
                j += 1
            parts.append(lit)
            i = j + 1
        elif re.fullmatch(r'[A-Za-z]', ch):
            n = 1
            while spec[i + n:i + n + 1] == ch:
                n += 1
            if ch not in _LDML:
                raise MarkupError(f'unsupported time field "{ch}" in "{spec}" (use y M d E a H h m s; quote text as \'text\')')
            if n > _MAX_RUN[ch]:
                raise MarkupError(f'too many "{ch}" in "{spec}"')
            parts.append((ch, n))
            i += n
        else:
            parts.append(ch)
            i += 1
    return parts


def _date_style(loc: QLocale, d: datetime, kind: QLocale.FormatType) -> str:
    return loc.toString(d.date(), kind)


_STRFTIME: dict[str, Callable[[datetime, QLocale], str]] = {
    'a': lambda d, l: _weekday(l, d, 3), 'A': lambda d, l: _weekday(l, d, 4),
    'b': lambda d, l: _month(l, d, 3), 'B': lambda d, l: _month(l, d, 4),
    'd': lambda d, l: _p2(d.day), 'e': lambda d, l: f'{d.day:2d}',
    'H': lambda d, l: _p2(d.hour), 'I': lambda d, l: _p2(d.hour % 12 or 12), 'm': lambda d, l: _p2(d.month),
    'M': lambda d, l: _p2(d.minute), 'S': lambda d, l: _p2(d.second), 'p': lambda d, l: _day_period(l, d),
    'y': lambda d, l: _p2(d.year % 100), 'Y': lambda d, l: str(d.year),
    'x': lambda d, l: l.toString(d.date(), QLocale.FormatType.ShortFormat),
    'X': lambda d, l: l.toString(d.time(), QLocale.FormatType.LongFormat),
    'c': lambda d, l: l.toString(d, QLocale.FormatType.ShortFormat), '%': lambda d, l: '%',
}
_STRFTIME_NOPAD: dict[str, Callable[[datetime, QLocale], str]] = {
    'd': lambda d, l: str(d.day), 'H': lambda d, l: str(d.hour), 'I': lambda d, l: str(d.hour % 12 or 12),
    'm': lambda d, l: str(d.month), 'M': lambda d, l: str(d.minute), 'S': lambda d, l: str(d.second),
}


def _compile_strftime(spec: str) -> list[_Part]:
    parts: list[_Part] = []
    i = 0
    while i < len(spec):
        if spec[i] != '%':
            parts.append(spec[i])
            i += 1
            continue
        i += 1
        ch = spec[i] if i < len(spec) else ''
        if ch == '-':
            i += 1
            ch = spec[i] if i < len(spec) else ''
            fn = _STRFTIME_NOPAD.get(ch)
        else:
            fn = _STRFTIME.get(ch)
        if not fn:
            raise MarkupError(f'unsupported strftime directive "%{ch}" in "{spec}"')
        parts.append(fn)
        i += 1
    return parts


class TimeFormat:
    """A compiled time format spec; `warnings` holds hints (MM is the month), `__call__(dt, locale_tag)` formats."""

    def __init__(self, parts: list[_Part], warnings: list[str], context_names: bool = False):
        self.parts = parts
        self.warnings = warnings
        self.context_names = context_names

    def __call__(self, d: datetime, locale: str = '') -> str:
        loc = qlocale(locale)
        out = []
        for p in self.parts:
            if isinstance(p, str):
                out.append(p)
            elif callable(p):
                out.append(p(d, loc))
            else:
                out.append(_LDML[p[0]](d, p[1], loc, self.context_names))
        return ''.join(out)


_MM_WARN = re.compile(r'[Hhk]+[^A-Za-z]{0,3}M{1,2}(?!M)')


def compile_time_format(spec: Optional[str]) -> TimeFormat:
    """Compiles a time format spec (LDML, or strftime when it holds a `%`); MarkupError when it is invalid."""
    text = spec or 'HH:mm'
    warnings: list[str] = []
    if '%' in text:
        return TimeFormat(_compile_strftime(text), warnings)
    parts = _compile_ldml(text)
    if _MM_WARN.search(re.sub(r"'[^']*'", '', text)):
        warnings.append(f'In "{text}", MM is the MONTH; minutes are mm (e.g. HH:mm)')
    return TimeFormat(parts, warnings)


def format_time(d: datetime, spec: Optional[str], locale: str = '') -> str:
    """One-off formatting, for tests and the clock."""
    return compile_time_format(spec)(d, locale)


# ── the template ─────────────────────────────────────────────────────────────

FIELDS = ('time', 'title', 'source', 'summary', 'link')
MAX_TEMPLATE = 500
MAX_FIELD_CHARS = 1000


@dataclass
class Parsed:
    tokens: list[dict]
    warnings: list[str] = field(default_factory=list)
    error: Optional[str] = None


def parse_template(source: Any) -> Parsed:
    """Parses a template. On an error `tokens` is the plain-title fallback and `error` says what is wrong and where, so a
    bad template never breaks the bar."""
    fallback = [{'t': 'field', 'name': 'title', 'conv': None, 'spec': None, 'fmt': None}]
    try:
        if not isinstance(source, str) or not source.strip():
            raise MarkupError('the template is empty')
        if len(source) > MAX_TEMPLATE:
            raise MarkupError(f'the template is longer than {MAX_TEMPLATE} characters')
        tokens, warnings = _tokenize(source)
        return Parsed(tokens, warnings, None)
    except MarkupError as e:
        return Parsed(fallback, [], str(e))


_TAG_START = re.compile(r'[a-zA-Z#/@]')
_FIELD_RE = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)(?:!([A-Za-z]))?(?::([\s\S]*))?', re.ASCII)


def _canonical(style: dict) -> str:
    return json.dumps(sorted(style.items()))


def _tokenize(src: str) -> tuple[list[dict], list[str]]:
    tokens: list[dict] = []
    warnings: list[str] = []
    open_tags: list[str] = []
    text = ''
    n_src = len(src)

    def flush():
        nonlocal text
        if text:
            tokens.append({'t': 'text', 'v': text})
            text = ''

    i = 0
    while i < n_src:
        ch = src[i]
        if ch == '{':
            if src[i + 1:i + 2] == '{':
                text += '{'
                i += 2
                continue
            end = src.find('}', i + 1)
            if end < 0:
                raise MarkupError(f'"{{" at position {i + 1} is never closed (write {{{{ for a brace)')
            flush()
            tokens.append(_parse_field(src[i + 1:end], warnings))
            i = end + 1
        elif ch == '}':
            if src[i + 1:i + 2] == '}':
                text += '}'
                i += 2
                continue
            raise MarkupError(f'single "}}" at position {i + 1} (write }}}} for a brace)')
        elif ch == '\\':
            # Rich: n backslashes before a tag: half of them stay, and an odd one escapes the bracket
            n = 0
            while src[i + n:i + n + 1] == '\\':
                n += 1
            if src[i + n:i + n + 1] == '[' and _TAG_START.fullmatch(src[i + n + 1:i + n + 2] or ' '):
                text += '\\' * (n // 2)
                i += n
                if n % 2:
                    text += '['
                    i += 1
            else:
                text += '\\' * n
                i += n
        elif ch == '[' and _TAG_START.fullmatch(src[i + 1:i + 2] or ' '):
            end = src.find(']', i + 1)
            inner = None if end < 0 else src[i + 1:end]
            if inner is None or '[' in inner:
                text += ch   # not a tag: plain text, like Rich
                i += 1
                continue
            flush()
            if inner[0] == '/':
                name = inner[1:].strip()
                idx = len(open_tags) - 1
                if name:   # [/] closes the last one, [/bold] the nearest open tag with that style ([/b] closes [bold] too)
                    want = _canonical(_parse_style(name))
                    while idx >= 0 and open_tags[idx] != want:
                        idx -= 1
                if idx < 0:
                    raise MarkupError(f'closing tag [/{name}] does not match any open tag' if name
                                      else 'closing tag [/] but nothing is open')
                del open_tags[idx]
                tokens.append({'t': 'close', 'index': idx})
            else:
                norm = inner.strip().lower()
                if re.match(r'(link|@)', norm):
                    raise MarkupError(f'[{inner}] is not supported on a ticker (no links or actions)')
                style = _parse_style(inner)
                tokens.append({'t': 'open', 'style': style})
                open_tags.append(_canonical(style))
            i = end + 1
        else:
            text += ch
            i += 1
    flush()
    if not any(t['t'] == 'field' for t in tokens):
        warnings.append('The template has no {field}: every headline would look the same')
    return tokens, warnings


def _parse_field(inner: str, warnings: list[str]) -> dict:
    m = _FIELD_RE.fullmatch(inner)
    if not m:
        raise MarkupError(f'invalid field {{{inner}}}')
    name, conv, spec = m.groups()
    if name not in FIELDS:
        raise MarkupError(f'unknown field {{{name}}} (use {", ".join("{" + f + "}" for f in FIELDS)})')
    if conv and conv not in _CONVERSIONS:
        raise MarkupError(f'unknown conversion !{conv} in {{{inner}}} (use !u upper, !l lower, !t title, !c capitalise)')
    if name == 'time':
        fmt = compile_time_format(spec)
        warnings.extend(fmt.warnings)
        return {'t': 'field', 'name': name, 'conv': conv or None, 'spec': spec, 'fmt': fmt}
    return {'t': 'field', 'name': name, 'conv': conv or None, 'spec': spec, 'fmt': _parse_text_spec(spec)}


@dataclass
class Segment:
    """A run of text of one style: `{bold, dim, italic, underline, strike, overline, reverse, color, bg}`, validated colours only."""
    text: str
    style: dict


def _local(ts: float) -> Optional[datetime]:
    try:
        return datetime.fromtimestamp(ts)
    except (OverflowError, OSError, ValueError):
        return None


def render_item(parsed: Parsed, item: dict, locale: str = '') -> list[Segment]:
    """One headline through the tokens. Feed text is data, not markup."""
    segments: list[Segment] = []
    tags: list[dict] = []
    current: dict = {}

    def push(text: str):
        if not text:
            return
        if segments and segments[-1].style is current:
            segments[-1].text += text   # one segment per run of the same style (a background is one block)
        else:
            segments.append(Segment(text, current))

    for tok in parsed.tokens:
        t = tok['t']
        if t == 'text':
            push(tok['v'])
        elif t == 'open':
            tags.append(tok['style'])
            current = _fold(tags)
        elif t == 'close':
            del tags[tok['index']]
            current = _fold(tags)
        else:
            if tok['name'] == 'time':
                ts = item.get('time')
                d = _local(ts) if isinstance(ts, (int, float)) and not isinstance(ts, bool) and math.isfinite(ts) else None
                value = tok['fmt'](d, locale) if d else ''
            else:
                raw = item.get(tok['name'])
                value = _apply_text_spec(('' if raw is None else str(raw))[:MAX_FIELD_CHARS], tok['fmt'])
            if tok['conv']:
                value = _CONVERSIONS[tok['conv']](value)
            push(value)
    return segments


def _fold(tags: list[dict]) -> dict:
    out: dict = {}
    for t in tags:
        out = _merge_style(out, t)
    return out


def plain_text(segments: list[Segment]) -> str:
    return ''.join(s.text for s in segments)


# ── selection ────────────────────────────────────────────────────────────────

def start_of_day(now_ms: float) -> float:
    """Local midnight (ms) of the day of `now_ms`; correct on the 23 and 25 hour days of a DST change."""
    d = datetime.fromtimestamp(now_ms / 1000)
    return datetime(d.year, d.month, d.day).timestamp() * 1000


def select_items(items: list[dict], select: Optional[dict], now_ms: float) -> list[dict]:
    """The headlines to show now: {mode: count, count: N} the newest N, {mode: today} those since local midnight,
    {mode: range, seconds: S} those of the last S seconds. Items are {time} in epoch seconds, sorted newest first here."""
    ordered = sorted(items, key=lambda i: -(i.get('time') or 0))
    mode = select.get('mode') if select else None
    if mode == 'today':
        start = start_of_day(now_ms) / 1000
        return [i for i in ordered if (i.get('time') or 0) >= start]
    if mode == 'range':
        start = now_ms / 1000 - (_num(select.get('seconds')))
        return [i for i in ordered if (i.get('time') or 0) >= start]
    return ordered[:max(0, math.floor(_num(select.get('count') if select else 0)))]


def _num(value: Any) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    return v if math.isfinite(v) else 0.0


def next_expiry(items: list[dict], select: Optional[dict], now_ms: float) -> Optional[float]:
    """When the selection can change by itself (an item ages out, midnight): that timestamp in ms, or None."""
    if not select:
        return None
    if select.get('mode') == 'today':
        d = datetime.fromtimestamp(now_ms / 1000)
        nxt = datetime(d.year, d.month, d.day).timestamp()   # local midnight of today
        tomorrow = datetime.fromtimestamp(nxt + 36 * 3600)
        return datetime(tomorrow.year, tomorrow.month, tomorrow.day).timestamp() * 1000
    if select.get('mode') == 'range':
        seconds = _num(select.get('seconds'))
        start = now_ms / 1000 - seconds
        soonest = None
        for i in items:
            if (i.get('time') or 0) >= start:
                at = ((i.get('time') or 0) + seconds) * 1000
                if soonest is None or at < soonest:
                    soonest = at
        return soonest
    return None


def item_key(item: dict) -> str:
    return f"{item.get('time')}|{item.get('source')}|{item.get('title')}"


def resume_index(items: list[dict], last_key: Optional[str], step: int = 1) -> int:
    """Where a lane goes on after the list changed: just after the last headline it placed, or from the start."""
    if not items or last_key is None:
        return 0
    for at, it in enumerate(items):
        if item_key(it) == last_key:
            return (at + step) % len(items)
    return 0


# ── geometry ─────────────────────────────────────────────────────────────────

LINE_HEIGHT = 1.45   # em
PADDING_EM = 0.25    # em, above and below the lines


def _round(x: float) -> int:
    """JavaScript's Math.round (half up)."""
    return math.floor(x + 0.5)


def font_px(cfg: dict, width: float, height: float) -> int:
    """Font size in px: a percentage of the smaller side of the window, or pixels (never below 6)."""
    px = cfg['font_size'] if cfg.get('font_unit') == 'px' else min(width, height) * cfg['font_size'] / 100
    return max(6, _round(px))


def effective_rows(cfg: dict) -> int:
    """Lines the bar is tall: the lanes, or the two lines of a clock showing its date under the time."""
    clock = cfg.get('clock') or {}
    return max(cfg['rows'], 2 if clock.get('enabled') and clock.get('rows') == 2 and clock.get('date') else 1)


def bar_height(cfg: dict, font: float) -> int:
    return _round(font * (effective_rows(cfg) * LINE_HEIGHT + 2 * PADDING_EM))


# ── clock text ───────────────────────────────────────────────────────────────

# time, time with seconds and date patterns per BCP 47 tag, derived from ICU's CLDR data (what Intl.DateTimeFormat gives
# for {hour, minute[, second]: '2-digit'} and {weekday, day, month: short}), with the no-break space before a day period
# replaced by a plain space as Chrome does; a tag without an entry uses its language.
# Patterns are indexes into _CLOCK_PATTERNS; _CLOCK_TAGS is generated by work/agents/native/a5-ticker/a5-pack.py.
_CLOCK_PATTERNS = (
    ('HH:mm', 'HH:mm:ss', 'EEE d MMM'),
    ('hh:mm a', 'hh:mm:ss a', 'EEE d MMM'),
    ('hh:mm a', 'hh:mm:ss a', 'EEE, MMM d'),
    ('hh:mm a', 'hh:mm:ss a', 'EEE፣ MMM d'),
    ('hh:mm a', 'hh:mm:ss a', 'EEE، d MMM'),
    ('HH:mm', 'HH:mm:ss', 'EEE، d MMM'),
    ('HH:mm', 'HH:mm:ss', 'EEE, MMM d'),
    ('HH:mm', 'HH:mm:ss', 'EEE, d MMM'),
    ('HH:mm', 'HH:mm:ss', 'd MMM, EEE'),
    ('HH:mm', 'HH:mm:ss', 'EEE, d.M'),
    ('HH:mm', 'HH:mm:ss', 'MMMཚེས་d, EEE'),
    ('hh:mm a', 'hh:mm:ss a', 'MMMཚེས་d, EEE'),
    ('a नि hh:mm', 'a hh:mm:ss', 'EEE, MMM d'),
    ('HH:mm', 'HH:mm:ss', 'EEE, d. MMM'),
    ('HH:mm', 'HH:mm:ss', 'MMM d, EEE'),
    ('HH:mm', 'HH:mm:ss', 'EEE d. M.'),
    ('hh:mm a', 'hh:mm:ss a', 'MMM d, EEE'),
    ('HH:mm', 'HH:mm:ss', 'MMM, d, EEE'),
    ('HH.mm', 'HH.mm.ss', 'EEE d. MMM'),
    ('hh:mm a', 'hh:mm:ss a', 'EEE, d MMM'),
    ("a' ga 'hh:mm", "a' ga 'hh:mm:ss", "EEE, MMM d' lia'"),
    ('HH:mm', 'HH:mm:ss', "EEE, MMM d' lia'"),
    ('HH.mm', 'HH.mm.ss', 'EEE, d MMM'),
    ('hh:mm a', 'hh:mm:ss a', "EEE, d' de 'MMM"),
    ('hh:mm a', 'hh:mm:ss a', "EEE d' de 'MMM"),
    ('HH:mm', 'HH:mm:ss', "MMM d'(a), 'EEE"),
    ('HH.mm', 'HH.mm.ss', 'EEE d.M.'),
    ('HH:mm', 'HH:mm:ss', 'EEE d. MMM'),
    ("HH' h 'mm", "HH' h 'mm' min 'ss' s'", 'EEE d MMM'),
    ('HH:mm', 'HH:mm:ss', "EEE, d' de 'MMM"),
    ('HH:mm', 'HH:mm:ss', 'EEE, d בMMM'),
    ("HH:mm' hodź.'", 'HH:mm:ss', 'EEE, d. MMM'),
    ('HH:mm', 'HH:mm:ss', 'MMM d., EEE'),
    ('HH:mm', 'HH:mm:ss', 'MMM dꑍ,EEE'),
    ('HH:mm', 'HH:mm:ss', 'M月d日(EEE)'),
    ('HH:mm', 'HH:mm:ss', "EEE, d' ne 'MMM"),
    ('HH:mm', 'HH:mm:ss', 'd- MMM، EEE'),
    ('HH.mm', 'HH.mm.ss', 'MMM d, EEE'),
    ('a hh:mm', 'a hh:mm:ss', 'MMM d일 (EEE)'),
    ('HH:mm', 'HH:mm:ss', 'MMM d일 (EEE)'),
    ('a hh:mm', 'a hh:mm:ss', 'EEE, d MMM'),
    ('a hh:mm', 'a hh:mm:ss', 'MMM d, EEE'),
    ('hh:mm a', 'hh:mm:ss a', 'd MMM, EEE'),
    ('HH:mm', 'HH:mm:ss', 'd-MMM, EEE'),
    ('HH:mm', 'HH:mm:ss', 'M-d, EEE'),
    ('HH:mm', 'HH:mm:ss', 'MMMын d. EEE'),
    ('HH:mm', 'HH:mm:ss', "EEE, d' ta’ 'MMM"),
    ('HH:mm', 'HH:mm:ss', 'EEE, d/M'),
    ('hh:mm a', 'hh:mm:ss a', 'EEE, d/M'),
    ('HH:mm', 'HH:mm:ss', "EEE d' de 'MMM"),
    ('HH:mm', 'HH:mm:ss', 'MMM d - EEE'),
    ('HH.mm', 'HH.mm.ss', 'MMM d EEE'),
    ('HH.mm', 'HH.mm.ss', 'EEE, MMM d.'),
    ('HH.mm', 'HH.mm.ss', 'EEE d MMM'),
    ('hh:mm a', 'hh:mm:ss a', 'EEE، d ܒMMM'),
    ('hh:mm a', 'hh:mm:ss a', 'EEE፣ d MMM'),
    ('HH:mm', 'HH:mm:ss', 'd MMM EEE'),
    ('hh:mm a', 'hh:mm:ss a', 'd MMM EEE'),
    ('HH:mm', 'HH:mm:ss', 'd-MMM، EEE'),
    ('HH:mm', 'HH:mm:ss', 'EEE, d-MMM'),
    ('ahh:mm', 'ahh:mm:ss', 'M月d日 EEE'),
    ('HH:mm', 'HH:mm:ss', 'M月d日 EEE'),
    ('HH:mm', 'HH:mm:ss', 'M月d日EEE'),
    ('ahh:mm', 'ahh:mm:ss', 'M月d日EEE'),
)
_CLOCK_TAGS = {
    'af': 0, 'af-NA': 1, 'agq': 0, 'ak': 2, 'am': 3, 'ar': 4, 'ar-MA': 5, 'asa': 6, 'ast': 7, 'az': 8, 'ba': 8,
    'bas': 0, 'be': 7, 'bem': 2, 'bez': 6, 'bg': 9, 'blo': 6, 'bm': 0, 'bo': 10, 'bo-IN': 11, 'br': 0, 'brx': 12,
    'bs': 13, 'ca': 7, 'ce': 14, 'ceb': 2, 'cgg': 6, 'chr': 2, 'cs': 15, 'csw': 16, 'cv': 17, 'cy': 7, 'da': 18,
    'dav': 6, 'de': 13, 'dje': 0, 'doi': 19, 'dsb': 13, 'dua': 0, 'dyo': 0, 'ebu': 6, 'ee': 20, 'ee-TG': 21, 'el': 1,
    'en': 2, 'en-001': 19, 'en-150': 7, 'en-AE': 19, 'en-AG': 19, 'en-AI': 7, 'en-AT': 7, 'en-AU': 19, 'en-BB': 19,
    'en-BE': 7, 'en-BI': 6, 'en-BM': 19, 'en-BS': 19, 'en-BW': 7, 'en-BZ': 7, 'en-CC': 7, 'en-CH': 7, 'en-CK': 7,
    'en-CM': 7, 'en-CX': 7, 'en-CY': 19, 'en-CZ': 7, 'en-DE': 7, 'en-DG': 7, 'en-DK': 22, 'en-DM': 19, 'en-EE': 7,
    'en-ER': 19, 'en-ES': 7, 'en-FI': 22, 'en-FJ': 19, 'en-FK': 7, 'en-FM': 19, 'en-FR': 7, 'en-GB': 0, 'en-GD': 19,
    'en-GE': 7, 'en-GG': 7, 'en-GH': 19, 'en-GI': 7, 'en-GM': 19, 'en-GS': 7, 'en-GY': 19, 'en-HK': 19, 'en-HU': 7,
    'en-ID': 22, 'en-IE': 7, 'en-IL': 7, 'en-IM': 7, 'en-IN': 19, 'en-IO': 7, 'en-IT': 7, 'en-JE': 7, 'en-JM': 19,
    'en-JP': 6, 'en-KE': 7, 'en-KI': 19, 'en-KN': 19, 'en-KY': 19, 'en-LC': 19, 'en-LR': 19, 'en-LS': 19, 'en-LT': 7,
    'en-LV': 7, 'en-MG': 7, 'en-MO': 19, 'en-MS': 7, 'en-MT': 7, 'en-MU': 7, 'en-MV': 7, 'en-MW': 19, 'en-MY': 19,
    'en-NA': 19, 'en-NF': 7, 'en-NG': 7, 'en-NL': 7, 'en-NO': 7, 'en-NR': 7, 'en-NU': 7, 'en-NZ': 19, 'en-PG': 19,
    'en-PK': 19, 'en-PL': 7, 'en-PN': 7, 'en-PT': 7, 'en-PW': 19, 'en-RO': 7, 'en-RW': 7, 'en-SB': 19, 'en-SC': 7,
    'en-SD': 19, 'en-SE': 7, 'en-SG': 19, 'en-SH': 7, 'en-SI': 7, 'en-SK': 7, 'en-SL': 19, 'en-SS': 19, 'en-SX': 7,
    'en-SZ': 19, 'en-TC': 19, 'en-TK': 7, 'en-TO': 19, 'en-TT': 19, 'en-TV': 7, 'en-TZ': 7, 'en-UA': 7, 'en-UG': 7,
    'en-VC': 19, 'en-VG': 19, 'en-VU': 19, 'en-WS': 19, 'en-ZA': 7, 'en-ZM': 19, 'en-ZW': 7, 'eo': 7, 'es': 7,
    'es-419': 19, 'es-AR': 19, 'es-BO': 19, 'es-CL': 19, 'es-CO': 23, 'es-CR': 19, 'es-CU': 19, 'es-DO': 19,
    'es-EC': 19, 'es-GT': 19, 'es-HN': 19, 'es-MX': 24, 'es-NI': 19, 'es-PA': 19, 'es-PE': 19, 'es-PH': 19,
    'es-PR': 19, 'es-PY': 19, 'es-SV': 19, 'es-US': 23, 'es-UY': 19, 'es-VE': 19, 'et': 13, 'eu': 25, 'ewo': 0,
    'ff': 0, 'ff-GH': 1, 'ff-GM': 1, 'ff-LR': 1, 'ff-MR': 1, 'ff-SL': 1, 'fi': 26, 'fil': 2, 'fo': 27, 'fr': 0,
    'fr-CA': 28, 'fr-DJ': 1, 'fr-DZ': 1, 'fr-MR': 1, 'fr-SY': 1, 'fr-TD': 1, 'fr-TN': 1, 'fr-VU': 1, 'fur': 0,
    'fy': 0, 'ga': 0, 'gaa': 16, 'gd': 7, 'gl': 29, 'gsw': 27, 'gu': 19, 'guz': 6, 'gv': 14, 'ha': 6, 'ha-GH': 2,
    'haw': 19, 'he': 30, 'hi': 19, 'hi-Latn': 19, 'hr': 13, 'hsb': 31, 'hu': 32, 'hy': 14, 'ia': 0, 'id': 22, 'ie': 0,
    'ig': 7, 'ii': 33, 'is': 13, 'it': 0, 'ja': 34, 'jgo': 14, 'jmc': 6, 'jv': 7, 'ka': 7, 'kab': 1, 'kam': 6,
    'kde': 6, 'kea': 7, 'kgp': 35, 'khq': 0, 'ki': 6, 'kk': 8, 'kk-CN': 36, 'kkj': 0, 'kl': 37, 'kln': 6, 'km': 1,
    'kn': 19, 'ko': 38, 'ko-CN': 39, 'kok': 19, 'kok-Latn': 40, 'ks-Deva': 41, 'ksb': 6, 'ksf': 0, 'ksh': 27, 'ku': 8,
    'ku-IQ': 16, 'ku-Latn-IQ': 42, 'kw': 14, 'kxv': 19, 'ky': 43, 'lag': 6, 'lb': 13, 'lg': 6, 'lij': 14, 'lkt': 16,
    'ln': 0, 'lo': 0, 'lt': 44, 'lu': 0, 'luo': 6, 'luy': 6, 'lv': 13, 'mai': 19, 'mas': 6, 'mer': 6, 'mfe': 0,
    'mg': 0, 'mgh': 6, 'mgo': 14, 'mi': 19, 'mk': 7, 'ml': 16, 'mn': 45, 'ms': 19, 'ms-ID': 22, 'mt': 46, 'mua': 0,
    'naq': 2, 'nb': 27, 'nd': 6, 'nds': 14, 'nl': 0, 'nmg': 0, 'nn': 27, 'nnh': 14, 'nso': 14, 'nus': 1, 'nyn': 6,
    'oc': 14, 'om': 2, 'om-KE': 6, 'or': 2, 'os': 7, 'pa': 19, 'pcm': 7, 'pl': 7, 'prg': 14, 'pt': 29, 'pt-AO': 47,
    'pt-CH': 47, 'pt-CV': 47, 'pt-GQ': 47, 'pt-GW': 47, 'pt-LU': 47, 'pt-MO': 48, 'pt-MZ': 47, 'pt-PT': 47,
    'pt-ST': 47, 'pt-TL': 47, 'qu': 19, 'rm': 7, 'rn': 0, 'ro': 7, 'rof': 6, 'ru': 7, 'rw': 7, 'rwk': 6, 'sah': 14,
    'saq': 6, 'sbp': 6, 'sc': 49, 'scn': 0, 'sd-IN': 2, 'se': 14, 'se-FI': 0, 'seh': 7, 'ses': 0, 'sg': 0, 'shi': 0,
    'shn': 50, 'si': 51, 'sk': 15, 'sl': 13, 'smn': 52, 'sn': 14, 'so': 2, 'so-KE': 6, 'sq': 19, 'sq-MK': 7,
    'sq-XK': 7, 'sr': 27, 'st': 14, 'st-LS': 16, 'su': 22, 'sv': 0, 'sv-FI': 53, 'sw': 7, 'syr': 54, 'szl': 14,
    'ta': 16, 'ta-LK': 14, 'te': 42, 'teo': 6, 'tg': 7, 'th': 0, 'ti': 55, 'tk': 56, 'tn': 14, 'to': 1, 'tok': 14,
    'tr': 56, 'tr-CY': 57, 'tt': 8, 'twq': 0, 'tzm': 6, 'ug': 58, 'uk': 7, 'ur': 4, 'uz': 59, 'uz-Cyrl': 7, 'vai': 2,
    'vai-Latn': 2, 'vec': 0, 'vi': 7, 'vun': 6, 'wae': 13, 'wo': 7, 'xh': 14, 'xnr': 19, 'xog': 6, 'yav': 0, 'yi': 14,
    'yo': 8, 'yrl': 7, 'yrl-CO': 19, 'yrl-VE': 19, 'yue': 60, 'yue-CN': 61, 'yue-Hant-CN': 61, 'za': 14, 'zgh': 0,
    'zh': 62, 'zh-HK': 63, 'zh-Hans-HK': 63, 'zh-Hans-MO': 63, 'zh-Hant-MY': 63, 'zh-MO': 63, 'zh-MY': 63,
    'zh-SG': 63, 'zh-TW': 63, 'zu': 6,
}


def _clock_patterns(tag: str) -> tuple[str, str, str]:
    loc = qlocale(tag)
    full = loc.bcp47Name()
    for key in (full, full.split('-')[0]):
        if key in _CLOCK_TAGS:
            return _CLOCK_PATTERNS[_CLOCK_TAGS[key]]
    return 'HH:mm', 'HH:mm:ss', 'EEE d MMM'


_clock_cache: dict[str, TimeFormat] = {}


def _clock_format(pattern: str) -> TimeFormat:
    fmt = _clock_cache.get(pattern)
    if fmt is None:
        fmt = _clock_cache[pattern] = TimeFormat(_compile_ldml(pattern), [], context_names=True)
    return fmt


def clock_text(d: datetime, clock: dict, locale: str = '') -> tuple[str, str]:
    """(time, date) of the bar's clock in the locale, like the page's Intl.DateTimeFormat calls."""
    short, with_seconds, date_pat = _clock_patterns(locale)
    time_text = _clock_format(with_seconds if clock.get('seconds') else short)(d, locale)
    date_text = _clock_format(date_pat)(d, locale) if clock.get('date') else ''
    return time_text, date_text


# ── page layout and drawing ──────────────────────────────────────────────────

FONT_FILE = Path(__file__).resolve().parent.parent / 'static' / 'NotoSans.ttf'   # the page's own "Noto Sans"
FALLBACK_FAMILY = 'DejaVu Sans'
MAX_PAGE_PX = 8192       # a page is never wider (the page module's limit: a layer inside the smallest GPU texture)
PAGES_AHEAD = 3          # the page on screen and the ones prepared behind it
TILE_PX = 2048           # a texture never wider than this (the VideoCore IV limit), plus one pixel of padding on each side
MAX_PAGE_ITEMS = 200
CLOCK_PAD_EM = 0.7
DATE_EM = 0.8
DATE_LINE = 1.3
SEP_OPACITY = 0.6
DIM_OPACITY = 0.6
BG_PAD_EM = 0.25
BG_RADIUS_EM = 0.15
INSET = (128, 128, 128, 0.22)    # the clock's grey inset (box-shadow of the page)
BORDER = (128, 128, 128, 0.5)    # 1 px border of the clock

_family_cache: list[str] = []
BOLD_WGHT = 700      # CSS `bold`: the page asks the variable font for this value of its wght axis (real bold, advances and shapes)


def style_font(font: QFont, bold: bool) -> QFont:
    """Bold through the variable font's wght axis when the page's font is loaded (what Chrome draws), else the family's bold."""
    if bold:
        if family() == FALLBACK_FAMILY:
            font.setBold(True)
        else:
            font.setVariableAxis(QFont.Tag('wght'), BOLD_WGHT)
    return font


def family() -> str:
    """The family of the viewer page's font file; DejaVu Sans when the file cannot be loaded."""
    if not _family_cache:
        _family_cache.append(register_font(str(FONT_FILE)) or FALLBACK_FAMILY)
    return _family_cache[0]


_metric_cache: dict[int, tuple[int, int]] = {}


def font_metrics(size: float) -> tuple[int, int]:
    """(ascent, descent) in whole pixels at `size`, the way Blink rounds them."""
    key = round(size * 64)
    found = _metric_cache.get(key)
    if found is None:
        o = _Outline(family(), False, 'x', 0)
        found = _metric_cache[key] = (round_half_up(o.ascent * size), round_half_up(o.descent * size))
    return found


DECORATION_EM = 0.05    # underline and line-through thickness (the font's post table: 50/1000), rounded up
UNDERLINE_EM = 0.1      # underline top below the baseline
STRIKE_ASCENT = 0.375   # line-through top above the baseline, as a fraction of the ascent
SUBPIXEL_BIAS = 0.22   # Skia's sub-pixel rounding: SSIM against the page 0.9788 -> 0.9901 on the plain bar
TEXT_BOOST = 0.3      # opacity of the second glyph pass (measured: SSIM 0.9889 -> 0.9900 against the page)


class Shaped:
    """A string shaped at OUTLINE_SIZE (kerning, font fallback): its advance in em and, per font used, the glyph indexes with
    their x offsets in em. Drawn through `hinted`: the font's own vertical (light) hinting, as FreeType draws it in the page."""
    __slots__ = ('advance', 'runs', 'bold', '_cache')

    def __init__(self, bold: bool, text: str):
        font = QFont(family())
        font.setPixelSize(OUTLINE_SIZE)
        style_font(font, bold)
        font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        font.setKerning(True)
        layout = QTextLayout(text)
        layout.setFont(font)
        layout.beginLayout()
        line = layout.createLine()
        layout.endLayout()
        self.advance = line.naturalTextWidth() / OUTLINE_SIZE
        self.bold = bold
        self._cache: dict = {}
        self.runs: list[tuple[QRawFont, list, list]] = [
            (gr.rawFont(), list(gr.glyphIndexes()), [p.x() / OUTLINE_SIZE for p in gr.positions()]) for gr in line.glyphRuns()]

    def hinted(self, size: float, origin: float = 0.0) -> list[QGlyphRun]:
        """The glyph runs at `size`, hinted by the font itself, for a run whose origin is at x = `origin` of the page. Glyph
        positions follow Skia: sub-pixel positions on a 1/4 pixel grid, rounded after adding 1/8 pixel."""
        fonts = self._cache.get(size)
        if fonts is None:
            fonts = []
            for raw, indexes, xs in self.runs:
                if raw.familyName() == family():
                    f = QFont(family())
                    f.setPixelSize(max(1, round(size)))
                    style_font(f, self.bold)
                    f.setHintingPreference(QFont.HintingPreference.PreferVerticalHinting)
                    target = QRawFont.fromFont(f)
                else:
                    target = QRawFont(raw)
                if abs(target.pixelSize() - size) > 1e-6:
                    target.setPixelSize(size)
                fonts.append(target)
            self._cache[size] = fonts
        out = []
        for target, (_, indexes, xs) in zip(fonts, self.runs):
            gr = QGlyphRun()
            gr.setRawFont(target)
            gr.setGlyphIndexes(indexes)
            gr.setPositions([QPointF(math.floor((origin + x * size + SUBPIXEL_BIAS) * 4) / 4 - origin, 0) for x in xs])
            out.append(gr)
        return out


@dataclass
class Run:
    """One drawn run of text: `x` from the left edge of its page (or box), `width` with the padding of a background."""
    x: float
    width: float
    text: str
    style: dict
    pad: float
    outline: Optional[Shaped]
    size: float


def _rgba(color: tuple, opacity: float = 1.0) -> QColor:
    r, g, b, a = color
    return QColor(r, g, b, max(0, min(255, round(a * opacity * 255))))


def _run_look(style: dict, cfg_fg: tuple, cfg_bg: tuple) -> tuple[tuple, Optional[tuple], bool]:
    """(text colour, background colour or None, has padding) of a style, like `styleSpan` of the page."""
    fg = css_rgba(style['color']) if style.get('color') else cfg_fg
    bg = css_rgba(style['bg']) if style.get('bg') else None
    pad = bool(bg)
    if style.get('reverse'):
        fg, bg, pad = cfg_bg, cfg_fg, True
    return fg, bg, pad


def make_run(text: str, style: dict, size: float, x: float) -> Run:
    pad = BG_PAD_EM * size if (style.get('bg') or style.get('reverse')) else 0.0
    outline = Shaped(bool(style.get('bold')), text)
    return Run(x, outline.advance * size + 2 * pad, text, style, pad, outline, size)


def layout_headline(parsed: Parsed, item: dict, separator: str, size: float, locale: str, x0: float = 0.0) -> tuple[list[Run], float]:
    """The runs of one headline followed by the separator (dimmed), from x0; and the x where the next one starts."""
    runs: list[Run] = []
    x = x0
    for seg in render_item(parsed, item, locale):
        run = make_run(seg.text, seg.style, size, x)
        runs.append(run)
        x += run.width
    if separator:
        run = make_run(separator, {'dim': True}, size, x)
        run.style = {'sep': True}
        runs.append(run)
        x += run.width
    return runs, x


def build_page(selected: list[dict], idx: int, step: int, parsed: Parsed, cfg: dict, size: float, lane_w: float
               ) -> tuple[list[Run], float, Optional[str], int]:
    """Consecutive headlines, as many as make 2-3 lane widths (never over 8192 px): (runs, width, last key, next index)."""
    target = min(MAX_PAGE_PX, max(2 * lane_w, 1200))
    runs: list[Run] = []
    x = 0.0
    last_key = None
    n = 0
    while n < MAX_PAGE_ITEMS and (x < target or n == 0):
        item = selected[idx % len(selected)]
        got, x = layout_headline(parsed, item, cfg['separator'], size, cfg['locale'], x)
        runs.extend(got)
        last_key = item_key(item)
        idx = (idx + step) % len(selected)
        n += 1
        if x >= MAX_PAGE_PX:
            break
    return runs, x, last_key, idx


def _paint_run(p: QPainter, run: Run, base: float, asc: int, desc: int, fg: tuple, bg: Optional[tuple], opacity: float) -> None:
    style = run.style
    size = run.size
    if opacity != 1.0:
        p.setOpacity(opacity)
    if bg:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_rgba(bg))
        left, right = round_half_up(run.x), round_half_up(run.x + run.width)    # backgrounds are pixel snapped
        p.drawRoundedRect(QRectF(left, base - asc, right - left, asc + desc), BG_RADIUS_EM * size, BG_RADIUS_EM * size)
    if run.outline is not None and run.text:
        p.save()
        p.setPen(_rgba(fg))
        t = QTransform()
        t.translate(run.x + run.pad, base)
        if style.get('italic'):
            t.shear(-0.25, 0)           # synthetic italic: the face has none
        p.setTransform(t, True)
        runs = run.outline.hinted(size, run.x + run.pad)
        for gr in runs:
            p.drawGlyphRun(QPointF(0, 0), gr)
        p.setOpacity(p.opacity() * TEXT_BOOST)      # a second, lighter pass: the page's text is a little heavier than Qt's
        for gr in runs:
            p.drawGlyphRun(QPointF(0, 0), gr)
        p.restore()
    thick = max(1, math.ceil(size * DECORATION_EM))
    tops = {'underline': base + round_half_up(size * UNDERLINE_EM), 'strike': base - round_half_up(asc * STRIKE_ASCENT),
            'overline': base - asc}
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(_rgba(fg))
    for kind in ('underline', 'strike', 'overline'):
        if style.get(kind):      # pixel aligned bars, positions as measured on the page
            p.drawRect(QRectF(run.x + run.pad, tops[kind], run.width - 2 * run.pad, thick))
    if opacity != 1.0:
        p.setOpacity(1.0)


def render_tiles(runs: list[Run], width: float, line_h: float, size: float, cfg_fg: tuple, cfg_bg: tuple,
                 height: int) -> list[QImage]:
    """The page as textures: tiles at most TILE_PX wide, each with one pixel of the neighbouring content on both sides so a
    linear filter at a fractional position shows no seam. Tile k covers page x in [k*TILE_PX, ...); the image holds one
    extra pixel on each side."""
    asc, desc = font_metrics(size)
    base = line_baseline(0.0, line_h, asc, desc)
    total = max(1, math.ceil(width))
    tiles = []
    for x0 in range(0, total, TILE_PX):
        tw = min(TILE_PX, total - x0)
        img = QImage(tw + 2, height, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(0)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.translate(-(x0 - 1), 0)
        for run in runs:
            if run.x + run.width < x0 - 1 or run.x > x0 + tw + 1:
                continue
            style = run.style
            if style.get('sep'):
                _paint_run(p, run, base, asc, desc, cfg_fg, None, SEP_OPACITY)
                continue
            fg, bg, _ = _run_look(style, cfg_fg, cfg_bg)
            if style.get('dim'):
                # CSS opacity is a group: background and text are drawn together, then blended once
                layer = QImage(img.size(), QImage.Format.Format_ARGB32_Premultiplied)
                layer.fill(0)
                lp = QPainter(layer)
                lp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                lp.translate(-(x0 - 1), 0)
                _paint_run(lp, run, base, asc, desc, fg, bg, 1.0)
                lp.end()
                p.save()
                p.resetTransform()
                p.setOpacity(DIM_OPACITY)
                p.drawImage(0, 0, layer)
                p.restore()
            else:
                _paint_run(p, run, base, asc, desc, fg, bg, 1.0)
        p.end()
        tiles.append(img)
    return tiles


# ── the clock ────────────────────────────────────────────────────────────────

def clock_layout(time_text: str, date_text: str, cfg: dict, size: float) -> tuple[float, list[Run], list[float]]:
    """(natural box width, text runs, baselines' top offsets) of the clock: the box width is the widest line plus the padding
    of 0.7 em on each side and the 1 px border; runs are positioned from the box's content left edge before centring."""
    clock = cfg['clock']
    two_rows = clock.get('rows') == 2 and bool(date_text)
    bold = {'bold': True}
    if two_rows:
        a = make_run(time_text, bold, size, 0.0)
        b = make_run(date_text, {}, size * DATE_EM, 0.0)
        runs = [a, b]
        text_w = max(a.width, b.width)
    else:
        text = f'{date_text} {time_text}' if date_text else time_text    # white-space: nowrap collapses the two spaces
        runs = [make_run(text, bold, size, 0.0)]
        text_w = runs[0].width
    return text_w + 2 * CLOCK_PAD_EM * size + 1, runs, []


def render_clock(cfg: dict, time_text: str, date_text: str, size: float, bar_h: int, box_w: float, natural_w: float,
                 width_px: int) -> QImage:
    """The clock box as one image (grey inset, 1 px border, centred bold text) `width_px` x `bar_h`."""
    clock = cfg['clock']
    start = clock.get('position') == 'start'
    fg = css_rgba(cfg['color'])
    img = QImage(width_px, bar_h, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(0)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    inset_x = 0 if start else 1
    p.setBrush(_rgba(INSET))
    p.drawRect(QRectF(inset_x, 0, width_px - 1, bar_h))
    p.setBrush(_rgba(BORDER))
    p.drawRect(QRectF(width_px - 1 if start else 0, 0, 1, bar_h))
    content_left = (0 if start else 1) + CLOCK_PAD_EM * size
    content_w = box_w - 2 * CLOCK_PAD_EM * size - 1
    runs = clock_layout(time_text, date_text, cfg, size)[1]
    lh = [LINE_HEIGHT * size] if len(runs) == 1 else [LINE_HEIGHT * size, DATE_LINE * DATE_EM * size]
    block = sum(lh)
    top = (bar_h - block) / 2
    for run, h in zip(runs, lh):
        asc, desc = font_metrics(run.size)
        base = line_baseline(top, h, asc, desc)
        run.x = content_left + (content_w - run.width) / 2
        _paint_run(p, run, base, asc, desc, fg, None, 1.0)
        top += h
    p.end()
    return img


# ── the crawl: lanes of chained pages ────────────────────────────────────────

@dataclass
class Page:
    """A page of a lane: `start` is its left edge in the lane's stream (px), pages follow each other with no gap, so at lane
    time t (s) it is at x = start - speed_px * t. `tiles` stays empty until the page is drawn."""
    pid: int
    start: float
    width: float
    tiles: list = field(default_factory=list)


class LaneModel(QAbstractListModel):
    """The pages of one lane for a QML Repeater."""
    PID, START, WIDTH, TILES = (Qt.ItemDataRole.UserRole + n for n in range(1, 5))

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pages: list[Page] = []
        self.idx = 0                    # next headline of the list
        self.last_key: Optional[str] = None
        self.next_start = 0.0           # stream position of the next page
        self.k = 0

    def roleNames(self):
        return {self.PID: b'pid', self.START: b'pageStart', self.WIDTH: b'pageWidth', self.TILES: b'tiles'}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.pages)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self.pages):
            return None
        page = self.pages[index.row()]
        return {self.PID: page.pid, self.START: page.start, self.WIDTH: page.width, self.TILES: page.tiles}.get(role)

    def clear(self):
        self.beginResetModel()
        self.pages = []
        self.next_start = 0.0
        self.endResetModel()

    def add(self, page: Page):
        self.beginInsertRows(QModelIndex(), len(self.pages), len(self.pages))
        self.pages.append(page)
        self.endInsertRows()

    def drop_first(self):
        self.beginRemoveRows(QModelIndex(), 0, 0)
        del self.pages[0]
        self.endRemoveRows()

    def set_tiles(self, pid: int, tiles: list):
        for row, page in enumerate(self.pages):
            if page.pid == pid:
                page.tiles = tiles
                i = self.index(row)
                self.dataChanged.emit(i, i, [self.TILES])
                return


class _Signals(QObject):
    done = Signal(int, int, int, object)    # generation, lane, page id, tiles


class _Job(QRunnable):
    """Draws a page on a pool thread (QImage and QPainter are safe off the GUI thread)."""

    def __init__(self, signals: _Signals, gen: int, lane: int, pid: int, args: tuple):
        super().__init__()
        self.signals, self.gen, self.lane, self.pid, self.args = signals, gen, lane, pid, args

    def run(self):
        self.signals.done.emit(self.gen, self.lane, self.pid, render_tiles(*self.args))


def _clamp(value: Any, low: float, high: float, default: float) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return min(high, max(low, v)) if math.isfinite(v) else default


def sanitise_config(raw: Any) -> dict:
    """The bar's settings as the page's `configure` reads them, every value checked and clamped."""
    raw = raw if isinstance(raw, dict) else {}
    select = raw.get('select') if isinstance(raw.get('select'), dict) else {}
    clock = raw.get('clock') if isinstance(raw.get('clock'), dict) else {}
    unit = 'px' if raw.get('font_unit') == 'px' else 'percent'
    template = raw.get('template')
    sep = raw.get('separator')
    locale = raw.get('locale')
    return {
        'enabled': bool(raw.get('enabled')),
        'position': 'top' if raw.get('position') == 'top' else 'bottom',
        'mode': 'overlay' if raw.get('mode') == 'overlay' else 'reserve',
        'rows': 2 if raw.get('rows') == 2 else 1,
        'font_unit': unit,
        'font_size': _clamp(raw.get('font_size'), 1, 15, 3.0) if unit == 'percent' else _clamp(raw.get('font_size'), 8, 400, 48),
        'color': str(raw.get('color') or 'rgb(255,255,255)')[:64],
        'background': str(raw.get('background') or 'rgba(0,0,0,0.85)')[:64],
        'speed': _clamp(raw.get('speed'), 0.25, 10, 2.5),
        'separator': ''.join(c for c in sep if ord(c) >= 32)[:20] if isinstance(sep, str) else '   •   ',
        'template': template if isinstance(template, str) else '[b]{time:HH:mm}[/b] - {title}',
        'select': {'mode': select.get('mode') if select.get('mode') in ('count', 'today', 'range') else 'count',
                   'count': int(_clamp(select.get('count'), 1, 500, 20)),
                   'seconds': int(_clamp(select.get('seconds'), 60, 2592000, 7200))},
        'clock': {'enabled': bool(clock.get('enabled')), 'position': 'start' if clock.get('position') == 'start' else 'end',
                  'seconds': bool(clock.get('seconds')), 'date': bool(clock.get('date')),
                  'rows': 2 if clock.get('rows') == 2 else 1},
        'locale': locale if isinstance(locale, str) and re.fullmatch(r'[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8}){0,3}', locale) else '',
    }


def sanitise_items(raw: Any) -> list[dict]:
    """At most 500 headlines, each {time, source, title, summary, link}; time is a finite number or absent."""
    out = []
    for it in (raw if isinstance(raw, list) else [])[:500]:
        if not isinstance(it, dict):
            continue
        t = it.get('time')
        out.append({'time': t if isinstance(t, (int, float)) and not isinstance(t, bool) and math.isfinite(t) else None,
                    **{k: str(it.get(k) or '')[:1000] for k in ('source', 'title', 'summary', 'link')}})
    return out


@QmlElement
class TickerEngine(QObject):
    """Plans and draws the bar for `Ticker.qml`. Set `config`, `items`, `setSize(...)`; read the geometry, the clock image
    and the two lane models; call `advance(t)` now and then with the lane time (the bar retires and prepares pages)."""

    layoutChanged = Signal()
    clockChanged = Signal()
    lanesReset = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cfg: Optional[dict] = None
        self._key = ''
        self._parsed: Optional[Parsed] = None
        self._items: list[dict] = []
        self._selected: list[dict] = []
        self._width = 0.0
        self._ref = (0.0, 0.0)
        self._font = 0
        self._line_h = 0
        self._bar_h = 0
        self._lane_w = 0.0
        self._lane_x = 0
        self._clock_x = 0
        self._clock_w = 0
        self._slot_w = 0.0          # room kept at one end of the bar for the keyboard button
        self._slot_end = False
        self._clock_img = QImage()
        self._clock_min = 0.0
        self._clock_text = ''
        self._hidden = False
        self._gen = 0
        self._next_pid = 1
        self._now_override = -1.0
        self._sync = False
        self._lanes = [LaneModel(self), LaneModel(self)]
        for k, lane in enumerate(self._lanes):
            lane.k = k
        self._signals = _Signals(self)
        self._signals.done.connect(self._page_done)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._expiry = QTimer(self)
        self._expiry.setSingleShot(True)
        self._expiry.timeout.connect(self._reselect)
        self._clock_timer = QTimer(self)
        self._clock_timer.setSingleShot(True)
        self._clock_timer.timeout.connect(self._tick_clock)
        self._t = 0.0

    # ---- inputs
    @Slot('QVariantMap')
    def setConfig(self, raw):
        cfg = sanitise_config(dict(raw) if raw else {})
        key = json.dumps(cfg, sort_keys=True)
        if key == self._key:
            return
        self._key = key
        self._cfg = cfg
        self._parsed = parse_template(cfg['template']) if cfg['enabled'] else None
        self._selected = self._select()
        self._clock_min = 0.0
        self._clock_text = ''
        self._relayout(force=True)
        self._arm_expiry()

    @Slot('QVariantList')
    def setItems(self, raw):
        items = sanitise_items(list(raw) if raw else [])
        if items == self._items:
            return
        self._items = items
        self._reselect()

    @Slot(float, float, float)
    def setSize(self, width, ref_width, ref_height):
        """`width` of the bar's box; `ref_*` the window's size (the font is a percentage of its smaller side)."""
        if (width, (ref_width, ref_height)) == (self._width, self._ref):
            return
        self._width, self._ref = float(width), (float(ref_width), float(ref_height))
        if self._cfg:
            self._relayout()

    @Slot(float, str)
    def setSlot(self, width, side):
        """Keeps `width` pixels at the 'start' or the 'end' of the bar for a button: the lanes and the clock share the rest."""
        width = float(width) if width == width and abs(width) != float('inf') else 0.0
        width, end = max(0.0, width), side == 'end'
        if (width, end) == (self._slot_w, self._slot_end):
            return
        self._slot_w, self._slot_end = width, end
        if self._cfg:
            self._relayout()
        else:
            self.layoutChanged.emit()

    def _get_sync(self):
        return self._sync

    def _set_sync(self, value):
        self._sync = bool(value)

    sync = Property(bool, _get_sync, _set_sync)         # draw pages in the calling thread (tests)

    def _get_now(self):
        return self._now_override

    def _set_now(self, value):
        """Wall clock override in ms since the epoch (tests); a negative value is the real clock."""
        self._now_override = float(value)
        if self._cfg:
            self._reselect()
            self._tick_clock()

    nowMs = Property(float, _get_now, _set_now)

    def _now(self) -> float:
        return self._now_override if self._now_override >= 0 else float(QDateTime.currentMSecsSinceEpoch())

    # ---- derived values for QML
    def _g_bar(self):
        return 0 if (not self._cfg or not self._cfg['enabled'] or self._hidden) else self._bar_h
    barHeight = Property(int, _g_bar, notify=layoutChanged)

    def _g_font(self):
        return self._font
    fontPx = Property(int, _g_font, notify=layoutChanged)

    def _g_line(self):
        return self._line_h
    lineHeight = Property(int, _g_line, notify=layoutChanged)

    def _g_lane_w(self):
        return self._lane_w
    laneWidth = Property(float, _g_lane_w, notify=layoutChanged)

    def _g_lane_x(self):
        return self._lane_x
    laneX = Property(int, _g_lane_x, notify=layoutChanged)

    def _slot_span(self):
        """(x, width) of the slot inside the bar, in whole pixels."""
        total = int(round_half_up(self._width))
        w = min(total, int(round_half_up(self._slot_w)))
        return (total - w if self._slot_end else 0), w

    slotX = Property(int, lambda s: s._slot_span()[0], notify=layoutChanged)
    slotWidth = Property(int, lambda s: s._slot_span()[1], notify=layoutChanged)

    def _g_rows(self):
        return self._cfg['rows'] if self._cfg else 1
    laneCount = Property(int, _g_rows, notify=layoutChanged)

    def _g_speed(self):
        return self._cfg['speed'] * self._font if self._cfg else 0.0
    speedPx = Property(float, _g_speed, notify=layoutChanged)

    def _g_tops(self):
        if not self._cfg:
            return []
        free = self._bar_h - self._cfg['rows'] * self._line_h
        return [round_half_up(free / 2 + k * self._line_h) for k in range(self._cfg['rows'])]
    laneTops = Property('QVariantList', _g_tops, notify=layoutChanged)

    def _g_fg(self):
        return _rgba(css_rgba(self._cfg['color'])) if self._cfg else QColor(0, 0, 0, 0)
    fgColor = Property(QColor, _g_fg, notify=layoutChanged)

    def _g_bg(self):
        return _rgba(css_rgba(self._cfg['background'])) if self._cfg else QColor(0, 0, 0, 0)
    bgColor = Property(QColor, _g_bg, notify=layoutChanged)

    def _g_clock_on(self):
        return bool(self._cfg and self._cfg['clock']['enabled'] and self._cfg['enabled'])
    clockOn = Property(bool, _g_clock_on, notify=layoutChanged)

    def _g_clock_x(self):
        return self._clock_x
    clockX = Property(int, _g_clock_x, notify=layoutChanged)

    def _g_clock_w(self):
        return self._clock_w
    clockWidth = Property(int, _g_clock_w, notify=layoutChanged)

    def _g_clock_img(self):
        return self._clock_img
    clockImage = Property(QImage, _g_clock_img, notify=clockChanged)

    def _g_lane0(self):
        return self._lanes[0]
    lane0 = Property(QObject, _g_lane0, constant=True)

    def _g_lane1(self):
        return self._lanes[1]
    lane1 = Property(QObject, _g_lane1, constant=True)

    def lane(self, k: int) -> LaneModel:
        return self._lanes[k]

    # ---- selection
    def _select(self) -> list[dict]:
        if not self._cfg or not self._cfg['enabled']:
            return []
        return select_items(self._items, self._cfg['select'], self._now())

    def _reselect(self):
        if not self._cfg or not self._cfg['enabled']:
            return
        self._expiry.stop()
        listing = self._select()
        rows = self._cfg['rows']
        if [item_key(i) for i in listing] != [item_key(i) for i in self._selected]:
            self._selected = listing
            for lane in self._lanes[:rows]:
                lane.idx = (resume_index(listing, lane.last_key, rows) if lane.last_key is not None
                            else (lane.k % len(listing) if listing else 0))
        self._arm_expiry()
        for lane in self._lanes[:self._cfg['rows']]:
            self._extend(lane)
        self._update_visibility()

    def _arm_expiry(self):
        if not self._cfg or self._now_override >= 0:
            return
        now = self._now()
        at = next_expiry(self._items, self._cfg['select'], now)
        if at is not None:
            self._expiry.start(int(min(2 ** 31 - 1, max(1000, at - now + 50))))

    # ---- geometry and the clock
    def _relayout(self, force: bool = False):
        cfg = self._cfg
        if not cfg or not cfg['enabled']:
            self._teardown()
            return
        w, h = self._width, 0.0
        rw, rh = self._ref
        font = font_px(cfg, rw or w, rh or h or w)
        before = (self._font, self._lane_w, self._bar_h)
        if font != self._font:
            self._clock_min = 0.0      # the minimum width belongs to a font size: a new size measures again
        self._font = font
        self._line_h = round_half_up(font * LINE_HEIGHT)
        self._bar_h = bar_height(cfg, font)
        self._update_clock_geometry()
        changed = force or before != (self._font, self._lane_w, self._bar_h)
        self.layoutChanged.emit()
        if changed:
            self._rebuild_lanes()
        self._update_visibility()

    def _clock_strings(self) -> tuple[str, str]:
        return clock_text(datetime.fromtimestamp(self._now() / 1000), self._cfg['clock'], self._cfg['locale'])

    def _update_clock_geometry(self):
        cfg = self._cfg
        slot_x, slot_w = self._slot_span()
        left = float(slot_w if slot_x == 0 and slot_w else 0)            # free span [left, right) between the slot and the edge
        right = float(slot_x if slot_x > 0 else int(round_half_up(self._width)) if slot_w else self._width)
        if not cfg['clock']['enabled']:
            self._clock_w = 0
            self._clock_x = 0
            self._lane_x = int(left)
            self._lane_w = max(0.0, right - left)
            self._clock_img = QImage()
            return
        time_text, date_text = self._clock_strings()
        natural, _, _ = clock_layout(time_text, date_text, cfg, self._font)
        box_w = max(natural, self._clock_min)
        self._clock_min = max(self._clock_min, float(round_half_up(natural)))   # never narrower than it has been
        wpx = max(1, round_half_up(box_w))
        if cfg['clock']['position'] == 'start':
            self._clock_x, self._lane_x = int(left), int(left) + wpx
            self._lane_w = max(0.0, right - self._lane_x)
        else:
            self._clock_x = max(int(left), round_half_up(right - box_w))
            wpx = int(round_half_up(right)) - self._clock_x if self._width else wpx
            self._lane_x = int(left)
            self._lane_w = float(self._clock_x) - left
        self._clock_w = wpx
        self._clock_img = render_clock(cfg, time_text, date_text, self._font, self._bar_h, box_w, natural, wpx)
        self.clockChanged.emit()
        self._arm_clock()

    def _arm_clock(self):
        self._clock_timer.stop()
        if self._now_override >= 0 or not self._cfg or not self._cfg['enabled'] or not self._cfg['clock']['enabled']:
            return
        period = 1000 if self._cfg['clock']['seconds'] else 60000
        self._clock_timer.start(int(period - (self._now() % period) + 5))   # aligned to the next second or minute

    def _tick_clock(self):
        if not self._cfg or not self._cfg['enabled'] or not self._cfg['clock']['enabled']:
            return
        time_text, date_text = self._clock_strings()
        key = f'{time_text}|{date_text}'
        if key != self._clock_text:
            self._clock_text = key
            old = (self._lane_w, self._clock_w)
            self._update_clock_geometry()
            if old != (self._lane_w, self._clock_w):
                self.layoutChanged.emit()
                self._rebuild_lanes()
        self._arm_clock()

    def _teardown(self):
        self._gen += 1
        self._expiry.stop()
        self._clock_timer.stop()
        for lane in self._lanes:
            lane.clear()
            lane.last_key = None
        self._selected = []
        self._clock_img = QImage()
        self._hidden = False
        self.clockChanged.emit()
        self.layoutChanged.emit()

    # ---- lanes
    def _rebuild_lanes(self):
        cfg = self._cfg
        self._gen += 1
        rows = cfg['rows']
        for lane in self._lanes:
            lane.clear()
        for lane in self._lanes[:rows]:
            lane.idx = (resume_index(self._selected, lane.last_key, rows) if lane.last_key is not None
                        else (lane.k % len(self._selected) if self._selected else 0))
        for lane in self._lanes[rows:]:
            lane.last_key = None
        self.lanesReset.emit()
        for lane in self._lanes[:rows]:
            self._extend(lane)

    def _extend(self, lane: LaneModel):
        while len(lane.pages) < PAGES_AHEAD and self._add_page(lane):
            pass

    def _add_page(self, lane: LaneModel) -> bool:
        cfg = self._cfg
        if not self._selected or self._lane_w <= 0 or not self._parsed:
            return False
        runs, width, last_key, nxt = build_page(self._selected, lane.idx, cfg['rows'], self._parsed, cfg, float(self._font), self._lane_w)
        lane.idx, lane.last_key = nxt, last_key
        page = Page(self._next_pid, lane.next_start, width)
        self._next_pid += 1
        lane.next_start += width
        lane.add(page)
        args = (runs, width, self._line_h_exact(), float(self._font), css_rgba(cfg['color']), css_rgba(cfg['background']),
                self._line_h)
        if self._sync or len(lane.pages) == 1:
            lane.set_tiles(page.pid, render_tiles(*args))     # the first page is there at once, the others while it crawls
        else:
            self._pool.start(_Job(self._signals, self._gen, lane.k, page.pid, args))
        return True

    def _line_h_exact(self) -> float:
        return LINE_HEIGHT * self._font

    @Slot(int, int, int, object)
    def _page_done(self, gen, lane, pid, tiles):
        if gen == self._gen:
            self._lanes[lane].set_tiles(pid, tiles)

    @Slot(float)
    def advance(self, t):
        """Lane time `t` in seconds since the last `lanesReset`: retire the pages that left, prepare the next ones."""
        if not self._cfg or not self._cfg['enabled']:
            return
        self._t = t
        px = self._cfg['speed'] * self._font
        for lane in self._lanes[:self._cfg['rows']]:
            while lane.pages and lane.pages[0].start + lane.pages[0].width - px * t <= 0:
                lane.drop_first()
            self._extend(lane)
        self._update_visibility()

    def _update_visibility(self):
        if not self._cfg or not self._cfg['enabled']:
            return
        busy = bool(self._selected) or self._cfg['clock']['enabled'] or any(l.pages for l in self._lanes)
        if busy == (not self._hidden):
            return
        self._hidden = not busy
        self.layoutChanged.emit()


@QmlElement
class TickerTile(QQuickItem):
    """One texture of a page: `image` is the tile with `padding` pixels of neighbouring content on the left and right; the item
    is as wide as the tile without them and draws it with a linear filter, so any fractional position is smooth and tiles
    join without seams."""

    imageChanged = Signal()
    paddingChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._image = QImage()
        self._padding = 1
        self._dirty = False
        self.setFlag(QQuickItem.Flag.ItemHasContents, True)

    def _get_image(self):
        return self._image

    def _set_image(self, img):
        self._image = img if isinstance(img, QImage) else QImage()
        self._dirty = True
        self.setWidth(max(0, self._image.width() - 2 * self._padding))
        self.setHeight(self._image.height())
        self.imageChanged.emit()
        self.update()

    image = Property(QImage, _get_image, _set_image, notify=imageChanged)

    def _get_padding(self):
        return self._padding

    def _set_padding(self, value):
        self._padding = max(0, int(value))
        self._dirty = True
        self.paddingChanged.emit()
        self._set_image(self._image)

    padding = Property(int, _get_padding, _set_padding, notify=paddingChanged)

    def updatePaintNode(self, old, data):
        if self._image.isNull() or self.window() is None:
            return None
        node = old
        if node is None:
            node = QSGSimpleTextureNode()
            node.setOwnsTexture(True)
            node.setFiltering(QSGTexture.Filtering.Linear)
            self._dirty = True
        if self._dirty:
            tex = self.window().createTextureFromImage(self._image)
            node.setTexture(tex)
            self._dirty = False
        node.setRect(QRectF(0, 0, self.width(), self.height()))
        node.setSourceRect(QRectF(self._padding, 0, self.width(), self.height()))
        return node
