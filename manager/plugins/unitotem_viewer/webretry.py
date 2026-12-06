"""
Retry of a web page that failed to load (no network, server down, DNS failure).

Chromium shows its error page in the frame and never tries again, and the frame's `load` event fires as for a good page.
The DevTools connection (`cdp.py`) sees the failure (`Network.loadingFailed`) and the success (`Network.loadingFinished`)
of every document: a failure schedules a reload of the page of that window, 1 s later and doubling to 30 s while it keeps
failing; a success, or a page that is no longer shown, ends it. A network that comes back (the page's `online` event)
retries at once. No polling: every retry is a timer started by a failure.
"""
import asyncio
from typing import Awaitable, Callable, Optional

BASE_S = 1.0
CAP_S = 30.0


class WebRetry:
    """`reload(window, url)` returns whether the window still shows `url` (and reloaded it); `call_later(seconds, fn)` returns a
    handle with `cancel()` (the asyncio loop's, or a fake clock's in tests)."""

    def __init__(self, reload: Callable[[int, str], Awaitable[bool]], call_later: Callable, base: float = BASE_S, cap: float = CAP_S):
        self._reload = reload
        self._call_later = call_later
        self._base = base
        self._cap = cap
        self._state: dict[tuple[int, str], dict] = {}   # (window, url) -> {'fails': n, 'timer': handle}

    def delay(self, fails: int) -> float:
        return min(self._base * 2 ** max(0, fails - 1), self._cap)

    def failed(self, window: int, url: str):
        """A document failed: retry after the delay of its n-th consecutive failure."""
        key = (window, url)
        entry = self._state.setdefault(key, {'fails': 0, 'timer': None})
        entry['fails'] += 1
        if entry['timer'] is not None:
            entry['timer'].cancel()
        entry['timer'] = self._call_later(self.delay(entry['fails']), lambda: self._fire(key))

    def succeeded(self, window: int, url: str) -> bool:
        """A document loaded; returns whether it had been failing."""
        entry = self._state.pop((window, url), None)
        if entry and entry['timer'] is not None:
            entry['timer'].cancel()
        return entry is not None

    def network_up(self, window: Optional[int] = None):
        """The network is back: every pending retry (of one window, or all) goes now, and the backoff starts again."""
        for key, entry in list(self._state.items()):
            if window is not None and key[0] != window:
                continue
            if entry['timer'] is not None:
                entry['timer'].cancel()
            entry['fails'] = 0
            entry['timer'] = self._call_later(0, lambda key=key: self._fire(key))

    def forget(self, window: Optional[int] = None):
        """Drops what is pending (a window is gone, the connection was lost)."""
        for key in [k for k in self._state if window is None or k[0] == window]:
            entry = self._state.pop(key)
            if entry['timer'] is not None:
                entry['timer'].cancel()

    def pending(self) -> dict:
        return {key: entry['fails'] for key, entry in self._state.items()}

    def _fire(self, key):
        entry = self._state.get(key)
        if entry is None:
            return
        entry['timer'] = None
        asyncio.ensure_future(self._run(key))

    async def _run(self, key):
        try:
            shown = await self._reload(*key)
        except Exception:
            self.failed(*key)       # the page could not be asked: try again later
            return
        if not shown:
            self._state.pop(key, None)      # the window shows something else now
