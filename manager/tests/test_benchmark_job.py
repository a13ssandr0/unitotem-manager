"""The benchmark job (unitotem_node/system/benchmark.py) against a fake viewer hook, a temporary store and recovery file."""
import asyncio
import json
import threading

import pytest

from unitotem_node.system import benchmark as bm
from utils.bench.recovery import RecoveryFile
from utils.bench.store import ReportStore
from utils.notifications import NotificationCenter

OUTPUT = {'name': 'HDMI-A-1', 'width': 1920, 'height': 1080, 'refresh_hz': 60.0, 'transform': 0}
HARDWARE = {'board': 'pc', 'arch': 'amd64', 'cpu_cores': 4, 'cpu_name': 'Test CPU', 'ram_mb': 8000, 'gpu_driver': None, 'machine': None}


class FakeHook:
    def __init__(self, output=OUTPUT, viewer=True, accept=True):
        self.output, self.viewer, self.accept = output, viewer, accept
        self.running = False
        self.plan = None
        self.emit = None
        self.aborted = 0

    def available(self):
        return {'viewer': self.viewer, 'output': self.output, 'running': self.running}

    def start(self, plan, on_event):
        if not self.accept:
            return False
        self.plan, self.emit, self.running = plan, on_event, True
        return True

    def abort(self):
        self.aborted += 1


def ok_test(test_id, **metrics):
    group = test_id.split('.')[0]
    base = {'cpu_cores': 0.3, 'temp_max_c': 50.0}
    if group == 'video':
        base.update(fps=30.0, expected_fps=30, frames=240, dropped=0, drop_pct=0.0, first_frame_ms=200)
    else:
        base.update(present_fps=60.0, jank_p95_ms=17.0, load_ms=300)
    base.update(metrics)
    return {'id': test_id, 'group': group, 'status': 'ok', 'reason': None, 'seconds': 8.0, 'metrics': base,
            'path': 'software' if group == 'video' else None}


@pytest.fixture
def job(tmp_path):
    j = bm.Benchmark()
    j.store = ReportStore(tmp_path / 'reports')
    j.recovery = RecoveryFile(tmp_path / 'state.json')
    j.notes = NotificationCenter(path=tmp_path / 'n.json')
    j.hook = FakeHook()
    j.hook_getter = lambda: j.hook
    j.hardware_getter = lambda: dict(HARDWARE)
    j.version_getter = lambda: '2026.12~test'
    j.clips = {'h264_1080p30': '/x/a.mp4', 'h264_720p30': '/x/b.mp4'}
    j.clips_getter = lambda: j.clips

    async def modes(name):
        return [{'width': 1920, 'height': 1080, 'refresh_hz': 60.0, 'current': True}] * 70

    j.modes_getter = modes
    j.pushed = []

    async def push(status):
        j.pushed.append(status)

    j.on_status = push
    j.shared = []
    j.share = lambda fields: j.shared.append(fields) or True
    return j


async def finish(job, tests, state='complete', reason=None, idle=None, thermal=None):
    """Send the events a viewer would, from another thread, then let the loop deliver them."""
    hook = job.hook

    def viewer():
        hook.emit({'event': 'progress', 'index': 1, 'count': 4, 'id': 'video.h264_1080p30', 'phase': 'measure', 'percent': 50.0})
        for test in tests:
            hook.emit({'event': 'result', 'test': test})
        hook.emit({'event': 'done', 'state': state, 'reason': reason, 'idle': idle or {'cpu_cores': 0.05, 'temp_c': 40.0},
                   'thermal': thermal or {'start_c': 40.0, 'max_c': 55.0, 'throttled': False, 'undervoltage': False}})

    thread = threading.Thread(target=viewer)
    thread.start()
    thread.join()
    for _ in range(50):
        await asyncio.sleep(0.02)
        if job._run is None:
            break


def test_refused_without_viewer_output_or_when_running(job):
    async def scenario():
        job.hook = None
        assert (await job.start())['error_code'] == 'viewer_unavailable'
        assert job.status()['supported'] is False
        job.hook = FakeHook(output=None)
        assert (await job.start())['error_code'] == 'no_output'
        assert job.status()['reason_unavailable'] == 'no_output'
        job.hook = FakeHook()
        assert (await job.start())['started'] is True
        assert (await job.start())['error_code'] == 'running'
        assert job.status()['running'] and job.status()['reason_unavailable'] == 'running'
        assert job._recovery().pending() is not None
        job.abort()
        job._run['abort_timer'].cancel()
        job._run['watchdog'].cancel()

    asyncio.run(scenario())


def test_a_viewer_that_refuses_ends_the_run_and_clears_the_recovery_file(job):
    async def scenario():
        job.hook = FakeHook(accept=False)
        assert (await job.start())['error_code'] == 'viewer_unavailable'
        assert job.status()['running'] is False
        assert job._recovery().pending() is None
        assert job.reports()[0]['state'] == 'failed'

    asyncio.run(scenario())


def test_missing_clips_are_a_note_not_a_block(job):
    async def scenario():
        job.clips = {}
        assert job.status()['reason_unavailable'] == 'no_clips'
        assert (await job.start())['started'] is True
        reasons = {s['id']: s['reason'] for s in job.hook.plan['skipped']}
        assert reasons['video.h264_1080p30'] == 'no_clip'
        await finish(job, [])
        assert job.reports()[0]['state'] == 'complete'

    asyncio.run(scenario())


def test_a_complete_run_makes_a_valid_stored_report(job):
    async def scenario():
        assert (await job.start(100))['budget_s'] == 100
        assert len(job.hook.plan['steps']) >= 3
        assert job._recovery().pending() is not None
        steps = [s['id'] for s in job.hook.plan['steps'] if s['id'] != 'baseline.idle']
        await finish(job, [ok_test(i) for i in steps])
        assert job._run is None and job._recovery().pending() is None
        report = job.report()
        assert report['state'] == 'complete' and report['hardware']['board'] == 'pc'
        assert len(report['output']['modes']) == bm.MAX_MODES
        by_id = {t['id']: t for t in report['tests']}
        assert by_id['baseline.idle']['metrics']['cpu_cores'] == 0.05
        assert by_id['video.h264_1080p30']['verdict'] == 'smooth'
        assert by_id['video.h264_1080p60']['status'] == 'skipped' and by_id['video.h264_1080p60']['reason'] in ('no_clip', 'time_budget')
        assert report['summary']['smooth'] >= 1
        assert job.last_summary()['id'] == report['id']
        assert job.report('') == report and job.report(report['id']) == report
        titles = [n['title'] for n in job.notes.snapshot(['admin'])]
        assert titles == ['Benchmark done']          # the bar is gone, the end is told once
        assert job.pushed[-1]['running'] is False and job.pushed[-1]['last']['id'] == report['id']
        subset = job.telemetry()
        assert subset['board'] == 'pc' and 'cpu_name' not in json.dumps(subset)
        assert len(job.shared) == 1
        fields = job.shared[0]
        assert fields['decode_h264_fps'] == 30.0 and fields['render_fps'] == 60.0
        assert fields['decode_score'] == 100.0 and fields['render_score'] == 100.0
        assert set(fields) <= {'decode_h264_fps', 'decode_hevc_fps', 'decode_vp9_fps', 'decode_av1_fps',
                               'render_fps', 'decode_score', 'render_score'}

    asyncio.run(scenario())


def test_a_refusing_or_failing_share_never_fails_the_benchmark(job):
    async def scenario():
        for hook in (lambda fields: False, lambda fields: 1 / 0):
            job.share = hook
            await job.start(100)
            steps = [s['id'] for s in job.hook.plan['steps'] if s['id'] != 'baseline.idle']
            await finish(job, [ok_test(i) for i in steps])
            assert job.report()['state'] == 'complete'

    asyncio.run(scenario())


def test_an_aborted_run_shares_nothing(job):
    async def scenario():
        await job.start(100)
        await finish(job, [], state='aborted', reason='user')
        assert job.shared == []

    asyncio.run(scenario())


def test_progress_raises_one_bar_and_pushes_are_throttled(job):
    async def scenario():
        await job.start(100)
        pushes = len(job.pushed)
        for percent in range(0, 100, 10):
            job.hook.emit({'event': 'progress', 'index': 1, 'count': 4, 'id': 'video.h264_1080p30', 'phase': 'measure',
                           'percent': float(percent)})
        await asyncio.sleep(0.05)
        bars = [n for n in job.notes.snapshot(['admin']) if n['persistent']]
        assert len(bars) == 1 and bars[0]['link'] == '/settings/benchmark' and bars[0]['progress'] is not None
        status = job.status()
        assert status['progress']['index'] == 1 and status['progress']['count'] == 4
        assert status['progress']['text'].startswith('H.264 1080p30')
        await asyncio.sleep(0.6)
        assert len(job.pushed) - pushes <= 3          # 10 events in half a second become one or two pushes
        job.abort()
        job._run['abort_timer'].cancel()
        job._run['watchdog'].cancel()

    asyncio.run(scenario())


def test_abort_calls_the_hook_and_records_an_aborted_report(job):
    async def scenario():
        await job.start()
        assert job.abort() == {'aborting': True}
        assert job.hook.aborted == 1
        await finish(job, [ok_test('video.h264_1080p30')], state='aborted', reason='user')
        report = job.report()
        assert report['state'] == 'aborted' and report['reason'] == 'user'
        statuses = {t['id']: t['status'] for t in report['tests']}
        assert statuses['video.h264_1080p30'] == 'ok'
        assert job.abort()['error_code'] == 'not-running'

    asyncio.run(scenario())


def test_a_viewer_that_never_answers_an_abort_is_cut_off(job, monkeypatch):
    monkeypatch.setattr(bm, 'ABORT_GRACE_S', 0.05)

    async def scenario():
        await job.start()
        job.abort()
        await asyncio.sleep(0.2)
        assert job._run is None
        report = job.report()
        assert report['state'] == 'aborted' and report['reason'] == 'user'

    asyncio.run(scenario())


def test_the_watchdog_ends_a_run_the_viewer_never_finishes(job, monkeypatch):
    monkeypatch.setattr(bm, 'WATCHDOG_MARGIN_S', -600 + 0.05)

    async def scenario():
        await job.start()
        await asyncio.sleep(0.3)
        assert job._run is None and job.hook.aborted == 1
        report = job.report()
        assert report['state'] == 'aborted' and report['reason'] == 'time_limit'
        assert job.status()['running'] is False

    asyncio.run(scenario())


def test_a_report_that_does_not_validate_is_stored_as_failed(job, monkeypatch):
    real = bm.Benchmark._assemble

    def broken(self, *args):
        report = real(self, *args)
        report['tests'][0]['status'] = 'bogus'
        return report

    monkeypatch.setattr(bm.Benchmark, '_assemble', broken)

    async def scenario():
        await job.start()
        await finish(job, [])
        assert job._run is None
        report = job.report()
        assert report['state'] == 'failed' and report['reason'] == 'error' and report['tests'] == []
        assert [n['title'] for n in job.notes.snapshot(['admin'])] == ['Benchmark failed']

    asyncio.run(scenario())


def test_an_unknown_done_state_is_an_error(job):
    async def scenario():
        await job.start()
        await finish(job, [], state='weird')
        assert job.report()['state'] == 'failed' and job.report()['reason'] == 'error'

    asyncio.run(scenario())


def test_recovery_records_an_interrupted_run_once(job):
    job.recovery.begin({'budget_s': 120})
    assert job.recover() is True
    report = job.report()
    assert report['state'] == 'failed' and report['reason'] == 'interrupted' and report['budget_s'] == 120
    assert job.recovery.pending() is None and not job.recovery.path.exists()
    assert job.recover() is False
    assert len(job.reports()) == 1


def test_reports_can_be_listed_loaded_and_deleted(job):
    job.recovery.begin({'budget_s': 60})
    job.recover()
    report_id = job.reports()[0]['id']
    assert job.report('nonsense') is None and job.report('20000101T000000Z') is None
    assert job.delete('nonsense') is False and job.delete('20000101T000000Z') is False
    assert job.delete(report_id) is True
    assert job.reports() == [] and job.last_summary() is None and job.telemetry() is None


def test_clips_are_read_from_the_manifest_with_their_sizes(tmp_path):
    (tmp_path / 'a.mp4').write_bytes(b'x' * 10)
    (tmp_path / 'b.mp4').write_bytes(b'x' * 5)
    manifest = {'clips': [{'name': 'ok', 'file': 'a.mp4', 'bytes': 10}, {'name': 'short', 'file': 'b.mp4', 'bytes': 6},
                          {'name': 'gone', 'file': 'c.mp4', 'bytes': 1}, {'name': 'esc', 'file': '../a.mp4', 'bytes': 10},
                          {'name': 3, 'file': 'a.mp4'}, 'junk']}
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest))
    assert bm.read_clips(tmp_path) == {'ok': str(tmp_path / 'a.mp4')}
    assert bm.read_clips(tmp_path / 'none') == {}
    (tmp_path / 'manifest.json').write_text('not json')
    assert bm.read_clips(tmp_path) == {}


def test_the_clips_folder_can_be_set_by_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv(bm.CLIPS_ENV, str(tmp_path))
    assert bm.clips_dir() == tmp_path
