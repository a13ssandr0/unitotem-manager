"""Benchmark logic: schema, scoring, reference, plan, recovery file, report store and telemetry subset. Pure functions.

Every file lives under tmp_path; no test reads or writes a system path.
"""
import copy
import json
import math
from datetime import datetime, timezone

import pytest

from utils.bench import plan as plan_mod
from utils.bench import recovery as recovery_mod
from utils.bench import reference as reference_mod
from utils.bench import store as store_mod
from utils.bench.plan import Scheduler, build_plan, clamp_budget
from utils.bench.recovery import RecoveryFile
from utils.bench.reference import load_reference, reference_for, reference_test, validate_reference
from utils.bench.schema import TEST_IDS, new_report, validate_report
from utils.bench.scoring import compare, summarize, verdict_for
from utils.bench.store import MAX_REPORTS, ReportStore
from utils.bench.telemetry import last_telemetry_subset, ram_bucket, telemetry_fields, telemetry_subset

HW = {'board': 'pi4', 'arch': 'arm64', 'cpu_cores': 4, 'cpu_name': None, 'ram_mb': 7800,
      'gpu_driver': 'v3d', 'machine': None}
OUT = {'present': True, 'width': 1920, 'height': 1080, 'refresh_hz': 60.0, 'transform': 0,
       'modes': [{'width': 1920, 'height': 1080, 'refresh_hz': 60.0, 'current': True}]}
STARTED = datetime(2026, 12, 6, 21, 30, 0, tzinfo=timezone.utc)
CLIP_NAMES = ('h264_720p30', 'h264_1080p30', 'h264_1080p60', 'h264_2160p30',
              'hevc_1080p30', 'vp9_1080p30', 'av1_1080p30')
CLIPS = {name: f'/usr/share/unitotem-bench/clips/{name}.mp4' for name in CLIP_NAMES}


def skeleton(minute=30) -> dict:
    return new_report(datetime(2026, 12, 6, 21, minute, 0, tzinfo=timezone.utc), '2026.12~dev13',
                      copy.deepcopy(HW), copy.deepcopy(OUT), 180)


def full_report() -> dict:
    report = skeleton()
    report.update(state='complete', reason=None, duration_s=171.4, idle={'cpu_cores': 0.08, 'temp_c': 51.0},
                  thermal={'start_c': 50.1, 'max_c': 63.4, 'throttled': False, 'undervoltage': False})
    report['tests'] = [
        {'id': 'baseline.idle', 'group': 'baseline', 'status': 'ok', 'reason': None, 'seconds': 3.0,
         'metrics': {'cpu_cores': 0.08, 'temp_max_c': 51.0}, 'path': None, 'verdict': None, 'reference': None},
        {'id': 'video.h264_1080p30', 'group': 'video', 'status': 'ok', 'reason': None, 'seconds': 8.0,
         'metrics': {'fps': 30.1, 'expected_fps': 30, 'frames': 241, 'dropped': 0, 'drop_pct': 0.0,
                     'cpu_cores': 0.7, 'first_frame_ms': 310, 'temp_max_c': 55.0},
         'path': 'v4l2', 'verdict': 'smooth',
         'reference': {'verdict': 'smooth', 'fps': 30.6, 'cpu_cores': 0.3, 'compare': 'worse'}},
        {'id': 'video.av1_1080p30', 'group': 'video', 'status': 'skipped', 'reason': 'no_clip', 'seconds': 0.0,
         'metrics': {}, 'path': None, 'verdict': None, 'reference': None},
    ]
    report['summary'] = summarize(report)
    return report


# ---- schema -----------------------------------------------------------------

def test_valid_report_passes():
    assert validate_report(full_report()) == []


def test_skeleton_is_valid():
    assert validate_report(skeleton()) == []


@pytest.mark.parametrize('key', ['schema', 'kind', 'id', 'started', 'version', 'state', 'reason', 'duration_s',
                                 'budget_s', 'hardware', 'output', 'idle', 'thermal', 'tests', 'summary'])
def test_missing_top_level_field_is_reported(key):
    report = full_report()
    del report[key]
    errors = validate_report(report)
    assert any(error.startswith(f'report.{key}') or error.startswith(f'{key}') for error in errors), errors


def test_unknown_top_level_field_is_reported():
    report = full_report()
    report['hostname'] = 'box'
    assert any('hostname' in e for e in validate_report(report))


@pytest.mark.parametrize('field, value', [
    ('schema', 2), ('schema', True), ('kind', 'other'), ('state', 'done'), ('reason', 'boom'),
    ('duration_s', -1.0), ('duration_s', math.nan), ('duration_s', 'fast'), ('budget_s', 10),
    ('budget_s', 601), ('budget_s', True), ('version', ''), ('id', '2026-12-06'), ('started', 'yesterday'),
])
def test_wrong_top_level_value_is_reported(field, value):
    report = full_report()
    report[field] = value
    errors = validate_report(report)
    assert errors and all(isinstance(e, str) for e in errors)


def test_id_must_match_started():
    report = full_report()
    report['id'] = '20260101T000000Z'
    assert validate_report(report) == ['id: does not match started']


@pytest.mark.parametrize('field, value', [
    ('board', 'pi9'), ('arch', 'mips'), ('cpu_cores', 0), ('cpu_cores', 'four'), ('cpu_cores', 4.5),
    ('ram_mb', math.inf), ('gpu_driver', 'Bad Driver!'), ('cpu_name', 'x' * 200), ('machine', 12),
])
def test_wrong_hardware_value_is_reported(field, value):
    report = full_report()
    report['hardware'][field] = value
    assert any(e.startswith(f'hardware.{field}') for e in validate_report(report))


def test_hardware_unknown_field_is_reported():
    report = full_report()
    report['hardware']['serial'] = 'abc'
    assert any('hardware.serial' in e for e in validate_report(report))


def test_present_output_needs_size():
    report = full_report()
    report['output']['width'] = None
    assert validate_report(report)


def test_more_than_64_modes_is_reported():
    report = full_report()
    report['output']['modes'] = [{'width': 640, 'height': 480, 'refresh_hz': 60.0, 'current': False}] * 65
    assert any('more than 64' in e for e in validate_report(report))


def test_64_modes_pass():
    report = full_report()
    report['output']['modes'] = [{'width': 640, 'height': 480, 'refresh_hz': 60.0, 'current': False}] * 64
    assert validate_report(report) == []


def test_mode_missing_field_is_reported():
    report = full_report()
    del report['output']['modes'][0]['current']
    assert any('current' in e for e in validate_report(report))


@pytest.mark.parametrize('field, value', [
    ('cpu_cores', -0.1), ('cpu_cores', 'x'), ('temp_c', math.nan), ('temp_c', '51'),
])
def test_wrong_idle_value_is_reported(field, value):
    report = full_report()
    report['idle'][field] = value
    assert any(e.startswith(f'idle.{field}') for e in validate_report(report))


def test_wrong_thermal_value_is_reported():
    report = full_report()
    report['thermal']['throttled'] = 'yes'
    assert any(e.startswith('thermal.throttled') for e in validate_report(report))


@pytest.mark.parametrize('mutate, expected', [
    (lambda t: t.update(id='video.h264_4k60'), 'tests[1].id'),
    (lambda t: t.update(id=None), 'tests[1].id'),
    (lambda t: t.update(group='graphics'), 'tests[1].group'),
    (lambda t: t.update(status='great'), 'tests[1].status'),
    (lambda t: t.update(reason='boom'), 'tests[1].reason'),
    (lambda t: t.update(seconds=-1.0), 'tests[1].seconds'),
    (lambda t: t.update(verdict='fast'), 'tests[1].verdict'),
    (lambda t: t.update(path='gpu9'), 'tests[1].path'),
    (lambda t: t['metrics'].update(fps=math.nan), 'tests[1].metrics.fps'),
    (lambda t: t['metrics'].update(fps='30'), 'tests[1].metrics.fps'),
    (lambda t: t['metrics'].update(frames=1.5), 'tests[1].metrics.frames'),
    (lambda t: t['metrics'].update(drop_pct=101), 'tests[1].metrics.drop_pct'),
    (lambda t: t['metrics'].update(secret=1), 'tests[1].metrics.secret'),
    (lambda t: t.update(reference={'verdict': 'smooth', 'fps': 30, 'cpu_cores': 0.3}), 'tests[1].reference'),
    (lambda t: t.update(reference={'verdict': 'smooth', 'fps': 30, 'cpu_cores': 0.3, 'compare': 'same'}),
     'tests[1].reference.compare'),
    (lambda t: t.pop('metrics'), 'tests[1].metrics'),
])
def test_wrong_test_entry_is_reported(mutate, expected):
    report = full_report()
    mutate(report['tests'][1])
    assert any(e.startswith(expected) for e in validate_report(report)), validate_report(report)


def test_duplicate_test_id_is_reported():
    report = full_report()
    report['tests'].append(copy.deepcopy(report['tests'][1]))
    assert any('duplicate' in e for e in validate_report(report))


def test_more_tests_than_ids_is_reported():
    report = full_report()
    report['tests'] = [copy.deepcopy(report['tests'][0]) for _ in range(len(TEST_IDS) + 1)]
    assert any('more than' in e for e in validate_report(report))


def test_summary_fields_are_checked():
    report = full_report()
    report['summary']['smooth'] = -1
    report['summary']['lines'] = ['x' * 201]
    errors = validate_report(report)
    assert any(e.startswith('summary.smooth') for e in errors)
    assert any(e.startswith('summary.lines[0]') for e in errors)


def test_summary_extra_field_is_reported():
    report = full_report()
    report['summary']['failed'] = 0
    assert any('summary.failed' in e for e in validate_report(report))


def test_non_object_report_is_reported():
    assert validate_report([1, 2]) == ['report: expected an object']


def test_new_report_defaults_to_failed_error():
    report = skeleton()
    assert report['state'] == 'failed' and report['reason'] == 'error'
    assert report['id'] == '20261206T213000Z'


def test_new_report_converts_naive_time_to_utc():
    report = new_report(datetime(2026, 12, 6, 23, 30, 0), 'v', HW, OUT, 180)
    assert report['started'] == '2026-12-06T23:30:00Z'


# ---- scoring ----------------------------------------------------------------

CTX = {'cpu_count': 4, 'refresh_hz': 60.0, 'throttled': False}


def video(fps, drop, cpu, expected=30):
    return {'id': 'video.h264_1080p30', 'status': 'ok',
            'metrics': {'fps': fps, 'expected_fps': expected, 'drop_pct': drop, 'cpu_cores': cpu}}


@pytest.mark.parametrize('fps, drop, cpu, verdict', [
    (30.0, 0.0, 0.7, 'smooth'),
    (28.5, 2.0, 3.4, 'smooth'),          # exactly 95 %, drop 2 %, cpu 85 % of 4 cores
    (28.49, 2.0, 3.4, 'marginal'),       # just under 95 %
    (28.5, 2.01, 3.4, 'marginal'),       # just over 2 % drop
    (28.5, 2.0, 3.41, 'marginal'),       # cpu just over 85 %
    (25.5, 10.0, 3.9, 'marginal'),       # exactly 85 %, drop 10 %
    (25.49, 0.0, 0.0, 'not_recommended'),
    (25.5, 10.01, 0.0, 'not_recommended'),
    (0.0, 0.0, 0.0, 'not_recommended'),
])
def test_video_thresholds_at_the_edges(fps, drop, cpu, verdict):
    assert verdict_for(video(fps, drop, cpu), CTX) == verdict


def test_throttle_lowers_smooth_to_marginal():
    assert verdict_for(video(30.0, 0.0, 0.7), {**CTX, 'throttled': True}) == 'marginal'


def test_throttle_does_not_touch_not_recommended():
    assert verdict_for(video(10.0, 50.0, 0.7), {**CTX, 'throttled': True}) == 'not_recommended'


def test_video_null_metric_gives_no_verdict():
    assert verdict_for(video(None, 0.0, 0.7), CTX) is None
    assert verdict_for(video(30.0, 0.0, None), CTX) is None


def test_video_without_cpu_count_gives_no_verdict():
    assert verdict_for(video(30.0, 0.0, 0.7), {'refresh_hz': 60.0}) is None


def test_skipped_and_baseline_have_no_verdict():
    skipped = {**video(30.0, 0.0, 0.7), 'status': 'skipped'}
    assert verdict_for(skipped, CTX) is None
    baseline = {'id': 'baseline.idle', 'status': 'ok', 'metrics': {'cpu_cores': 0.1}}
    assert verdict_for(baseline, CTX) is None


def test_unknown_test_id_is_refused():
    with pytest.raises(ValueError):
        verdict_for({'id': 'video.h265_4k', 'status': 'ok', 'metrics': {}}, CTX)


def graphics(test_id, present, jank):
    return {'id': test_id, 'status': 'ok', 'metrics': {'present_fps': present, 'jank_p95_ms': jank}}


@pytest.mark.parametrize('present, jank, verdict', [
    (54.0, 41.66, 'smooth'),             # 90 % of 60 Hz; jank within 2.5 frame periods
    (54.0, 41.7, 'marginal'),            # jank just over 2.5 frame periods (41.67 ms)
    (53.9, 10.0, 'marginal'),
    (36.0, 0.0, 'marginal'),             # exactly 60 %
    (35.9, 0.0, 'not_recommended'),
])
def test_graphics_thresholds_at_60hz(present, jank, verdict):
    assert verdict_for(graphics('graphics.scene', present, jank), CTX) == verdict


def test_graphics_target_follows_refresh_and_clamps():
    # 144 Hz: 90 % is 129.6 fps
    assert verdict_for(graphics('graphics.ticker', 100.0, 1.0), {**CTX, 'refresh_hz': 144.0}) == 'marginal'
    # refresh below 24 clamps to 24: 90 % is 21.6 fps
    assert verdict_for(graphics('graphics.split4', 21.6, 100.0), {**CTX, 'refresh_hz': 10.0}) == 'smooth'
    # unknown refresh uses 60
    assert verdict_for(graphics('graphics.scene', 54.0, 1.0), {**CTX, 'refresh_hz': None}) == 'smooth'


def test_graphics_null_metric_gives_no_verdict():
    assert verdict_for(graphics('graphics.scene', None, 1.0), CTX) is None
    assert verdict_for(graphics('graphics.scene', 60.0, None), CTX) is None


@pytest.mark.parametrize('load_ms, verdict', [
    (1000, 'smooth'), (1001, 'marginal'), (3000, 'marginal'), (3001, 'not_recommended'), (None, None),
])
def test_image_thresholds(load_ms, verdict):
    test = {'id': 'graphics.image4k', 'status': 'ok', 'metrics': {'load_ms': load_ms}}
    assert verdict_for(test, CTX) == verdict


def test_compare_similar_better_worse():
    ref = {'verdict': 'smooth', 'fps': 30.0, 'cpu_cores': 0.5}
    assert compare(video(30.0, 0, 0.5), ref, CTX) == {'verdict': 'smooth', 'fps': 30.0,
                                                      'cpu_cores': 0.5, 'compare': 'similar'}
    assert compare(video(27.0, 0, 0.5), ref, CTX)['compare'] == 'similar'      # exactly -10 %
    assert compare(video(33.1, 0, 0.5), ref, CTX)['compare'] == 'better'       # fps above +10 %
    assert compare(video(30.0, 0, 0.1), ref, CTX)['compare'] == 'better'       # cpu below tolerance
    assert compare(video(26.0, 0, 0.5), ref, CTX)['compare'] == 'worse'        # fps below -10 %
    assert compare(video(26.0, 0, 0.9), ref, CTX)['compare'] == 'worse'        # cpu above tolerance
    assert compare(video(40.0, 0, 0.9), ref, CTX)['compare'] == 'better'       # fps higher wins


def test_compare_cpu_floor():
    ref = {'verdict': 'smooth', 'fps': 30.0, 'cpu_cores': 0.2}
    # tolerance is max(25 %, 0.1 core) = 0.1 core here (25 % of 0.2 is 0.05)
    assert compare(video(30.0, 0, 0.29), ref, CTX)['compare'] == 'similar'
    assert compare(video(30.0, 0, 0.31), ref, CTX)['compare'] == 'worse'


def test_compare_without_reference_is_null():
    assert compare(video(30.0, 0, 0.5), None, CTX) is None
    assert compare(video(30.0, 0, 0.5), {}, CTX) is None


def test_compare_without_common_metrics_is_null():
    ref = {'verdict': 'smooth', 'fps': 30.0, 'cpu_cores': 0.5}
    assert compare({'id': 'video.h264_1080p30', 'status': 'ok', 'metrics': {}}, ref, CTX) is None


def test_compare_refuses_invalid_reference_verdict():
    with pytest.raises(ValueError):
        compare(video(30.0, 0, 0.5), {'verdict': 'great', 'fps': 30.0}, CTX)


def test_summarize_counts_and_lines():
    report = full_report()
    summary = summarize(report)
    assert summary['smooth'] == 1 and summary['marginal'] == 0 and summary['not_recommended'] == 0
    assert summary['skipped'] == 1
    assert 'H.264 1080p30: smooth' in summary['lines']
    assert 'AV1 1080p30: skipped (no clip)' in summary['lines']
    assert 'Idle baseline: measured' in summary['lines']


# ---- plan -------------------------------------------------------------------

def test_budget_180_keeps_everything_with_default_clips():
    plan = build_plan(HW, OUT, CLIPS, 180)
    assert plan['skipped'] == []
    assert [s['id'] for s in plan['steps']] == list(TEST_IDS)
    assert plan['budget_s'] == 180 and plan['hard_cap_s'] == 600
    assert plan['tmp_dir'] == '/run/unitotem/bench'
    assert plan['planned_s'] <= 180


def test_expected_fps_comes_from_the_test_id():
    steps = {s['id']: s for s in build_plan(HW, OUT, CLIPS, 180)['steps']}
    assert steps['video.h264_1080p60']['expected_fps'] == 60
    assert steps['video.h264_2160p30']['expected_fps'] == 30
    assert steps['video.h264_1080p30']['clip'] == CLIPS['h264_1080p30']
    assert steps['graphics.split4']['clip'] == CLIPS['h264_720p30']


def test_budget_60_drops_lowest_priority_with_time_budget():
    plan = build_plan(HW, OUT, CLIPS, 60)
    kept = [s['id'] for s in plan['steps']]
    assert kept == list(TEST_IDS[:6])
    assert plan['planned_s'] <= 60
    dropped = {item['id']: item['reason'] for item in plan['skipped']}
    assert dropped == {tid: 'time_budget' for tid in TEST_IDS[6:]}


def test_missing_clip_is_skipped_with_no_clip():
    clips = {k: v for k, v in CLIPS.items() if k != 'h264_1080p30'}
    skipped = {item['id']: item['reason'] for item in build_plan(HW, OUT, clips, 180)['skipped']}
    assert skipped == {'video.h264_1080p30': 'no_clip'}


def test_split4_needs_the_720p_clip():
    clips = {k: v for k, v in CLIPS.items() if k != 'h264_720p30'}
    skipped = {item['id']: item['reason'] for item in build_plan(HW, OUT, clips, 180)['skipped']}
    assert skipped == {'video.h264_720p30': 'no_clip', 'graphics.split4': 'no_clip'}


def test_empty_clip_path_counts_as_missing():
    clips = {**CLIPS, 'vp9_1080p30': ''}
    assert {'id': 'video.vp9_1080p30', 'reason': 'no_clip'} in build_plan(HW, OUT, clips, 180)['skipped']


@pytest.mark.parametrize('output', [None, {}, {'present': False, 'width': None, 'height': None}])
def test_no_output_skips_video_and_graphics(output):
    plan = build_plan(HW, output, CLIPS, 180)
    skipped = {item['id']: item['reason'] for item in plan['skipped']}
    expected = {tid: 'no_output' for tid in TEST_IDS if not tid.startswith('baseline.')}
    assert skipped == expected
    assert [s['id'] for s in plan['steps']] == ['baseline.idle']


def test_baseline_runs_without_clips_and_output():
    plan = build_plan(HW, None, {}, 180)
    assert [s['id'] for s in plan['steps']] == ['baseline.idle']


@pytest.mark.parametrize('value, expected', [
    (5, 30), (30, 30), (45.4, 45), (180, 180), (600, 600), (9999, 600), (-1, 30),
    ('long', 180), (None, 180), (True, 180), (math.nan, 180),
])
def test_budget_is_clamped(value, expected):
    assert clamp_budget(value) == expected


def test_build_plan_clamps_budget_and_records_board():
    plan = build_plan(HW, OUT, CLIPS, 9999)
    assert plan['budget_s'] == 600
    assert plan['board'] == 'pi4'


def test_build_plan_stamps_created_with_clock():
    assert build_plan(HW, OUT, CLIPS, 180, clock=lambda: 12.5)['created'] == 12.5
    assert build_plan(HW, OUT, CLIPS, 180)['created'] is None


class FakeClock:
    def __init__(self, now=100.0):
        self.now = now

    def __call__(self):
        return self.now


def test_scheduler_remaining_and_fits_with_fake_clock():
    clock = FakeClock()
    plan = build_plan(HW, OUT, CLIPS, 180)
    scheduler = Scheduler(plan, clock=clock)
    assert scheduler.elapsed() == 0.0
    scheduler.begin()
    clock.now += 10.0
    assert scheduler.elapsed() == 10.0
    assert scheduler.remaining() == pytest.approx(170.0)
    step = plan['steps'][1]   # 9.5 s + 0.5 s setup
    assert scheduler.fits(step)
    clock.now += 161.0
    assert scheduler.remaining() == pytest.approx(9.0)
    assert not scheduler.fits(step)
    assert not scheduler.expired()
    clock.now += 10.0
    assert scheduler.expired()


def test_scheduler_uses_the_hard_cap_when_smaller():
    plan = {'budget_s': 600, 'hard_cap_s': 300}
    clock = FakeClock()
    scheduler = Scheduler(plan, clock=clock)
    scheduler.begin()
    clock.now += 299.0
    assert scheduler.remaining() == pytest.approx(1.0)


# ---- reference --------------------------------------------------------------

REF = {'schema': 1, 'boards': {
    'pi4': {'label': 'Raspberry Pi 4', 'output': '1920x1080', 'source': 'test',
            'tests': {'video.h264_1080p30': {'fps': 30.3, 'cpu_cores': 0.7, 'path': 'v4l2', 'verdict': 'smooth'}}},
    'pc': {'tests': {'video.h264_1080p30': {'verdict': 'smooth'}}},
}}


def test_reference_lookup_by_board():
    assert reference_for('pi4', REF)['label'] == 'Raspberry Pi 4'
    assert reference_for('pc', REF) is not None
    assert reference_for('pi3', REF) is None
    assert reference_for('unknown', REF) is None
    assert reference_for('pi9', REF) is None
    assert reference_test('pi4', 'video.h264_1080p30', REF)['verdict'] == 'smooth'
    assert reference_test('pi4', 'video.h264_720p30', REF) is None


def test_valid_reference_passes_and_bad_ones_fail():
    assert validate_reference(REF) == []
    bad = {'schema': 1, 'boards': {'pi9': {'tests': {}}}}
    assert validate_reference(bad) == ['boards.pi9: unknown board']
    bad = {'schema': 1, 'boards': {'pi4': {'tests': {'video.h264_1080p30': {'fps': 30}}}}}
    assert any('verdict' in e for e in validate_reference(bad))
    bad = {'schema': 1, 'boards': {'pi4': {'tests': {'video.bogus': {'verdict': 'smooth'}}}}}
    assert validate_reference(bad) == ['boards.pi4.tests.video.bogus: unknown test id']


def test_missing_reference_file_gives_empty_table(tmp_path):
    assert load_reference(tmp_path / 'absent.json') == {'schema': 1, 'boards': {}}


def test_corrupt_reference_file_gives_empty_table(tmp_path):
    path = tmp_path / 'ref.json'
    path.write_text('{not json', encoding='utf-8')
    assert load_reference(path) == {'schema': 1, 'boards': {}}
    path.write_text(json.dumps({'schema': 9, 'boards': {}}), encoding='utf-8')
    assert load_reference(path) == {'schema': 1, 'boards': {}}


def test_reference_loads_from_given_path(tmp_path):
    path = tmp_path / 'ref.json'
    path.write_text(json.dumps(REF), encoding='utf-8')
    assert load_reference(path) == REF


def test_reference_path_override_by_environment(tmp_path, monkeypatch):
    path = tmp_path / 'ref.json'
    monkeypatch.setenv(reference_mod.ENV_OVERRIDE, str(path))
    assert reference_mod.default_path() == path
    monkeypatch.delenv(reference_mod.ENV_OVERRIDE)
    assert reference_mod.default_path() == reference_mod.DEFAULT_PATH


# ---- recovery file ----------------------------------------------------------

def test_recovery_begin_pending_end_clear(tmp_path):
    rec = RecoveryFile(tmp_path / 'bench' / 'state.json')
    assert rec.pending() is None
    rec.begin({'run': '20261206T213000Z'})
    pending = rec.pending()
    assert pending['state'] == 'running' and pending['info'] == {'run': '20261206T213000Z'}
    rec.end()
    assert rec.pending() is None
    assert rec.path.exists()
    rec.clear()
    assert not rec.path.exists()
    rec.clear()   # clearing a missing file is fine


def test_recovery_corrupt_file_is_tolerated(tmp_path):
    path = tmp_path / 'state.json'
    path.write_text('{"version": 1, "sta', encoding='utf-8')
    rec = RecoveryFile(path)
    assert rec.pending() is None
    rec.begin({'run': 'x'})
    assert rec.pending() is not None


def test_recovery_wrong_shape_is_not_pending(tmp_path):
    path = tmp_path / 'state.json'
    path.write_text('[1, 2]', encoding='utf-8')
    assert RecoveryFile(path).pending() is None
    path.write_text(json.dumps({'version': 9, 'state': 'running'}), encoding='utf-8')
    assert RecoveryFile(path).pending() is None


def test_recovery_write_is_atomic(tmp_path, monkeypatch):
    path = tmp_path / 'state.json'
    rec = RecoveryFile(path)
    rec.begin({'run': 'first'})
    before = path.read_text(encoding='utf-8')

    def broken_replace(src, dst):
        raise OSError('disk gone')

    monkeypatch.setattr(recovery_mod.os, 'replace', broken_replace)
    with pytest.raises(OSError):
        rec.begin({'run': 'second'})
    monkeypatch.undo()
    assert path.read_text(encoding='utf-8') == before
    assert rec.pending()['info'] == {'run': 'first'}


# ---- report store -----------------------------------------------------------

def test_store_save_list_load_delete(tmp_path):
    store = ReportStore(tmp_path / 'benchmark')
    assert store.list() == []
    report = full_report()
    report_id = store.save(report)
    assert report_id == report['id']
    listed = store.list()
    assert listed == [{'id': report_id, 'started': report['started'], 'state': 'complete',
                       'verdict_counts': {'smooth': 1, 'marginal': 0, 'not_recommended': 0}}]
    assert store.load(report_id) == report
    assert store.delete(report_id) is True
    assert store.delete(report_id) is False
    assert store.load(report_id) is None
    assert store.list() == []


def test_store_lists_newest_first(tmp_path):
    store = ReportStore(tmp_path)
    for minute in (1, 3, 2):
        store.save(skeleton(minute))
    assert [e['id'] for e in store.list()] == ['20261206T210300Z', '20261206T210200Z', '20261206T210100Z']


def test_store_keeps_the_newest_twenty(tmp_path):
    store = ReportStore(tmp_path)
    for minute in range(MAX_REPORTS + 2):
        store.save(skeleton(minute))
    ids = [e['id'] for e in store.list()]
    # minutes 0..21 were saved; the newest 20 (21 down to 2) stay
    assert ids == [f'20261206T21{m:02d}00Z' for m in range(MAX_REPORTS + 1, 1, -1)]
    assert len(list(tmp_path.iterdir())) == MAX_REPORTS


@pytest.mark.parametrize('bad', [
    '../etc/passwd', '../../x', '20261206T213000Z/../x', '2026-12-06', '20261206T213000', '20261206T213000Z\n',
    '', 'latest', 12, None,
])
def test_store_refuses_invalid_ids(tmp_path, bad):
    store = ReportStore(tmp_path / 'benchmark')
    with pytest.raises(ValueError):
        store.load(bad)
    with pytest.raises(ValueError):
        store.path(bad)
    with pytest.raises(ValueError):
        store.delete(bad)


def test_store_path_stays_inside_the_directory(tmp_path):
    store = ReportStore(tmp_path / 'benchmark')
    assert store.path('20261206T213000Z') == tmp_path / 'benchmark' / '20261206T213000Z.json'


def test_store_refuses_invalid_report(tmp_path):
    store = ReportStore(tmp_path)
    report = full_report()
    report['state'] = 'done'
    with pytest.raises(ValueError):
        store.save(report)
    assert list(tmp_path.iterdir()) == []


def test_store_skips_corrupt_and_foreign_files(tmp_path):
    store = ReportStore(tmp_path)
    store.save(full_report())
    (tmp_path / '20261206T220000Z.json').write_text('{broken', encoding='utf-8')
    (tmp_path / 'notes.txt').write_text('hello', encoding='utf-8')
    (tmp_path / '.20261206T230000Z.json.tmp').write_text('{}', encoding='utf-8')
    assert [e['id'] for e in store.list()] == ['20261206T213000Z']
    assert store.load('20261206T220000Z') is None


def test_store_directory_is_created_on_save(tmp_path):
    store = ReportStore(tmp_path / 'a' / 'b')
    store.save(skeleton())
    assert (tmp_path / 'a' / 'b' / '20261206T213000Z.json').is_file()


def test_store_default_directory_name_is_benchmark():
    # The default is only computed here; nothing is created.
    assert store_mod.default_directory().name == 'benchmark'


# ---- telemetry subset -------------------------------------------------------

def test_telemetry_subset_has_only_numbers_and_enums():
    report = full_report()
    report['hardware']['machine'] = 'Secret Box 9000'
    report['hardware']['cpu_name'] = 'CPU-XYZ 1234'
    subset = telemetry_subset(report)
    assert set(subset) == {'schema', 'board', 'arch', 'cpu_cores', 'ram_mb_bucket', 'gpu_driver', 'output', 'tests'}
    text = json.dumps(subset)
    for forbidden in ('Secret Box', 'CPU-XYZ', report['id'], report['started'], '2026', 'version', 'dev13'):
        assert forbidden not in text
    allowed = {'pi3', 'pi4', 'pi5', 'pc', 'unknown', 'arm64', 'amd64', 'other', 'v3d', 'smooth', 'marginal',
               'not_recommended', 'v4l2', 'vaapi', 'drm', 'software', '1920x1080'}

    def walk(value):
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, str):
            assert value in allowed, value
    walk(subset)
    assert subset['tests']['video.h264_1080p30'] == {'verdict': 'smooth', 'fps': 30.1, 'cpu_cores': 0.7,
                                                     'path': 'v4l2'}


def test_telemetry_ram_bucket():
    assert ram_bucket(7800) == 8192
    assert ram_bucket(3700) == 4096
    assert ram_bucket(1000) == 1024
    assert ram_bucket(100) == 512
    assert ram_bucket(None) is None
    assert ram_bucket(0) is None


def test_telemetry_output_bucket():
    report = full_report()
    assert telemetry_subset(report)['output'] == {'size': '1920x1080'}
    report['output'] = {**OUT, 'width': 1366, 'height': 768, 'modes': []}
    assert telemetry_subset(report)['output'] == {'size': 'other'}
    report['output'] = {'present': False, 'width': None, 'height': None, 'refresh_hz': None,
                        'transform': None, 'modes': []}
    assert telemetry_subset(report)['output'] == {'size': None}


def test_telemetry_refuses_invalid_report():
    report = full_report()
    report['tests'][0]['id'] = 'nope'
    with pytest.raises(ValueError):
        telemetry_subset(report)


def test_last_telemetry_subset_uses_newest_complete(tmp_path):
    store = ReportStore(tmp_path)
    assert last_telemetry_subset(store) is None
    old = full_report()
    store.save(old)
    newer = full_report()
    newer['id'], newer['started'] = '20261206T220000Z', '2026-12-06T22:00:00Z'
    newer['state'], newer['reason'] = 'aborted', 'user'
    store.save(newer)
    subset = last_telemetry_subset(store)
    assert subset is not None and subset['board'] == 'pi4'
    assert last_telemetry_subset(ReportStore(tmp_path / 'empty')) is None


def test_telemetry_fields_are_numbers_of_the_listed_fields():
    report = full_report()
    fields = telemetry_fields(report)
    assert fields == {'decode_h264_fps': 30.1, 'decode_score': 100.0}      # the skipped clip adds nothing


def test_telemetry_fields_need_a_complete_valid_report():
    report = full_report()
    report['state'], report['reason'] = 'aborted', 'user'
    assert telemetry_fields(report) == {}
    report = full_report()
    report['bogus'] = 1
    assert telemetry_fields(report) == {}
