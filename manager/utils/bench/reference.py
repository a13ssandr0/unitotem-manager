"""The reference table of tested boards (resources/bench-reference.json), read-only at run time.

A missing or invalid file gives an empty table: reports then carry a null reference, never an error.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

from loguru import logger

from utils.bench.schema import PATHS, SCHEMA_VERSION, TEST_IDS, VERDICTS

DEFAULT_PATH = Path('/usr/share/unitotem-manager/resources/bench-reference.json')
ENV_OVERRIDE = 'UNITOTEM_BENCH_REFERENCE'
REFERENCE_BOARDS = ('pi3', 'pi4', 'pi5', 'pc')


def default_path() -> Path:
    return Path(os.environ.get(ENV_OVERRIDE) or DEFAULT_PATH)


def empty_reference() -> dict:
    return {'schema': SCHEMA_VERSION, 'boards': {}}


def _number(value, low: float, high: float) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and low <= value <= high


def validate_reference(data) -> list[str]:
    """Error strings for a reference table; an empty list means it is valid."""
    if not isinstance(data, dict):
        return ['reference: expected an object']
    errors = []
    if data.get('schema') != SCHEMA_VERSION or isinstance(data.get('schema'), bool):
        errors.append(f'schema: expected {SCHEMA_VERSION}')
    boards = data.get('boards')
    if not isinstance(boards, dict):
        return errors + ['boards: expected an object']
    for board, entry in boards.items():
        base = f'boards.{board}'
        if board not in REFERENCE_BOARDS:
            errors.append(f'{base}: unknown board')
            continue
        if not isinstance(entry, dict):
            errors.append(f'{base}: expected an object')
            continue
        tests = entry.get('tests')
        if not isinstance(tests, dict):
            errors.append(f'{base}.tests: expected an object')
            continue
        for test_id, values in tests.items():
            path = f'{base}.tests.{test_id}'
            if test_id not in TEST_IDS:
                errors.append(f'{path}: unknown test id')
                continue
            if not isinstance(values, dict):
                errors.append(f'{path}: expected an object')
                continue
            if values.get('verdict') not in VERDICTS:
                errors.append(f'{path}.verdict: invalid')
            if 'fps' in values and not _number(values['fps'], 0, 1000):
                errors.append(f'{path}.fps: invalid')
            if 'cpu_cores' in values and not _number(values['cpu_cores'], 0, 1024):
                errors.append(f'{path}.cpu_cores: invalid')
            if 'path' in values and values['path'] not in PATHS:
                errors.append(f'{path}.path: invalid')
    return errors


def load_reference(path: Path | str | None = None) -> dict:
    """The table at `path` (default: the installed file or the environment override)."""
    target = Path(path) if path is not None else default_path()
    try:
        text = target.read_text(encoding='utf-8')
    except FileNotFoundError:
        return empty_reference()
    except OSError as exc:
        logger.warning(f'benchmark reference unreadable: {exc}')
        return empty_reference()
    try:
        data = json.loads(text)
    except ValueError as exc:
        logger.warning(f'benchmark reference is not JSON: {exc}')
        return empty_reference()
    errors = validate_reference(data)
    if errors:
        logger.warning(f'benchmark reference invalid: {errors[0]}')
        return empty_reference()
    return data


def reference_for(board: str, reference: dict | None = None) -> dict | None:
    """The table entry of a board: pi3, pi4, pi5 or pc. Other boards (unknown) have none."""
    if board not in REFERENCE_BOARDS:
        return None
    table = reference if reference is not None else load_reference()
    return table.get('boards', {}).get(board)


def reference_test(board: str, test_id: str, reference: dict | None = None) -> dict | None:
    """The reference entry of one test on a board, or None."""
    entry = reference_for(board, reference)
    if not entry:
        return None
    return entry.get('tests', {}).get(test_id)
