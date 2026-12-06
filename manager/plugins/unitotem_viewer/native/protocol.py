"""
The manager protocol of the native viewer, with no Qt in it: frames, the websocket client thread, the messages the viewer
sends, and the validation of what the manager sends (it comes from a file, a web page and, for a remote viewer, another machine:
every value is clamped or refused here, before it reaches the scene).

The client runs on its own thread with its own asyncio loop (like the CEF viewer's); the Qt thread talks to it through
`send`/`set_info` and receives commands through the `on_command` callback, which is called on the client thread.
"""
import asyncio
import json
import math
import re
import ssl
import threading
from base64 import b64decode
from typing import Any, Awaitable, Callable, Optional

from loguru import logger

RETRY_SECONDS = 3.0
MAX_SRC = 8192
MAX_COLOUR = 64
MAX_LEAVES, MAX_DEPTH = 8, 4
DEFAULT_TREE = {'kind': 'leaf', 'id': 1}
DEFAULT_AREA = {'left': 0.0, 'top': 0.0, 'width': 100.0, 'height': 100.0, 'margin_color': 'rgb(0,0,0)'}
# CSS colours: #hex or rgb()/rgba() with plain numbers, as the page accepted them (sanitizeArea of boot-screen.html)
_COLOUR = re.compile(r'#[0-9a-fA-F]{3,8}|rgba?\([0-9 ,.%]{5,40}\)')


def decode_frame(raw) -> dict:
    """The manager signs every command: frames are 'b64(json).b64(signature)' (WSManager.prepare_message); plain JSON is
    accepted as well. Raises ValueError when the frame is neither or is not an object."""
    if isinstance(raw, (bytes, bytearray)):
        raw = bytes(raw).decode('utf-8', 'replace')
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        payload, _, _signature = raw.partition('.')
        try:
            data = json.loads(b64decode(payload))
        except (ValueError, TypeError) as exc:
            raise ValueError('not a protocol frame') from exc
    if not isinstance(data, dict):
        raise ValueError('a frame must be an object')
    return data


# ── values ──

def number(value, low: float, high: float, default: float) -> float:
    """`value` as a finite float clamped to [low, high]; `default` when it is not a number."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return default
    try:
        result = float(value)
    except ValueError:
        return default
    return min(high, max(low, result)) if math.isfinite(result) else default


def integer(value, low: int, high: int, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return default
    try:
        result = int(float(value))
    except (ValueError, OverflowError):
        return default
    return min(high, max(low, result))


def pane_id(value) -> Optional[int]:
    """The pane a command is for: None (the main pane) or a leaf id; False for anything else."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return False
    return value


def colour(value, default: str = 'rgb(0,0,0)') -> str:
    """A plain CSS colour or `default`: a colour is never a way to put a url() or an expression in a style."""
    if isinstance(value, str) and len(value) <= MAX_COLOUR and _COLOUR.fullmatch(value.strip()):
        return value.strip()
    return default


def normalize_show(data: dict) -> Optional[tuple[Optional[int], dict]]:
    """(pane, payload) of a `Show` command, None when it cannot be understood. The payload has `src`, `container` (-1 the page
    decides, 0 boot, 1 web, 2 image, 3 video, 4 audio), `fit` (0 contain, 1 cover, 2 fill), `bg`, `volume`, `muted`, `zoom`
    (0.25..5), `pinch`, `idle`, `pane` (None: the main pane) and `window_id`."""
    pane = pane_id(data.get('pane'))
    if pane is False:
        return None
    src = data.get('src', '')
    if not isinstance(src, str) or len(src) > MAX_SRC:
        return None
    # an explicit null is "no colour chosen": the view takes the picture's own average
    bg = '' if ('bg_color' in data and data['bg_color'] is None) else colour(data.get('bg_color'))
    return pane, {
        'src': src,
        'container': integer(data.get('container', -1), -1, 4, -1),
        'fit': integer(data.get('fit', 0), 0, 2, 0),
        'bg': bg,
        'volume': number(data.get('volume', 1.0), 0.0, 1.0, 1.0),
        'muted': bool(data.get('muted', False)),
        'zoom': number(data.get('zoom', 1.0), 0.25, 5.0, 1.0),
        'pinch': bool(data.get('allow_pinch_zoom', False)),
        'idle': bool(data.get('idle', False)),
        'pane': pane,
        'window_id': integer(data.get('window_id', 0), 0, 1 << 30, 0),
    }


def normalize_area(area) -> dict:
    """The content rectangle, percent of the window, clamped like the page did (sanitizeArea of boot-screen.html)."""
    area = area if isinstance(area, dict) else {}
    width, height = number(area.get('width'), 5, 100, 100), number(area.get('height'), 5, 100, 100)
    return {'left': number(area.get('left'), 0, 100 - width, 0), 'top': number(area.get('top'), 0, 100 - height, 0),
            'width': width, 'height': height,
            'margin_color': colour(area.get('margin_color'))}


def normalize_tree(tree) -> Optional[dict]:
    """The pane tree as it should be, None when it is not one (duplicate ids, too many panes, too deep): the old one stays."""
    seen: set[int] = set()

    def walk(node, depth):
        if not isinstance(node, dict) or depth > MAX_DEPTH or len(seen) > MAX_LEAVES:
            return None
        if node.get('kind') == 'leaf':
            ident = node.get('id')
            if isinstance(ident, bool) or not isinstance(ident, int) or ident < 1 or ident in seen:
                return None
            seen.add(ident)
            return {'kind': 'leaf', 'id': ident}
        if node.get('kind') != 'split' or node.get('dir') not in ('h', 'v'):
            return None
        a, b = walk(node.get('a'), depth + 1), walk(node.get('b'), depth + 1)
        if a is None or b is None:
            return None
        return {'kind': 'split', 'dir': node['dir'], 'ratio': number(node.get('ratio'), 0.1, 0.9, 0.5), 'a': a, 'b': b}

    clean = walk(tree, 0)
    return clean if clean is not None and len(seen) <= MAX_LEAVES else None


def leaf_ids(tree: dict) -> list[int]:
    """The ids of the panes in tree order; the first is the main pane."""
    if tree.get('kind') == 'leaf':
        return [tree['id']]
    return leaf_ids(tree['a']) + leaf_ids(tree['b'])


def strip_command(data: dict) -> dict:
    """The arguments of a command without its routing keys."""
    return {k: v for k, v in data.items() if k not in ('target', 'window_id')}


# ── messages the viewer sends ──

def webview_info(screens: list[dict], windows: list[dict]) -> dict:
    """`WebviewInfo`: the outputs and the windows. `layout: true` tells the manager this viewer knows panes and the area."""
    return {'target': 'WebviewInfo', 'screens': screens, 'windows': windows, 'layout': True}


def window_reloaded(window_id: int) -> dict:
    return {'target': 'WindowReloaded', 'window_id': window_id}


# ── the client ──

class ProtocolClient:
    """The websocket client of the manager's /remote endpoint, on a thread of its own. Reconnects every RETRY_SECONDS until
    stopped; the last `WebviewInfo` given to `set_info` is sent on every connection."""

    def __init__(self, url: str, instance_id: str, hostname: str, on_command: Callable[[dict], None],
                 retry: float = RETRY_SECONDS):
        self.url = url
        self.loop = asyncio.new_event_loop()
        self._headers = {'instance_id': instance_id, 'hostname': hostname}
        self._on_command = on_command
        self._retry = retry
        self._ws = None
        self._info: Optional[dict] = None
        self._thread: Optional[threading.Thread] = None
        self._task: Optional[asyncio.Task] = None
        self._stopping = False

    @property
    def connected(self) -> bool:
        return self._ws is not None

    def start(self):
        self._thread = threading.Thread(target=self._main, name='viewer-ws', daemon=True)
        self._thread.start()

    def stop(self):
        self._stopping = True
        if self._thread is not None and self._thread.is_alive():
            self.loop.call_soon_threadsafe(lambda: self._task and self._task.cancel())
            self._thread.join(2.0)

    def submit(self, coroutine: Awaitable) -> 'asyncio.Future':
        """Runs a coroutine on the client's loop (thread safe)."""
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop)

    def call_soon(self, function: Callable, *args):
        self.loop.call_soon_threadsafe(function, *args)

    def set_info(self, info: dict):
        """Remembers the `WebviewInfo` and sends it now when connected (thread safe)."""
        self._info = info
        self.send(info)

    def send(self, message: dict):
        """Sends a message when connected; a message sent while disconnected is dropped (the state is re-sent on connect)."""
        if self._ws is not None and not self._stopping:
            self.submit(self._send(message))

    async def _send(self, message: dict):
        ws = self._ws
        if ws is None:
            return
        try:
            await ws.send(json.dumps(message))
        except Exception as exc:
            logger.debug('Message to the manager not sent: {}', exc)

    def _main(self):
        asyncio.set_event_loop(self.loop)
        self._task = self.loop.create_task(self._run())
        try:
            self.loop.run_until_complete(self._task)
        except asyncio.CancelledError:
            pass

    async def _run(self):
        import websockets
        kwargs: dict[str, Any] = {'additional_headers': self._headers}
        if self.url.startswith('wss:'):
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
            kwargs['ssl'] = context
        while not self._stopping:
            try:
                async with websockets.connect(self.url, **kwargs) as ws:
                    self._ws = ws
                    if self._info is not None:
                        await ws.send(json.dumps(self._info))
                    async for raw in ws:
                        try:
                            command = decode_frame(raw)
                        except ValueError:
                            continue
                        try:
                            self._on_command(command)
                        except Exception:
                            logger.exception('Command {} failed', command.get('target'))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug('Manager connection: {}', exc)
            finally:
                self._ws = None
            if not self._stopping:
                await asyncio.sleep(self._retry)
