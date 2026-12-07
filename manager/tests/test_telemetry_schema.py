"""The telemetry allow-list: what can be built, what is refused, and the hardware class of a machine. Pure functions."""
import copy
import json
from datetime import datetime, timezone

import pytest

from utils.telemetry import facts, schema

def utc(*args):
    return datetime(*args, tzinfo=timezone.utc).timestamp()


FACTS = {'version': '2026.12.1', 'build': '2026-12-01', 'arch': 'arm64', 'hardware': 'Raspberry Pi 4',
         'os': '13', 'kernel': '6.12'}


def payload(**extra):
    return schema.build(FACTS, '2026-W49', **extra)


def test_build_takes_only_the_listed_fields():
    out = schema.build({**FACTS, 'hostname': 'box', 'ip': '192.0.2.1', 'machine_id': 'abc'}, '2026-W49')
    assert set(out) == set(schema.REQUIRED)
    assert out['schema'] == 1 and out['week'] == '2026-W49'


def test_dumps_is_compact_sorted_ascii():
    text = schema.dumps(payload()).decode()
    assert text == json.dumps(json.loads(text), sort_keys=True, separators=(',', ':'))


@pytest.mark.parametrize('field,value', [
    ('version', 'development'), ('version', '2026.12.1; rm'), ('build', '2026-13-01'), ('arch', 'riscv'),
    ('hardware', 'x' * 41), ('hardware', 'pi\nfour'), ('os', 'thirteen'), ('kernel', '6'),
])
def test_a_bad_fact_is_refused(field, value):
    with pytest.raises(ValueError):
        schema.build({**FACTS, field: value}, '2026-W49')


@pytest.mark.parametrize('week', ['2026-W00', '2026-W54', '2026-49', '26-W49', '2026-W49\n'])
def test_a_bad_week_is_refused(week):
    with pytest.raises(ValueError):
        schema.build(FACTS, week)


def test_validate_refuses_unknown_missing_and_empty_optional_fields():
    good = payload()
    schema.validate(good)
    for bad in (good | {'hostname': 'box'}, {k: v for k, v in good.items() if k != 'arch'},
                good | {'errors': []}, good | {'benchmark': {}}, good | {'schema': True}, good | {'schema': 2}, [], 'x'):
        with pytest.raises(ValueError):
            schema.validate(bad)


def test_error_entries_carry_a_class_and_a_hash_only():
    out = payload(errors=[{'class': 'KeyError', 'where': '0123456789abcdef'}])
    assert out['errors'] == [{'class': 'KeyError', 'where': '0123456789abcdef'}]
    for bad in ({'class': 'KeyError', 'where': '0123456789abcdef', 'message': 'secret'},
                {'class': 'KeyError', 'where': '/etc/passwd'}, {'class': 'Key Error', 'where': '0123456789abcdef'},
                {'class': 'KeyError'}):
        with pytest.raises(ValueError):
            payload(errors=[bad])


def test_errors_are_capped():
    entries = [{'class': 'E', 'where': f'{i:016x}'} for i in range(30)]
    assert len(payload(errors=entries)['errors']) == schema.MAX_ERRORS


def test_benchmark_is_numbers_only_inside_ranges():
    assert schema.benchmark({'render_fps': 59.999, 'decode_score': 12}) == {'render_fps': 60.0, 'decode_score': 12.0}
    for bad in ({'render_fps': '60'}, {'render_fps': True}, {'render_fps': float('nan')}, {'render_fps': float('inf')},
                {'render_fps': -1}, {'render_fps': 1e6}, {'cpu_model': 1}, {}, [1], None, {'render_fps': None}):
        with pytest.raises(ValueError):
            schema.benchmark(bad)


def test_size_limit_applies_on_send_and_receipt():
    with pytest.raises(ValueError):
        schema.loads(b' ' * (schema.MAX_BYTES + 1))
    assert len(schema.dumps(payload(errors=[{'class': 'E' * 64, 'where': f'{i:016x}'} for i in range(10)],
                                    bench={k: 99999.99 for k in schema.BENCHMARK_FIELDS}))) <= schema.MAX_BYTES


def test_loads_refuses_non_ascii_and_non_json():
    for raw in (b'\xff', b'{', '{"a":"é"}'.encode(), b'[]'):
        with pytest.raises(ValueError):
            schema.loads(raw)
    assert schema.loads(schema.dumps(payload())) == payload()


def test_weeks_are_iso_and_utc():
    assert schema.iso_week(1796515200) == '2026-W49'        # Sun 2026-12-06 00:00 UTC
    assert schema.iso_week(1796515200 + 86400) == '2026-W50'
    assert schema.week_start(1796515200 + 86400) == 1796515200 + 86400
    assert schema.week_start(1796515200) == 1796515200 - 6 * 86400
    assert schema.iso_week(utc(2026, 12, 27, 23, 59, 59)) == '2026-W52'     # Sunday
    assert schema.iso_week(utc(2026, 12, 28)) == '2026-W53'                 # 2026 has 53 ISO weeks
    assert schema.iso_week(utc(2027, 1, 3, 23, 59)) == '2026-W53'
    assert schema.iso_week(utc(2027, 1, 4)) == '2027-W01'


@pytest.mark.parametrize('model,cpu,expected', [
    ('Raspberry Pi 4 Model B Rev 1.4', None, 'Raspberry Pi 4'),
    ('Raspberry Pi 5 Model B Rev 1.0', None, 'Raspberry Pi 5'),
    ('Raspberry Pi 3 Model B Rev 1.2', None, 'Raspberry Pi 3'),
    ('Raspberry Pi Zero 2 W Rev 1.0', None, 'Raspberry Pi Zero'),
    (None, '11th Gen Intel Core i7-1165G7 @ 2.80GHz', 'Intel Core gen 11'),
    (None, 'Intel Core i7-8700 CPU @ 3.20GHz', 'Intel Core gen 8'),
    (None, 'Intel Core i5-13400', 'Intel Core gen 13'),
    (None, 'Intel Core Ultra 7 155H', 'Intel Core Ultra'),
    (None, 'Intel Celeron N4020', 'Intel Celeron'),
    (None, 'AMD Ryzen 5 5600X 6-Core Processor', 'AMD Ryzen 5000'),
    (None, 'AMD Ryzen 7 7840HS', 'AMD Ryzen 7000'),
    (None, 'AMD Athlon 3000G', 'AMD Athlon'),
    (None, 'Something else', 'Other'),
    (None, None, 'Other'),
])
def test_hardware_class_is_coarse(model, cpu, expected):
    got = facts.hardware_class(model, cpu)
    assert got == expected
    schema.build({**FACTS, 'hardware': got}, '2026-W49')            # and always acceptable to the schema


def test_gather_is_acceptable_to_the_schema(monkeypatch):
    from utils import release
    monkeypatch.setattr(release, 'version', lambda: '2026.12.1')
    schema.build(facts.gather(), '2026-W49')


def test_facts_contain_no_identifier():
    gathered = copy.deepcopy(facts.gather())
    assert set(gathered) == {'version', 'build', 'arch', 'hardware', 'os', 'kernel'}
