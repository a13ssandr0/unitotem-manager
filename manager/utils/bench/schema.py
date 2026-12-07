"""Benchmark report schema 1: test ids, enums, the report skeleton and the executable validator."""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone

SCHEMA_VERSION = 1
KIND = 'unitotem-benchmark'
MAX_MODES = 64
MIN_BUDGET_S = 30
MAX_BUDGET_S = 600

# (id, group, priority, label). Low priority number = kept first when the budget is short.
TEST_DEFS = (
    ('baseline.idle', 'baseline', 1, 'Idle baseline'),
    ('video.h264_1080p30', 'video', 2, 'H.264 1080p30'),
    ('video.h264_720p30', 'video', 3, 'H.264 720p30'),
    ('graphics.scene', 'graphics', 4, 'Welcome scene'),
    ('graphics.ticker', 'graphics', 5, 'Ticker'),
    ('graphics.split4', 'graphics', 6, 'Four panes with ticker'),
    ('video.h264_1080p60', 'video', 7, 'H.264 1080p60'),
    ('video.hevc_1080p30', 'video', 8, 'HEVC 1080p30'),
    ('video.vp9_1080p30', 'video', 9, 'VP9 1080p30'),
    ('video.av1_1080p30', 'video', 10, 'AV1 1080p30'),
    ('video.h264_2160p30', 'video', 11, 'H.264 2160p30'),
    ('graphics.image4k', 'graphics', 12, '4K image'),
)
TEST_IDS = tuple(t[0] for t in TEST_DEFS)
TEST_GROUP = {t[0]: t[1] for t in TEST_DEFS}
TEST_PRIORITY = {t[0]: t[2] for t in TEST_DEFS}
TEST_LABEL = {t[0]: t[3] for t in TEST_DEFS}

STATES = ('complete', 'aborted', 'failed')
# Reasons of the whole run (report "reason").
STATE_REASONS = ('user', 'time_limit', 'no_output', 'interrupted', 'viewer_unavailable', 'no_clips', 'error')
# Reasons of one test (tests[].reason and skipped[].reason of a plan).
TEST_REASONS = ('no_output', 'no_clip', 'time_budget', 'decoder_error', 'load_failed', 'aborted', 'error')
TEST_STATUS = ('ok', 'skipped', 'failed', 'aborted')
GROUPS = ('baseline', 'video', 'graphics')
VERDICTS = ('smooth', 'marginal', 'not_recommended')
PATHS = ('v4l2', 'vaapi', 'drm', 'software', 'unknown')
BOARDS = ('pi3', 'pi4', 'pi5', 'pc', 'unknown')
ARCHS = ('arm64', 'amd64', 'other')
COMPARE = ('better', 'similar', 'worse')

# Metric name -> (kind, low, high). Unknown metric names are refused.
METRICS = {
    'fps': ('num', 0, 1000),
    'expected_fps': ('num', 0, 1000),
    'frames': ('int', 0, 10_000_000),
    'dropped': ('int', 0, 10_000_000),
    'drop_pct': ('num', 0, 100),
    'cpu_cores': ('num', 0, 1024),
    'first_frame_ms': ('num', 0, 3_600_000),
    'temp_max_c': ('num', -40, 150),
    'present_fps': ('num', 0, 1000),
    'jank_p95_ms': ('num', 0, 3_600_000),
    'load_ms': ('num', 0, 3_600_000),
}

_ID_RE = re.compile(r'\d{8}T\d{6}Z')
_TIME_RE = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z')
_NAME_RE = re.compile(r'[a-z0-9][a-z0-9_.-]{0,31}')
_TEXT_MAX = 128
_LINE_MAX = 200
_MAX_LINES = 64

_TOP = ('schema', 'kind', 'id', 'started', 'version', 'state', 'reason', 'duration_s', 'budget_s',
        'hardware', 'output', 'idle', 'thermal', 'tests', 'summary')
_HARDWARE = ('board', 'arch', 'cpu_cores', 'cpu_name', 'ram_mb', 'gpu_driver', 'machine')
_OUTPUT = ('present', 'width', 'height', 'refresh_hz', 'transform', 'modes')
_MODE = ('width', 'height', 'refresh_hz', 'current')
_IDLE = ('cpu_cores', 'temp_c')
_THERMAL = ('start_c', 'max_c', 'throttled', 'undervoltage')
_TEST = ('id', 'group', 'status', 'reason', 'seconds', 'metrics', 'path', 'verdict', 'reference')
_REFERENCE = ('verdict', 'fps', 'cpu_cores', 'compare')
_SUMMARY = ('smooth', 'marginal', 'not_recommended', 'skipped', 'lines')


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _num(value, path: str, low: float, high: float, nullable: bool = False, integer: bool = False) -> str | None:
    if value is None:
        return None if nullable else f'{path}: required'
    if integer:
        ok = isinstance(value, int) and not isinstance(value, bool)
    else:
        ok = _is_number(value)
    if not ok:
        return f'{path}: expected {"an integer" if integer else "a number"}'
    if not low <= value <= high:
        return f'{path}: {value} outside {low}..{high}'
    return None


def _bool(value, path: str, nullable: bool = False) -> str | None:
    if value is None and nullable:
        return None
    if not isinstance(value, bool):
        return f'{path}: expected a boolean'
    return None


def _enum(value, path: str, values: tuple, nullable: bool = False) -> str | None:
    if value is None and nullable:
        return None
    if not isinstance(value, str) or value not in values:
        return f'{path}: expected one of {", ".join(values)}'
    return None


def _text(value, path: str, nullable: bool = False, maxlen: int = _TEXT_MAX, pattern=None) -> str | None:
    if value is None and nullable:
        return None
    if not isinstance(value, str) or not value or len(value) > maxlen:
        return f'{path}: expected a string of 1..{maxlen} characters'
    if pattern is not None and not pattern.fullmatch(value):
        return f'{path}: invalid value'
    return None


def _keys(obj, path: str, expected: tuple) -> list[str]:
    if not isinstance(obj, dict):
        return [f'{path}: expected an object']
    errors = [f'{path}.{key}: missing' for key in expected if key not in obj]
    errors += [f'{path}.{key}: unknown field' for key in obj if key not in expected]
    return errors


def _add(errors: list[str], result: str | None) -> None:
    if result:
        errors.append(result)


def _validate_hardware(hw, errors: list[str]) -> None:
    errors.extend(_keys(hw, 'hardware', _HARDWARE))
    if not isinstance(hw, dict):
        return
    _add(errors, _enum(hw.get('board'), 'hardware.board', BOARDS))
    _add(errors, _enum(hw.get('arch'), 'hardware.arch', ARCHS))
    _add(errors, _num(hw.get('cpu_cores'), 'hardware.cpu_cores', 1, 1024, integer=True))
    _add(errors, _text(hw.get('cpu_name'), 'hardware.cpu_name', nullable=True))
    _add(errors, _num(hw.get('ram_mb'), 'hardware.ram_mb', 0, 1_048_576, nullable=True, integer=True))
    _add(errors, _text(hw.get('gpu_driver'), 'hardware.gpu_driver', nullable=True, maxlen=32, pattern=_NAME_RE))
    _add(errors, _text(hw.get('machine'), 'hardware.machine', nullable=True))


def _validate_output(out, errors: list[str]) -> None:
    errors.extend(_keys(out, 'output', _OUTPUT))
    if not isinstance(out, dict):
        return
    _add(errors, _bool(out.get('present'), 'output.present'))
    _add(errors, _num(out.get('width'), 'output.width', 1, 16384, nullable=True, integer=True))
    _add(errors, _num(out.get('height'), 'output.height', 1, 16384, nullable=True, integer=True))
    _add(errors, _num(out.get('refresh_hz'), 'output.refresh_hz', 0.001, 1000, nullable=True))
    _add(errors, _num(out.get('transform'), 'output.transform', 0, 7, nullable=True, integer=True))
    if out.get('present') is True and (out.get('width') is None or out.get('height') is None):
        errors.append('output: present without width and height')
    modes = out.get('modes')
    if not isinstance(modes, list):
        errors.append('output.modes: expected a list')
        return
    if len(modes) > MAX_MODES:
        errors.append(f'output.modes: more than {MAX_MODES} entries')
    for i, mode in enumerate(modes[:MAX_MODES]):
        path = f'output.modes[{i}]'
        errors.extend(_keys(mode, path, _MODE))
        if not isinstance(mode, dict):
            continue
        _add(errors, _num(mode.get('width'), f'{path}.width', 1, 16384, integer=True))
        _add(errors, _num(mode.get('height'), f'{path}.height', 1, 16384, integer=True))
        _add(errors, _num(mode.get('refresh_hz'), f'{path}.refresh_hz', 0.001, 1000, nullable=True))
        _add(errors, _bool(mode.get('current'), f'{path}.current'))


def _validate_test(test, index: int, errors: list[str]) -> None:
    path = f'tests[{index}]'
    errors.extend(_keys(test, path, _TEST))
    if not isinstance(test, dict):
        return
    _add(errors, _enum(test.get('id'), f'{path}.id', TEST_IDS))
    _add(errors, _enum(test.get('group'), f'{path}.group', GROUPS))
    if test.get('id') in TEST_GROUP and test.get('group') != TEST_GROUP[test['id']]:
        errors.append(f'{path}.group: does not match the test id')
    _add(errors, _enum(test.get('status'), f'{path}.status', TEST_STATUS))
    _add(errors, _enum(test.get('reason'), f'{path}.reason', TEST_REASONS, nullable=True))
    _add(errors, _num(test.get('seconds'), f'{path}.seconds', 0, 3600))
    metrics = test.get('metrics')
    if not isinstance(metrics, dict):
        errors.append(f'{path}.metrics: expected an object')
    else:
        for name, value in metrics.items():
            if name not in METRICS:
                errors.append(f'{path}.metrics.{name}: unknown metric')
                continue
            kind, low, high = METRICS[name]
            _add(errors, _num(value, f'{path}.metrics.{name}', low, high, nullable=True, integer=kind == 'int'))
    _add(errors, _enum(test.get('path'), f'{path}.path', PATHS, nullable=True))
    _add(errors, _enum(test.get('verdict'), f'{path}.verdict', VERDICTS, nullable=True))
    reference = test.get('reference')
    if reference is not None:
        errors.extend(_keys(reference, f'{path}.reference', _REFERENCE))
        if isinstance(reference, dict):
            _add(errors, _enum(reference.get('verdict'), f'{path}.reference.verdict', VERDICTS))
            _add(errors, _num(reference.get('fps'), f'{path}.reference.fps', 0, 1000, nullable=True))
            _add(errors, _num(reference.get('cpu_cores'), f'{path}.reference.cpu_cores', 0, 1024, nullable=True))
            _add(errors, _enum(reference.get('compare'), f'{path}.reference.compare', COMPARE))


def validate_report(report) -> list[str]:
    """Error strings for a report; an empty list means the report is valid."""
    errors = _keys(report, 'report', _TOP)
    if not isinstance(report, dict):
        return errors
    if report.get('schema') != SCHEMA_VERSION or isinstance(report.get('schema'), bool):
        errors.append(f'schema: expected {SCHEMA_VERSION}')
    if report.get('kind') != KIND:
        errors.append(f'kind: expected {KIND}')
    _add(errors, _text(report.get('id'), 'id', maxlen=16, pattern=_ID_RE))
    _add(errors, _text(report.get('started'), 'started', maxlen=20, pattern=_TIME_RE))
    try:
        started = datetime.strptime(report['started'], '%Y-%m-%dT%H:%M:%SZ')
    except (KeyError, TypeError, ValueError):
        pass
    else:
        if report.get('id') != started.strftime('%Y%m%dT%H%M%SZ'):
            errors.append('id: does not match started')
    _add(errors, _text(report.get('version'), 'version', maxlen=64))
    _add(errors, _enum(report.get('state'), 'state', STATES))
    _add(errors, _enum(report.get('reason'), 'reason', STATE_REASONS, nullable=True))
    _add(errors, _num(report.get('duration_s'), 'duration_s', 0, 86400))
    _add(errors, _num(report.get('budget_s'), 'budget_s', MIN_BUDGET_S, MAX_BUDGET_S, integer=True))

    _validate_hardware(report.get('hardware'), errors)
    _validate_output(report.get('output'), errors)

    idle = report.get('idle')
    errors.extend(_keys(idle, 'idle', _IDLE))
    if isinstance(idle, dict):
        _add(errors, _num(idle.get('cpu_cores'), 'idle.cpu_cores', 0, 1024, nullable=True))
        _add(errors, _num(idle.get('temp_c'), 'idle.temp_c', -40, 150, nullable=True))

    thermal = report.get('thermal')
    errors.extend(_keys(thermal, 'thermal', _THERMAL))
    if isinstance(thermal, dict):
        _add(errors, _num(thermal.get('start_c'), 'thermal.start_c', -40, 150, nullable=True))
        _add(errors, _num(thermal.get('max_c'), 'thermal.max_c', -40, 150, nullable=True))
        _add(errors, _bool(thermal.get('throttled'), 'thermal.throttled', nullable=True))
        _add(errors, _bool(thermal.get('undervoltage'), 'thermal.undervoltage', nullable=True))

    tests = report.get('tests')
    if not isinstance(tests, list):
        errors.append('tests: expected a list')
    else:
        if len(tests) > len(TEST_IDS):
            errors.append(f'tests: more than {len(TEST_IDS)} entries')
        seen = set()
        for index, test in enumerate(tests):
            _validate_test(test, index, errors)
            test_id = test.get('id') if isinstance(test, dict) else None
            if test_id in seen:
                errors.append(f'tests[{index}].id: duplicate {test_id}')
            seen.add(test_id)

    summary = report.get('summary')
    errors.extend(_keys(summary, 'summary', _SUMMARY))
    if isinstance(summary, dict):
        for key in ('smooth', 'marginal', 'not_recommended', 'skipped'):
            _add(errors, _num(summary.get(key), f'summary.{key}', 0, 1000, integer=True))
        lines = summary.get('lines')
        if not isinstance(lines, list) or len(lines) > _MAX_LINES:
            errors.append(f'summary.lines: expected a list of at most {_MAX_LINES} strings')
        else:
            for i, line in enumerate(lines):
                _add(errors, _text(line, f'summary.lines[{i}]', maxlen=_LINE_MAX))
    return errors


def new_report(started: datetime, version: str, hardware: dict, output: dict, budget_s: int) -> dict:
    """A report skeleton. It is failed/error until the job fills it in and sets the final state."""
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    started = started.astimezone(timezone.utc)
    return {
        'schema': SCHEMA_VERSION,
        'kind': KIND,
        'id': started.strftime('%Y%m%dT%H%M%SZ'),
        'started': started.strftime('%Y-%m-%dT%H:%M:%SZ'),
        'version': version,
        'state': 'failed',
        'reason': 'error',
        'duration_s': 0.0,
        'budget_s': budget_s,
        'hardware': hardware,
        'output': output,
        'idle': {'cpu_cores': None, 'temp_c': None},
        'thermal': {'start_c': None, 'max_c': None, 'throttled': None, 'undervoltage': None},
        'tests': [],
        'summary': {'smooth': 0, 'marginal': 0, 'not_recommended': 0, 'skipped': 0, 'lines': []},
    }
