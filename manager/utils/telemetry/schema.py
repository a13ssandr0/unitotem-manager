"""
The telemetry payload: every field that can leave the node, with its validator.

Standard library only: the node and the reference receiver (tools/telemetry-server) use the same file. A payload is
built from the allow-list below by a serialiser (never by string formatting) and checked again, field by field, before
it is sent and when it is received. A field that is not listed here cannot be sent.
"""
from __future__ import annotations

import json
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional

SCHEMA = 1
MAX_BYTES = 2048
MAX_ERRORS = 10

ARCHITECTURES = ('amd64', 'arm64')
WEEK_RE = re.compile(r'20[0-9]{2}-W(?:0[1-9]|[1-4][0-9]|5[0-3])')
VERSION_RE = re.compile(r'[0-9]{4}\.[0-9]{2}(?:\.[0-9]+)?(?:~[a-z]+[0-9]+)?')
BUILD_RE = re.compile(r'20[0-9]{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01])')
HARDWARE_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9 .+-]{0,39}')
OS_RE = re.compile(r'[0-9]{1,3}')
KERNEL_RE = re.compile(r'[0-9]{1,2}\.[0-9]{1,3}')
ERROR_CLASS_RE = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,63}')
ERROR_WHERE_RE = re.compile(r'[0-9a-f]{16}')

# The optional benchmark report: numbers only, each inside its range.
BENCHMARK_MAX = 100000.0
BENCHMARK_FIELDS = (
    'decode_h264_fps', 'decode_hevc_fps', 'decode_vp9_fps', 'decode_av1_fps',
    'render_fps', 'decode_score', 'render_score',
)

REQUIRED = ('schema', 'week', 'version', 'build', 'arch', 'hardware', 'os', 'kernel')
OPTIONAL = ('errors', 'benchmark')


def _text(value: Any, pattern: re.Pattern, what: str) -> str:
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise ValueError(f'{what} is not acceptable')
    return value


def _number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f'{what} is not a number')
    if not math.isfinite(value) or not 0 <= value <= BENCHMARK_MAX:
        raise ValueError(f'{what} is out of range')
    return round(float(value), 2)


def benchmark(raw: Any) -> dict[str, float]:
    """A benchmark report: a non-empty object of the listed fields, numbers only. Anything else is refused."""
    if not isinstance(raw, Mapping) or not raw:
        raise ValueError('The benchmark is not an object of numbers')
    unknown = [key for key in raw if key not in BENCHMARK_FIELDS]
    if unknown:
        raise ValueError('The benchmark has a field that is not in the list')
    return {key: _number(raw[key], key) for key in BENCHMARK_FIELDS if key in raw}


def error_entry(raw: Any) -> dict[str, str]:
    """An error signature: the exception class and the hash of its code location. No message text exists."""
    if not isinstance(raw, Mapping) or set(raw) != {'class', 'where'}:
        raise ValueError('An error entry is not a class and a location')
    return {'class': _text(raw['class'], ERROR_CLASS_RE, 'The error class'),
            'where': _text(raw['where'], ERROR_WHERE_RE, 'The error location')}


def build(facts: Mapping[str, Any], week: str, errors: Optional[list] = None, bench: Optional[Mapping] = None) -> dict:
    """The payload for `facts`, taking only the allow-listed fields; a bad value raises ValueError."""
    payload: dict[str, Any] = {
        'schema': SCHEMA,
        'week': _text(week, WEEK_RE, 'The week'),
        'version': _text(facts.get('version'), VERSION_RE, 'The version'),
        'build': _text(facts.get('build'), BUILD_RE, 'The build'),
        'arch': facts.get('arch'),
        'hardware': _text(facts.get('hardware'), HARDWARE_RE, 'The hardware class'),
        'os': _text(facts.get('os'), OS_RE, 'The system version'),
        'kernel': _text(facts.get('kernel'), KERNEL_RE, 'The kernel version'),
    }
    if payload['arch'] not in ARCHITECTURES:
        raise ValueError('The architecture is not acceptable')
    if errors:
        payload['errors'] = [error_entry(e) for e in errors[:MAX_ERRORS]]
    if bench:
        payload['benchmark'] = benchmark(bench)
    return payload


def validate(payload: Any) -> dict:
    """Strict check of a payload (on send and on receipt): exactly the allow-listed keys, each value valid."""
    if not isinstance(payload, Mapping):
        raise ValueError('The payload is not an object')
    keys = set(payload)
    if not set(REQUIRED) <= keys or keys - set(REQUIRED) - set(OPTIONAL):
        raise ValueError('The payload has missing or unknown fields')
    if payload['schema'] != SCHEMA or isinstance(payload['schema'], bool):
        raise ValueError('The schema version is not supported')
    errors = payload.get('errors')
    if errors is not None and (not isinstance(errors, list) or len(errors) > MAX_ERRORS):
        raise ValueError('The error list is not acceptable')
    if 'errors' in payload and not errors or 'benchmark' in payload and not payload['benchmark']:
        raise ValueError('An optional field is present but empty')
    return build(payload, payload['week'], errors, payload.get('benchmark'))


def dumps(payload: Mapping) -> bytes:
    """The bytes that are sent: validated, compact, sorted, ASCII, never above MAX_BYTES."""
    data = json.dumps(validate(payload), sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')
    if len(data) > MAX_BYTES:
        raise ValueError('The payload is too large')
    return data


def loads(data: bytes) -> dict:
    """Parse and validate received bytes (size first, then JSON, then the allow-list)."""
    if len(data) > MAX_BYTES:
        raise ValueError('The payload is too large')
    try:
        raw = json.loads(data.decode('ascii'))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError('The payload is not JSON') from exc
    return validate(raw)


def iso_week(epoch: float) -> str:
    """The ISO week (UTC) of a moment, as 2026-W49."""
    year, week, _ = datetime.fromtimestamp(epoch, timezone.utc).isocalendar()
    return f'{year:04d}-W{week:02d}'


def week_start(epoch: float) -> float:
    """Monday 00:00 UTC of the week that holds `epoch`."""
    moment = datetime.fromtimestamp(epoch, timezone.utc)
    monday = (moment - timedelta(days=moment.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return monday.timestamp()
