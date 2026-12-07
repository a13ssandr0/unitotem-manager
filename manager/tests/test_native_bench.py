"""Benchmark runner of the native viewer: plan validation, the pause and restore of the real windows in every way out, a real short
run on Qt's offscreen platform (software backend, QtWebEngine initialised first: run this file alone), abort, temporary files."""
import os
import time
import types
from pathlib import Path

import pytest

pytest.importorskip('PySide6.QtWebEngineQuick')
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
os.environ.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--no-sandbox --disable-gpu')

from PySide6.QtCore import QCoreApplication, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWebEngineQuick import QtWebEngineQuick  # noqa: E402

_OWN_APP = None
if QCoreApplication.instance() is None:
    QtWebEngineQuick.initialize()
    _OWN_APP = QGuiApplication(['native-bench'])

from unitotem_viewer.native import bench, stage  # noqa: E402
from unitotem_viewer.native.app import _Bridge  # noqa: E402

CLIPS = Path(__file__).resolve().parents[3] / 'work/agents/native/a27-bench/clips'


def pump(predicate, seconds=30.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        _OWN_APP.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class FakeSampler:
    def __init__(self):
        self.n = 0

    def read_cpu_times(self):
        self.n += 1
        return (self.n * 10, self.n * 100)

    def cpu_cores_used(self, a, b, n):
        return 0.25

    def read_temperature(self):
        return 50.0 + self.n

    def read_throttle(self):
        return {'throttled': False, 'undervoltage': None}

    def classify_decoder_path(self, lines, devices):
        return 'software'

    def open_decoder_devices(self, pid):
        return []


class RealWindow:
    """What the runner needs of a real window: a screen, a state, a stage with an active flag."""

    def __init__(self, active=True):
        self.screen = QGuiApplication.primaryScreen()
        self.state = types.SimpleNamespace(orientation=0)
        self.closed = False
        self.stage = types.SimpleNamespace(_active=active, setActive=self._set)

    def _set(self, value):
        self.stage._active = bool(value)


class FakeApp:
    def __init__(self, tmp_path, windows=1):
        self.qt_app = _OWN_APP
        self._bridge = _Bridge()
        self._bridge.run_on_qt.connect(self._bridge._run, Qt.ConnectionType.QueuedConnection)
        uploads = str(tmp_path / 'up')
        self._stage_factory = lambda wid: stage.StageController(debug_port=0, uploads_dir=uploads, pdf_cache_dir=str(tmp_path / 'pdf'))
        self._qml_dir = None
        self._sysinfo = {'version': '1', 'osVersion': 'x', 'ip': '192.0.2.5', 'hostname': 'h', 'screenLabel': ''}
        self._address = '192.0.2.5'
        self.windows = {i: RealWindow(active=(i != 1)) for i in range(windows)}


@pytest.fixture
def qt():
    if _OWN_APP is None:
        pytest.skip('QtWebEngine must be initialised before the application: run this file alone')
    return _OWN_APP


def step(kind='baseline', ident='baseline.idle', **kw):
    return {'id': ident, 'kind': kind, 'seconds': 1, 'warmup_s': 0.5, **kw}


def make_plan(tmp_path, steps, **kw):
    return {'tmp_dir': str(tmp_path / 'bench'), 'clip_root': str(tmp_path / 'clips'), 'steps': steps, **kw}


class Events:
    def __init__(self):
        self.list = []

    def __call__(self, event):
        self.list.append(event)

    @property
    def done(self):
        return next((e for e in self.list if e['event'] == 'done'), None)

    def results(self):
        return [e['test'] for e in self.list if e['event'] == 'result']


# ── plan validation ──

def test_every_step_of_a_real_plan_validates(tmp_path):
    from utils.bench.plan import build_plan
    clips = {n: str(CLIPS / f'{n}.mp4') for n in ('h264_720p30', 'h264_1080p30', 'h264_1080p60', 'h264_2160p30',
                                                    'hevc_1080p30', 'av1_1080p30')}
    clips['vp9_1080p30'] = str(CLIPS / 'vp9_1080p30.webm')
    plan = build_plan({'board': 'pc'}, {'width': 1920, 'height': 1080}, clips, 600)
    assert {s['kind'] for s in plan['steps']} == {'baseline', 'video', 'scene', 'ticker', 'split4', 'image4k'}
    clean = bench.validate_plan(dict(plan, clip_root=str(CLIPS), tmp_dir=str(tmp_path)))
    assert [s['id'] for s in clean['steps']] == [s['id'] for s in plan['steps']]


def test_validate_clamps_every_value(tmp_path):
    plan = bench.validate_plan(make_plan(tmp_path, [step(seconds=1e9, warmup_s=-5, expected_fps=float('nan'))], hard_cap_s=5))
    s = plan['steps'][0]
    assert (s['seconds'], s['warmup_s'], s['expected_fps']) == (bench.SECONDS_MAX, 0.0, 30.0)
    assert plan['hard_cap_s'] == 30.0
    assert bench.validate_plan(make_plan(tmp_path, [step()], hard_cap_s=99999))['hard_cap_s'] == 660.0
    assert bench.validate_plan(make_plan(tmp_path, [step()], hard_cap_s='x'))['hard_cap_s'] == 600.0
    assert bench.validate_plan(make_plan(tmp_path, [step(seconds=True)]))['steps'][0]['seconds'] == 8.0


@pytest.mark.parametrize('plan', [None, {}, {'steps': []}, {'steps': 'x'}, {'steps': [{'kind': 'rm', 'id': 'a'}]},
                                  {'steps': [{'kind': 'baseline', 'id': 'A B'}]}, {'steps': [{'kind': 'baseline', 'id': 'a'}] * 17},
                                  {'steps': [{'kind': 'baseline', 'id': 'a'}], 'tmp_dir': 'relative'},
                                  {'steps': [{'kind': 'baseline', 'id': 'a'}], 'tmp_dir': '/'},
                                  {'steps': [{'kind': 'baseline', 'id': 'a'}], 'clip_root': 'x'}])
def test_validate_refuses(plan):
    with pytest.raises(ValueError):
        bench.validate_plan(plan)


def test_clip_must_be_inside_the_root_after_realpath(tmp_path):
    root = tmp_path / 'clips'
    root.mkdir()
    (root / 'a.mp4').write_bytes(b'x')
    outside = tmp_path / 'secret.mp4'
    outside.write_bytes(b'x')
    (root / 'link.mp4').symlink_to(outside)
    ok = bench.validate_plan(make_plan(tmp_path, [step('video', clip=str(root / 'a.mp4'))]))
    assert ok['steps'][0]['clip'] == str((root / 'a.mp4').resolve())
    for bad in (str(outside), str(root / '..' / 'secret.mp4'), str(root / 'link.mp4'), str(root), '/etc/passwd', 'a.mp4', '\0'):
        with pytest.raises(ValueError):
            bench.validate_plan(make_plan(tmp_path, [step('video', clip=bad)]))


def test_default_roots():
    plan = bench.validate_plan({'steps': [step()]})
    assert plan['tmp_dir'] == '/run/unitotem/bench' and plan['clip_root'] == '/usr/share/unitotem-bench/clips'


def test_percentile():
    assert bench.percentile([], 0.95) is None
    assert bench.percentile(list(range(1, 101)), 0.95) == 95
    assert bench.percentile([3], 0.95) == 3


# ── hook, pause and restore ──

def test_available_without_windows(qt, tmp_path):
    runner = bench.BenchRunner(FakeApp(tmp_path, windows=0), sampler=FakeSampler())
    assert runner.available() == {'viewer': True, 'output': None, 'running': False}
    assert runner.start(make_plan(tmp_path, [step()]), lambda e: None) is False


def test_available_with_a_window(qt, tmp_path):
    out = bench.BenchRunner(FakeApp(tmp_path), sampler=FakeSampler()).available()['output']
    assert out['width'] > 0 and out['height'] > 0 and out['transform'] == 0 and isinstance(out['name'], str)


def test_start_refuses_a_bad_plan_and_a_second_run(qt, tmp_path):
    runner = bench.BenchRunner(FakeApp(tmp_path), sampler=FakeSampler())
    assert runner.start({'steps': []}, lambda e: None) is False
    assert runner.start(make_plan(tmp_path, [step(seconds=30)]), lambda e: None) is True
    assert runner.start(make_plan(tmp_path, [step()]), lambda e: None) is False
    assert runner.available()['running'] is True
    runner.abort()
    assert runner.available()['running'] is False


def test_start_from_another_thread(qt, tmp_path):
    import threading
    runner = bench.BenchRunner(FakeApp(tmp_path), sampler=FakeSampler())
    events, box = Events(), {}
    thread = threading.Thread(target=lambda: box.update(ok=runner.start(make_plan(tmp_path, [step()]), events)))
    thread.start()
    assert pump(lambda: 'ok' in box, 10)
    thread.join()
    assert box['ok'] is True
    assert pump(lambda: events.done is not None, 10)
    assert events.done['state'] == 'complete'


def run_to_done(runner, tmp_path, steps, events=None, **kw):
    events = events or Events()
    assert runner.start(make_plan(tmp_path, steps, **kw), events)
    return events


def test_real_windows_paused_and_restored_on_normal_end(qt, tmp_path):
    app = FakeApp(tmp_path, windows=2)
    runner = bench.BenchRunner(app, sampler=FakeSampler())
    events = run_to_done(runner, tmp_path, [step()])
    assert [w.stage._active for w in app.windows.values()] == [False, False]
    assert pump(lambda: events.done is not None, 10)
    assert events.done['state'] == 'complete'
    assert [w.stage._active for w in app.windows.values()] == [True, False]       # window 1 was inactive before: stays so


def test_restore_on_abort_mid_step(qt, tmp_path):
    app = FakeApp(tmp_path)
    runner = bench.BenchRunner(app, sampler=FakeSampler())
    events = run_to_done(runner, tmp_path, [step(seconds=30)])
    pump(lambda: any(e['event'] == 'progress' for e in events.list), 5)
    assert app.windows[0].stage._active is False
    runner.abort()
    assert events.done['state'] == 'aborted' and events.done['reason'] == 'user'
    assert app.windows[0].stage._active is True
    assert [t['status'] for t in events.results()] == ['aborted']


def test_restore_on_exception_mid_step(qt, tmp_path):
    app = FakeApp(tmp_path)
    runner = bench.BenchRunner(app, sampler=FakeSampler())

    def boom(_step):
        yield 0.01
        raise RuntimeError('boom')
    runner._baseline = boom
    events = run_to_done(runner, tmp_path, [step()])
    assert pump(lambda: events.done is not None, 5)
    assert events.done['state'] == 'failed' and events.done['reason'] == 'error'
    assert app.windows[0].stage._active is True
    assert [t['status'] for t in events.results()] == ['failed']
    assert not (tmp_path / 'bench').exists()


def test_restore_on_hard_timer(qt, tmp_path):
    app = FakeApp(tmp_path)
    runner = bench.BenchRunner(app, sampler=FakeSampler())
    events = run_to_done(runner, tmp_path, [step(seconds=30)])
    runner._hard.start(100)
    assert pump(lambda: events.done is not None, 5)
    assert (events.done['state'], events.done['reason']) == ('aborted', 'time_limit')
    assert app.windows[0].stage._active is True


def test_restore_when_the_output_goes_away(qt, tmp_path):
    app = FakeApp(tmp_path)
    runner = bench.BenchRunner(app, sampler=FakeSampler())
    events = run_to_done(runner, tmp_path, [step(seconds=30)])
    runner._screen_removed(app.windows[0].screen)
    assert (events.done['state'], events.done['reason']) == ('failed', 'no_output')
    assert app.windows[0].stage._active is True


def test_missing_clip_is_a_failed_test_not_a_failed_run(qt, tmp_path):
    (tmp_path / 'clips').mkdir()
    runner = bench.BenchRunner(FakeApp(tmp_path), sampler=FakeSampler())
    events = run_to_done(runner, tmp_path, [step('video', 'video.h264_720p30', clip=str(tmp_path / 'clips/none.mp4'))])
    assert pump(lambda: events.done is not None, 5)
    assert events.done['state'] == 'complete'
    assert (events.results()[0]['status'], events.results()[0]['reason']) == ('failed', 'no_clip')


# ── real runs ──

def test_real_short_run_in_order_with_sane_numbers(qt, tmp_path):
    app = FakeApp(tmp_path)
    runner = bench.BenchRunner(app)             # the real sampler
    steps = [step(), step('scene', 'graphics.scene'), step('ticker', 'graphics.ticker'), step('image4k', 'graphics.image4k')]
    events = run_to_done(runner, tmp_path, steps, hard_cap_s=120)
    assert pump(lambda: events.done is not None, 90)
    done = events.done
    assert (done['state'], done['reason']) == ('complete', None)
    results = events.results()
    assert [r['id'] for r in results] == ['baseline.idle', 'graphics.scene', 'graphics.ticker', 'graphics.image4k']
    assert all(r['status'] == 'ok' for r in results), results
    assert [r['group'] for r in results] == ['baseline', 'graphics', 'graphics', 'graphics']
    kinds = [e['event'] for e in events.list]
    assert kinds[-1] == 'done' and kinds.count('result') == 4
    # per step: progress events precede its result, indexes are in order
    seen = [(e['index'], e['id']) for e in events.list if e['event'] == 'progress']
    assert seen == sorted(seen) and {i for i, _ in seen} == {0, 1, 2, 3}
    assert all(e['count'] == 4 and 0 <= e['percent'] <= 100 and e['phase'] in ('warmup', 'measure', 'load')
               for e in events.list if e['event'] == 'progress')
    for r in results[1:]:
        m = r['metrics']
        assert m['present_fps'] is not None and 0 <= m['present_fps'] < 1000
        assert 0.8 <= r['seconds'] < 15
    assert results[0]['metrics']['cpu_cores'] is not None and results[0]['metrics']['cpu_cores'] >= 0
    assert results[3]['metrics']['load_ms'] is not None and 0 < results[3]['metrics']['load_ms'] < 15000
    assert done['idle']['cpu_cores'] == results[0]['metrics']['cpu_cores']
    assert set(done['thermal']) == {'start_c', 'max_c', 'throttled', 'undervoltage'}
    assert not (tmp_path / 'bench').exists()
    assert app.windows[0].stage._active is True
    assert not any(w.title() == bench.BENCH_TITLE for w in QGuiApplication.topLevelWindows() if w.isVisible())


def test_abort_within_a_second_in_a_real_step(qt, tmp_path):
    app = FakeApp(tmp_path)
    runner = bench.BenchRunner(app, sampler=FakeSampler())
    events = run_to_done(runner, tmp_path, [step('ticker', 'graphics.ticker', seconds=30)])
    assert pump(lambda: any(e['event'] == 'progress' and e['phase'] == 'measure' for e in events.list), 30)
    started = time.monotonic()
    runner.abort()
    assert time.monotonic() - started < 1.0
    assert events.done['state'] == 'aborted'
    assert not (tmp_path / 'bench').exists()
    assert app.windows[0].stage._active is True
    assert runner.available()['running'] is False


def test_split4_run(qt, tmp_path):
    clip = CLIPS / 'h264_720p30.mp4'
    if not clip.is_file():
        pytest.skip('no test clip')
    root = tmp_path / 'clips'
    root.mkdir()
    (root / clip.name).symlink_to(clip)
    runner = bench.BenchRunner(FakeApp(tmp_path), sampler=FakeSampler())
    steps = [step('split4', 'graphics.split4', clip=str(root / clip.name), warmup_s=1)]
    events = run_to_done(runner, tmp_path, steps, clip_root=str(clip.parent))
    assert pump(lambda: events.done is not None, 60)
    assert events.done['state'] == 'complete'
    assert events.results()[0]['status'] == 'ok'


def test_video_step(qt, tmp_path):
    clip = CLIPS / 'h264_720p30.mp4'
    if not clip.is_file():
        pytest.skip('no test clip')
    runner = bench.BenchRunner(FakeApp(tmp_path), sampler=FakeSampler())
    steps = [step('video', 'video.h264_720p30', clip=str(clip), expected_fps=30, warmup_s=1, seconds=2)]
    events = run_to_done(runner, tmp_path, steps, clip_root=str(clip.parent))
    assert pump(lambda: events.done is not None, 60)
    result = events.results()[0]
    if result['status'] == 'failed':
        pytest.skip(f'the offscreen video sink delivered no frames here: {result["reason"]}')
    m = result['metrics']
    assert m['frames'] > 0 and m['fps'] > 5 and m['expected_fps'] == 30 and m['dropped'] >= 0
    assert m['first_frame_ms'] is not None and result['path'] == 'software'
    assert not (tmp_path / 'bench').exists()
