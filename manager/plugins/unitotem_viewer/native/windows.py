"""
The windows of the native viewer.

`WindowState` (no Qt) is everything the manager's commands mean for one window: it validates them, remembers what must be sent
again when something changes (the idle scene when the address or the screen label changes, the turn) and calls the slots of the
window's `StageController`. `NativeWindow` is the Qt side: a frameless fullscreen `QQuickView` on the window's output, titled
`unitotem-<id>` (what the compositor's window rules see), whose scene is `qml/Stage.qml` with the controller as the context property `stage`.

Slots a stage may offer beyond the base set are optional and called by name (`StageHooks`): `configureSaver(enabled, homeUrl)`,
`showSaver() -> bool`, `refreshPages() -> bool`, `reloadPane(pane) -> bool`, `touchSetup(state)`, `setKeyboard(config)`, `keyboardFocus(focused, kind)`; and its
optional signals `saverDismissed`, `reloaded`, `activity`.
"""
from pathlib import Path
from typing import Any, Callable, Optional

from loguru import logger

from . import protocol
from .identify import identify_info, idle_kind, screen_label
from .screensaver import parse_saver

APP_ID = 'org.unitotem.viewer'      # xdg_toplevel.app_id of every window: what the compositor's rules can match
QML_DIR = Path(__file__).parent / 'qml'
PRESENT_MS = 300                    # from the first drawn frame to the splash leaving


class StageHooks:
    """Calls of the optional slots of a stage: a stage without the slot does nothing (and says so once, at debug level)."""

    def __init__(self, stage):
        self._stage = stage
        self._missing: set[str] = set()

    def has(self, name: str) -> bool:
        return callable(getattr(self._stage, name, None))

    def call(self, name: str, *args, default: Any = None):
        function = getattr(self._stage, name, None)
        if not callable(function):
            if name not in self._missing:
                self._missing.add(name)
                logger.debug('The stage has no {}', name)
            return default
        return function(*args)


class WindowState:
    """The state of one window and the translation of commands into stage calls. Runs on the Qt thread."""

    def __init__(self, window_id: int, stage, turn_view: Optional[Callable[[int, int], None]] = None):
        self.window_id = window_id
        self.stage = stage
        self.hooks = StageHooks(stage)
        self.turn_view = turn_view          # the window turns its own content (orientation, flip) when the compositor did not
        self.orientation = 0                # quarter turns clockwise and the flip asked for, reported to the manager
        self.flip = 0                       # 0 none, 1 horizontal, 2 vertical
        self.turned_by_output = False       # the compositor turned the screen: the content is left alone
        self.sysinfo: dict = {}
        self.address = ''
        self.screen_index = 0               # 1-based number of this window's screen, 0 while one screen is connected
        self.screen_count = 1
        self.screen_name = ''
        self.idle_kind: Optional[str] = None    # the idle scene the window shows now (None: a real asset)
        self.ticker_config: Optional[dict] = None
        self.ticker_items: list = []
        self.keyboard_config: Optional[dict] = None
        self.saver_config: dict = {}
        self.web_urls: dict[int, str] = {}  # pane -> the address of the page it shows (to tell which window a DevTools page belongs to)

    def start(self):
        """The first layout (one pane, whole window) and the stage's active state."""
        self.stage.setLayout({'area': dict(protocol.DEFAULT_AREA), 'tree': dict(protocol.DEFAULT_TREE)})
        self.stage.setActive(True)

    # ── content ──

    def show(self, data: dict):
        parsed = protocol.normalize_show(data)
        if parsed is None:
            logger.warning('Window {}: Show refused', self.window_id)
            return
        pane, payload = parsed
        payload['window_id'] = self.window_id
        if payload['idle'] or payload['container'] == 0:
            self.idle_kind = payload['idle_kind'] = idle_kind(payload['src'], payload['container'])
            self._push_idle()
        else:
            self.idle_kind = None
        if payload['container'] in (-1, 1) and payload['src'].startswith(('http://', 'https://')):
            self.web_urls[pane or 0] = payload['src']
        else:
            self.web_urls.pop(pane or 0, None)
        self.stage.showAsset(pane or 0, payload)       # 0: the main pane

    def _push_idle(self):
        """The idle scene shows the address and the screen label live: handed to the stage again whenever one changes."""
        if self.idle_kind is None:
            return
        info = dict(self.sysinfo)
        info['ip'] = self.address or info.get('ip', '')
        info['screenLabel'] = screen_label(self.screen_index, self.screen_name) if self.screen_count > 1 else ''
        self.stage.setIdle(self.idle_kind, info, info['ip'], self.screen_index, self.screen_count)

    def set_sysinfo(self, info: dict):
        self.sysinfo = dict(info)
        self._push_idle()

    def set_address(self, text: str):
        if text != self.address:
            self.address = text
            self._push_idle()

    def set_screen(self, number: Optional[int], count: int, name: str):
        """This window's screen number (1-based) and name, and how many screens are connected; the label shows only for more than one."""
        number = number if (number and count > 1) else 0
        if (number, count, name) == (self.screen_index, self.screen_count, self.screen_name):
            return
        self.screen_index, self.screen_count, self.screen_name = number, count, name
        self._push_idle()

    def set_layout(self, data: dict):
        tree = protocol.normalize_tree(data.get('tree'))
        if tree is None:
            logger.warning('Window {}: layout refused, the previous one stays', self.window_id)
            return
        self.stage.setLayout({'area': protocol.normalize_area(data.get('area')), 'tree': tree})

    def set_ticker(self, data: dict):
        self.ticker_config = protocol.strip_command(data)
        self._push_ticker()

    def set_ticker_items(self, items):
        self.ticker_items = items if isinstance(items, list) else []
        if self.ticker_config is not None:
            self._push_ticker()

    def _push_ticker(self):
        self.stage.setTicker({**(self.ticker_config or {}), 'items': self.ticker_items})

    def set_asset_audio(self, data: dict):
        pane = protocol.pane_id(data.get('pane'))
        if pane is False:
            return
        self.stage.setAssetAudio(pane or 0, protocol.number(data.get('volume', 1.0), 0.0, 1.0, 1.0), bool(data.get('muted', False)))

    def reload_page(self, data: dict) -> bool:
        """`ReloadPage {pane}`: the page of one pane is loaded again (same address, the old content stays until the new one is ready).
        Returns whether the pane showed a web page."""
        pane = protocol.pane_id(data.get('pane'))
        if pane is False:
            return False
        return bool(self.hooks.call('reloadPane', pane or 0, default=False))

    def set_audio_output(self, device):
        self.stage.setAudioOutput(device if isinstance(device, str) and len(device) <= 256 else '')

    def identify(self, name: str, number: Optional[int]):
        self.stage.identify(identify_info(name, number))

    # ── turn ──

    def set_turn(self, orientation: Optional[int] = None, flip: Optional[int] = None):
        """Remembers the turn and/or mirror asked for (flip: 0 none, 1 horizontal, 2 vertical)."""
        if orientation is not None:
            self.orientation = protocol.integer(orientation, -(1 << 20), 1 << 20, 0) % 4
        if flip is not None:
            self.flip = flip if flip in (1, 2) else 0

    def show_turn(self):
        """When the compositor already turned the output the content is shown as it is; otherwise the window turns it."""
        orientation, flip = (0, 0) if self.turned_by_output else (self.orientation, self.flip)
        if self.turn_view is not None:
            self.turn_view(orientation, flip)

    # ── touch panel, language, keyboard ──

    def touch_setup(self, state: dict):
        """The guided setup of this window's touch panel: the scene draws the target to touch, or takes the veil away."""
        self.hooks.call('touchSetup', state)

    def set_keyboard(self, data: dict):
        self.keyboard_config = {'enabled': bool(data.get('enabled')), 'button_position': data.get('button_position', 'bottom-right'),
                                'layout': data.get('layout', 'english')}
        self.hooks.call('setKeyboard', self.keyboard_config)

    # ── screensaver ──

    def configure_saver(self, data: dict):
        """`SetScreensaver {enabled, home_url, idle_timeout}`: the layers are the stage's (home page, playlist overlay, shield)."""
        self.saver_config = parse_saver(data)
        self.hooks.call('configureSaver', self.saver_config['enabled'], self.saver_config['home_url'])

    def show_saver(self) -> bool:
        return bool(self.hooks.call('showSaver', default=False))

    def refresh_pages(self) -> bool:
        return bool(self.hooks.call('refreshPages', default=False))


_TURN_QML = b"""
import QtQuick
Item {
    id: turn
    property int quarter: 0
    property int flip: 0
    Item {
        id: inner
        width: turn.quarter % 2 ? turn.height : turn.width
        height: turn.quarter % 2 ? turn.width : turn.height
        x: (turn.width - width) / 2
        y: (turn.height - height) / 2
        rotation: turn.quarter * 90
        transformOrigin: Item.Center
        // the mirror is inside the quarter turn (the content's own axes), like the compositor's `flipped-N` transforms
        Item {
            id: flipper
            anchors.fill: parent
            transform: Scale {
                origin.x: flipper.width / 2
                origin.y: flipper.height / 2
                xScale: turn.flip === 1 ? -1 : 1
                yScale: turn.flip === 2 ? -1 : 1
            }
        }
    }
    property alias holder: flipper
}
"""


class NativeWindow:
    """One display window: a frameless fullscreen `QQuickView` on the output of its screen showing `qml/Stage.qml`."""

    def __init__(self, window_id: int, screen, make_stage: Callable[[int], Any], on_first_frame: Callable[[int], None],
                 on_geometry: Callable[[], None], on_reloaded: Callable[[int], None], qml_dir: Path = QML_DIR):
        from PySide6.QtCore import Qt, QUrl
        from PySide6.QtQuick import QQuickView
        self.window_id = window_id
        self.screen = screen
        self.closed = False
        self._on_first_frame = on_first_frame
        self._on_geometry = on_geometry
        self._framed = False
        self._content = False       # a pane has loaded something: only a frame after that counts as the first one (the splash waits for it)
        self._turn_item = None
        self._turn_component = None
        self.stage = make_stage(window_id)
        self.state = WindowState(window_id, self.stage, turn_view=self._turn)
        self.view = QQuickView()
        self.view.setScreen(screen)
        self.view.setTitle(f'unitotem-{window_id}')
        self.view.setFlags(Qt.WindowType.FramelessWindowHint)
        self.view.setColor(Qt.GlobalColor.black)
        self.view.setCursor(Qt.CursorShape.BlankCursor)
        self.view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
        self.view.rootContext().setContextProperty('stage', self.stage)
        self.view.frameSwapped.connect(self._frame_swapped)
        self.view.widthChanged.connect(lambda _w: self._on_geometry())
        self.view.heightChanged.connect(lambda _h: self._on_geometry())
        self.view.statusChanged.connect(self._status)
        first_content = getattr(self.stage, 'firstContent', None)
        if first_content is not None and hasattr(first_content, 'connect'):
            first_content.connect(self._content_loaded)
        else:
            self._content = True
        for name, handler in (('reloaded', lambda: on_reloaded(window_id)), ('saverDismissed', None)):
            signal = getattr(self.stage, name, None)
            if signal is not None and handler is not None and hasattr(signal, 'connect'):
                signal.connect(handler)
        self._qml = Path(qml_dir) / 'Stage.qml'
        self._QUrl = QUrl

    def show(self):
        """Loads the scene and goes fullscreen on this window's output."""
        self.view.setSource(self._QUrl.fromLocalFile(str(self._qml)))
        self.state.start()
        self.view.setGeometry(self.screen.geometry())    # Qt asks for fullscreen on the output holding the window's geometry, not on `setScreen`'s
        self.view.showFullScreen()

    def _status(self, status):
        from PySide6.QtQuick import QQuickView
        if status == QQuickView.Status.Error:
            for error in self.view.errors():
                logger.error('Window {}: {}', self.window_id, error.toString())

    def _content_loaded(self):
        self._content = True
        self.view.update()          # a frame that shows it follows even when nothing else changes

    def _frame_swapped(self):
        if self._content and not self._framed:
            self._framed = True
            self._on_first_frame(self.window_id)

    def geometry(self):
        return self.screen.geometry()

    def _turn(self, quarter: int, flip: int):
        """Turns and mirrors the scene inside the window (orientation outermost, flip inside, like the CEF page's wrappers)."""
        root = self.view.rootObject()
        if root is None:
            return
        if self._turn_item is None:
            if quarter == 0 and flip == 0:
                return
            from PySide6.QtQml import QQmlComponent
            component = QQmlComponent(self.view.engine())
            component.setData(_TURN_QML, self._QUrl('turn.qml'))
            item = component.create(self.view.rootContext())
            if item is None:
                logger.error('Window {}: cannot turn the scene: {}', self.window_id, component.errorString())
                return
            item.setParentItem(self.view.contentItem())
            item.setWidth(self.view.width())
            item.setHeight(self.view.height())
            self.view.widthChanged.connect(lambda w: item.setWidth(w))
            self.view.heightChanged.connect(lambda h: item.setHeight(h))
            holder = item.property('holder')
            root.setParentItem(holder)
            self._turn_item, self._turn_component = item, component      # the wrappers own the QML objects: keep them
            # the view resizes its root object to the window: a turned scene has the turned size
            for signal in (holder.widthChanged, holder.heightChanged, root.widthChanged, root.heightChanged):
                signal.connect(lambda item=item: self._fit_root(item))
        self._turn_item.setProperty('quarter', quarter % 4)
        self._turn_item.setProperty('flip', flip)
        self._fit_root(self._turn_item)

    def _fit_root(self, item):
        """The scene fills the turned space: a quarter turn swaps its width and height."""
        root, holder = self.view.rootObject(), item.property('holder')
        if (root.width(), root.height()) != (holder.width(), holder.height()):
            root.setWidth(holder.width())
            root.setHeight(holder.height())
        root.setX(0)
        root.setY(0)

    def close(self):
        self.closed = True
        self.view.close()
        self.view.deleteLater()
        if hasattr(self.stage, 'deleteLater'):
            self.stage.deleteLater()
