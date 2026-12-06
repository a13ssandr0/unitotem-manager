"""
Screensaver and refresh of a touch panel's windows: the idle logic on the client thread (idle.py's `IdleWatch`, unchanged) and the
parsing of its settings. The layers themselves (home page, playlist overlay, the shield that swallows the first touch) are the
stage's; this module decides WHEN: after `idle_timeout` seconds without activity it asks the stage to raise the screensaver, and the
stage reports the touch that ends it. A plain page is reloaded after `refresh_after_idle` seconds without activity and at the minutes
matching `refresh_schedules`.

Activity comes from the page scripts of cdp.py (`utActivity`, at most once a second per frame) and from the stage's own `activity` signal.
"""
import asyncio
from datetime import datetime
from typing import Any, Awaitable, Callable, Optional

from loguru import logger

from ..idle import IdleWatch, schedule_due, seconds_to_next_minute
from . import protocol

SAVER_MIN_S, SAVER_MAX_S = 5, 86400
REFRESH_MIN_S, REFRESH_MAX_S = 10, 604800
MAX_SCHEDULES, MAX_SCHEDULE_LENGTH = 50, 100

QtCall = Callable[[Callable[[], Any]], Awaitable[Any]]      # runs a function on the Qt thread and returns its result


def parse_saver(data: dict) -> dict:
    """`SetScreensaver {enabled, home_url, idle_timeout}` as {enabled, home_url, idle_timeout}: on only with an http(s) home page."""
    home = data.get('home_url', '')
    enabled = bool(data.get('enabled')) and isinstance(home, str) and home.startswith(('http://', 'https://')) \
        and len(home) <= protocol.MAX_SRC
    return {'enabled': enabled, 'home_url': home if enabled else '',
            'idle_timeout': protocol.number(data.get('idle_timeout', 120), SAVER_MIN_S, SAVER_MAX_S, 120)}


def parse_refresh(data: dict) -> dict:
    """`SetRefresh {refresh_after_idle, refresh_schedules}`: seconds clamped, at most MAX_SCHEDULES cron expressions."""
    after = data.get('refresh_after_idle')
    after = None if after in (None, '', 0) else protocol.number(after, REFRESH_MIN_S, REFRESH_MAX_S, REFRESH_MIN_S)
    schedules = data.get('refresh_schedules')
    schedules = [s for s in schedules if isinstance(s, str) and len(s) <= MAX_SCHEDULE_LENGTH][:MAX_SCHEDULES] \
        if isinstance(schedules, list) else []
    return {'refresh_after_idle': after, 'refresh_schedules': schedules}


class ScreensaverController:
    """The idle watches of the windows, on the client thread. `call_qt` runs a function on the Qt thread; `state_of(window)` (called
    there) gives the window's `WindowState` or None."""

    def __init__(self, call_qt: QtCall, state_of: Callable[[int], Any]):
        self._call_qt = call_qt
        self._state_of = state_of
        self._saver: dict[int, dict] = {}
        self._refresh: dict[int, dict] = {}
        self._watches: dict[int, IdleWatch] = {}

    # ── settings ──

    async def set_saver(self, window: int, data: dict):
        self._saver[window] = parse_saver(data)
        self._configure(window)

    async def set_refresh(self, window: int, data: dict):
        self._refresh[window] = parse_refresh(data)
        self._configure(window)

    def _configure(self, window: int):
        saver, refresh = self._saver.get(window, {}), self._refresh.get(window, {})
        watch = self._watches.get(window)
        if watch is None:
            watch = self._watches[window] = IdleWatch(lambda: self._show_saver(window), lambda: self._refresh_page(window))
        watch.configure(saver.get('idle_timeout') if saver.get('enabled') else None, refresh.get('refresh_after_idle'))

    def drop(self, window: int):
        self._saver.pop(window, None)
        self._refresh.pop(window, None)
        watch = self._watches.pop(window, None)
        if watch:
            watch.close()

    # ── events ──

    def on_activity(self, window: int, _data: Optional[dict] = None):
        watch = self._watches.get(window)
        if watch:
            watch.activity()

    def on_dismissed(self, window: int, _data: Optional[dict] = None):
        watch = self._watches.get(window)
        if watch:
            watch.dismissed()

    def on_page_loaded(self, window: int):
        """A page has just loaded: it is not showing a screensaver."""
        watch = self._watches.get(window)
        if watch:
            watch.reset()

    # ── actions ──

    async def _show_saver(self, window: int) -> bool:
        shown = bool(await self._call_qt(lambda: (s := self._state_of(window)) is not None and s.show_saver()))
        logger.debug('Window {}: idle, screensaver {}', window, 'up' if shown else 'has nothing to show')
        return shown

    async def _refresh_page(self, window: int):
        if await self._call_qt(lambda: (s := self._state_of(window)) is not None and s.refresh_pages()):
            logger.info('Window {}: page reloaded', window)

    async def run_scheduler(self):
        """Reloads, at the start of each minute that matches a schedule, the pages of every window that has one. Sleeps to the
        minute boundary (no polling); a missed minute is not made up."""
        while True:
            await asyncio.sleep(seconds_to_next_minute(datetime.now()))
            try:
                when = datetime.now().replace(second=0, microsecond=0)
                for window, config in list(self._refresh.items()):
                    if schedule_due(config.get('refresh_schedules') or [], when):
                        asyncio.ensure_future(self._refresh_page(window))
            except Exception:
                logger.exception('Scheduled refresh failed')
