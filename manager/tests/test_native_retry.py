"""Native viewer page-load retry: backoff sequence, reset, network-up retry, no retry after reset, error classification,
Retry-After, blank-page check and their QML objects."""
import calendar

import pytest

pytest.importorskip('PySide6')

from unitotem_viewer.native import retry  # noqa: E402


class Clock:
    """Fake scheduler: handles are ids, advance() runs due callbacks."""

    def __init__(self):
        self.now = 0.0
        self.jobs = {}
        self.n = 0

    def schedule(self, delay, fn):
        self.n += 1
        self.jobs[self.n] = (self.now + delay, fn)
        return self.n

    def cancel(self, handle):
        self.jobs.pop(handle, None)

    def advance(self, seconds):
        end = self.now + seconds
        while True:
            due = sorted((t, h) for h, (t, _) in self.jobs.items() if t <= end)
            if not due:
                break
            t, h = due[0]
            self.now = t
            _, fn = self.jobs.pop(h)
            fn()
        self.now = end


@pytest.fixture
def env():
    clock, calls = Clock(), []
    logic = retry.RetryLogic(lambda: calls.append(clock.now), clock.schedule, clock.cancel)
    return clock, calls, logic


def test_backoff_sequence_caps_at_30(env):
    clock, calls, logic = env
    delays = []
    for _ in range(9):
        delays.append(logic.failed())
        clock.advance(delays[-1])
    assert delays == [1, 2, 4, 8, 16, 30, 30, 30, 30]
    assert calls == [1, 3, 7, 15, 31, 61, 91, 121, 151]


def test_no_early_fire(env):
    clock, calls, logic = env
    logic.failed()
    clock.advance(0.9)
    assert calls == [] and logic.pending


def test_success_resets_backoff(env):
    clock, calls, logic = env
    for _ in range(3):
        clock.advance(logic.failed())
    logic.succeeded()
    assert not logic.pending and logic.attempts == 0
    assert logic.failed() == 1


def test_reset_cancels_pending(env):
    clock, calls, logic = env
    logic.failed()
    logic.reset()
    clock.advance(100)
    assert calls == []


def test_network_up_retries_now_and_cancels_timer(env):
    clock, calls, logic = env
    for _ in range(3):
        clock.advance(logic.failed())
    calls.clear()
    logic.failed()                      # 8 s pending
    clock.advance(2)
    assert logic.network_up() is True
    assert calls == [clock.now]
    clock.advance(100)
    assert len(calls) == 1              # the timer was cancelled
    assert logic.failed() == 1          # backoff restarted


def test_network_up_without_failure_does_nothing(env):
    clock, calls, logic = env
    assert logic.network_up() is False and calls == []


def test_failed_twice_keeps_one_timer(env):
    clock, calls, logic = env
    logic.failed()
    logic.failed()
    clock.advance(10)
    assert len(calls) == 1


def test_retry_after_lengthens_first_delay(env):
    clock, calls, logic = env
    assert logic.failed(after=7) == 7
    clock.advance(7)
    assert calls == [7]
    assert logic.failed() == 2          # backoff kept doubling


def test_retry_after_is_capped_at_30(env):
    clock, calls, logic = env
    assert logic.failed(after=100) == 30


def test_retry_after_never_shortens_backoff(env):
    clock, calls, logic = env
    assert logic.failed(after=0.5) == 1


RETRYABLE_STATUS = [500, 501, 502, 503, 504, 599, 408, 429]
SLOW_STATUS = [400, 401, 403, 404, 410, 451, 499]
NOT_RETRYABLE_STATUS = [200, 301, 399, 600]


@pytest.mark.parametrize('domain,code,expected', [
    (retry.CONNECTION, -102, True), (retry.DNS, -105, True), (retry.CERTIFICATE, -200, True), (retry.INTERNAL, -2, True),
    (retry.INTERNAL, retry.ERR_ABORTED, False), (retry.NO_ERROR, 0, False), (retry.HTTP, 500, False),
    (retry.HTTP, 503, False), (retry.FTP, 0, False), (retry.HTTP_STATUS, 503, True)]
    + [(retry.HTTP_STATUS, c, True) for c in RETRYABLE_STATUS]
    + [(retry.HTTP_STATUS, c, True) for c in SLOW_STATUS]
    + [(retry.HTTP_STATUS, c, False) for c in NOT_RETRYABLE_STATUS])
def test_classify(domain, code, expected):
    assert retry.classify(domain, code) is expected


def test_reason():
    assert retry.reason(retry.HTTP_STATUS, 503, 'x') == 'http 503'
    assert retry.reason(retry.HTTP_STATUS, 404, 'x') == 'http 404 (slow retry)'
    assert retry.reason(retry.HTTP_STATUS, 429, 'x') == 'http 429'
    assert retry.reason(retry.CONNECTION, -102, 'net::ERR') == 'net::ERR'


def _gmt(hour, minute, second):
    return calendar.timegm((2026, 12, 6, hour, minute, second, 0, 0, 0))


@pytest.mark.parametrize('headers,expected', [
    ({'Retry-After': '7'}, 7.0),
    ({'Retry-After': ' 120 '}, 120.0),
    ({'Retry-After': [b'5']}, 5.0),
    ({b'retry-after': b'9'}, 9.0),
    ({'retry-after': '9'}, 9.0),
    ({b'Retry-After': [b'7']}, 7.0),
    ({'Other': '1'}, None),
    ({'Retry-After': 'soon'}, None),
    ({'Retry-After': '-3'}, None),
    ({'Retry-After': '1e3'}, None),
    ({'Retry-After': ''}, None),
    (None, None),
    ({}, None),
])
def test_retry_after_values(headers, expected):
    assert retry.retry_after(headers, now=_gmt(17, 11, 25)) == expected


def test_retry_after_http_date_in_future():
    headers = {'Retry-After': 'Sun, 06 Dec 2026 17:11:30 GMT'}
    assert retry.retry_after(headers, now=_gmt(17, 11, 25)) == 5.0


def test_retry_after_http_date_in_past():
    headers = {'Retry-After': 'Sun, 06 Dec 2026 17:11:30 GMT'}
    assert retry.retry_after(headers, now=_gmt(17, 12, 0)) == 0.0


def test_probe_js_is_a_script():
    assert isinstance(retry.PROBE_JS, str)
    assert 'innerText' in retry.PROBE_JS
    assert 'getBoundingClientRect' in retry.PROBE_JS


@pytest.fixture
def check():
    clock = Clock()
    probes, verdicts = [], []

    def probe(cb):
        probes.append((clock.now, cb))

    bc = retry.BlankCheck(probe, clock.schedule, clock.cancel,
                          lambda: verdicts.append('blank'), lambda: verdicts.append('filled'))
    return clock, probes, verdicts, bc


def test_blank_check_settle_default():
    clock = Clock()
    bc = retry.BlankCheck(lambda cb: None, clock.schedule, clock.cancel, lambda: None, lambda: None)
    assert bc.settle == 2.0 == retry.SETTLE_S


def test_blank_check_waits_for_settle_time(check):
    clock, probes, verdicts, bc = check
    bc.loaded()
    clock.advance(1.9)
    assert probes == []
    clock.advance(0.2)
    assert len(probes) == 1 and probes[0][0] == 2.0


def test_blank_check_answer_blank(check):
    clock, probes, verdicts, bc = check
    bc.loaded()
    clock.advance(2)
    probes[0][1](True)
    assert verdicts == ['blank']


def test_blank_check_answer_filled(check):
    clock, probes, verdicts, bc = check
    bc.loaded()
    clock.advance(2)
    probes[0][1](False)
    assert verdicts == ['filled']


def test_blank_check_second_answer_ignored(check):
    clock, probes, verdicts, bc = check
    bc.loaded()
    clock.advance(2)
    probes[0][1](True)
    probes[0][1](False)
    assert verdicts == ['blank']


def test_blank_check_cancel_before_settle(check):
    clock, probes, verdicts, bc = check
    bc.loaded()
    clock.advance(1)
    bc.cancel()
    clock.advance(5)
    assert probes == [] and verdicts == []


def test_blank_check_late_answer_after_cancel_ignored(check):
    clock, probes, verdicts, bc = check
    bc.loaded()
    clock.advance(2)
    bc.cancel()
    probes[0][1](True)
    assert verdicts == []


def test_blank_check_second_load_restarts_settle(check):
    clock, probes, verdicts, bc = check
    bc.loaded()                         # t=0, would ask at 2.0
    clock.advance(1.5)
    bc.loaded()                         # restarts: asks at 3.5
    clock.advance(1.5)
    assert probes == []
    clock.advance(0.5)
    assert [t for t, _ in probes] == [3.5]


class FakeNet(retry.NetworkSource):
    def __init__(self):
        self.cbs = []

    def subscribe(self, cb):
        self.cbs.append(cb)

    def unsubscribe(self, cb):
        self.cbs.remove(cb)

    def up(self):
        for cb in list(self.cbs):
            cb()


def _app():
    from PySide6.QtCore import QCoreApplication
    return QCoreApplication.instance() or QCoreApplication([])


def _run(ms):
    from PySide6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def test_qml_object_with_fake_network(qtbot=None):
    from PySide6.QtCore import QTimer, QEventLoop
    _app()
    net = FakeNet()
    retry.set_network_source(net)
    try:
        obj = retry.LoadRetry()
        obj.firstDelayMs = 5000
        fired = []
        obj.retry.connect(lambda: fired.append(1))
        assert obj.failed('http://192.0.2.1/', retry.INTERNAL, retry.ERR_ABORTED) is False
        assert obj.failed('http://192.0.2.1/', retry.CONNECTION, -102) is True
        assert obj.pending and obj.attempts == 1
        net.up()
        assert fired == [1] and not obj.pending
        obj.failed('http://192.0.2.1/', retry.CONNECTION, -102)
        obj.reset()
        loop = QEventLoop()
        QTimer.singleShot(300, loop.quit)
        loop.exec()
        assert fired == [1]
        obj.firstDelayMs = 50
        obj.failed('http://192.0.2.1/', retry.DNS, -105)
        QTimer.singleShot(400, loop.quit)
        loop.exec()
        assert fired == [1, 1]
    finally:
        retry.set_network_source(None)


def test_is_slow():
    for c in SLOW_STATUS:
        assert retry.is_slow(retry.HTTP_STATUS, c)
    for c in RETRYABLE_STATUS + NOT_RETRYABLE_STATUS:
        assert not retry.is_slow(retry.HTTP_STATUS, c)
    assert not retry.is_slow(retry.CONNECTION, 404)          # connection errors keep the fast backoff


def test_slow_schedule_60_120_300(env):
    clock, calls, logic = env
    delays = []
    for _ in range(5):
        delays.append(logic.failed(slow=True))
        clock.advance(delays[-1])
    assert delays == [60, 120, 300, 300, 300]
    assert logic.failed() == 1                      # the fast backoff is independent of the slow one
    logic.reset()
    assert logic.failed(slow=True) == 60
    assert logic.network_up() is True
    assert logic.failed(slow=True) == 60            # network return restarts the slow schedule too


def test_slow_ignores_retry_after(env):
    assert env[2].failed(after=500, slow=True) == 60


def test_jitter_is_plus_minus_15_percent():
    clock, calls = Clock(), []
    for r, factor in ((0.0, 0.85), (0.5, 1.0), (0.999999, 1.15)):
        logic = retry.RetryLogic(lambda: calls.append(1), clock.schedule, clock.cancel, rand=lambda r=r: r)
        assert logic.failed() == pytest.approx(1 * factor, abs=1e-5)
        assert logic.failed(slow=True) == pytest.approx(60 * factor, abs=1e-3)
        logic.reset()
    values = iter([0.0, 1.0 - 1e-9, 0.25])
    logic = retry.RetryLogic(lambda: None, clock.schedule, clock.cancel, rand=lambda: next(values))
    assert [round(logic.failed(), 3) for _ in range(3)] == [0.85, 2.3, 3.7]      # 1 s, 2 s, 4 s with their own factors


def test_load_retry_status_classification():
    _app()
    retry.set_network_source(FakeNet())
    try:
        obj = retry.LoadRetry()
        scheduled = []
        obj.retryScheduled.connect(lambda a, d: scheduled.append((a, d)))
        obj.jitter = False
        assert obj.failed('http://192.0.2.1/', retry.HTTP_STATUS, 200) is False
        assert scheduled == [] and not obj.pending
        assert obj.failed('http://192.0.2.1/', retry.HTTP_STATUS, 404) is True      # slow schedule
        assert scheduled == [(1, 60000)]
        obj.reset()
        assert obj.failed('http://192.0.2.1/', retry.HTTP_STATUS, 503) is True
        assert obj.pending
        obj.reset()
    finally:
        retry.set_network_source(None)


def test_load_retry_honours_retry_after():
    _app()
    retry.set_network_source(FakeNet())
    try:
        obj = retry.LoadRetry()
        obj.firstDelayMs = 1000
        obj.jitter = False
        scheduled = []
        obj.retryScheduled.connect(lambda a, d: scheduled.append((a, d)))
        assert obj.failed('http://192.0.2.1/', retry.HTTP_STATUS, 503, {b'Retry-After': [b'7']}) is True
        assert scheduled == [(1, 7000)]
        obj.reset()
    finally:
        retry.set_network_source(None)


def test_load_retry_blank_schedules_retry():
    _app()
    retry.set_network_source(FakeNet())
    try:
        obj = retry.LoadRetry()
        obj.jitter = False
        scheduled = []
        obj.retryScheduled.connect(lambda a, d: scheduled.append((a, d)))
        assert obj.blank('http://192.0.2.1/') is True
        assert scheduled == [(1, 1000)]
        obj.reset()
    finally:
        retry.set_network_source(None)


def test_load_retry_reason_slot():
    _app()
    assert retry.LoadRetry().reason(7, 503, 'x') == 'http 503'


def test_blank_watch_probe_and_verdict():
    _app()
    watch = retry.BlankWatch()
    watch.settleMs = 50
    probes, blanks, filled = [], [], []
    watch.probe.connect(lambda ident: probes.append(ident))
    watch.blank.connect(lambda: blanks.append(1))
    watch.filled.connect(lambda: filled.append(1))
    watch.loaded()
    _run(400)
    assert len(probes) == 1 and isinstance(probes[0], int)
    watch.answer(probes[0], True)
    assert blanks == [1] and filled == []
    watch.answer(probes[0], False)      # same id again: ignored
    assert blanks == [1] and filled == []


def test_blank_watch_filled_verdict():
    _app()
    watch = retry.BlankWatch()
    watch.settleMs = 50
    probes, blanks, filled = [], [], []
    watch.probe.connect(lambda ident: probes.append(ident))
    watch.blank.connect(lambda: blanks.append(1))
    watch.filled.connect(lambda: filled.append(1))
    watch.loaded()
    _run(400)
    watch.answer(probes[0], False)
    assert filled == [1] and blanks == []


def test_blank_watch_cancel_stops_probe():
    _app()
    watch = retry.BlankWatch()
    watch.settleMs = 50
    probes = []
    watch.probe.connect(lambda ident: probes.append(ident))
    watch.loaded()
    watch.cancel()
    _run(300)
    assert probes == []


def test_blank_watch_unknown_id_does_nothing():
    _app()
    watch = retry.BlankWatch()
    watch.settleMs = 50
    blanks, filled = [], []
    watch.blank.connect(lambda: blanks.append(1))
    watch.filled.connect(lambda: filled.append(1))
    watch.answer(999, True)
    watch.answer(999, False)
    assert blanks == [] and filled == []


def test_load_retry_jitter_default_on():
    _app()
    retry.set_network_source(FakeNet())
    try:
        obj = retry.LoadRetry()
        assert obj.jitter is True
        got = []
        obj.retryScheduled.connect(lambda a, d: got.append(d))
        for _ in range(20):
            obj.reset()
            obj.failed('http://192.0.2.1/', retry.CONNECTION, -102)
        assert all(850 <= d <= 1150 for d in got) and len(set(got)) > 1
        obj.reset()
    finally:
        retry.set_network_source(None)
