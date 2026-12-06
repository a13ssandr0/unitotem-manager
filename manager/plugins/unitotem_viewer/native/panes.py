"""Pane bookkeeping of the native stage: which panes exist, which `Show` waits for its pane, and the model the QML `Repeater` reads.

`PaneBook` is pure Python (no Qt) so the rules can be tested without a display; `PaneModel` is the Qt list model over it. A surviving
pane keeps its row and so its QML item: a split, a close or a splitter drag never re-creates it, so its media keeps playing.
"""
from __future__ import annotations

from typing import Any, Optional

from PySide6.QtCore import QAbstractListModel, QModelIndex, Qt

from .layout import Rect, clamp, clamp_zoom, css_to_qt_color, layout_rects, number, sanitize_tree

IdRole = Qt.ItemDataRole.UserRole + 1
XRole, YRole, WRole, HRole = (Qt.ItemDataRole.UserRole + n for n in (2, 3, 4, 5))
MainRole = Qt.ItemDataRole.UserRole + 6


class PaneBook:
    """The panes of one window and the shows waiting for them.

    - `set_layout` takes a tree as the manager sent it; an invalid one is ignored and the old one kept (returns None).
    - `show(pane, payload)`: pane None (or < 1) is the main pane. A pane the layout has not created yet, or whose item is not up yet,
      is waited for: the latest payload per pane is kept (`pendingShows` of the page). Returns the deliveries to make now.
    - `ready(pane)` / `gone(pane)`: the QML item of a pane appeared / went; `ready` returns what was waiting for it."""

    def __init__(self):
        self.rects: dict[int, Rect] = {1: (0.0, 0.0, 100.0, 100.0)}     # the window's own first pane exists before any layout
        self.layout_seen = False
        self._ready: set[int] = set()
        self._pending: dict[int, dict] = {}
        self._last: dict[int, dict] = {}

    @property
    def ids(self) -> list[int]:
        return list(self.rects)

    @property
    def main(self) -> int:
        return next(iter(self.rects))

    def set_layout(self, tree) -> Optional[tuple[list[int], list[int], list[tuple[int, dict]]]]:
        """Applies a tree: returns (ids in tree order, ids removed, shows to deliver now) or None when the tree is not valid.
        The shows are the waiting ones whose pane exists and is up; the others are delivered by `ready`."""
        clean = sanitize_tree(tree)
        if clean is None:
            return None
        rects = layout_rects(clean)
        removed = [pane for pane in self.rects if pane not in rects]
        for pane in removed:
            self._ready.discard(pane)
            self._pending.pop(pane, None)
            self._last.pop(pane, None)
        self.rects = rects
        self.layout_seen = True
        for pane in [p for p in self._pending if p not in rects]:      # the page clears what the layout did not create
            del self._pending[pane]
        deliver = []
        for pane in [p for p in self._pending if p in self._ready]:
            deliver += self.ready(pane)
        return list(rects), removed, deliver

    @staticmethod
    def explicit(pane) -> Optional[int]:
        """The pane id a command names, None when it names none (the main pane is meant)."""
        return pane if isinstance(pane, int) and not isinstance(pane, bool) and pane >= 1 else None

    def show(self, pane, payload: dict) -> list[tuple[int, dict]]:
        named = self.explicit(pane)
        if named is not None and (not self.layout_seen or named not in self.rects):
            self._pending[named] = payload
            return []
        target = self.main if named is None else named
        if target not in self._ready:
            self._pending[target] = payload
            return []
        self._last[target] = payload
        return [(target, payload)]

    def ready(self, pane: int) -> list[tuple[int, dict]]:
        self._ready.add(pane)
        payload = self._pending.pop(pane, None)
        if payload is None:
            return []
        self._last[pane] = payload
        return [(pane, payload)]

    def gone(self, pane: int) -> None:
        self._ready.discard(pane)

    def current(self, pane: int) -> Optional[dict]:
        """The payload last delivered to a pane (what it shows or is about to)."""
        return self._last.get(pane)

    def shown(self) -> dict[int, dict]:
        return dict(self._last)


class PaneModel(QAbstractListModel):
    """Rows `id, x, y, w, h (percent of the panes box), main`, in tree order; rows of surviving panes are updated in place."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[tuple[int, Rect]] = [(1, (0.0, 0.0, 100.0, 100.0))]

    def roleNames(self):
        return {IdRole: b'paneId', XRole: b'px', YRole: b'py', WRole: b'pw', HRole: b'ph', MainRole: b'isMain'}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or not 0 <= index.row() < len(self._rows):
            return None
        pane, rect = self._rows[index.row()]
        return {IdRole: pane, XRole: rect[0], YRole: rect[1], WRole: rect[2], HRole: rect[3],
                MainRole: index.row() == 0}.get(role)

    def ids(self) -> list[int]:
        return [pane for pane, _ in self._rows]

    def apply(self, rects: dict[int, Rect]) -> None:
        """Brings the rows to `rects` (an ordered mapping): removes closed panes, inserts new ones at their place, moves survivors only if
        their order changed, and reports a geometry change as `dataChanged`."""
        wanted = list(rects)
        for row in range(len(self._rows) - 1, -1, -1):
            if self._rows[row][0] not in rects:
                self.beginRemoveRows(QModelIndex(), row, row)
                del self._rows[row]
                self.endRemoveRows()
        for position, pane in enumerate(wanted):
            have = self.ids()
            if position < len(have) and have[position] == pane:
                continue
            if pane in have:
                source = have.index(pane)
                self.beginMoveRows(QModelIndex(), source, source, QModelIndex(), position if position < source else position + 1)
                self._rows.insert(position, self._rows.pop(source))
                self.endMoveRows()
            else:
                self.beginInsertRows(QModelIndex(), position, position)
                self._rows.insert(position, (pane, rects[pane]))
                self.endInsertRows()
        for row, (pane, old) in enumerate(self._rows):
            if rects[pane] != old:
                self._rows[row] = (pane, rects[pane])
                self.dataChanged.emit(self.index(row), self.index(row), [XRole, YRole, WRole, HRole])
        if self._rows:      # the main pane is the first row: its flag moves when the order does
            self.dataChanged.emit(self.index(0), self.index(len(self._rows) - 1), [MainRole])


# ── the Show payload ─────────────────────────────────────────────────────────

CONTAINERS = ('boot', 'web', 'image', 'video', 'audio')      # index of the protocol's `container` (= media type + 1)
FITS = ('contain', 'cover', 'fill')


def _container_kind(value) -> Optional[str]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return CONTAINERS[value] if 0 <= value < len(CONTAINERS) else None
    if isinstance(value, str):
        text = value.strip().lower()
        if text in CONTAINERS:
            return text
        if text.isdigit() and int(text) < len(CONTAINERS):
            return CONTAINERS[int(text)]
    return None


def normalize_show(payload: dict) -> dict:
    """What a pane needs from a `Show`: `src`, `container` (kind name, None = unknown: the type is probed), `fit` (0..2), `bg` (Qt colour string or
    ''), `volume` 0..1, `muted`, `zoom` 0.25..5, `pinch`, `idle`. Both the wire keys (`bg_color`, `allow_pinch_zoom`) and the short ones
    (`bg`, `pinch`) are read; whatever arrives is clamped, nothing is refused."""
    payload = payload if isinstance(payload, dict) else {}
    fit = payload.get('fit', 0)
    if isinstance(fit, str):
        fit = FITS.index(fit) if fit in FITS else 0
    elif isinstance(fit, bool) or not isinstance(fit, int) or not 0 <= fit < len(FITS):
        fit = 0
    bg = payload.get('bg_color', payload.get('bg', ''))
    bg = css_to_qt_color(bg) if isinstance(bg, str) and bg.strip() else ''
    return {
        'src': str(payload.get('src') or ''),
        'container': _container_kind(payload.get('container')),
        'fit': fit,
        'bg': bg,
        'volume': clamp(number(payload.get('volume'), 1.0), 0.0, 1.0),
        'muted': bool(payload.get('muted', False)),
        'zoom': clamp_zoom(payload.get('zoom')),
        'pinch': bool(payload.get('allow_pinch_zoom', payload.get('pinch', False))),
        'idle': bool(payload.get('idle', False)),
    }


def kind_of_mime(mime: str) -> str:
    """The container for a Content-Type: audio, video, image, else a web page (what the page of the CEF viewer does)."""
    mime = (mime or '').lower()
    for kind in ('audio', 'video', 'image'):
        if mime.startswith(kind):
            return kind
    return 'web'


def detect_container(src: str, timeout: float = 5.0) -> str:
    """Probes a URL with HEAD for the type of its content; anything that fails or is not media is a web page.
    Blocking: call from a worker thread. Only http(s) is probed; a local path is classified by its content type guess."""
    import mimetypes
    import ssl
    import urllib.request
    if src.startswith(('/', 'file://')):
        return kind_of_mime(mimetypes.guess_type(src)[0] or '')
    if not src.startswith(('http://', 'https://')):
        return 'web'
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE        # the node's own certificate and kiosk content, as `disable-web-security` of the CEF viewer
    request = urllib.request.Request(src, method='HEAD')
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
            return kind_of_mime(response.headers.get('Content-Type', ''))
    except (OSError, ValueError):
        return 'web'
