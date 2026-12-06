"""On-screen keyboard of the native viewer: the logic of webui/src/keyboard.js, without the drawing.

Layouts are the generated data of webui/src/keyboard (AOSP LatinIME, Apache-2.0, see its NOTICE). KeyboardLogic keeps the
state (page, shift, caps lock, digit pad, layout) and turns a tap into actions: ('text', s) and ('key', name).
KeyboardModel exposes it to QML: rows, page, numeric, layoutId, the slots tap, tapAlt, focusKind and reset, and the
signals text(str) and key(str) for the actions. The drawing is in the QML files of this folder.
"""
import json
import logging
import os
import re
import time
import unicodedata
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Property, QObject, Signal, Slot
from PySide6.QtQml import QmlElement

log = logging.getLogger(__name__)
QML_IMPORT_NAME = 'UniTotem.Native'
QML_IMPORT_MAJOR_VERSION = 1

FALLBACK = 'en-US'
ROW_WEIGHT = 786.0        # every row of the tablet layout is this wide (LatinIME's % widths times 7.86)
ARROW_WEIGHT = 70.74
DOUBLE_TAP_S = 0.4        # two shift taps closer than this are caps lock
NUMERIC_KINDS = ('number', 'tel')
LEGACY = {'english': 'en-US', 'italian': 'it', 'german': 'de', 'french': 'fr', 'spanish': 'es', 'brazilian': 'pt-BR',
          'russian': 'ru', 'polish': 'pl', 'czech': 'cs', 'greek': 'el', 'turkish': 'tr', 'ukrainian': 'uk'}
DISPLAY = {'{bksp}': '⌫', '{enter}': '⏎', '{shift}': '⇧', '{tab}': '⇥', '{space}': ' ', '{sym1}': '?123', '{sym2}': '~ [ <',
           '{abc}': 'ABC', '{left}': '◀', '{right}': '▶', '{numpad}': '▦', '{gap}': ' '}
FUNCTION_TOKENS = {'tab': '{tab}', 'bksp': '{bksp}', 'enter': '{enter}', 'shift': '{shift}', 'space': '{space}', 'sym1': '{sym1}',
                   'sym2': '{sym2}', 'abc': '{abc}', 'numpad': '{numpad}', 'left': '{left}', 'right': '{right}'}
TOKEN_FN = {token: name for name, token in FUNCTION_TOKENS.items()}
SPECIAL = {'{bksp}': 'Backspace', '{enter}': 'Enter', '{tab}': 'Tab', '{left}': 'ArrowLeft', '{right}': 'ArrowRight'}
REPEATING = {'bksp', 'left', 'right'}
NUMERIC_ROWS = (('1', '2', '3'), ('4', '5', '6'), ('7', '8', '9'), ('{bksp}', '0', '{enter}'))
NUMERIC_MANUAL_ROWS = (('1', '2', '3'), ('4', '5', '6'), ('7', '8', '9'), ('{abc}', '0', '{bksp}', '{enter}'))
BRACED = re.compile(r'\{.+\}')
LAYOUT_ID = re.compile(r'[A-Za-z0-9_-]{1,32}(?:/[A-Za-z0-9_-]{1,32})?')


def keyboard_dir() -> Optional[Path]:
    """The layout data: $UNITOTEM_KEYBOARD_DIR, else keyboard/ of this plugin's package, else the source tree (webui/src/keyboard)."""
    env = os.environ.get('UNITOTEM_KEYBOARD_DIR')
    if env:
        return Path(env)
    package = Path(__file__).resolve().parents[1] / 'keyboard'
    if (package / 'index.json').is_file():
        return package
    for parent in Path(__file__).resolve().parents:
        source = parent / 'webui' / 'src' / 'keyboard'
        if (source / 'index.json').is_file():
            return source
    return None


def parse_layout_id(layout_id) -> Optional[tuple]:
    """'it', 'bg/bulgarian_bds' or a legacy name -> (language, variant or None); None when the text is not a layout id."""
    if not isinstance(layout_id, str) or not LAYOUT_ID.fullmatch(layout_id):
        return None
    lang, slash, variant = layout_id.partition('/')
    return LEGACY.get(lang, lang), (variant if slash else None)


def _or(value, fallback):
    return fallback if value is None else value


def _capital(text: str) -> str:
    """The capital of a text; a text whose capital changes its length (sharp s) stays as it is."""
    up = text.upper()
    return up if len(up) == len(text) else text


def _pairs(items) -> list:
    """Long-press entries: a text, or [label, text] (mirrored brackets, ligatures)."""
    return [(p[0], p[1] if len(p) > 1 else p[0]) if isinstance(p, list) else (p, p) for p in (items or [])]


def _caps_popup(key: dict):
    if key.get('L') is not None:
        return key['L']
    if key.get('l') is None:
        return None
    return [[_capital(x) for x in p] if isinstance(p, list) else _capital(p) for p in key['l']]


def _fit_rows(rows, symbols: bool) -> list:
    """Full-width rows with UniTotem's own keys: the arrows after the space bar and, on the symbol pages, the digit pad key
    after ABC. A row without a space bar is widened in proportion when it is narrower than ROW_WEIGHT."""
    out = []
    for row in rows:
        if not any(k.get('f') == 'space' for k in row):
            total = sum(k['w'] for k in row)
            out.append(row if total >= ROW_WEIGHT or total <= 0 else [dict(k, w=k['w'] * ROW_WEIGHT / total) for k in row])
            continue
        keys = []
        for k in row:
            keys.append(k)
            if symbols and k.get('f') == 'abc':
                keys.append({'f': 'numpad', 'w': ARROW_WEIGHT})
        keys += [{'f': 'left', 'w': ARROW_WEIGHT}, {'f': 'right', 'w': ARROW_WEIGHT}]
        others = sum(k['w'] for k in keys if k.get('f') != 'space')
        out.append([dict(k, w=ROW_WEIGHT - others) if k.get('f') == 'space' else k for k in keys])
    return out


def _cell(key: dict, mode: str, display: dict) -> dict:
    """One key of a page: its token (a function token, a character or a gap), weight and long-press entries."""
    if key.get('f'):
        token = FUNCTION_TOKENS.get(key['f'], '{gap}')
        if key.get('t'):
            display[token] = key['t']
        return {'token': token, 'w': key['w'], 'popup': []}
    text = key.get('k')
    if not text or re.search(r'\s', text):
        return {'token': '{gap}', 'w': key['w'], 'popup': []}
    caps = _or(key.get('u'), _capital(text))
    if mode == 'shift':
        token, src = _or(key.get('s'), caps), _or(key.get('S'), _caps_popup(key))
    elif mode == 'caps':
        token, src = caps, _caps_popup(key)
    else:
        token, src = text, key.get('l')
    if key.get('t'):
        display[token] = key['t']
    return {'token': token, 'w': key['w'], 'popup': _pairs(src)}


def _page_of(rows, mode: str, symbols: bool, display: dict) -> list:
    """One page as rows of cells (see _cell); `display` collects the labels the file gives to tokens."""
    return [[_cell(key, mode, display) for key in row] for row in _fit_rows(rows, symbols)]


def _is_letter(text: str) -> bool:
    return len(text) == 1 and unicodedata.category(text).startswith('L')


def _has_letter(text: str) -> bool:
    return any(unicodedata.category(ch).startswith('L') for ch in text)


def _fn(token: str) -> str:
    if token in TOKEN_FN:
        return TOKEN_FN[token]
    return 'gap' if BRACED.fullmatch(token) else ''


class KeyboardLogic:
    """State and key behaviour of the keyboard (Qt-free). `directory` holds index.json and layouts/ (default: keyboard_dir())."""

    def __init__(self, directory=None):
        self.dir = Path(directory) if directory else keyboard_dir()
        self._index = None
        self._records = {}
        self._symbols = None
        self._layout = None
        self.loaded_id = None
        self.layout_id = FALLBACK
        self.page = 'letters'        # letters | sym1 | sym2
        self.shift = False
        self.caps = False
        self.numeric = False         # the digit pad is on show
        self.manual_numeric = False  # the digit pad was opened from the symbols page (`?123` key)
        self._last_shift = float('-inf')
        self._kind = ''              # kind of the last field that had the focus
        self.set_layout(FALLBACK)

    # ── layout data ──────────────────────────────────────────────────────

    def _read(self, *parts):
        if self.dir is None:
            return None
        try:
            with open(self.dir.joinpath(*parts), encoding='utf-8') as f:
                return json.load(f)
        except (OSError, ValueError):
            log.warning('keyboard: cannot read %s', os.path.join(*parts))
            return None

    def _languages(self) -> dict:
        if self._index is None:
            self._index = {item['id']: item for item in (self._read('index.json') or [])}
        return self._index

    def _record(self, lang: str):
        if lang not in self._languages():
            return None
        if lang not in self._records:
            self._records[lang] = self._read('layouts', lang + '.json')
        return self._records[lang]

    def _symbol_pages(self) -> list:
        if self._symbols is None:
            self._symbols = self._read('symbols.json') or []
        return self._symbols

    def set_layout(self, layout_id) -> None:
        """Loads a layout ('it', 'de/qwertz', a legacy name); an unknown one loads en-US, as the page does."""
        self.layout_id = layout_id if isinstance(layout_id, str) else FALLBACK
        parsed = parse_layout_id(layout_id)
        record = self._record(parsed[0]) if parsed else None
        if record is None:
            parsed = (FALLBACK, None)
            record = self._record(FALLBACK)
        variants = (record or {}).get('variants') or {}
        if not variants:
            self._layout = None
            self.loaded_id = None
            return
        name = parsed[1] if parsed[1] in variants else next(iter(variants))
        display = {}
        symbols = record.get('symbols') or self._symbol_pages()
        rows = variants[name]
        pages = {'default': _page_of(rows, '', False, display), 'caps': _page_of(rows, 'caps', False, display),
                 'shift': _page_of(rows, 'shift', False, display)}
        for index, page in enumerate(('sym1', 'sym2')):
            pages[page] = _page_of(symbols[index], '', True, display)
        self._layout = {'pages': pages, 'display': display}
        self.loaded_id = parsed[0] if name == next(iter(variants)) else f'{parsed[0]}/{name}'

    # ── what is on show ──────────────────────────────────────────────────

    @property
    def layout_name(self) -> str:
        """The page as the keyboard names it: default, caps, shift, sym1 or sym2 (the digit pad is 'default')."""
        if self.numeric:
            return 'default'
        if self.page != 'letters':
            return self.page
        return 'caps' if self.caps else ('shift' if self.shift else 'default')

    def _hint(self, token: str, fn: str, alts: list) -> str:
        """The first long-press label, shown at the top right of a key: on the letters page only letters that have a symbol."""
        if fn or not alts or not alts[0]['label']:
            return ''
        first = alts[0]['label']
        if self.page == 'letters' and not (_is_letter(token) and not _has_letter(first)):
            return ''
        return first

    def _keys(self) -> list:
        if self.numeric:
            source = NUMERIC_MANUAL_ROWS if self.manual_numeric else NUMERIC_ROWS
            rows = [[{'token': t, 'w': 1.0, 'popup': []} for t in row] for row in source]
            labels = DISPLAY
        elif self._layout is None:
            return []
        else:
            rows = self._layout['pages'][self.layout_name]
            labels = {**DISPLAY, **self._layout['display']}
        out = []
        for i, row in enumerate(rows, 1):
            line = []
            for j, cell in enumerate(row, 1):
                token, fn = cell['token'], _fn(cell['token'])
                alts = [{'label': label, 'text': text} for label, text in cell['popup']]
                line.append({'id': f'r{i}c{j}', 'token': token, 'label': '' if fn == 'gap' else labels.get(token, token),
                             'weight': float(cell['w']), 'fn': fn, 'text': '' if fn else token, 'alts': alts,
                             'hint': self._hint(token, fn, alts), 'on': fn == 'shift' and (self.shift or self.caps),
                             'repeat': fn in REPEATING})
            out.append(line)
        return out

    def rows(self) -> list:
        """The rows of the page on show; each key: id, label, weight, fn, text, alts, hint, on, repeat."""
        return [[{k: v for k, v in key.items() if k != 'token'} for key in row] for row in self._keys()]

    def _find(self, key_id) -> Optional[dict]:
        if not isinstance(key_id, str):
            return None
        return next((key for row in self._keys() for key in row if key['id'] == key_id), None)

    # ── input ────────────────────────────────────────────────────────────

    def _after_key(self) -> None:
        if self.shift and not self.caps:
            self.shift = False

    def tap(self, key_id, now: Optional[float] = None) -> list:
        """Types a key on release: the actions it causes. `now` in seconds (monotonic) for the caps lock double tap."""
        key = self._find(key_id)
        if key is None:
            return []
        now = time.monotonic() if now is None else float(now)
        token = key['token']
        if token == '{shift}':
            if self.caps:
                self.caps = self.shift = False
            elif self.shift and now - self._last_shift < DOUBLE_TAP_S:
                self.caps, self.shift = True, False
            else:
                self.shift = not self.shift
            self._last_shift = now
            return []
        if token == '{numpad}':
            self.manual_numeric = self.numeric = True
            return []
        if token == '{abc}' and self.manual_numeric:
            self.manual_numeric = self.numeric = False
            self.page = 'letters'
            return []
        if token in ('{sym1}', '{sym2}', '{abc}'):
            self.page = 'letters' if token == '{abc}' else token[1:-1]
            return []
        actions = []
        if token in SPECIAL:
            actions.append(('key', SPECIAL[token]))
        elif token == '{space}':
            actions.append(('text', ' '))
        elif not BRACED.fullmatch(token):
            actions.append(('text', token))
        self._after_key()
        return actions

    def tap_alt(self, key_id, index) -> list:
        """Types the long-press entry `index` of a key (nothing when there is no such entry)."""
        key = self._find(key_id)
        if key is None or type(index) is not int or not 0 <= index < len(key['alts']):
            return []
        actions = [('text', key['alts'][index]['text'])]
        self._after_key()
        return actions

    def focus_kind(self, kind) -> None:
        """A field got the focus: a number or tel field shows the digit pad, any other field leaves it."""
        self._kind = kind if isinstance(kind, str) else ''
        wants = self._kind in NUMERIC_KINDS
        if not self.manual_numeric and wants != self.numeric:
            self.numeric = wants
        if self.manual_numeric and not wants:
            self.manual_numeric = self.numeric = False

    def reset(self) -> None:
        """Back to the letters, shift and caps lock off; the digit pad stays on only for a number or tel field."""
        self.page = 'letters'
        self.shift = self.caps = self.manual_numeric = False
        self.numeric = self._kind in NUMERIC_KINDS
        self._last_shift = float('-inf')


@QmlElement
class KeyboardModel(QObject):
    """QML side of KeyboardLogic. Every state change emits rowsChanged; text and key carry the actions of a tap."""

    rowsChanged = Signal()
    numericChanged = Signal()
    pageChanged = Signal()
    layoutIdChanged = Signal()
    text = Signal(str)
    key = Signal(str)

    def __init__(self, parent=None, directory=None):
        super().__init__(parent)
        self._logic = KeyboardLogic(directory)
        self._snapshot = self._state()

    def _state(self) -> tuple:
        logic = self._logic
        return (logic.page, logic.numeric, logic.shift, logic.caps, logic.layout_id)

    def _apply(self, actions: list) -> None:
        before, after = self._snapshot, self._state()
        self._snapshot = after
        if before[0] != after[0]:
            self.pageChanged.emit()
        if before[1] != after[1]:
            self.numericChanged.emit()
        if before[4] != after[4]:
            self.layoutIdChanged.emit()
        if before != after:
            self.rowsChanged.emit()
        for kind, value in actions:
            (self.text if kind == 'text' else self.key).emit(value)

    def _get_layout_id(self) -> str:
        return self._logic.layout_id

    def _set_layout_id(self, value) -> None:
        self._logic.set_layout(str(value))
        self._apply([])

    def _get_rows(self) -> list:
        return self._logic.rows()

    layoutId = Property(str, _get_layout_id, _set_layout_id, notify=layoutIdChanged)
    rows = Property(list, _get_rows, notify=rowsChanged)
    numeric = Property(bool, lambda s: s._logic.numeric, notify=numericChanged)
    page = Property(str, lambda s: s._logic.page, notify=pageChanged)

    @Slot(str)
    def tap(self, keyId: str) -> None:
        self._apply(self._logic.tap(keyId))

    @Slot(str, int)
    def tapAlt(self, keyId: str, index: int) -> None:
        self._apply(self._logic.tap_alt(keyId, index))

    @Slot(str)
    def focusKind(self, kind: str) -> None:
        self._logic.focus_kind(kind)
        self._apply([])

    @Slot()
    def reset(self) -> None:
        self._logic.reset()
        self._apply([])
