"""Native viewer page-load retry: backoff sequence, reset, network-up retry, no retry after reset, error classification."""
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


@pytest.mark.parametrize('domain,code,expected', [
    (retry.CONNECTION, -102, True), (retry.DNS, -105, True), (retry.CERTIFICATE, -200, True), (retry.INTERNAL, -2, True),
    (retry.INTERNAL, retry.ERR_ABORTED, False), (retry.NO_ERROR, 0, False), (retry.HTTP, 500, False),
    (retry.FTP, 0, False), (retry.HTTP_STATUS, 503, False)])
def test_classify(domain, code, expected):
    assert retry.classify(domain, code) is expected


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


def test_qml_object_with_fake_network(qtbot=None):
    from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
    app = QCoreApplication.instance() or QCoreApplication([])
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
