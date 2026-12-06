"""`StageController`: the state of one window's stage (panes, layout, ticker, screensaver) that `qml/Stage.qml` reads.

The window loads `qml/Stage.qml` with this object as the context property `stage`. The integration calls the slots below with the
commands of the manager protocol (`Show`, `SetWindowLayout`, `SetTicker`, `SetAssetAudio`, `SetAudioOutput`, `Identify`, idle pages);
panes are drawn by the QML pane items, which the controller feeds through the `paneShow` and `paneAssetAudio` signals.
"""
from __future__ import annotations

import os
import re
import threading
import time
from typing import Optional
from urllib.parse import unquote

from loguru import logger
from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from . import audio, imagecolor, keyboard, pdf, retry, textitem, ticker, webengine    # noqa: F401  (importing registers the UniTotem.Native QML types)
from .layout import Shield, css_to_qt_color, sanitize_area
from .panes import PaneBook, PaneModel, detect_container, normalize_show

IDENTIFY_MS = 5000          # how long the name of a screen stays on it
IDENTIFY_MIN_MS, IDENTIFY_MAX_MS = 1000, 60000
IDLE_KINDS = ('no_assets', 'first_boot', 'boot')
TICKER_MODES = ('overlay', 'reserve')
ACTIVITY_GAP_S = 0.25
SPECIAL_KEYS = ('Backspace', 'Tab', 'Enter', 'Escape', 'Delete', 'Home', 'End', 'ArrowLeft', 'ArrowUp', 'ArrowRight', 'ArrowDown')
DEFAULT_UPLOADS_DIR = '/var/lib/unitotem/uploaded'
DEFAULT_PDF_CACHE_DIR = '/var/lib/unitotem/pdf-cache'
UPLOADED = re.compile(r'https://(?:localhost|127\.0\.0\.1)(?::\d+)?/uploaded/([^/?#]+)')


def local_upload(src: str, uploads_dir: str) -> Optional[str]:
    """The file of an address the manager serves from its uploads (`https://localhost/uploaded/NAME`): read from disk, the node's own
    certificate never has to be accepted. None for any other address or a name that is not a plain file name."""
    match = UPLOADED.fullmatch(src)
    if match is None:
        return None
    name = unquote(match.group(1))
    if not name or name in ('.', '..') or '/' in name or '\\' in name or '\0' in name:
        return None
    path = os.path.join(uploads_dir, name)
    return path if os.path.isfile(path) else None


class StageController(QObject):
    # to the QML side
    paneShow = Signal(int, 'QVariantMap')                   # pane id, normalised payload (see `normalize_show`)
    paneAssetAudio = Signal(int, float, bool)
    refreshRequested = Signal()                              # reload the web pages
    paneReload = Signal(int)                                 # reload the page of one pane
    # to the integration
    saverDismissed = Signal()                                # a touch ended the screensaver
    reloaded = Signal()                                      # the web pages were reloaded (`refreshPages`)
    activity = Signal()                                      # somebody used the window (touch, pointer, wheel; at most 4 per second)
    firstContent = Signal()                                  # the first pane has loaded its asset (the window's first real frame follows)
    paneLoaded = Signal(int, str)                            # pane, url
    paneFailed = Signal(int, str, str)                       # pane, url, reason
    _resolved = Signal(int, int, 'QVariantMap')              # (internal) type probe finished: key, sequence, payload

    areaChanged = Signal()
    tickerChanged = Signal()
    activeChanged = Signal()
    idleChanged = Signal()
    audioDeviceChanged = Signal()
    saverChanged = Signal()
    identifyChanged = Signal()
    certsChanged = Signal()
    touchChanged = Signal()
    keyboardChanged = Signal()
    wifiChanged = Signal()
    keyInput = Signal(str, str)                              # ('text' | 'key', value): typed on the on-screen keyboard
    fieldRect = Signal(int, 'QVariantList')                  # pane, [left, top, width, height, innerWidth, innerHeight] of the focused text field in the page

    def __init__(self, debug_port: Optional[int] = None, profile_dir: str = '', cache_dir: str = '', parent: Optional[QObject] = None,
                 uploads_dir: str = DEFAULT_UPLOADS_DIR, pdf_cache_dir: str = DEFAULT_PDF_CACHE_DIR):
        super().__init__(parent)
        self._uploads_dir = uploads_dir
        self._pdf_cache_dir = pdf_cache_dir
        self._wifi: dict = {}
        self._keyboard_seq = 0
        self._content_seen = False
        self._debug_port = webengine.debug_port() if debug_port is None else int(debug_port)
        default_profile, default_cache = webengine.directories()
        self._profile_dir = profile_dir or default_profile
        self._cache_dir = cache_dir or default_cache
        self.book = PaneBook()
        self._model = PaneModel(self)
        self._area = sanitize_area({})
        self._ticker_config: dict = {}
        self._ticker_items: list = []
        self._active = True
        self._idle = {'kind': 'no_assets', 'sysinfo': {}, 'address': '', 'screenIndex': 0, 'screenCount': 1}
        self._audio_device = ''
        self._shield = Shield()
        self._shield_timer = QTimer(self)
        self._shield_timer.setSingleShot(True)
        self._shield_timer.timeout.connect(self._shield_expired)
        self._identify = ('', '', False)
        self._identify_timer = QTimer(self)
        self._identify_timer.setSingleShot(True)
        self._identify_timer.timeout.connect(self._identify_over)
        self._allow_insecure = False
        self._touch_state: dict = {}
        self._keyboard_config: dict = {}
        self._keyboard_focus = (False, '')
        self._last_activity = 0.0
        self._seq: dict[int, int] = {}
        self._resolved.connect(self._on_resolved)

    # ── properties read by QML ───────────────────────────────────────────────

    def _get_model(self):
        return self._model
    paneModel = Property(QObject, _get_model, constant=True)

    def _get_debug_port(self):
        return self._debug_port
    debugPort = Property(int, _get_debug_port, constant=True)

    def _get_profile_dir(self):
        return self._profile_dir
    profileDir = Property(str, _get_profile_dir, constant=True)

    def _get_cache_dir(self):
        return self._cache_dir
    cacheDir = Property(str, _get_cache_dir, constant=True)

    def _get_web_profile(self):
        return webengine.shared_profile(self._profile_dir, self._cache_dir)
    webProfile = Property(QObject, _get_web_profile, constant=True)

    def _get_pdf_cache_dir(self):
        return self._pdf_cache_dir
    pdfCacheDir = Property(str, _get_pdf_cache_dir, constant=True)

    def _get_wifi(self):
        return self._wifi
    wifi = Property('QVariantMap', _get_wifi, notify=wifiChanged)

    def _get_keyboard_seq(self):
        return self._keyboard_seq
    keyboardSeq = Property(int, _get_keyboard_seq, notify=keyboardChanged)

    def _get_area(self):
        return {k: self._area[k] for k in ('left', 'top', 'width', 'height')}
    area = Property('QVariantMap', _get_area, notify=areaChanged)

    def _get_margin(self):
        return css_to_qt_color(self._area['margin_color'])
    marginColor = Property(str, _get_margin, notify=areaChanged)

    def _get_ticker_mode(self):
        cfg = self._ticker_config
        return cfg.get('mode') if cfg.get('enabled') and cfg.get('mode') in TICKER_MODES else 'off'
    tickerMode = Property(str, _get_ticker_mode, notify=tickerChanged)

    def _get_ticker_position(self):
        return 'top' if self._ticker_config.get('position') == 'top' else 'bottom'
    tickerPosition = Property(str, _get_ticker_position, notify=tickerChanged)

    def _get_ticker_config(self):
        return self._ticker_config
    tickerConfig = Property('QVariantMap', _get_ticker_config, notify=tickerChanged)

    def _get_ticker_items(self):
        return self._ticker_items
    tickerItems = Property('QVariantList', _get_ticker_items, notify=tickerChanged)

    def _get_active(self):
        return self._active
    active = Property(bool, _get_active, notify=activeChanged)

    def _get_idle_kind(self):
        return self._idle['kind']
    idleKind = Property(str, _get_idle_kind, notify=idleChanged)

    def _get_sysinfo(self):
        return self._idle['sysinfo']
    sysinfo = Property('QVariantMap', _get_sysinfo, notify=idleChanged)

    def _get_address(self):
        return self._idle['address']
    address = Property(str, _get_address, notify=idleChanged)

    def _get_screen_index(self):
        return self._idle['screenIndex']
    screenIndex = Property(int, _get_screen_index, notify=idleChanged)

    def _get_screen_count(self):
        return self._idle['screenCount']
    screenCount = Property(int, _get_screen_count, notify=idleChanged)

    def _get_audio_device(self):
        return self._audio_device
    audioDevice = Property(str, _get_audio_device, notify=audioDeviceChanged)

    def _get_saver_on(self):
        return self._shield.on
    saverOn = Property(bool, _get_saver_on, notify=saverChanged)

    def _get_saver_up(self):
        return self._shield.up
    saverUp = Property(bool, _get_saver_up, notify=saverChanged)

    def _get_home_url(self):
        return self._shield.home_url
    homeUrl = Property(str, _get_home_url, notify=saverChanged)

    def _get_content_visible(self):
        return self._shield.stage_visible()
    contentVisible = Property(bool, _get_content_visible, notify=saverChanged)

    def _get_shield_active(self):
        return self._shield.active(time.monotonic())
    shieldActive = Property(bool, _get_shield_active, notify=saverChanged)

    def _get_identify_name(self):
        return self._identify[0]
    identifyName = Property(str, _get_identify_name, notify=identifyChanged)

    def _get_identify_caption(self):
        return self._identify[1]
    identifyCaption = Property(str, _get_identify_caption, notify=identifyChanged)

    def _get_identify_visible(self):
        return self._identify[2]
    identifyVisible = Property(bool, _get_identify_visible, notify=identifyChanged)

    def _get_touch_state(self):
        return self._touch_state
    touchState = Property('QVariantMap', _get_touch_state, notify=touchChanged)

    def _get_keyboard_config(self):
        return self._keyboard_config
    keyboardConfig = Property('QVariantMap', _get_keyboard_config, notify=keyboardChanged)

    def _get_keyboard_focused(self):
        return self._keyboard_focus[0]
    keyboardFocused = Property(bool, _get_keyboard_focused, notify=keyboardChanged)

    def _get_keyboard_kind(self):
        return self._keyboard_focus[1]
    keyboardKind = Property(str, _get_keyboard_kind, notify=keyboardChanged)

    def _get_allow_insecure(self):
        return self._allow_insecure
    allowInsecureCerts = Property(bool, _get_allow_insecure, notify=certsChanged)

    # ── commands of the integration ──────────────────────────────────────────

    @Slot(int, 'QVariantMap')
    def showAsset(self, pane: int, payload: dict) -> None:
        """`Show`: the asset of a pane (pane < 1: the main pane). A pane the layout has not created yet waits (latest only). An unknown
        content type is probed in the background; a newer `Show` for the same pane drops the answer."""
        shown = self._localise(normalize_show(payload), payload)
        key = self.book.explicit(pane) or 0
        self._seq[key] = self._seq.get(key, 0) + 1
        if shown['container'] is None and not shown['idle']:
            sequence = self._seq[key]
            src = shown['src']

            def probe():
                shown['container'] = detect_container(src)
                self._resolved.emit(key, sequence, shown)
            threading.Thread(target=probe, name='stage-probe', daemon=True).start()
            return
        if shown['idle'] and shown['container'] is None:
            shown['container'] = 'web'
        self._deliver(self.book.show(pane if key else None, shown))

    def _localise(self, shown: dict, payload: dict) -> dict:
        """Uploaded files are read from disk; a PDF (sent as the page `/pdf-view` of the manager) becomes the `pdf` container with its
        file and page."""
        view = pdf.pdf_show_to_view(payload if isinstance(payload, dict) else {}, self._uploads_dir)
        if view is not None and view['file']:
            shown.update(container='pdf', src='file://' + view['file'], pdfFile=view['file'], pdfPage=view['page'], fit=view['fit'],
                         bg=view['bgColor'])
            return shown
        path = local_upload(shown['src'], self._uploads_dir)
        if path is not None:
            shown['src'] = 'file://' + path
        return shown

    @Slot(int, int, 'QVariantMap')
    def _on_resolved(self, key: int, sequence: int, shown: dict) -> None:
        if self._seq.get(key) == sequence:
            self._deliver(self.book.show(key or None, shown))

    def _deliver(self, shows) -> None:
        for pane, shown in shows:
            self.paneShow.emit(pane, shown)

    @Slot('QVariantMap')
    def setLayout(self, layout: dict) -> None:
        """`SetWindowLayout`: `area` and `tree`. The area is applied whatever the tree; an invalid tree is ignored and the old one kept."""
        layout = layout if isinstance(layout, dict) else {}
        self._area = sanitize_area(layout.get('area'))
        self.areaChanged.emit()
        result = self.book.set_layout(layout.get('tree'))
        if result is None:
            return
        _, _, deliver = result
        self._model.apply(self.book.rects)
        self._deliver(deliver)

    @Slot('QVariantMap')
    def setTicker(self, config: dict) -> None:
        """`SetTicker` settings with the headlines in `items`; the bar is drawn by `Ticker.qml` from `tickerConfig`."""
        self._ticker_config = dict(config) if isinstance(config, dict) else {}
        items = self._ticker_config.get('items')
        self._ticker_items = list(items) if isinstance(items, list) else []
        self.tickerChanged.emit()

    @Slot(int, float, bool)
    def setAssetAudio(self, pane: int, volume: float, muted: bool) -> None:
        target = self.book.explicit(pane) or self.book.main
        current = self.book.current(target)
        if current is not None:
            current['volume'], current['muted'] = max(0.0, min(1.0, volume)), bool(muted)
        self.paneAssetAudio.emit(target, max(0.0, min(1.0, volume)), bool(muted))

    @Slot(str)
    def setAudioOutput(self, device: str) -> None:
        self._audio_device = device or ''
        self.audioDeviceChanged.emit()

    @Slot(bool)
    def setActive(self, active: bool) -> None:
        if self._active != bool(active):
            self._active = bool(active)
            self.activeChanged.emit()

    @Slot('QVariantMap')
    def identify(self, info: dict) -> None:
        """`Identify`: the name of the output and the screen's caption over the whole window (`name`, `caption`, `ms`); a call while
        it is shown starts the time again."""
        info = info if isinstance(info, dict) else {}
        try:
            ms = int(min(IDENTIFY_MAX_MS, max(IDENTIFY_MIN_MS, float(info.get('ms') or IDENTIFY_MS))))
        except (TypeError, ValueError):
            ms = IDENTIFY_MS
        self._identify = (str(info.get('name', '')), str(info.get('caption', '')), True)
        self.identifyChanged.emit()
        self._identify_timer.start(ms)

    def _identify_over(self) -> None:
        self._identify = (self._identify[0], self._identify[1], False)
        self.identifyChanged.emit()

    @Slot(str, 'QVariantMap', str, int, int)
    def setIdle(self, kind: str, sysinfo: dict, address: str, screenIndex: int, screenCount: int) -> None:
        self._idle = {'kind': kind if kind in IDLE_KINDS else 'no_assets', 'sysinfo': dict(sysinfo or {}),
                      'address': address or '', 'screenIndex': int(screenIndex), 'screenCount': max(1, int(screenCount))}
        self.idleChanged.emit()

    @Slot(bool)
    def setAllowInsecureCerts(self, allow: bool) -> None:
        self._allow_insecure = bool(allow)
        self.certsChanged.emit()

    @Slot('QVariantMap')
    def touchSetup(self, state: dict) -> None:
        """`SetTouchSetup`: the state of the guided touch panel setup (`TouchSetup.qml`); a phase other than running, try or error takes the veil away."""
        self._touch_state = dict(state) if isinstance(state, dict) else {}
        self.touchChanged.emit()

    @Slot('QVariantMap')
    def setKeyboard(self, config: dict) -> None:
        """`SetKeyboard`: settings of the on-screen keyboard (`Keyboard.qml` draws it)."""
        self._keyboard_config = dict(config) if isinstance(config, dict) else {}
        self.keyboardChanged.emit()

    @Slot(bool, str)
    def keyboardFocus(self, focused: bool, kind: str) -> None:
        """A text field took or lost the focus in a page (`kind`: the field type); every call counts (`keyboardSeq`), also a touch on
        a field that already had the focus, which reopens a keyboard the visitor closed."""
        self._keyboard_focus = (bool(focused), str(kind or ''))
        self._keyboard_seq += 1
        self.keyboardChanged.emit()

    @Slot(str)
    def typeText(self, text: str) -> None:
        """The keyboard typed text: it goes to whatever has the focus in the page."""
        if text and len(text) <= 64:
            self.keyInput.emit('text', text)

    @Slot(str)
    def pressKey(self, key: str) -> None:
        """The keyboard pressed a special key (`Backspace`, `Enter`, `Tab`, `ArrowLeft`, ...)."""
        if key in SPECIAL_KEYS:
            self.keyInput.emit('key', key)

    @Slot(int, 'QVariantList')
    def fieldReported(self, pane: int, rect: list) -> None:
        """The rectangle of the text field that took the focus in the page of a pane (0: the main pane), in the page's own pixels."""
        if len(rect) == 6:
            self.fieldRect.emit(self.book.explicit(pane) or self.book.main, rect)

    @Slot('QVariantMap')
    def setWifi(self, wifi: dict) -> None:
        """The hotspot of the Welcome page: `ssid`, `password` and `qrcode` (SVG text); empty without one."""
        self._wifi = dict(wifi) if isinstance(wifi, dict) and wifi.get('ssid') else {}
        self.wifiChanged.emit()

    # ── screensaver (interactive windows) ────────────────────────────────────

    @Slot(bool, str)
    def configureSaver(self, enabled: bool, homeUrl: str) -> None:
        """`SetScreensaver`: with a home page the playlist is an overlay shown after the idle timeout (`showSaver`); without, the playlist is the screen."""
        self._shield.configure(bool(enabled), homeUrl or '')
        self._shield_timer.stop()
        self.saverChanged.emit()

    @Slot(result=bool)
    def showSaver(self) -> bool:
        """The window has been idle: raises the screensaver if some pane has something to play. Returns whether it is up."""
        something = any(shown['container'] not in ('boot', None) and not shown['idle'] for shown in self.book.shown().values())
        raised = self._shield.show(something)
        if raised:
            self.saverChanged.emit()
        return self._shield.up

    @Slot(bool)
    def shieldEvent(self, ends: bool) -> None:
        """A touch, pointer or wheel event reached the shield (`ends`: a press); a key press goes through `keyActivity`."""
        now = time.monotonic()
        if self._shield.event(bool(ends), now):
            self.saverDismissed.emit()
        self.saverChanged.emit()
        self._arm_shield(now)

    @Slot()
    def keyActivity(self) -> None:
        """A key was pressed while the screensaver is up: it ends it and goes no further."""
        if self._shield.up:
            self.shieldEvent(True)

    def _arm_shield(self, now: float) -> None:
        deadline = self._shield.next_deadline()
        if deadline is None:
            self._shield_timer.stop()
        else:
            self._shield_timer.start(max(1, int((deadline - now) * 1000) + 1))

    def _shield_expired(self) -> None:
        self._shield.expire(time.monotonic())
        self.saverChanged.emit()
        self._arm_shield(time.monotonic())

    @Slot(result=bool)
    def refreshPages(self) -> bool:
        """Scheduled or idle refresh: reloads the web pages of the panes (not the idle page); not on an interactive window. Returns whether it did."""
        if self._shield.on:
            return False
        did = any(shown['container'] == 'web' and not shown['idle'] for shown in self.book.shown().values())
        if did:
            self.refreshRequested.emit()
            self.reloaded.emit()
        return did

    @Slot(int, result=bool)
    def reloadPane(self, pane: int) -> bool:
        """`ReloadPage`: reloads the web page of one pane (the main one for 0); an idle scene, an image, a video or a PDF is left alone.
        Returns whether the pane showed a web page."""
        target = self.book.explicit(pane) or self.book.main
        shown = self.book.current(target)
        if shown is None or shown['container'] != 'web' or shown['idle']:
            return False
        self.paneReload.emit(target)
        return True

    @Slot()
    def noteActivity(self) -> None:
        """A pointer or touch event passed over the stage (reported by passive handlers: nothing is consumed)."""
        now = time.monotonic()
        if now - self._last_activity >= ACTIVITY_GAP_S:
            self._last_activity = now
            self.activity.emit()

    # ── reports of the QML panes ─────────────────────────────────────────────

    @Slot(int)
    def paneReady(self, pane: int) -> None:
        self._deliver(self.book.ready(pane))

    @Slot(int)
    def paneGone(self, pane: int) -> None:
        self.book.gone(pane)

    @Slot(int, str)
    def reportLoaded(self, pane: int, url: str) -> None:
        if not self._content_seen:
            self._content_seen = True
            self.firstContent.emit()
        self.paneLoaded.emit(pane, url)

    @Slot(int, str, str)
    def reportFailed(self, pane: int, url: str, reason: str) -> None:
        logger.info('Pane {} failed to show {}: {}', pane, url, reason)
        self.paneFailed.emit(pane, url, reason)
