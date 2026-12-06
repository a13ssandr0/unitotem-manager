"""Keyboard panel auto-hide: IdleTimeout (fake clock and scheduler) and its QObject wrapper KeyboardIdle."""
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')

from unitotem_viewer.native import keyboard as kb  # noqa: E402


class Fake:
    """A clock and a scheduler driven by hand: advance(s) runs the calls that fall due, in order."""

    def __init__(self):
        self.now = 1000.0
        self.calls = []

    def clock(self):
        return self.now

    def schedule(self, delay, fn):
        entry = [self.now + delay, fn, False]
        self.calls.append(entry)

        class Handle:
            def cancel(_):
                entry[2] = True
        return Handle()

    def advance(self, seconds):
        end = self.now + seconds
        while True:
            due = sorted((c for c in self.calls if not c[2] and c[0] <= end), key=lambda c: c[0])
            if not due:
                break
            entry = due[0]
            entry[2] = True
            self.now = max(self.now, entry[0])
            entry[1]()
        self.now = end

    def pending(self):
        return [c for c in self.calls if not c[2]]


def make(timeout=60.0):
    fake, fired = Fake(), []
    idle = kb.IdleTimeout(timeout, lambda: fired.append(fake.now), clock=fake.clock, schedule=fake.schedule)
    return idle, fake, fired


def test_idle_default_is_sixty_seconds():
    assert kb.IDLE_MS == 60000


def test_expires_exactly_at_the_timeout():
    idle, fake, fired = make()
    idle.start()
    fake.advance(59.999)
    assert not fired and not idle.expired() and idle.running
    fake.advance(0.001)
    assert fired == [1060.0] and not idle.running


def test_expires_once():
    idle, fake, fired = make()
    idle.start()
    fake.advance(300)
    assert len(fired) == 1 and not fake.pending()


def test_activity_resets_the_deadline():
    idle, fake, fired = make()
    idle.start()
    fake.advance(30)
    idle.touch()
    fake.advance(59.9)
    assert not fired
    fake.advance(0.1)
    assert fired == [1090.0]


def test_activity_just_before_the_deadline_moves_it():
    idle, fake, fired = make()
    idle.start()
    fake.advance(59.9)
    idle.touch()
    fake.advance(59.9)
    assert not fired
    fake.advance(0.1)
    assert fired == [1119.9]


def test_one_scheduled_call_for_many_touches():
    idle, fake, _ = make()
    idle.start()
    for _ in range(500):
        fake.advance(0.05)
        idle.touch()
    assert len(fake.pending()) == 1


def test_no_expiry_while_stopped():
    idle, fake, fired = make()
    idle.start()
    fake.advance(10)
    idle.stop()
    fake.advance(600)
    assert not fired and not idle.running and not idle.expired() and not fake.pending()


def test_touch_while_stopped_does_not_start_it():
    idle, fake, fired = make()
    idle.touch()
    fake.advance(600)
    assert not fired and not idle.running


def test_restart_after_stop_counts_from_the_restart():
    idle, fake, fired = make()
    idle.start()
    fake.advance(50)
    idle.stop()
    fake.advance(100)
    idle.start()
    fake.advance(59.9)
    assert not fired
    fake.advance(0.1)
    assert len(fired) == 1


def test_start_again_while_running_restarts_the_count():
    idle, fake, fired = make()
    idle.start()
    fake.advance(40)
    idle.start()
    fake.advance(59.9)
    assert not fired
    fake.advance(0.1)
    assert len(fired) == 1


def test_restart_after_expiry():
    idle, fake, fired = make()
    idle.start()
    fake.advance(61)
    idle.start()
    fake.advance(60)
    assert len(fired) == 2


# ── the QObject ──

@pytest.fixture
def qapp():
    from PySide6.QtCore import QCoreApplication
    return QCoreApplication.instance() or QCoreApplication([])


def spin(ms):
    from PySide6.QtTest import QTest
    QTest.qWait(ms)


def test_qobject_defaults_and_clamps(qapp):
    obj = kb.KeyboardIdle()
    assert obj.timeoutMs == kb.IDLE_MS and not obj.running
    obj.timeoutMs = 1
    assert obj.timeoutMs == 50
    obj.timeoutMs = 10 ** 12
    assert obj.timeoutMs == 24 * 3600 * 1000


def test_qobject_expires_and_activity_postpones(qapp):
    obj = kb.KeyboardIdle()
    obj.timeoutMs = 300
    hits = []
    obj.expired.connect(lambda: hits.append(1))
    obj.start()
    assert obj.running
    spin(200)
    obj.activity()
    spin(200)
    assert not hits and obj.running                  # 400 ms since start, 200 since the activity
    spin(250)
    assert hits == [1] and not obj.running
    spin(400)
    assert hits == [1]


def test_qobject_stop_cancels(qapp):
    obj = kb.KeyboardIdle()
    obj.timeoutMs = 100
    hits = []
    obj.expired.connect(lambda: hits.append(1))
    obj.start()
    obj.stop()
    spin(300)
    assert not hits and not obj.running
    obj.start()
    spin(250)
    assert hits == [1]


def test_qobject_shorter_timeout_while_running_applies_at_once(qapp):
    obj = kb.KeyboardIdle()
    hits = []
    obj.expired.connect(lambda: hits.append(1))
    obj.start()
    obj.timeoutMs = 100
    spin(250)
    assert hits == [1]
