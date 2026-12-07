"""Verdicts, reference comparison and the summary of a benchmark report.

Thresholds are integer percentages and millisecond products, so boundary values compare exactly.
"""
from __future__ import annotations

import math

from utils.bench.schema import TEST_GROUP, TEST_LABEL, VERDICTS

# Video (v1): smooth needs every condition, marginal the two looser ones.
VIDEO_SMOOTH_DROP_PCT = 2
VIDEO_SMOOTH_FPS_PCT = 95      # fps >= 95% of the expected rate
VIDEO_SMOOTH_CPU_PCT = 85      # cpu cores <= 85% of the machine's cores
VIDEO_MARGINAL_DROP_PCT = 10
VIDEO_MARGINAL_FPS_PCT = 85

# Graphics (scene, ticker, split4): present fps against the output refresh.
GRAPHICS_TARGET_DEFAULT_HZ = 60
GRAPHICS_TARGET_MIN_HZ = 24
GRAPHICS_TARGET_MAX_HZ = 144
GRAPHICS_SMOOTH_PCT = 90
GRAPHICS_MARGINAL_PCT = 60
GRAPHICS_JANK_FRAMES = 2.5     # jank p95 <= 2.5 frame periods

# 4K image: time to the first full frame.
IMAGE_SMOOTH_LOAD_MS = 1000
IMAGE_MARGINAL_LOAD_MS = 3000

# Comparison with the reference table.
COMPARE_FPS_PCT = 10
COMPARE_CPU_PCT = 25
COMPARE_CPU_FLOOR_CORES = 0.1


def _metric(test: dict, name: str):
    value = (test.get('metrics') or {}).get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value


def _fps(test: dict):
    fps = _metric(test, 'fps')
    return fps if fps is not None else _metric(test, 'present_fps')


def _downgrade(verdict: str | None, ctx: dict) -> str | None:
    # A thermal throttle during the step means the machine could not hold the rate: smooth becomes marginal.
    if verdict == 'smooth' and ctx.get('throttled') is True:
        return 'marginal'
    return verdict


def _video(test: dict, ctx: dict) -> str | None:
    fps = _metric(test, 'fps')
    expected = _metric(test, 'expected_fps')
    drop = _metric(test, 'drop_pct')
    cpu = _metric(test, 'cpu_cores')
    cpu_count = ctx.get('cpu_count')
    if None in (fps, expected, drop, cpu) or expected <= 0 or not isinstance(cpu_count, int) or cpu_count < 1:
        return None
    if drop <= VIDEO_SMOOTH_DROP_PCT and fps * 100 >= VIDEO_SMOOTH_FPS_PCT * expected \
            and cpu * 100 <= VIDEO_SMOOTH_CPU_PCT * cpu_count:
        return 'smooth'
    if drop <= VIDEO_MARGINAL_DROP_PCT and fps * 100 >= VIDEO_MARGINAL_FPS_PCT * expected:
        return 'marginal'
    return 'not_recommended'


def _graphics(test: dict, ctx: dict) -> str | None:
    present = _metric(test, 'present_fps')
    jank = _metric(test, 'jank_p95_ms')
    if present is None or jank is None:
        return None
    refresh = ctx.get('refresh_hz')
    if not _is_positive(refresh):
        refresh = GRAPHICS_TARGET_DEFAULT_HZ
    target = min(max(refresh, GRAPHICS_TARGET_MIN_HZ), GRAPHICS_TARGET_MAX_HZ)
    if present * 100 >= GRAPHICS_SMOOTH_PCT * target and jank * target <= GRAPHICS_JANK_FRAMES * 1000:
        return 'smooth'
    if present * 100 >= GRAPHICS_MARGINAL_PCT * target:
        return 'marginal'
    return 'not_recommended'


def _image(test: dict) -> str | None:
    load = _metric(test, 'load_ms')
    if load is None:
        return None
    if load <= IMAGE_SMOOTH_LOAD_MS:
        return 'smooth'
    if load <= IMAGE_MARGINAL_LOAD_MS:
        return 'marginal'
    return 'not_recommended'


def _is_positive(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0


def verdict_for(test: dict, ctx: dict) -> str | None:
    """Verdict of one tests[] entry. ctx: cpu_count (int), refresh_hz (number|None), throttled (bool|None).

    None when the test was not measured or a needed metric is null. Baseline entries have no verdict.
    """
    test_id = test.get('id')
    if test_id not in TEST_GROUP:
        raise ValueError(f'unknown test id: {test_id!r}')
    if test.get('status') != 'ok' or TEST_GROUP[test_id] == 'baseline':
        return None
    if test_id.startswith('video.'):
        verdict = _video(test, ctx)
    elif test_id == 'graphics.image4k':
        verdict = _image(test)
    else:
        verdict = _graphics(test, ctx)
    return _downgrade(verdict, ctx)


def compare(test: dict, ref: dict | None, ctx: dict | None = None) -> dict | None:
    """Comparison of a tests[] entry with its reference entry; None without a reference or without common metrics.

    Result: {"verdict", "fps", "cpu_cores", "compare"} with the reference values. `similar` when every available
    metric is within tolerance; `better` when cpu is lower beyond tolerance or fps is higher beyond tolerance;
    `worse` otherwise.
    """
    if not ref:
        return None
    ref_verdict = ref.get('verdict')
    if ref_verdict not in VERDICTS:
        raise ValueError(f'reference verdict invalid: {ref_verdict!r}')
    ref_fps = ref.get('fps')
    ref_cpu = ref.get('cpu_cores')
    fps = _fps(test)
    cpu = _metric(test, 'cpu_cores')

    fps_state = None
    if fps is not None and _is_positive(ref_fps):
        if fps * 100 > ref_fps * (100 + COMPARE_FPS_PCT):
            fps_state = 'higher'
        elif fps * 100 < ref_fps * (100 - COMPARE_FPS_PCT):
            fps_state = 'lower'
        else:
            fps_state = 'same'

    cpu_state = None
    if cpu is not None and ref_cpu is not None and ref_cpu >= 0:
        tolerance = max(ref_cpu * COMPARE_CPU_PCT / 100, COMPARE_CPU_FLOOR_CORES)
        if cpu < ref_cpu - tolerance:
            cpu_state = 'lower'
        elif cpu > ref_cpu + tolerance:
            cpu_state = 'higher'
        else:
            cpu_state = 'same'

    states = [s for s in (fps_state, cpu_state) if s is not None]
    if not states:
        return None
    if all(s == 'same' for s in states):
        result = 'similar'
    elif cpu_state == 'lower' or fps_state == 'higher':
        result = 'better'
    else:
        result = 'worse'
    return {'verdict': ref_verdict, 'fps': ref_fps, 'cpu_cores': ref_cpu, 'compare': result}


def _line(test: dict) -> str:
    label = TEST_LABEL[test['id']]
    if test.get('verdict'):
        return f'{label}: {test["verdict"]}'
    if test.get('status') == 'ok':
        return f'{label}: measured'
    reason = test.get('reason')
    suffix = f' ({reason.replace("_", " ")})' if reason else ''
    return f'{label}: {test.get("status")}{suffix}'


def summarize(report: dict) -> dict:
    """The summary object of a report: verdict counts, skipped count and one English line per test."""
    counts = {verdict: 0 for verdict in VERDICTS}
    skipped = 0
    lines = []
    for test in report.get('tests', []):
        if test.get('verdict') in counts:
            counts[test['verdict']] += 1
        if test.get('status') == 'skipped':
            skipped += 1
        if test.get('id') in TEST_LABEL:
            lines.append(_line(test))
    return {**counts, 'skipped': skipped, 'lines': lines}
