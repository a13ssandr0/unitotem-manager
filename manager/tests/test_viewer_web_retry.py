"""A web page that failed to load is retried with a backoff (1 s doubling to 30 s) until it loads, is not shown any more or the network returns."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from plugins.unitotem_viewer.cdp import Cdp
from plugins.unitotem_viewer.webretry import WebRetry

URL = 'http://192.0.2.10/page'


def run(coro):
    """A fresh loop, not asyncio.run: that would unset the current loop the modules imported later (conftest) rely on."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class Clock:
    """Fake clock: timers fire when time is advanced."""

    def __init__(self):
        self.now = 0.0
        self.timers = []

    def call_later(self, delay, fn):
        timer = type('T', (), {})()
        timer.at, timer.fn, timer.cancelled = self.now + delay, fn, False
        timer.cancel = lambda: setattr(timer, 'cancelled', True)
        self.timers.append(timer)
        return timer

    async def advance(self, seconds):
        end = self.now + seconds
        while True:
            due = sorted((t for t in self.timers if not t.cancelled and t.at <= end), key=lambda t: t.at)
            if not due:
                break
            t = due[0]
            self.timers.remove(t)
            self.now = t.at
            t.fn()
            await asyncio.sleep(0)
            await asyncio.sleep(0)
        self.now = end

    def live(self):
        return [t for t in self.timers if not t.cancelled]


def make(shown=True):
    clock = Clock()
    calls = []

    async def reload(window, url):
        calls.append((clock.now, window, url))
        return shown() if callable(shown) else shown

    return WebRetry(reload, clock.call_later), clock, calls


def test_backoff_doubles_to_the_cap():
    async def go():
        retry, clock, calls = make()
        times = []
        for _ in range(8):
            retry.failed(1, URL)
            times.append(clock.live()[-1].at - clock.now)
            await clock.advance(times[-1])
        assert times == [1, 2, 4, 8, 16, 30, 30, 30]
        assert [c[0] for c in calls] == [1, 3, 7, 15, 31, 61, 91, 121]
    run(go())


def test_success_stops_and_resets():
    async def go():
        retry, clock, calls = make()
        retry.failed(1, URL)
        await clock.advance(1)
        retry.failed(1, URL)
        assert retry.succeeded(1, URL) is True
        assert clock.live() == [] and retry.pending() == {}
        await clock.advance(100)
        assert len(calls) == 1
        assert retry.succeeded(1, URL) is False
        retry.failed(1, URL)
        assert clock.live()[0].at - clock.now == 1      # a new failure starts from 1 s again
    run(go())


def test_stops_when_the_window_shows_something_else():
    async def go():
        retry, clock, calls = make(shown=False)
        retry.failed(1, URL)
        await clock.advance(1)
        assert len(calls) == 1 and retry.pending() == {} and clock.live() == []
        await clock.advance(100)
        assert len(calls) == 1
    run(go())


def test_network_back_retries_at_once_and_restarts_the_backoff():
    async def go():
        retry, clock, calls = make()
        for _ in range(4):
            retry.failed(1, URL)
            await clock.advance(clock.live()[-1].at - clock.now)
        retry.failed(1, URL)                  # waiting 16 s
        retry.failed(2, URL)
        before = len(calls)
        retry.network_up(1)
        await clock.advance(0)
        assert len(calls) == before + 1 and calls[-1][1] == 1
        retry.failed(1, URL)
        assert clock.live()[-1].at - clock.now == 1
        retry.network_up()
        await clock.advance(0)
        assert {c[1] for c in calls[before + 1:]} == {1, 2}
    run(go())


def test_windows_and_urls_are_independent():
    async def go():
        retry, clock, calls = make()
        retry.failed(1, URL)
        retry.failed(2, URL)
        retry.failed(1, URL + '2')
        retry.succeeded(1, URL)
        assert set(retry.pending()) == {(2, URL), (1, URL + '2')}
        retry.forget(2)
        assert set(retry.pending()) == {(1, URL + '2')}
        retry.forget()
        assert clock.live() == []
    run(go())


def test_a_reload_that_raises_is_tried_again():
    async def go():
        clock = Clock()
        calls = []

        async def reload(window, url):
            calls.append(clock.now)
            raise RuntimeError('page gone')

        retry = WebRetry(reload, clock.call_later)
        retry.failed(1, URL)
        await clock.advance(1)
        assert retry.pending() == {(1, URL): 2} and len(calls) == 1
        await clock.advance(2)
        assert len(calls) == 2
    run(go())


# ── wiring in the DevTools client ───────────────────────────────────────

def test_devtools_events_drive_the_retry(monkeypatch):
    async def go():
        cdp = Cdp(0, lambda *a: None)
        cdp._sessions['s1'] = {'type': 'page', 'window': 3, 'page': 's1', 'target': 't'}
        cdp._pages[3] = 's1'
        notes = []
        monkeypatch.setattr('plugins.unitotem_viewer.cdp.notifications.notify', lambda *a, **k: notes.append(('notify', a[0])))
        monkeypatch.setattr('plugins.unitotem_viewer.cdp.notifications.resolve', lambda key: notes.append(('resolve', key)))
        clock = Clock()
        asked = []

        async def reload(window, url):
            asked.append((window, url))
            return True

        cdp._retry = WebRetry(reload, clock.call_later)

        async def event(method, **params):
            await cdp._event({'method': method, 'sessionId': 's1', 'params': params})

        await event('Network.requestWillBeSent', requestId='r1', type='Document', request={'url': URL})
        await event('Network.loadingFailed', requestId='r1', type='Document', errorText='net::ERR_CONNECTION_REFUSED')
        assert cdp._retry.pending() == {(3, URL): 1}
        await clock.advance(1)
        assert asked == [(3, URL)]
        await event('Network.requestWillBeSent', requestId='r2', type='Document', request={'url': URL})
        await event('Network.loadingFinished', requestId='r2')
        assert cdp._retry.pending() == {} and ('resolve', 'viewer.load.3') in notes
        # an aborted load (a newer asset replaced it) is not a failure
        await event('Network.requestWillBeSent', requestId='r3', type='Document', request={'url': URL})
        await event('Network.loadingFailed', requestId='r3', type='Document', errorText='net::ERR_ABORTED', canceled=True)
        assert cdp._retry.pending() == {}
        assert cdp._documents == {}
    run(go())
