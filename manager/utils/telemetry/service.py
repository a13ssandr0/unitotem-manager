"""
The telemetry client: the opt-in state, the weekly schedule and the sender.

Nothing is sent before the administrator chose to share (`choice is True`) and a receiving URL is set. One request per ISO
week at a random moment, no identifier, at most one attempt a day, silent on failure. The task sleeps until the next due
moment and wakes on a change of the choice: no polling.
"""
from __future__ import annotations

import asyncio
import random
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Optional

from loguru import logger

from utils.telemetry import facts as facts_module
from utils.telemetry import schema

DAY = 86400
WEEK = 7 * DAY
TIMEOUT = 10
MAX_URL = 200
LOOPBACK = ('localhost', '127.0.0.1', '::1')


def check_url(url: str) -> Optional[str]:
    """The URL when it is acceptable (https, or http to this machine), else None. No credentials, query or fragment."""
    if not isinstance(url, str) or not url or len(url) > MAX_URL or not url.isascii():
        return None
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname
        parts.port                     # raises on a bad port
    except ValueError:
        return None
    if not host or parts.username or parts.password or parts.query or parts.fragment:
        return None
    if parts.scheme == 'https' or (parts.scheme == 'http' and host in LOOPBACK):
        return url
    return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def post(url: str, body: bytes) -> bool:
    """One POST of `body`: certificates verified, no redirect, short timeout. True only for a 2xx answer."""
    request = urllib.request.Request(url, data=body, method='POST', headers={
        'Content-Type': 'application/json', 'User-Agent': 'unitotem-telemetry', 'Accept': 'application/json'})
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ssl.create_default_context()), _NoRedirect())
    try:
        with opener.open(request, timeout=TIMEOUT) as response:
            response.read(1024)
            return 200 <= response.status < 300
    except (urllib.error.URLError, OSError, ValueError) as exc:
        logger.debug('The usage report was not delivered: {}', exc)
        return False


class Telemetry:
    def __init__(self, settings, url: Callable[[], str], *, clock: Callable[[], float] = time.time,
                 rng: Optional[random.Random] = None, facts: Callable[[], dict] = facts_module.gather,
                 sender: Callable[[str, bytes], bool] = post):
        self.settings = settings
        self._url = url
        self._clock = clock
        self._rng = rng or random.Random()
        self._facts = facts
        self._sender = sender
        self._wake = asyncio.Event()
        self._changed: Optional[Callable[[], Awaitable[None]]] = None

    # ── state ────────────────────────────────────────────────────────────────

    def bind(self, changed: Callable[[], Awaitable[None]]):
        """`changed` runs after every change of what the page shows (the choice)."""
        self._changed = changed

    @property
    def url(self) -> Optional[str]:
        return check_url(self._url())

    def status(self) -> dict:
        return {'choice': self.settings.choice, 'configured': self.url is not None}

    def enabled(self) -> bool:
        return self.settings.choice is True and self.url is not None

    async def set_choice(self, share: Optional[bool]):
        """True shares, False does not, None asks again."""
        self.settings.choice = None if share is None else bool(share)
        if share is not True:                      # turning off forgets what was waiting
            self.settings.errors = []
            self.settings.benchmark = None
        self.settings.save()
        self._wake.set()
        if self._changed is not None:
            await self._changed()

    # ── what is collected ────────────────────────────────────────────────────

    def record_error(self, cls: str, where: str) -> bool:
        """Remember an error signature for the next report: only after Share, once per signature, at most MAX_ERRORS."""
        if self.settings.choice is not True:
            return False
        try:
            entry = schema.error_entry({'class': cls, 'where': where})
        except ValueError:
            return False
        pending = [e.entry() for e in self.settings.errors]
        if entry in pending or len(pending) >= schema.MAX_ERRORS:
            return False
        self.settings.errors = [*self.settings.errors, entry]
        self.settings.save()
        return True

    def set_benchmark(self, report: Any) -> bool:
        """A benchmark report (numbers only) to send once with the next report; refused before Share."""
        report = schema.benchmark(report)          # a bad report is an error for the caller
        if self.settings.choice is not True:
            return False
        self.settings.benchmark = report
        self.settings.save()
        return True

    def payload(self, now: Optional[float] = None) -> dict:
        """Exactly what the next report contains."""
        now = self._clock() if now is None else now
        return schema.build(self._facts(), schema.iso_week(now), [e.entry() for e in self.settings.errors],
                            self.settings.benchmark)

    # ── schedule ─────────────────────────────────────────────────────────────

    def plan(self, now: float) -> float:
        """When to send next: a random moment within a day when this week is unsent, else a random moment of next week."""
        if self.settings.last_week != schema.iso_week(now):
            remaining = schema.week_start(now) + WEEK - now
            return now + self._rng.uniform(60, max(61, min(DAY, remaining)))
        return schema.week_start(now) + WEEK + self._rng.uniform(0, WEEK)

    @staticmethod
    def _day(now: float) -> str:
        return datetime.fromtimestamp(now, timezone.utc).strftime('%Y-%m-%d')

    async def send(self) -> bool:
        """One attempt; records the day, and on success the week. Never raises."""
        now = self._clock()
        url = self.url
        if not self.enabled() or url is None:
            return False
        if self.settings.last_attempt == self._day(now):
            return False                                    # one attempt a day
        self.settings.last_attempt = self._day(now)
        self.settings.save()
        try:
            payload = self.payload(now)
            body = schema.dumps(payload)
        except ValueError as exc:
            logger.debug('No usage report this time: {}', exc)
            return False
        try:
            ok = await asyncio.to_thread(self._sender, url, body)
        except Exception as exc:                            # silent: nothing for the user to act on
            logger.debug('The usage report failed: {}', exc)
            return False
        if ok:
            sent = payload.get('errors', [])
            self.settings.last_week = payload['week']
            self.settings.errors = [e for e in self.settings.errors if e.entry() not in sent]
            self.settings.benchmark = None
            self.settings.save()
        return ok

    async def _sleep(self, seconds: Optional[float], stop: asyncio.Event):
        """Until `seconds` pass, the choice changes or `stop` is set."""
        self._wake.clear()
        waiters = [asyncio.ensure_future(self._wake.wait()), asyncio.ensure_future(stop.wait())]
        try:
            await asyncio.wait(waiters, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in waiters:
                task.cancel()

    async def run(self, stop: asyncio.Event):
        """The task: wait until sharing is on, then one report a week."""
        while not stop.is_set():
            if not self.enabled():
                await self._sleep(None, stop)
                continue
            now = self._clock()
            due = self.plan(now)
            while not stop.is_set() and self.enabled():
                left = due - self._clock()
                if left <= 0:
                    break
                await self._sleep(min(left, DAY), stop)     # a day at most: a clock that jumped is noticed
            if stop.is_set() or not self.enabled():
                continue
            if self.settings.last_attempt == self._day(self._clock()):
                await self._sleep(DAY - self._clock() % DAY + self._rng.uniform(0, 3600), stop)
                continue
            if not await self.send():
                continue            # the next pass plans a new moment, the attempt limit keeps it to one a day
