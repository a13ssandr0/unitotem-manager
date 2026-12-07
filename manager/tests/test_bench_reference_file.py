"""resources/bench-reference.json: schema, board list, known test ids, verdict enums, finite positive numbers.

Reads the shipped file only (no write, no system path). TEST_IDS is imported once utils/bench/schema.py exists; the import
is polled every 60 s for at most 20 minutes.
"""
import json
import math
import time
from pathlib import Path

import pytest

REFERENCE = Path(__file__).resolve().parent.parent / 'resources' / 'bench-reference.json'
BOARDS = ('pi3', 'pi4', 'pi5', 'pc')
VERDICTS = ('smooth', 'marginal', 'not_recommended')
PATHS = ('v4l2', 'vaapi', 'drm', 'software', 'unknown')
NUMBER_KEYS = ('fps', 'cpu_cores')


def _test_ids():
    deadline = time.monotonic() + 20 * 60
    while True:
        try:
            from utils.bench.schema import TEST_IDS
            return TEST_IDS
        except ImportError:
            if time.monotonic() >= deadline:
                pytest.fail('utils/bench/schema.py with TEST_IDS does not exist after 20 minutes')
            time.sleep(60)


@pytest.fixture(scope='module')
def reference():
    with REFERENCE.open(encoding='utf-8') as f:
        return json.load(f)


def test_schema_and_boards(reference):
    assert reference['schema'] == 1
    assert set(reference['boards']) == set(BOARDS)
    for name, board in reference['boards'].items():
        assert isinstance(board['label'], str) and board['label'], name
        assert isinstance(board['source'], str) and board['source'], name
        assert isinstance(board['tests'], dict), name


def test_pc_figures_are_vaapi_measurements(reference):
    tests = reference['boards']['pc']['tests']
    assert tests and reference['boards']['pc']['output'] == '1920x1080'
    assert all(t['verdict'] in ('smooth', 'marginal', 'not_recommended') for t in tests.values())
    assert all(t['path'] == 'vaapi' for name, t in tests.items() if name.startswith('video.'))


def test_every_key_is_a_known_test_id(reference):
    known = set(_test_ids())
    for name, board in reference['boards'].items():
        unknown = set(board['tests']) - known
        assert not unknown, f'{name}: unknown test ids {sorted(unknown)}'


def test_verdicts_and_numbers(reference):
    for name, board in reference['boards'].items():
        for test_id, entry in board['tests'].items():
            where = f'{name}/{test_id}'
            assert entry['verdict'] in VERDICTS, where
            for key in NUMBER_KEYS:
                if key in entry:
                    value = entry[key]
                    assert isinstance(value, (int, float)) and not isinstance(value, bool), where
                    assert math.isfinite(value) and value > 0, where
            if 'path' in entry:
                assert entry['path'] in PATHS, where
