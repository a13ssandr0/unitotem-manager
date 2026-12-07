"""The reference receiver (tools/telemetry-server): validation, counters, k-anonymity, rate limit, no address kept. The
database is in a temp folder and the HTTP server listens on a loopback port of its own."""
import http.client
import importlib.util
import json
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[2] / 'tools' / 'telemetry-server'
sys.path.insert(0, str(TOOL))
try:
    _spec = importlib.util.spec_from_file_location('telemetry_server_under_test', TOOL / 'server.py')
    server = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(server)
finally:
    sys.path.remove(str(TOOL))
schema = server.schema

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc).timestamp()
FACTS = {'version': '2026.12.1', 'build': '2026-12-01', 'arch': 'amd64', 'hardware': 'Intel Core gen 11',
         'os': '13', 'kernel': '6.12'}


def report(**over):
    return schema.build({**FACTS, **{k: v for k, v in over.items() if k in FACTS}}, over.get('week', '2026-W49'),
                        over.get('errors'), over.get('bench'))


@pytest.fixture
def store(tmp_path):
    return server.Store(str(tmp_path / 'c.sqlite3'), clock=lambda: NOW)


@pytest.fixture
def live(store):
    httpd = server.ThreadingHTTPServer(('127.0.0.1', 0), server.make_handler(store, server.Bucket(rate=0.0001, burst=200)))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def call(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
    conn.request(method, path, body=body, headers=headers or {})
    response = conn.getresponse()
    data = response.read()
    conn.close()
    return response.status, data


def post(port, payload, **headers):
    body = payload if isinstance(payload, bytes) else schema.dumps(payload)
    return call(port, 'POST', '/v1/report', body, {'Content-Type': 'application/json', **headers})[0]


def test_the_receiver_validates_with_the_clients_schema():
    assert (TOOL / 'schema.py').read_bytes() == (Path(schema.__file__)).read_bytes()


def test_a_valid_report_is_counted_and_stores_nothing_else(store, live):
    assert post(live, report(errors=[{'class': 'KeyError', 'where': '0123456789abcdef'}], bench={'render_fps': 60})) == 204
    tables = {r[0] for r in store.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == {'cells', 'errors', 'bench'}
    assert store.db.execute('SELECT * FROM cells').fetchall() == [('2026-W49', '2026.12.1', 'amd64', 'Intel Core gen 11', 1)]
    columns = {c[1] for t in tables for c in store.db.execute(f'PRAGMA table_info({t})')}
    assert columns.isdisjoint({'ip', 'addr', 'build', 'kernel', 'os', 'time', 'timestamp', 'id'})


@pytest.mark.parametrize('mutate', [
    lambda p: {**p, 'hostname': 'box'}, lambda p: {**p, 'week': '2026-W99'}, lambda p: {**p, 'arch': 'mips'},
    lambda p: {**p, 'errors': [{'class': 'E', 'where': '0123456789abcdef', 'message': 'x'}]},
    lambda p: {**p, 'benchmark': {'render_fps': 'fast'}}, lambda p: [p],
])
def test_an_invalid_report_is_refused_and_not_counted(store, live, mutate):
    body = json.dumps(mutate(report())).encode()
    assert post(live, body) == 400
    assert store.db.execute('SELECT COUNT(*) FROM cells').fetchone() == (0,)


def test_wrong_method_path_type_and_size(live):
    assert call(live, 'GET', '/v1/report')[0] == 404
    assert call(live, 'POST', '/v1/other', b'{}', {'Content-Type': 'application/json'})[0] == 404
    assert call(live, 'POST', '/v1/report', b'{}', {'Content-Type': 'text/plain'})[0] == 415
    assert post(live, b'x' * (schema.MAX_BYTES + 1)) == 413
    assert call(live, 'POST', '/v1/report', None, {'Content-Type': 'application/json'})[0] in (411, 413)


def test_a_week_far_from_now_is_refused(store, live):
    assert post(live, report(week='2026-W40')) == 400
    assert post(live, report(week='2026-W50')) == 204          # the next week: a clock a little ahead


def test_global_rate_limit():
    bucket = server.Bucket(rate=1, burst=3, clock=iter([0, 0, 0, 0, 0, 0.5, 2.5]).__next__)
    assert [bucket.allow() for _ in range(4)] == [True, True, True, False]
    assert bucket.allow() is False                                # 0.5 s later: half a token
    assert bucket.allow() is True


def test_the_server_answers_429_when_the_bucket_is_empty(store):
    httpd = server.ThreadingHTTPServer(('127.0.0.1', 0), server.make_handler(store, server.Bucket(rate=0.0001, burst=1)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        port = httpd.server_address[1]
        assert [post(port, report()) for _ in range(2)] == [204, 429]
    finally:
        httpd.shutdown()
        httpd.server_close()


def fill(store, count, **over):
    for _ in range(count):
        store.add(report(**over))


def test_cells_below_k_are_merged_into_other(store):
    fill(store, 12, hardware='Raspberry Pi 4')
    fill(store, 4, hardware='Raspberry Pi 5')
    fill(store, 3, hardware='Raspberry Pi 3')
    fill(store, 5, version='2026.12.2')
    out = store.stats('2026-W49')['reports']
    assert {'version': '2026.12.1', 'arch': 'amd64', 'hardware': 'Raspberry Pi 4', 'n': 12} in out
    assert {'version': 'other', 'arch': 'other', 'hardware': 'other', 'n': 12} in out        # 4 + 3 + 5
    assert all(cell['n'] >= server.K for cell in out)


def test_other_is_not_published_below_k(store):
    fill(store, 12, hardware='Raspberry Pi 4')
    fill(store, 3, hardware='Raspberry Pi 5')
    out = store.stats('2026-W49')['reports']
    assert out == [{'version': '2026.12.1', 'arch': 'amd64', 'hardware': 'Raspberry Pi 4', 'n': 12}]


def test_exactly_k_is_published(store):
    fill(store, server.K)
    assert store.stats('2026-W49')['reports'][0]['n'] == server.K
    fresh = server.Store(':memory:', clock=lambda: NOW)
    fill(fresh, server.K - 1)
    assert fresh.stats('2026-W49')['reports'] == []


def test_errors_and_benchmarks_follow_the_same_threshold(store):
    for _ in range(11):
        store.add(report(errors=[{'class': 'KeyError', 'where': '0123456789abcdef'}], bench={'render_fps': 50}))
    store.add(report(errors=[{'class': 'OSError', 'where': 'fedcba9876543210'}], bench={'decode_score': 7}))
    stats = store.stats('2026-W49')
    assert [e['class'] for e in stats['errors']] == ['KeyError']
    assert stats['benchmark'] == [{'hardware': 'Intel Core gen 11', 'field': 'render_fps', 'n': 11, 'mean': 50.0}]


def test_stats_endpoint_validates_the_week(store, live):
    fill(store, 11)
    status, body = call(live, 'GET', '/v1/stats?week=2026-W49')
    assert status == 200 and json.loads(body)['reports'][0]['n'] == 11
    assert call(live, 'GET', '/v1/stats?week=x')[0] == 400
    assert call(live, 'GET', '/v1/stats')[0] == 400
    assert call(live, 'GET', "/v1/stats?week=2026-W49%27;%20DROP%20TABLE%20cells;--")[0] == 400
    assert store.db.execute('SELECT COUNT(*) FROM cells').fetchone()[0] == 1


def test_no_access_log_is_written(live, capsys):
    post(live, report())
    out = capsys.readouterr()
    assert out.out == '' and out.err == ''


def test_the_client_sender_talks_to_the_receiver(store, live):
    from utils.telemetry import service
    assert service.post(f'http://127.0.0.1:{live}/v1/report', schema.dumps(report())) is True
    assert store.db.execute('SELECT n FROM cells').fetchone() == (1,)
    assert service.post(f'http://127.0.0.1:{live}/v1/nothing', schema.dumps(report())) is False      # 404
    assert service.post('http://127.0.0.1:9/v1/report', b'{}') is False                              # nobody listens
