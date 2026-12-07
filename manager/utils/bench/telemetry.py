"""Anonymous benchmark subset: hardware class and verdicts only, for the optional report sent by the user.

Only numbers and enums: no times, ids, hostnames, addresses, serials, machine or CPU names.
"""
from __future__ import annotations

import math

from utils.bench.schema import SCHEMA_VERSION, TEST_IDS, validate_report

OUTPUT_SIZES = ((1280, 720), (1920, 1080), (2560, 1440), (3840, 2160))
RAM_BUCKET_MIN_MB = 512


def ram_bucket(ram_mb) -> int | None:
    """Nearest power of two of the RAM in MB (log scale), at least 512; None when unknown."""
    if isinstance(ram_mb, bool) or not isinstance(ram_mb, (int, float)) or ram_mb <= 0:
        return None
    return max(RAM_BUCKET_MIN_MB, 2 ** round(math.log2(ram_mb)))


def output_size(output: dict | None) -> dict:
    """{"size": "1920x1080"} for a known size, {"size": "other"} otherwise, {"size": None} without output."""
    if not isinstance(output, dict) or not output.get('present'):
        return {'size': None}
    size = (output.get('width'), output.get('height'))
    return {'size': f'{size[0]}x{size[1]}' if size in OUTPUT_SIZES else 'other'}


def _test_subset(test: dict) -> dict:
    metrics = test.get('metrics') or {}
    fps = metrics.get('fps')
    if fps is None:
        fps = metrics.get('present_fps')
    return {
        'verdict': test.get('verdict'),
        'fps': fps,
        'cpu_cores': metrics.get('cpu_cores'),
        'path': test.get('path'),
    }


def telemetry_subset(report: dict) -> dict:
    """The anonymous subset of a valid report. Raises ValueError for an invalid report."""
    errors = validate_report(report)
    if errors:
        raise ValueError(f'invalid report: {errors[0]}')
    hw = report['hardware']
    tests = {test['id']: _test_subset(test) for test in report['tests']}
    return {
        'schema': SCHEMA_VERSION,
        'board': hw['board'],
        'arch': hw['arch'],
        'cpu_cores': hw['cpu_cores'],
        'ram_mb_bucket': ram_bucket(hw['ram_mb']),
        'gpu_driver': hw['gpu_driver'],
        'output': output_size(report['output']),
        'tests': {test_id: tests[test_id] for test_id in TEST_IDS if test_id in tests},
    }


def last_telemetry_subset(store) -> dict | None:
    """The subset of the newest complete report in the store, or None."""
    for entry in store.list():
        if entry['state'] == 'complete':
            report = store.load(entry['id'])
            if report is not None:
                return telemetry_subset(report)
    return None


_DECODE_TESTS = {
    'decode_h264_fps': 'video.h264_1080p30',
    'decode_hevc_fps': 'video.hevc_1080p30',
    'decode_vp9_fps': 'video.vp9_1080p30',
    'decode_av1_fps': 'video.av1_1080p30',
}
_VERDICT_POINTS = {'smooth': 1.0, 'marginal': 0.5, 'not_recommended': 0.0}


def _fps(test: dict) -> float | None:
    metrics = test.get('metrics') or {}
    for key in ('fps', 'present_fps'):
        value = metrics.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0:
            return float(value)
    return None


def _score(tests: list[dict], group: str) -> float | None:
    """Percent of points of the measured tests of a group (smooth 1, marginal 0.5, not recommended 0)."""
    points = [_VERDICT_POINTS[t['verdict']] for t in tests
              if t.get('group') == group and t.get('status') == 'ok' and t.get('verdict') in _VERDICT_POINTS]
    return round(100 * sum(points) / len(points), 1) if points else None


def telemetry_fields(report: dict) -> dict:
    """The numbers-only fields of a complete valid report for the usage report (utils/telemetry/schema.py
    BENCHMARK_FIELDS); empty when the report is not a complete one or holds no measurement."""
    if validate_report(report) or report.get('state') != 'complete':
        return {}
    tests = report['tests']
    by_id = {t['id']: t for t in tests if t.get('status') == 'ok'}
    fields: dict[str, float] = {}
    for key, test_id in _DECODE_TESTS.items():
        fps = _fps(by_id[test_id]) if test_id in by_id else None
        if fps is not None:
            fields[key] = fps
    scene = _fps(by_id['graphics.scene']) if 'graphics.scene' in by_id else None
    if scene is not None:
        fields['render_fps'] = scene
    for key, group in (('decode_score', 'video'), ('render_score', 'graphics')):
        score = _score(tests, group)
        if score is not None:
            fields[key] = score
    return fields
