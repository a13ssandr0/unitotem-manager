"""
NativeViewerApp: the native viewer (Qt Quick scenes, QtWebEngine for web pages) in the manager process.

  Qt main thread : one `NativeWindow` per output, the commands of the manager (`_handle_command`), the splash hand-off
  client thread : the websocket client (protocol.py), the DevTools connection (cdp.py), idle watches (screensaver.py)

Same lifecycle and same protocol as the CEF viewer (../app.py): `display_available()`, `run()`, `request_quit()`. Commands cross to
the Qt thread by the `_Bridge` signal; the Qt thread calls the client thread through `ProtocolClient.submit`, and the client
thread runs code on the Qt thread through `_Bridge.run_on_qt` (`_call_qt`).
"""
import asyncio
import concurrent.futures
import json
import os
import re
import socket
import threading
from typing import Any, Callable, Optional

from loguru import logger
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

import utils.ready as ready

from .. import wayland
from ..boot import stop_boot_splash
from ..cdp import Cdp, _WINDOW_RE
from ..language import default_language
from ..splash import show_splashes
from . import outputs, pdf, platform, protocol, textitem, webengine
from .bench import BenchRunner
from .identify import first_boot_extra, system_info
from .screensaver import ScreensaverController
from .windows import APP_ID, PRESENT_MS, NativeWindow

SPLASH_MAX_MS = 20000


class _Bridge(QObject):
    """Carries work across threads: commands from the client thread to the Qt thread, calls back the other way."""
    command_received = Signal(dict)
    quit_requested = Signal()
    address_changed = Signal(str)
    run_on_qt = Signal(object, object)      # (function, concurrent future for its result)

    @Slot(object, object)
    def _run(self, function, future):
        if future.set_running_or_notify_cancel():
            try:
                future.set_result(function())
            except Exception as exc:
                future.set_exception(exc)


class NativeCdp(Cdp):
    """The DevTools connection of cdp.py for pages that are not ours: a page target is given to the window that shows its address
    (`resolve(url)`), by adding the `window=N` marker cdp.py reads to the URL it sees; the page itself is not changed."""

    def __init__(self, *args, resolve: Callable[[str], Optional[int]], on_field: Optional[Callable[[str, list], None]] = None, **kwargs):
        super().__init__(*args, **kwargs)
        self._resolve = resolve
        self._on_field = on_field           # (page url, [left, top, width, height, innerWidth, innerHeight]) of a focused text field
        self._urls: dict[str, str] = {}     # page session -> the address it was opened with

    async def _binding(self, session, name, payload):
        """A text field that takes the focus in a page makes it the window's page for typed keys (a split window has one page per
        pane); its rectangle is passed on to place the keyboard."""
        info = self._sessions.get(session or '')
        if name == 'utFocus' and info is not None and info['type'] == 'page':
            try:
                data = json.loads(payload)
                if data.get('on'):
                    if info['window'] is not None:
                        self._pages[info['window']] = session
                    if self._on_field is not None and isinstance(data.get('rect'), list):
                        self._on_field(self._urls.get(session, ''), data['rect'])
            except (ValueError, TypeError, AttributeError):
                pass
        await super()._binding(session, name, payload)

    async def _set_up(self, session: str, info: dict, parent: Optional[str]):
        if info.get('type') == 'page' and not _WINDOW_RE.search(info.get('url', '')):
            url = info.get('url', '')
            window = self._resolve(url)
            if window is None:
                return
            info = {**info, 'url': f"{url}{'&' if '?' in url else '?'}window={window}"}
            self._urls[session] = url
        await super()._set_up(session, info, parent)


def _uploads_dir() -> str:
    """Where the manager keeps the uploaded media (`UNITOTEM_UPLOADS` overrides it)."""
    if os.environ.get('UNITOTEM_UPLOADS'):
        return os.environ['UNITOTEM_UPLOADS']
    try:
        from utils.constants import uploads_folder
        return str(uploads_folder)
    except ImportError:
        from .stage import DEFAULT_UPLOADS_DIR
        return DEFAULT_UPLOADS_DIR


def _default_stage_factory():
    from .stage import DEFAULT_PDF_CACHE_DIR, StageController
    uploads, cache = _uploads_dir(), os.environ.get('UNITOTEM_PDF_CACHE', DEFAULT_PDF_CACHE_DIR)
    return lambda window_id: StageController(uploads_dir=uploads, pdf_cache_dir=cache)


class NativeViewerApp:

    @staticmethod
    def display_available() -> bool:
        """Whether the compositor's socket exists: Qt aborts the whole process natively when there is none."""
        return wayland.socket_available()

    @staticmethod
    def available() -> bool:
        """Whether the scene (stage.py) and QtQuick can be imported."""
        try:
            from . import stage  # noqa: F401
            from PySide6 import QtQuick  # noqa: F401
        except ImportError as exc:
            logger.warning('Native viewer unavailable: {}', exc)
            return False
        return True

    def __init__(self, manager_url: str, instance_id: str, stage_factory: Optional[Callable[[int], Any]] = None,
                 qml_dir=None):
        self.manager_url = manager_url
        self.instance_id = instance_id
        self.hostname = socket.gethostname()
        self._stage_factory = stage_factory or _default_stage_factory()
        self._qml_dir = qml_dir

        platform.configure()
        self.qt_app = QApplication.instance() or QApplication([])
        textitem.release_freetype_env()      # FreeType has read FREETYPE_PROPERTIES by now: the web engine processes must not inherit it
        self.qt_app.setApplicationName('UniTotem')
        QGuiApplication.setDesktopFileName(APP_ID)
        self.qt_app.setQuitOnLastWindowClosed(False)

        # The first frame goes up before the scenes load: the boot splash of the system ends on it
        screens = outputs.real_screens(self.qt_app.screens())
        self._splashes = dict(zip(screens, show_splashes(screens)))
        stop_boot_splash()
        ready.ready('first frame on screen')

        self._bridge = _Bridge()
        self._bridge.command_received.connect(self._handle_command)
        self._bridge.quit_requested.connect(self.qt_app.quit)
        self._bridge.address_changed.connect(self._set_address)
        self._bridge.run_on_qt.connect(self._bridge._run, Qt.ConnectionType.QueuedConnection)

        self._geometry_timer = QTimer()
        self._geometry_timer.setSingleShot(True)
        self._geometry_timer.setInterval(100)
        self._geometry_timer.timeout.connect(self._notify_screens_changed)

        self.windows: dict[int, NativeWindow] = {}
        self._screen_windows: dict[Any, int] = {}       # QScreen -> the window opened for it by hotplug
        self._turn_seq: dict[int, int] = {}
        self._next_id = 0
        self._sysinfo = system_info()
        self._extra: dict = {}
        self._pdf_pruned = 0.0
        self._address = self._sysinfo.get('ip', '')
        self._cdp: Optional[NativeCdp] = None
        self._text_focus: dict[int, dict[str, Optional[str]]] = {}
        self._keyboard_wanted: dict[int, bool] = {}

        self.client = protocol.ProtocolClient(manager_url, instance_id, self.hostname, self._on_command)
        self._saver = ScreensaverController(self._call_qt, self._state_of)
        self.outputs = outputs.OutputTracker(self.qt_app, self._open_window_for_screen, self._on_screen_removed)

        self.bench = BenchRunner(self)

        for screen in self.outputs.screens():
            self._open_window_for_screen(screen)
        self._raise_splashes()

    # ── threads ──

    def _on_command(self, data: dict):
        self._bridge.command_received.emit(data)        # client thread -> Qt thread

    def _call_qt(self, function: Callable[[], Any]) -> 'asyncio.Future':
        """From the client thread: runs `function` on the Qt thread; the awaitable gives its result."""
        future: concurrent.futures.Future = concurrent.futures.Future()
        self._bridge.run_on_qt.emit(function, future)
        return asyncio.wrap_future(future)

    def _state_of(self, window_id: int):
        win = self.windows.get(window_id)
        return win.state if win is not None else None

    # ── windows ──

    def _new_window(self, screen) -> NativeWindow:
        win = NativeWindow(self._next_id, screen, self._stage_factory, self._on_first_frame, self._geometry_timer.start,
                           self._window_reloaded, **({'qml_dir': self._qml_dir} if self._qml_dir else {}))
        win.state.set_sysinfo(self._sysinfo)
        win.state.set_address(self._address)
        saver = getattr(win.stage, 'saverDismissed', None)
        if saver is not None and hasattr(saver, 'connect'):
            saver.connect(lambda wid=win.window_id: self.client.call_soon(self._saver.on_dismissed, wid))
        key_input = getattr(win.stage, 'keyInput', None)
        if key_input is not None and hasattr(key_input, 'connect'):
            key_input.connect(lambda kind, value, wid=win.window_id: self.client.submit(self._key_input(wid, kind, value)))
        activity = getattr(win.stage, 'activity', None)
        if activity is not None and hasattr(activity, 'connect'):
            activity.connect(lambda wid=win.window_id: self.client.call_soon(self._saver.on_activity, wid))
        return win

    def _open_window_for_screen(self, screen) -> int:
        """A fullscreen window on a newly detected output. No playlist is assigned here (the manager does that)."""
        if outputs.is_placeholder(screen) or screen in self._screen_windows:
            return -1
        win = self._new_window(screen)
        self.windows[win.window_id] = win
        self._screen_windows[screen] = win.window_id
        self._next_id += 1
        win.show()
        screen.geometryChanged.connect(lambda _new: self._geometry_timer.start())
        self._port_known(win)
        self._notify_screens_changed()
        return win.window_id

    def _open_window(self, display=0) -> int:
        """`AddWindow`: one more window on an already connected output."""
        screen = outputs.pick_screen(self.qt_app.screens(), display)
        if screen is None:
            logger.warning('AddWindow requested but no screens are connected; ignoring')
            return -1
        win = self._new_window(screen)
        self.windows[win.window_id] = win
        self._next_id += 1
        win.show()
        self._port_known(win)
        self._notify_screens_changed()
        return win.window_id

    def _on_screen_removed(self, screen):
        window_id = self._screen_windows.pop(screen, None)
        logger.info('Output {} is gone: closing its window ({})', screen.name(), window_id)
        if window_id is not None:
            self._close_window(window_id)
        self._notify_screens_changed()

    def _close_window(self, window_id: int):
        win = self.windows.pop(window_id, None)
        if win is not None:
            win.close()
        self._turn_seq.pop(window_id, None)
        self._text_focus.pop(window_id, None)
        self._keyboard_wanted.pop(window_id, None)
        self.client.call_soon(self._saver.drop, window_id)

    def _window_reloaded(self, window_id: int):
        """A window's scene or page loaded again (a crashed web engine process): the manager sends its content again."""
        self.client.send(protocol.window_reloaded(window_id))

    # ── first frame and splash ──

    def _raise_splashes(self):
        for splash in self._splashes.values():
            splash.raise_()
        self.qt_app.processEvents()      # not `sync()`: its compositor round trip never returns with two Stage windows

    def _close_splashes(self, screens=None):
        for screen in list(self._splashes if screens is None else screens):
            splash = self._splashes.pop(screen, None)
            if splash is not None:
                splash.close()

    def _on_first_frame(self, window_id: int):
        """A window has drawn: the splash of its screen has done its job (it leaves a moment later, the frame must be on screen)."""
        logger.debug('Window {}: first frame drawn', window_id)
        win = self.windows.get(window_id)
        if win is not None and win.screen in self._splashes:
            QTimer.singleShot(PRESENT_MS, lambda s=win.screen: self._close_splashes([s]))

    # ── screens, labels, identify ──

    def _notify_screens_changed(self):
        """Pushes the screens and windows to the manager now (a monitor plugged at runtime shows on the Viewers page at once)."""
        screens = self.outputs.screens()
        many = len(screens) > 1
        names = {}
        for window_id, win in self.windows.items():
            number = outputs.screen_number(self.qt_app.screens(), win.screen)
            win.state.set_screen(number if many else None, len(screens), win.screen.name())
            names[window_id] = win.screen.name()
        windows = []
        for window_id, win in self.windows.items():
            g = win.geometry()
            windows.append(outputs.window_info(window_id, names.get(window_id), g.x(), g.y(), g.width(), g.height(),
                                               win.state.orientation, win.state.flip, win.state.turned_by_output))
        self.client.set_info(protocol.webview_info(outputs.screens_info(self.qt_app.screens()), windows))
        try:
            from unitotem_node.system.touch_service import touch_service
            touch_service.outputs_changed()      # a touch screen on automatic belongs to the only screen there is
        except ImportError:
            pass

    def _identify(self, screen_name: Optional[str]):
        """The name and number of one output on its window, or of every screen when no name is given (Identify)."""
        for win in self.windows.values():
            if screen_name is not None and win.screen.name() != screen_name:
                continue
            win.state.identify(win.screen.name(), outputs.screen_number(self.qt_app.screens(), win.screen))

    def _set_address(self, text: str):
        self._address = text
        for win in self.windows.values():
            win.state.set_address(text)

    async def _watch_address(self):
        """The address of the idle scenes follows the network (netlink events, no polling)."""
        try:
            from utils.system.ip import address_changes, address_text
        except ImportError:
            return
        await self._refresh_wifi()
        self._bridge.address_changed.emit(address_text())
        async for _ in address_changes():
            self._bridge.address_changed.emit(address_text())
            await self._refresh_wifi()

    async def _refresh_wifi(self):
        """The hotspot's network and QR code of the Welcome page, asked of the plugins again (it comes up after the viewer)."""
        self._extra = await first_boot_extra()
        wifi = self._extra.get('wifi') or {}
        await self._call_qt(lambda: [win.stage.setWifi(wifi) for win in list(self.windows.values()) if hasattr(win.stage, 'setWifi')])

    async def _key_input(self, window: int, kind: str, value: str):
        """Text or a special key typed on the on-screen keyboard goes to whatever has the focus in the window's page."""
        if self._cdp is None:
            return
        if kind == 'text':
            await self._cdp.insert_text(window, value)
        elif kind == 'key':
            await self._cdp.press(window, value)

    def _prune_pdf_cache(self):
        """Drops the cached pages of PDFs that left every playlist (once a minute at most, from a worker thread)."""
        import time
        if time.monotonic() - self._pdf_pruned < 60:
            return
        self._pdf_pruned = time.monotonic()

        def work():
            try:
                from utils.constants import uploads_folder
                from utils.models.playlists import playlists_manager
                from .stage import DEFAULT_PDF_CACHE_DIR
                files = [os.path.join(str(uploads_folder), name) for name in playlists_manager.referenced_files()
                         if name.lower().endswith('.pdf') and os.path.basename(name) == name]
                pdf.prune_cache(os.environ.get('UNITOTEM_PDF_CACHE', DEFAULT_PDF_CACHE_DIR), files)
            except Exception as exc:
                logger.debug('PDF cache not pruned: {}', exc)
        threading.Thread(target=work, name='pdf-prune', daemon=True).start()

    # ── DevTools (the web engine's remote debugging port) ──

    def _port_known(self, win: NativeWindow):
        port = getattr(win.stage, 'debugPort', 0)
        if self._cdp is None and isinstance(port, int) and port > 0:
            self.client.submit(self._start_cdp(port))

    async def _start_cdp(self, port: int):
        if self._cdp is not None:
            return
        from utils.browser import user_agent
        self._cdp = NativeCdp(port, self._on_focus_changed, self._on_page_ready, user_agent(), resolve=self._window_for_url,
                              on_field=lambda url, rect: self._bridge.run_on_qt.emit(lambda: self._field_reported(url, rect),
                                                                                       concurrent.futures.Future()))
        self._cdp.on_binding('utActivity', self._saver.on_activity)
        self._cdp.on_binding('utSaver', self._on_saver_event)
        asyncio.ensure_future(self._cdp.run(asyncio.Event()))

    def _window_for_url(self, url: str) -> Optional[int]:
        """Which window shows this page: the one whose pane has this address; else the only window there is."""
        for window_id, win in list(self.windows.items()):
            if url and url in win.state.web_urls.values():
                return window_id
        return next(iter(self.windows)) if len(self.windows) == 1 else None

    def _field_reported(self, url: str, rect: list):
        """The rectangle of the focused text field of the page at `url`, handed to the stage of the window and pane that show it."""
        for win in self.windows.values():
            for pane, shown in win.state.web_urls.items():
                if shown == url and hasattr(win.stage, 'fieldReported'):
                    win.stage.fieldReported(pane, [float(v) for v in rect[:6] if isinstance(v, (int, float))])
                    return
        if len(self.windows) == 1 and hasattr(next(iter(self.windows.values())).stage, 'fieldReported'):
            next(iter(self.windows.values())).stage.fieldReported(0, [float(v) for v in rect[:6] if isinstance(v, (int, float))])

    def _on_page_ready(self, window: int):
        self._saver.on_page_loaded(window)

    def _on_saver_event(self, window: int, data: dict):
        if data.get('event') == 'dismissed':
            self._saver.on_dismissed(window)

    def _on_focus_changed(self, window: int, frame: str, on: bool, kind: Optional[str], touch: bool = False):
        """A text field took or lost the focus in a page: the stage's keyboard is told (every frame reports for itself)."""
        frames = self._text_focus.setdefault(window, {})
        if on:
            frames[frame] = kind
        else:
            frames.pop(frame, None)
        focused = bool(frames)
        if self._keyboard_wanted.get(window) == focused and not (touch and focused):
            return
        self._keyboard_wanted[window] = focused
        kind_now = next(iter(frames.values()), None)
        self._bridge.run_on_qt.emit(
            lambda: (s := self._state_of(window)) and s.hooks.call('keyboardFocus', focused, kind_now),
            concurrent.futures.Future())

    async def _set_language(self, window: int, tag: str, reload: bool):
        """The language a window's pages are told to show; a choice made now loads them again, which is how they take it."""
        if self._cdp is None:
            return
        await self._cdp.set_language(window, tag)
        if reload:
            await self._call_qt(lambda: (s := self._state_of(window)) is not None and s.refresh_pages())

    # ── turning a window's screen ──

    def _turn_window(self, window: int):
        """Orientation and flip are the screen's: the compositor does it (everything, splash included, turns the same way);
        when it cannot, the window turns its content."""
        win = self.windows.get(window)
        seq = self._turn_seq[window] = self._turn_seq.get(window, 0) + 1
        if win is None:
            return
        screen = next((s.name() for s, wid in self._screen_windows.items() if wid == window), None)
        if screen is None:
            win.state.show_turn()
            return
        self.client.submit(self._turn_output(window, screen, win.state.orientation, win.state.flip, seq))

    async def _turn_output(self, window: int, screen: str, orientation: int, flip: int, seq: int):
        ok = await outputs.turn_output(screen, orientation, flip)
        self._bridge.command_received.emit({'target': '_OutputTurned', 'window_id': window, 'ok': ok, 'seq': seq})

    # ── entry point ──

    def run(self):
        """Starts the client thread, then runs Qt on this thread until it quits."""
        self.client.start()
        self.client.submit(self._watch_address())
        self.client.submit(self._saver.run_scheduler())
        QTimer.singleShot(SPLASH_MAX_MS, self._close_splashes)      # a splash must never stay for good
        sigcheck = QTimer()         # a Python callable now and then lets pending signals (SIGTERM) run their handler
        sigcheck.timeout.connect(lambda: None)
        sigcheck.start(200)
        code = self.qt_app.exec()
        self.client.stop()
        self.shutdown()
        return code

    def shutdown(self):
        """Orderly teardown after the event loop ended: windows (and with them every web view and scene) first, then the shared web
        profile, before the application object. Leaving it to the interpreter's exit destroys objects in no fixed order."""
        self._geometry_timer.stop()
        self._close_splashes()
        for window_id in list(self.windows):
            self._close_window(window_id)
        self._flush_deletions()
        self.windows.clear()
        self._screen_windows.clear()
        webengine.release_profile()
        self._flush_deletions()

    def _flush_deletions(self):
        """Runs the deferred deletions and the events they queue (the web engine hands pages back to its own threads)."""
        for _ in range(5):
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.qt_app.processEvents()

    def request_quit(self):
        """Thread safe: asks Qt's loop to return (the only way it ever does, quitOnLastWindowClosed is off)."""
        self._bridge.quit_requested.emit()

    # ── command dispatch (Qt thread) ──

    def _handle_command(self, data: dict):
        target = data.get('target')
        window_id = protocol.integer(data.get('window_id', 0), 0, 1 << 30, 0)
        win = self.windows.get(window_id)
        state = win.state if win is not None else None

        if target == 'Show' and state:
            state.show(data)
            if state.idle_kind == 'first_boot':
                self.client.submit(self._refresh_wifi())
            elif pdf.is_pdf_show(data):
                self._prune_pdf_cache()
        elif target == 'SetWindowLayout' and state:
            state.set_layout(data)
        elif target == 'SetScreensaver' and state:
            state.configure_saver(data)
            self.client.submit(self._saver.set_saver(window_id, data))
        elif target == 'SetRefresh' and state:
            self.client.submit(self._saver.set_refresh(window_id, data))
        elif target == 'SetTouchSetup' and state:
            state.touch_setup(protocol.strip_command(data))
        elif target == 'SetLanguage' and state:
            language = data.get('language')
            self.client.submit(self._set_language(window_id, language if isinstance(language, str) and len(language) <= 35 else '',
                                                  bool(data.get('reload'))))
        elif target == 'SetKeyboard' and state:
            state.set_keyboard(data)
        elif target == 'SetTicker' and state:
            state.set_ticker(data)
        elif target == 'TickerItems' and state:
            state.set_ticker_items(data.get('items'))
        elif target == 'SetAssetAudio' and state:
            state.set_asset_audio(data)
        elif target == 'SetAudioOutput' and state:
            state.set_audio_output(data.get('device'))
        elif target in ('SetOrientation', 'SetFlip') and state:
            if target == 'SetOrientation':
                state.set_turn(orientation=data.get('orientation', 0))
            else:
                state.set_turn(flip=data.get('flip', 0))
            self._turn_window(window_id)
        elif target == '_OutputTurned' and state:
            # the answer of _turn_output, back on the Qt thread; an older request that finishes late does not count
            if data.get('seq') == self._turn_seq.get(window_id):
                state.turned_by_output = bool(data.get('ok'))
                state.show_turn()
                self._notify_screens_changed()
        elif target == 'ReloadPage' and state:
            state.reload_page(data)
        elif target == 'Identify':
            name = data.get('screen_name')
            self._identify(name if isinstance(name, str) else None)
        elif target == 'AddWindow':
            self._open_window(data.get('display', 0))
        elif target == 'RemoveWindow' and win:
            self._close_window(window_id)
            for screen, wid in list(self._screen_windows.items()):
                if wid == window_id:
                    del self._screen_windows[screen]
            self._notify_screens_changed()

