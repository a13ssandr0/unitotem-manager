"""PDF pages for the native viewer: Poppler renders each page once at the pane size into an on-disk cache of WebP images.

The view only ever shows an image. A cached page is a full pane (physical pixels) with the paper placed by the fit mode
and the background colour around it, so it is displayed 1:1 with no resampling.

Cache layout: <cacheDir>/<content hash>/<set key>/<page>.webp. The set key hashes width, height, rotation, fit and
background (and the cache format version), so the full key of a page is (content hash, set key, page). Files are written
to a temporary name and renamed, a half-written file is never seen, and a leftover temporary file is removed at the next
start. A new set is built first (its current page), the old sets of the same content are deleted only afterwards.

Renderer: `gir1.2-poppler-0.18` with `python3-gi` and `python3-gi-cairo` (Debian and Ubuntu packages, in process, no
compile). Encoder: Pillow (`python3-pil`, already a dependency of the manager).
"""
import hashlib
import io
import logging
import math
import os
import re
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Optional
from urllib.parse import parse_qs, unquote, urlsplit

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot
from PySide6.QtQml import QmlElement

log = logging.getLogger(__name__)
QML_IMPORT_NAME = 'UniTotem.Native'
QML_IMPORT_MAJOR_VERSION = 1

FIT_NAMES = ('contain', 'cover', 'fill')
CACHE_VERSION = 1
MAX_SIDE = 8192            # largest pane side rendered
MAX_PAGE = 1_000_000       # page numbers beyond this are nonsense
LOSSLESS_LIMIT = 3         # lossless is kept while it is at most this many times the per-page share of the PDF
LOSSY_QUALITY = 92
AHEAD_PAGES = 2            # pages rendered after the shown one
BUDGET_FACTOR = 4          # a set never keeps more than this many times the PDF size (or BUDGET_FLOOR)
BUDGET_FLOOR = 2 << 20
PAPER = (255, 255, 255)

_NAMED = {'black': (0, 0, 0), 'white': (255, 255, 255), 'red': (255, 0, 0), 'green': (0, 128, 0), 'blue': (0, 0, 255),
          'gray': (128, 128, 128), 'grey': (128, 128, 128), 'yellow': (255, 255, 0), 'transparent': (0, 0, 0)}
_CSS_COLOUR = re.compile(r'[\w#(),.% ]{1,40}')
_HEX = re.compile(r'#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})')
_RGB = re.compile(r'rgba?\(\s*(\d{1,3}(?:\.\d+)?)\s*,\s*(\d{1,3}(?:\.\d+)?)\s*,\s*(\d{1,3}(?:\.\d+)?)\s*(?:,\s*[\d.]+\s*)?\)')
_HEX_COLOUR = re.compile(r'#[0-9a-f]{6}')


class PdfError(Exception):
    """A PDF that cannot be shown; `code` is the reason of `failed(reason)`: encrypted, damaged, unreadable, render."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ---- values from the Show command --------------------------------------------------------------------------------

def parse_colour(text: Optional[str], default=(0, 0, 0)) -> tuple:
    """(r, g, b) of a CSS colour as `controller.show_payload` sends it (`rgb(r,g,b)`), also `#rgb`, `#rrggbb` and a few names."""
    text = (text or '').strip().lower()
    if not _CSS_COLOUR.fullmatch(text):
        return default
    if text in _NAMED:
        return _NAMED[text]
    m = _HEX.fullmatch(text)
    if m:
        h = m.group(1)
        if len(h) == 3:
            h = ''.join(c * 2 for c in h)
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    m = _RGB.fullmatch(text)
    if m:
        return tuple(max(0, min(255, round(float(v)))) for v in m.groups())
    return default


def colour_hex(rgb: tuple) -> str:
    return '#%02x%02x%02x' % rgb


def clamp_page(page, count: int) -> int:
    """1-based page clamped to 1..count (count < 1 counts as 1)."""
    try:
        page = int(page)
    except (TypeError, ValueError):
        page = 1
    return max(1, min(page, max(1, int(count))))


def is_pdf_show(payload: dict) -> bool:
    """True for the `Show` command of a PDF: the controller sends it as the web page /pdf-view of the local manager."""
    parts = urlsplit(str((payload or {}).get('src') or ''))
    return parts.scheme == 'https' and parts.hostname == 'localhost' and parts.path == '/pdf-view'


def pdf_show_to_view(payload: dict, uploads_dir: Optional[str] = None) -> Optional[dict]:
    """The PdfView properties for a `Show` payload (`src` https://localhost/pdf-view?file&page&fit&bg), None for another asset.

    `file` is the uploads path when `uploads_dir` is given (the bare name otherwise, "" when the name is not a plain
    file name), `page` >= 1, `fit` 0 contain / 1 cover / 2 fill, `bgColor` `#rrggbb` (black when absent or invalid).
    """
    if not is_pdf_show(payload):
        return None
    query = parse_qs(urlsplit(payload['src']).query, keep_blank_values=True)

    def one(key):
        values = query.get(key)
        return values[0] if values else None

    name = unquote(one('file') or '')
    if not name or name in ('.', '..') or os.path.basename(name) != name or '\0' in name or '\\' in name:
        name = ''
    try:
        page = max(1, min(int(one('page') or 1), MAX_PAGE))
    except ValueError:
        page = 1
    fit = FIT_NAMES.index(one('fit')) if one('fit') in FIT_NAMES else 0
    bg = one('bg')
    if bg is None:
        bg = payload.get('bg_color')
    return {'file': os.path.join(uploads_dir, name) if (uploads_dir and name) else name, 'page': page, 'fit': fit,
            'bgColor': colour_hex(parse_colour(bg))}


# ---- cache keys and files ----------------------------------------------------------------------------------------

_hash_memo: dict = {}
_hash_lock = threading.Lock()


def content_hash(path: str) -> str:
    """SHA-256 (first 32 hex digits) of the file content, remembered per (path, size, mtime)."""
    st = os.stat(path)
    token = (path, st.st_size, st.st_mtime_ns)
    with _hash_lock:
        if token in _hash_memo:
            return _hash_memo[token]
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    digest = h.hexdigest()[:32]
    with _hash_lock:
        if len(_hash_memo) > 64:
            _hash_memo.clear()
        _hash_memo[token] = digest
    return digest


def set_key(width: int, height: int, rotation: int, fit: int, background: str) -> str:
    """Name of the set of pages of one content at one resolution, rotation, fit and background."""
    text = f'{CACHE_VERSION}|{int(width)}|{int(height)}|{int(rotation) % 360}|{int(fit)}|{background}'
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def page_key(chash: str, page: int, width: int, height: int, rotation: int, fit: int, background: str) -> str:
    """Full key of one cached page (content hash, set key, page) as a path relative to the cache directory."""
    return f'{chash}/{set_key(width, height, rotation, fit, background)}/{int(page):06d}.webp'


def _webp_ok(path: str, width: int, height: int) -> bool:
    """A cache entry is used only when its RIFF header matches its length and its size is the wanted one."""
    try:
        size = os.path.getsize(path)
        with open(path, 'rb') as f:
            head = f.read(12)
        if len(head) < 12 or head[:4] != b'RIFF' or head[8:12] != b'WEBP' or int.from_bytes(head[4:8], 'little') != size - 8:
            return False
        from PIL import Image
        with Image.open(path) as im:
            return im.format == 'WEBP' and im.size == (width, height)
    except Exception:
        return False


def write_atomic(path: str, data: bytes) -> None:
    """Writes through a temporary name in the same folder and renames: readers see the old file or the whole new one."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    tmp = os.path.join(folder, f'.tmp-{os.getpid()}-{threading.get_ident()}-{os.path.basename(path)}')
    try:
        with open(tmp, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


class PageCache:
    """The on-disk cache below `root`."""

    def __init__(self, root: str):
        self.root = root

    def set_dir(self, chash: str, skey: str) -> str:
        return os.path.join(self.root, chash, skey)

    def page_path(self, chash: str, skey: str, page: int) -> str:
        return os.path.join(self.root, chash, skey, f'{int(page):06d}.webp')

    def lookup(self, chash: str, skey: str, page: int, width: int, height: int) -> Optional[str]:
        path = self.page_path(chash, skey, page)
        return path if _webp_ok(path, width, height) else None

    def store(self, chash: str, skey: str, page: int, data: bytes) -> str:
        path = self.page_path(chash, skey, page)
        write_atomic(path, data)
        return path

    def sets(self, chash: str) -> list:
        folder = os.path.join(self.root, chash)
        try:
            return sorted(n for n in os.listdir(folder) if not n.startswith('.') and os.path.isdir(os.path.join(folder, n)))
        except OSError:
            return []

    def delete_set(self, chash: str, skey: str) -> None:
        """Renames the set to a name the sweep recognises, then removes it: an interruption leaves nothing half-deleted."""
        folder = self.set_dir(chash, skey)
        gone = os.path.join(self.root, chash, f'.del-{skey}')
        try:
            if os.path.isdir(folder):
                os.replace(folder, gone)
        except OSError:
            return
        shutil.rmtree(gone, ignore_errors=True)

    def delete_other_sets(self, chash: str, keep: str) -> None:
        for name in self.sets(chash):
            if name != keep:
                self.delete_set(chash, name)

    def sweep(self) -> None:
        """Removes what an interruption left: temporary files and sets being deleted."""
        try:
            hashes = os.listdir(self.root)
        except OSError:
            return
        for h in hashes:
            folder = os.path.join(self.root, h)
            if not os.path.isdir(folder):
                continue
            for name in os.listdir(folder):
                full = os.path.join(folder, name)
                if name.startswith('.del-'):
                    shutil.rmtree(full, ignore_errors=True)
                elif os.path.isdir(full):
                    for leaf in os.listdir(full):
                        if leaf.startswith('.tmp-'):
                            _unlink(os.path.join(full, leaf))
                elif name.startswith('.tmp-'):
                    _unlink(full)

    def prune(self, keep_hashes) -> None:
        """Deletes the cache of every content not in `keep_hashes` (files that are gone from the playlist)."""
        keep = set(keep_hashes)
        try:
            names = os.listdir(self.root)
        except OSError:
            return
        for h in names:
            full = os.path.join(self.root, h)
            if h not in keep and os.path.isdir(full) and not h.startswith('.'):
                shutil.rmtree(full, ignore_errors=True)

    def trim(self, chash: str, skey: str, keep_pages: set, budget: int, count: int, current: int) -> None:
        """Keeps the set within `budget` bytes: pages farthest (cyclically) from `current` go first, `keep_pages` never."""
        folder = self.set_dir(chash, skey)
        entries = []
        total = 0
        try:
            for n in os.listdir(folder):
                if n.endswith('.webp') and not n.startswith('.'):
                    size = os.path.getsize(os.path.join(folder, n))
                    total += size
                    entries.append((int(n[:-5]), size))
        except (OSError, ValueError):
            return
        if total <= budget:
            return

        def distance(p):
            d = abs(p - current)
            return min(d, count - d) if count > 0 else d

        for p, size in sorted(entries, key=lambda e: -distance(e[0])):
            if total <= budget:
                break
            if p in keep_pages:
                continue
            _unlink(self.page_path(chash, skey, p))
            total -= size


def _unlink(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


# ---- encoding ----------------------------------------------------------------------------------------------------

def encode_webp(image, lossless: bool, fast: bool = False) -> bytes:
    """WebP bytes of a Pillow image; `fast` is the cheap lossless effort (method 0), the default effort is method 4."""
    out = io.BytesIO()
    if lossless:
        image.save(out, 'WEBP', lossless=True, quality=100, method=0 if fast else 4)
    else:
        image.save(out, 'WEBP', quality=LOSSY_QUALITY, method=4)
    return out.getvalue()


def choose_encoding(image, share: float, encoder: Callable = encode_webp) -> bytes:
    """Lossless WebP while it is at most LOSSLESS_LIMIT times the per-page share of the PDF size, else the smaller of
    lossless and lossy q92. A fast lossless pass decides first (a photographic page costs 10x less to reject); the full
    effort runs only when the fast result is within 4/3 of the limit."""
    limit = LOSSLESS_LIMIT * share
    lossless = encoder(image, True, True)
    if len(lossless) <= limit:
        return lossless
    if len(lossless) <= limit * 4 / 3:
        full = encoder(image, True, False)
        if len(full) <= limit:
            return full
        lossless = min(lossless, full, key=len)
    lossy = encoder(image, False, False)
    return lossy if len(lossy) < len(lossless) else lossless


# ---- Poppler -----------------------------------------------------------------------------------------------------

def fit_rect(page_w: float, page_h: float, width: int, height: int, fit: int) -> tuple:
    """(x, y, w, h) in pixels of the paper inside a width x height pane: contain centres it whole, cover fills the pane
    and overflows, fill stretches (CSS object-fit of the canvas the web page draws)."""
    if fit == 2:
        return 0.0, 0.0, float(width), float(height)
    if fit == 1:
        # The web page draws a canvas of floor(page * larger scale) pixels and the browser places it by object-fit: cover at the
        # fractional centre of the overflow (y = (height - h) / 2, not floored), so the paper sits half a pixel off a floored one.
        scale = max(width / page_w, height / page_h)
        canvas_w, canvas_h = max(1, math.floor(page_w * scale)), max(1, math.floor(page_h * scale))
        k = max(width / canvas_w, height / canvas_h)
        w, h = canvas_w * k, canvas_h * k
        return (width - w) / 2, (height - h) / 2, w, h
    scale = min(width / page_w, height / page_h)
    w, h = round(page_w * scale), round(page_h * scale)
    return float((width - w) // 2), float((height - h) // 2), float(w), float(h)


class PopplerDocument:
    """One open PDF. Not thread safe: the engine uses it from its single worker thread."""

    def __init__(self, path: str):
        try:
            import gi
            gi.require_version('Poppler', '0.18')
            gi.require_version('Gio', '2.0')
            from gi.repository import Gio, GLib, Poppler
        except (ImportError, ValueError) as error:
            raise PdfError('unreadable') from error
        try:
            self._doc = Poppler.Document.new_from_gfile(Gio.File.new_for_path(path), None, None)
        except GLib.Error as error:
            raise PdfError(_gerror_code(error)) from error
        if self._doc is None:
            raise PdfError('unreadable')
        self.page_count = max(1, self._doc.get_n_pages())

    def render(self, index: int, width: int, height: int, fit: int, background: tuple) -> bytes:
        """Raw BGRX pixels (stride 4*width) of the pane with page `index` (0-based) placed by `fit`."""
        import cairo
        page = self._doc.get_page(index)
        if page is None:
            raise PdfError('render')
        page_w, page_h = page.get_size()
        if not (page_w > 0 and page_h > 0):
            raise PdfError('render')
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, width, height)
        options = cairo.FontOptions()
        options.set_antialias(cairo.ANTIALIAS_GRAY)
        options.set_hint_style(cairo.HINT_STYLE_NONE)
        options.set_hint_metrics(cairo.HINT_METRICS_OFF)
        ctx = cairo.Context(surface)
        ctx.set_font_options(options)
        ctx.set_source_rgb(*(c / 255 for c in background))
        ctx.paint()
        x, y, w, h = fit_rect(page_w, page_h, width, height, fit)
        ctx.rectangle(0, 0, width, height)
        ctx.clip()
        ctx.translate(x, y)
        ctx.scale(w / page_w, h / page_h)
        ctx.set_source_rgb(*(c / 255 for c in PAPER))
        ctx.rectangle(0, 0, page_w, page_h)
        ctx.fill()
        page.render(ctx)
        surface.flush()
        return bytes(surface.get_data())


def _gerror_code(error) -> str:
    text = str(error).lower()
    if 'encrypted' in text:
        return 'encrypted'
    if 'damaged' in text:
        return 'damaged'
    return 'unreadable'


def bgrx_image(raw: bytes, width: int, height: int):
    from PIL import Image
    return Image.frombuffer('RGB', (width, height), raw, 'raw', 'BGRX', width * 4, 1)


# ---- the engine --------------------------------------------------------------------------------------------------

class PdfEngine:
    """Renders and caches the pages of one PDF; no Qt. `emit(event, *args)` is called from the worker thread with
    ('count', n), ('ready', page, path, generation) and ('failed', reason)."""

    def __init__(self, cache_dir: str, emit: Callable, opener: Callable = PopplerDocument, encoder: Callable = encode_webp,
                 ahead: int = AHEAD_PAGES):
        self.cache = PageCache(cache_dir)
        self._emit = emit
        self._opener = opener
        self._encoder = encoder
        self._ahead = max(0, ahead)
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='pdf-render')
        self._generation = 0
        self._cfg = None
        self._doc = None
        self._doc_path = None
        self._doc_token = None
        self._doc_error = None
        self._count = 1
        self._swept = False

    def configure(self, file: str, page: int, width: int, height: int, fit: int, background: str, rotation: int = 0) -> None:
        """Declares what must be shown; supersedes the work in flight and queues the render of the page and the next ones."""
        width, height = max(1, min(int(width), MAX_SIDE)), max(1, min(int(height), MAX_SIDE))
        cfg = (file, max(1, min(int(page), MAX_PAGE)), width, height, fit if fit in (0, 1, 2) else 0,
               colour_hex(parse_colour(background)), int(rotation) % 360)
        with self._lock:
            if cfg == self._cfg:
                return
            self._cfg = cfg
            self._generation += 1
            gen = self._generation
        self._pool.submit(self._run, gen)

    def rerender(self) -> None:
        """Forgets the cached image of the current page (found broken by the view) and renders it again."""
        with self._lock:
            cfg = self._cfg
            if cfg is None or not cfg[0]:
                return
            self._generation += 1
            gen = self._generation
        self._pool.submit(self._run, gen, True)

    def prune(self, files) -> None:
        """Drops the cache of every PDF not in `files`."""
        def job():
            keep = set()
            for f in files:
                try:
                    keep.add(content_hash(f))
                except OSError:
                    pass
            self.cache.prune(keep)
        self._pool.submit(job)

    def shutdown(self) -> None:
        with self._lock:
            self._generation += 1
        self._pool.shutdown(wait=True)

    def _current(self, gen: int) -> bool:
        with self._lock:
            return gen == self._generation

    def _open(self, file: str):
        """Opens `file` when it changed on disk; returns its content hash. Raises PdfError."""
        try:
            st = os.stat(file)
        except OSError as error:
            raise PdfError('unreadable') from error
        token = (file, st.st_size, st.st_mtime_ns)
        if token != self._doc_token:
            self._doc = None
            self._doc_error = None
            self._doc_token = token
            self._doc_path = file
            try:
                self._doc = self._opener(file)
                self._count = self._doc.page_count
            except PdfError as error:
                self._doc_error = error
                self._count = 1
            self._emit('count', self._count)
        if self._doc_error is not None:
            raise self._doc_error
        return content_hash(file)

    def _run(self, gen: int, force: bool = False) -> None:
        if not self._current(gen):
            return
        file, page, width, height, fit, background, rotation = self._cfg
        if not self._swept:
            self.cache.sweep()
            self._swept = True
        if not file:
            self._emit('failed', 'unreadable')
            return
        try:
            chash = self._open(file)
            page = clamp_page(page, self._count)
            skey = set_key(width, height, rotation, fit, background)
            path = self._page(chash, skey, page, file, width, height, fit, background, force)
        except PdfError as error:
            self._emit('failed', error.code)
            return
        except Exception:
            log.exception('PDF page render failed')
            self._emit('failed', 'render')
            return
        if not self._current(gen):
            return
        self._emit('ready', page, path, gen)
        # The new set has its page: the sets of the old resolution can go
        self.cache.delete_other_sets(chash, skey)
        wanted = [page]
        if self._count > 1:
            wanted += [(page - 1 + i) % self._count + 1 for i in range(1, self._ahead + 1)]
        wanted = list(dict.fromkeys(wanted))
        for p in wanted[1:]:
            if not self._current(gen):
                return
            try:
                self._page(chash, skey, p, file, width, height, fit, background, False)
            except Exception:
                return
        try:
            budget = max(BUDGET_FACTOR * os.path.getsize(file), BUDGET_FLOOR)
        except OSError:
            return
        self.cache.trim(chash, skey, set(wanted), budget, self._count, page)

    def _page(self, chash, skey, page, file, width, height, fit, background, force) -> str:
        """Path of the cached image of `page`, rendering and storing it when missing, broken or `force`."""
        if not force:
            hit = self.cache.lookup(chash, skey, page, width, height)
            if hit:
                return hit
        raw = self._doc.render(page - 1, width, height, fit, parse_colour(background))
        image = bgrx_image(raw, width, height)
        share = os.path.getsize(file) / self._count
        data = choose_encoding(image, share, self._encoder)
        del raw, image
        return self.cache.store(chash, skey, page, data)


def prune_cache(cache_dir: str, files) -> None:
    """Deletes the cached pages of every PDF not in `files` (full paths); blocking, for a worker thread."""
    keep = set()
    for path in files:
        try:
            keep.add(content_hash(path))
        except OSError:
            pass
    PageCache(cache_dir).prune(keep)


# ---- the QML element ---------------------------------------------------------------------------------------------

@QmlElement
class PdfRenderer(QObject):
    """QML side of PdfEngine: set file, page, size (physical pixels), fit, bgColor, rotation and cacheDir; the signals
    report the page count, the image of the requested page and failures."""

    changed = Signal()
    countKnown = Signal(int)
    imageReady = Signal(int, str)        # page, file URL of the cached image
    failedWith = Signal(str)
    _fromWorker = Signal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._p = {'file': '', 'page': 1, 'width': 0, 'height': 0, 'fit': 0, 'bg': '#000000', 'rotation': 0, 'cache': ''}
        self._engine = None
        self._engine_dir = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._apply)
        self._fromWorker.connect(self._deliver)
        self.destroyed.connect(self._close)

    def _set(self, key, value):
        if self._p[key] != value:
            self._p[key] = value
            self._timer.start()

    file = Property(str, lambda s: s._p['file'], lambda s, v: s._set('file', str(v).removeprefix('file://')), notify=changed)
    page = Property(int, lambda s: s._p['page'], lambda s, v: s._set('page', int(v)), notify=changed)
    paneWidth = Property(int, lambda s: s._p['width'], lambda s, v: s._set('width', int(v)), notify=changed)
    paneHeight = Property(int, lambda s: s._p['height'], lambda s, v: s._set('height', int(v)), notify=changed)
    fit = Property(int, lambda s: s._p['fit'], lambda s, v: s._set('fit', int(v)), notify=changed)
    bgColor = Property(str, lambda s: s._p['bg'], lambda s, v: s._set('bg', str(v)), notify=changed)
    rotation = Property(int, lambda s: s._p['rotation'], lambda s, v: s._set('rotation', int(v)), notify=changed)
    cacheDir = Property(str, lambda s: s._p['cache'], lambda s, v: s._set('cache', str(v)), notify=changed)

    def _apply(self):
        p = self._p
        if not p['cache'] or p['width'] < 1 or p['height'] < 1:
            return
        if self._engine is None or self._engine_dir != p['cache']:
            self._close()
            self._engine = PdfEngine(p['cache'], lambda *a: self._fromWorker.emit(a[0], a[1:]))
            self._engine_dir = p['cache']
        self._engine.configure(p['file'], p['page'], p['width'], p['height'], p['fit'], p['bg'], p['rotation'])

    def _deliver(self, event, args):
        if event == 'count':
            self.countKnown.emit(args[0])
        elif event == 'ready':
            self.imageReady.emit(args[0], 'file://' + args[1])
        elif event == 'failed':
            self.failedWith.emit(args[0])

    @Slot()
    def rerender(self):
        if self._engine is not None:
            self._engine.rerender()

    @Slot('QStringList')
    def prune(self, files):
        if self._engine is not None:
            self._engine.prune(list(files))

    def _close(self, *_):
        engine, self._engine = self._engine, None
        if engine is not None:
            engine.shutdown()
