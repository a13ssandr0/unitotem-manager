"""The telemetry client: opt-in gating, the weekly schedule with a fake clock, rate limits, error signatures, the API and
the setup route. The sender is a fake and the settings live in a temp folder: nothing leaves the machine."""
import asyncio
import random
import sys
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import telemetry as telemetry_api
from utils import backup
from utils.models import telemetry as models
from utils.models.command_line import cmdargs
from utils.telemetry import errors, schema, service

FACTS = {'version': '2026.12.1', 'build': '2026-12-01', 'arch': 'amd64', 'hardware': 'Intel Core gen 11',
         'os': '13', 'kernel': '6.12'}
URL = 'https://stats.example.org/v1/report'
WED = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc).timestamp()        # ISO week 2026-W49


class Clock:
    def __init__(self, now=WED):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setitem(cmdargs.__dict__, 'users_file', tmp_path / 'users.json')
    sent = []
    clock = Clock()
    box = SimpleNamespace(sent=sent, clock=clock, url=URL, ok=True)

    def sender(url, body):
        sent.append((url, body))
        return box.ok

    box.settings = models.TelemetrySettings()
    box.t = service.Telemetry(box.settings, lambda: box.url, clock=clock, rng=random.Random(1),
                              facts=lambda: dict(FACTS), sender=sender)
    return box


def run(coro):
    return asyncio.run(coro)


# ── opt-in gating ───────────────────────────────────────────────────────────

def test_nothing_is_sent_before_share(env):
    assert env.settings.choice is None
    assert run(env.t.send()) is False
    run(env.t.set_choice(False))
    assert run(env.t.send()) is False
    assert env.sent == []


def test_nothing_is_sent_without_a_url(env):
    env.url = ''
    run(env.t.set_choice(True))
    assert env.t.status() == {'choice': True, 'configured': False}
    assert run(env.t.send()) is False and env.sent == []


@pytest.mark.parametrize('url', ['http://stats.example.org/x', 'ftp://stats.example.org', 'https://u:p@stats.example.org/',
                                 'https://stats.example.org/x?a=1', 'https://stats.example.org/#f', 'stats.example.org',
                                 'https://', 'https://stats.example.org:99999/', 'https://' + 'a' * 300 + '.org/'])
def test_unsafe_urls_are_refused(env, url):
    env.url = url
    run(env.t.set_choice(True))
    assert env.t.status()['configured'] is False
    assert run(env.t.send()) is False and env.sent == []


def test_http_is_accepted_for_this_machine_only():
    assert service.check_url('http://127.0.0.1:8080/r') and service.check_url('http://localhost/r')
    assert not service.check_url('http://192.0.2.1/r')


def test_turning_off_stops_at_once_and_forgets_what_waited(env):
    run(env.t.set_choice(True))
    assert env.t.record_error('KeyError', '0123456789abcdef') and env.t.set_benchmark({'render_fps': 60})
    run(env.t.set_choice(False))
    assert env.settings.errors == [] and env.settings.benchmark is None
    assert run(env.t.send()) is False and env.sent == []
    assert env.t.record_error('KeyError', 'fedcba9876543210') is False
    assert env.t.set_benchmark({'render_fps': 60}) is False


def test_choice_is_saved_and_reloaded(env):
    run(env.t.set_choice(True))
    assert models.TelemetrySettings.load().choice is True
    run(env.t.set_choice(None))
    assert models.TelemetrySettings.load().choice is None


def test_choice_change_calls_the_bound_callback(env):
    calls = []

    async def changed():
        calls.append(env.settings.choice)

    env.t.bind(changed)
    run(env.t.set_choice(True))
    run(env.t.set_choice(False))
    assert calls == [True, False]


# ── what is sent ────────────────────────────────────────────────────────────

def test_the_payload_shown_is_the_payload_sent(env):
    run(env.t.set_choice(True))
    env.t.record_error('ValueError', '0123456789abcdef')
    env.t.set_benchmark({'render_fps': 59.5})
    shown = schema.dumps(env.t.payload())
    assert run(env.t.send()) is True
    assert env.sent == [(URL, shown)]
    body = schema.loads(shown)
    assert body['week'] == '2026-W49' and body['errors'] == [{'class': 'ValueError', 'where': '0123456789abcdef'}]
    assert body['benchmark'] == {'render_fps': 59.5}


def test_a_report_has_no_identifier(env):
    run(env.t.set_choice(True))
    assert set(env.t.payload()) == set(schema.REQUIRED)


def test_success_records_only_the_week_and_clears_what_was_sent(env):
    run(env.t.set_choice(True))
    env.t.record_error('ValueError', '0123456789abcdef')
    env.t.set_benchmark({'render_fps': 59.5})
    assert run(env.t.send())
    assert env.settings.last_week == '2026-W49' and env.settings.errors == [] and env.settings.benchmark is None
    saved = models.TelemetrySettings.load()
    assert saved.last_week == '2026-W49' and saved.last_attempt == '2026-12-02'


def test_failure_keeps_what_waited_and_does_not_mark_the_week(env):
    env.ok = False
    run(env.t.set_choice(True))
    env.t.record_error('ValueError', '0123456789abcdef')
    assert run(env.t.send()) is False
    assert env.settings.last_week == '' and len(env.settings.errors) == 1


def test_a_sender_that_raises_is_silent(env):
    def boom(url, body):
        raise RuntimeError('network down')

    env.t._sender = boom
    run(env.t.set_choice(True))
    assert run(env.t.send()) is False


def test_never_retried_more_than_once_a_day(env):
    env.ok = False
    run(env.t.set_choice(True))
    assert run(env.t.send()) is False
    assert run(env.t.send()) is False and len(env.sent) == 1
    env.clock.now += 86400
    env.ok = True
    assert run(env.t.send()) is True and len(env.sent) == 2


def test_a_version_that_is_not_a_release_sends_nothing(env):
    env.t._facts = lambda: {**FACTS, 'version': 'development'}
    run(env.t.set_choice(True))
    assert run(env.t.send()) is False and env.sent == []


# ── errors ──────────────────────────────────────────────────────────────────

def test_error_signatures_are_deduplicated_and_capped(env):
    run(env.t.set_choice(True))
    assert env.t.record_error('KeyError', '0123456789abcdef') is True
    assert env.t.record_error('KeyError', '0123456789abcdef') is False
    for i in range(20):
        env.t.record_error('KeyError', f'{i + 100:016x}')
    assert len(env.settings.errors) == schema.MAX_ERRORS


def test_a_malformed_signature_is_dropped(env):
    run(env.t.set_choice(True))
    assert env.t.record_error('Key Error: secret', '0123456789abcdef') is False
    assert env.t.record_error('KeyError', 'a message with text') is False


def test_signature_has_class_and_hash_but_no_text(tmp_path):
    source = tmp_path / 'mod.py'
    source.write_text("def f():\n    raise ValueError('secret message 192.0.2.7')\n")
    sys.path.insert(0, str(tmp_path))
    try:
        import mod
        with pytest.raises(ValueError) as caught:
            mod.f()
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop('mod', None)
    cls, where = errors.signature(ValueError, caught.value.__traceback__, root=tmp_path)
    assert cls == 'ValueError' and len(where) == 16 and int(where, 16) >= 0
    assert 'secret' not in cls + where
    assert errors.signature(ValueError, caught.value.__traceback__, root=tmp_path / 'other') is None
    again = errors.signature(ValueError, caught.value.__traceback__, root=tmp_path)
    assert again == (cls, where)


def test_signature_differs_by_location(tmp_path):
    source = tmp_path / 'mod2.py'
    source.write_text("def a():\n    raise ValueError('x')\n\n\ndef b():\n    raise ValueError('x')\n")
    sys.path.insert(0, str(tmp_path))
    try:
        import mod2
        sigs = []
        for fn in (mod2.a, mod2.b):
            with pytest.raises(ValueError) as caught:
                fn()
            sigs.append(errors.signature(ValueError, caught.value.__traceback__, root=tmp_path))
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop('mod2', None)
    assert sigs[0] != sigs[1]


# ── schedule ────────────────────────────────────────────────────────────────

def test_an_unsent_week_is_planned_within_a_day(env):
    for seed in range(50):
        env.t._rng = random.Random(seed)
        due = env.t.plan(WED)
        assert WED + 60 <= due <= WED + 86400


def test_late_in_the_week_stays_inside_the_week(env):
    sunday = datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc).timestamp()
    for seed in range(20):
        env.t._rng = random.Random(seed)
        assert env.t.plan(sunday) < sunday + 3600


def test_a_sent_week_is_planned_in_the_next_week(env):
    env.settings.last_week = '2026-W49'
    start = schema.week_start(WED) + 7 * 86400
    dues = set()
    for seed in range(200):
        env.t._rng = random.Random(seed)
        due = env.t.plan(WED)
        assert start <= due < start + 7 * 86400
        dues.add(int(due))
    assert len(dues) > 150                  # random: devices spread over the week


def test_one_report_per_week_over_a_simulated_month(env):
    run(env.t.set_choice(True))
    weeks = []
    for _ in range(8):
        due = env.t.plan(env.clock.now)
        env.clock.now = due
        assert run(env.t.send())
        weeks.append(env.settings.last_week)
        env.clock.now += 1
    assert weeks == sorted(set(weeks)) and len(weeks) == 8


def test_run_waits_for_share_and_sends_after(env):
    async def scenario():
        stop = asyncio.Event()
        env.t._clock = time.time                    # the loop really sleeps: a real clock
        env.t.plan = lambda now: time.time() + 0.05
        task = asyncio.create_task(env.t.run(stop))
        await asyncio.sleep(0.2)
        assert env.sent == []                       # undecided: it only sleeps
        await env.t.set_choice(True)
        for _ in range(100):
            if env.sent:
                break
            await asyncio.sleep(0.02)
        assert len(env.sent) == 1
        stop.set()
        await asyncio.wait_for(task, 2)

    run(scenario())


def test_run_stops_when_turned_off_before_due(env):
    async def scenario():
        stop = asyncio.Event()
        await env.t.set_choice(True)
        env.t._clock = time.time
        env.t.plan = lambda now: time.time() + 0.3
        task = asyncio.create_task(env.t.run(stop))
        await asyncio.sleep(0.05)
        await env.t.set_choice(False)
        await asyncio.sleep(0.5)
        assert env.sent == []
        stop.set()
        await asyncio.wait_for(task, 2)

    run(scenario())


# ── API, setup route, backup ────────────────────────────────────────────────

@pytest.fixture
def api(env, monkeypatch):
    monkeypatch.setattr(telemetry_api, 'telemetry', env.t)
    monkeypatch.setattr(telemetry_api, 'user_manager', SimpleNamespace(admins=lambda: ['root']))
    return telemetry_api.Telemetry(None, None)


def test_changing_and_showing_are_administrator_only_the_state_is_open():
    for name in ('set_choice', 'payload'):
        assert not hasattr(getattr(telemetry_api.Telemetry, name), 'perms')     # no decorator: the default is admin
    assert telemetry_api.Telemetry.status.perms is None                          # every page may ask the state


def test_api_status_answers_the_caller(api):
    out = api.status()
    assert out.kwargs == {'choice': None, 'configured': True}


def test_a_change_is_pushed_to_the_administrators(env, monkeypatch):
    pushed = []

    class FakeWS:
        async def multicast(self, users, target, /, **kwargs):
            pushed.append((users, target, kwargs))

    import api.ws.endpoints as endpoints
    monkeypatch.setattr(endpoints, 'WS', FakeWS(), raising=False)
    monkeypatch.setattr(telemetry_api, 'telemetry', env.t)
    monkeypatch.setattr(telemetry_api, 'user_manager', SimpleNamespace(admins=lambda: ['root']))
    env.t.bind(telemetry_api.push_status)
    run(env.t.set_choice(True))
    assert pushed == [(['root'], 'Settings/Telemetry/status', {'choice': True, 'configured': True})]


def test_api_set_choice_and_payload(api, env):
    run(api.set_choice(True))
    assert env.settings.choice is True
    out = api.payload()
    assert schema.loads(out.kwargs['text'].encode()) and out.kwargs['problem'] is None
    env.t._facts = lambda: {**FACTS, 'version': 'development'}
    assert api.payload().kwargs['text'] is None


def test_setup_route_needs_an_administrator_session(env, monkeypatch):
    from routers import login, setup
    monkeypatch.setattr(telemetry_api, 'telemetry', env.t)
    monkeypatch.setattr(login, 'user_manager', SimpleNamespace(has_admin=lambda: True))
    app = FastAPI()
    app.add_exception_handler(login.NotAuthenticatedException, login.login_redirect)
    app.include_router(setup.router)
    client = TestClient(app, follow_redirects=False)
    r = client.post('/setup/telemetry', json={'share': True})
    assert r.status_code == 307 and r.headers['location'].startswith('/login') and env.settings.choice is None


def test_setup_route_sets_the_choice_for_an_administrator(env, monkeypatch):
    from routers import login, setup
    monkeypatch.setattr(telemetry_api, 'telemetry', env.t)
    app = FastAPI()
    app.include_router(setup.router)
    admin = SimpleNamespace(name='boss', has_perm=SimpleNamespace(admin=True))
    for route in app.routes:
        if getattr(route, 'path', '') == '/setup/telemetry':
            dep = route.dependant.dependencies[0].call
            app.dependency_overrides[dep] = lambda: admin
    client = TestClient(app)
    assert client.post('/setup/telemetry', json={'share': 'maybe'}).status_code == 422
    assert client.post('/setup/telemetry', json={'share': True}).json() == {'ok': True}
    assert env.settings.choice is True
    assert client.post('/setup/telemetry', json={'share': False}).status_code == 200
    assert env.settings.choice is False


def test_backup_part_carries_the_choice_only(env, monkeypatch):
    monkeypatch.setattr(models, 'telemetry_settings', env.settings)
    monkeypatch.setattr(telemetry_api, 'telemetry', env.t)
    part = backup.parts()['telemetry']
    run(env.t.set_choice(True))
    env.t.record_error('KeyError', '0123456789abcdef')
    assert part.export() == {'choice': True}
    run(backup.maybe_await(part.restore({'choice': False}, '2026.12.0')))
    assert env.settings.choice is False
    with pytest.raises(ValueError):
        run(backup.maybe_await(part.restore({'choice': 'yes'}, '2026.12.0')))
    run(backup.maybe_await(part.reset()))
    assert env.settings.choice is None


def test_settings_file_survives_garbage(env):
    path = models.TelemetrySettings._filepath()
    path.write_text('{"choice": "perhaps", "last_week": 3}')
    assert models.TelemetrySettings.load().choice is None
    path.write_text('{"choice": true, "errors": [{"class": "A b", "where": "x"}]}')
    assert models.TelemetrySettings.load().choice is None           # an invalid file is ignored as a whole


def test_the_receiver_uses_the_same_schema():
    from pathlib import Path
    here = Path(__file__).resolve()
    server = here.parents[2] / 'tools' / 'telemetry-server' / 'schema.py'
    assert server.read_bytes() == (here.parents[1] / 'utils' / 'telemetry' / 'schema.py').read_bytes()


def test_logged_and_unhandled_exceptions_reach_the_service_as_signatures_only(monkeypatch, capsys):
    from loguru import logger
    seen = []
    undo = errors.install(SimpleNamespace(record_error=lambda cls, where: seen.append((cls, where))))
    try:
        try:
            raise KeyError('secret 192.0.2.9')
        except KeyError:
            logger.exception('could not do it for user bob')
        logger.error('no exception here')                       # a message alone is never reported
        try:
            raise OSError('disk')
        except OSError:
            exc_type, exc, tb = sys.exc_info()
        monkeypatch.setattr(errors.sys.modules['sys'], 'excepthook', sys.excepthook)    # restored after the test
        sys.excepthook(exc_type, exc, tb)
    finally:
        undo()
    assert [c for c, _ in seen] == ['KeyError', 'OSError']
    assert all(len(w) == 16 for _, w in seen)
    assert 'secret' not in repr(seen) and 'bob' not in repr(seen)
