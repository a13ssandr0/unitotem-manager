"""The update bundle upload (POST /update/upload): what it accepts, where the bytes go, what the reply is. The updater is never run:
install_bundle is mocked, and the upload folder is a temp folder."""
import asyncio
import os
import re
import sys
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect

from api.ws import endpoints


def _real_login():
    """test_vnc installs a stand-in routers.login (no LOGMAN, no permission check). The route of this module needs the real one."""
    if 'routers.login' in sys.modules and getattr(sys.modules['routers.login'], 'LOGMAN', None) is None:
        for name in [n for n in sys.modules if n == 'routers.login' or n.startswith('plugins.unitotem_node')]:
            del sys.modules[name]
    import routers.login  # noqa: F401


_real_login()

from plugins.unitotem_node import update_upload as uu  # noqa: E402
from plugins.unitotem_node.system import updater  # noqa: E402
from routers.login import NotAuthenticatedException  # noqa: E402

BUNDLE = 'unitotem-2026.12.1-amd64.update'
REAL_INSTALL_BUNDLE = updater.install_bundle      # the autouse fixture stands in for it; the argv test needs the real one
IDLE = {'supported': True, 'op': None}


def admin():
    return SimpleNamespace(name='alice', sid='s1', has_perm=SimpleNamespace(admin=True))


class FakeWS:
    def __init__(self):
        self.sent = []

    async def broadcast(self, target, /, **kwargs):
        self.sent.append((target, kwargs))


@pytest.fixture(autouse=True)
def upload_folder(tmp_path, monkeypatch):
    """Every test: the folder is under tmp_path, no update is running, no upload is held, the broadcast is recorded."""
    folder = tmp_path / 'upload'
    monkeypatch.setattr(updater, 'UPLOAD_DIR', str(folder))
    monkeypatch.setattr(uu, '_busy', False)

    async def idle_status():
        return dict(IDLE)

    async def ok_install(path):
        return {'supported': True, 'started': True, 'returncode': 0}

    expected = []
    monkeypatch.setattr(updater, 'status', idle_status)
    monkeypatch.setattr(updater, 'install_bundle', ok_install)
    monkeypatch.setattr(uu.update_progress, 'expect', lambda name='fetch', poll=True: expected.append(name))
    ws = FakeWS()
    monkeypatch.setattr(endpoints, 'WS', ws)
    return SimpleNamespace(folder=folder, ws=ws, expected=expected)


def build_app(current):
    app = FastAPI()
    app.include_router(uu.router)
    app.add_exception_handler(NotAuthenticatedException, lambda request, exc: JSONResponse({}, status_code=401))

    def session():
        if current['user'] is None:
            raise NotAuthenticatedException()
        return current['user']

    route = next(r for r in uu.router.routes if getattr(r, 'path', '') == '/update/upload')
    # the permission dependency of the route is the admin check; its session loader is overridden like the real login is in tests
    loader = route.dependant.dependencies[0].dependencies[0].call
    app.dependency_overrides[loader] = session
    return app


@pytest.fixture
def current():
    return {'user': admin()}


@pytest.fixture
def client(current):
    tc = TestClient(build_app(current))
    return tc


def post(client, body=b'x' * 1000, name=BUNDLE, headers=None):
    params = {'name': name} if name is not None else None
    return client.post('/update/upload', params=params, content=body, headers=headers or {})


def listing(folder):
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


# ── the happy path ───────────────────────────────────────────────────────────

def test_a_bundle_is_received_private_and_handed_to_the_updater(client, monkeypatch, upload_folder):
    seen = []

    async def install(path):
        seen.append(path)
        return {'supported': True, 'started': True, 'returncode': 0}

    monkeypatch.setattr(updater, 'install_bundle', install)
    body = b'signed-bundle' * 500
    answer = post(client, body)
    assert answer.status_code == 200
    assert answer.json() == {'supported': True, 'started': True, 'returncode': 0}
    assert len(seen) == 1
    path = seen[0]
    assert os.path.dirname(path) == str(upload_folder.folder)
    assert re.fullmatch(r'[0-9a-f]{32}\.update', os.path.basename(path))
    assert 'unitotem' not in os.path.basename(path)
    assert os.stat(path).st_mode & 0o777 == 0o600
    assert os.stat(upload_folder.folder).st_mode & 0o777 == 0o700
    with open(path, 'rb') as fh:
        assert fh.read() == body
    assert upload_folder.ws.sent == [('Settings/Update/status', {'status': IDLE})]
    assert upload_folder.expected == ['fetch']      # the watcher tells the result of a run it may never see


def test_the_updater_error_is_passed_through_and_the_file_removed(client, monkeypatch, upload_folder):
    async def refuse(path):
        return {'supported': True, 'error': 'The bundle is damaged', 'error_code': 'bad-bundle', 'returncode': 2}

    monkeypatch.setattr(updater, 'install_bundle', refuse)
    answer = post(client)
    assert answer.status_code == 200
    assert answer.json()['error_code'] == 'bad-bundle'
    assert upload_folder.expected == []             # nothing was started: nothing to wait for
    assert not [n for n in listing(upload_folder.folder) if n.endswith(('.update', '.part'))]
    assert upload_folder.ws.sent  # the status is pushed after the refusal too


def test_the_updater_error_keeps_the_file_when_the_updater_left_it(client, monkeypatch, upload_folder):
    """A file the updater did not delete is removed by the route; a success leaves deletion to the updater."""
    kept = []

    async def refuse(path):
        kept.append(path)
        return {'supported': True, 'error': 'not newer', 'error_code': 'not-newer', 'returncode': 2}

    monkeypatch.setattr(updater, 'install_bundle', refuse)
    post(client)
    assert not os.path.exists(kept[0])


# ── the name ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('name', [
    None, '', 'x.update', 'unitotem-1.0.update.exe', '../unitotem-1.update', 'unitotem-1.update/../../x.update',
    'unitotem-../../etc.update', 'unitotem-.update', 'unitotem-1.0\n.update', 'unitotem-' + 'a' * 65 + '.update',
    'unitotem-1.0.update ', '/unitotem-1.update',
])
def test_a_name_that_is_not_a_bundle_name_is_refused_before_anything_is_written(client, upload_folder, name):
    answer = post(client, name=name)
    assert answer.status_code == 400
    assert answer.json()['error_code'] == 'bad-name'
    assert not os.path.exists(upload_folder.folder)


# ── the size ─────────────────────────────────────────────────────────────────

def test_an_empty_file_is_refused(client, upload_folder):
    answer = post(client, b'')
    assert answer.status_code == 400 and answer.json()['error_code'] == 'empty'
    assert not os.path.exists(upload_folder.folder)


def test_a_file_above_four_gib_is_refused_without_reading_it(client, upload_folder):
    answer = post(client, b'x', headers={'Content-Length': str(4 * 1024 ** 3 + 1)})
    assert answer.status_code == 413 and answer.json()['error_code'] == 'too-large'
    assert not os.path.exists(upload_folder.folder)


def test_a_body_without_content_length_is_refused(client, upload_folder):
    def chunks():
        yield b'abc'
        yield b'def'

    answer = client.post('/update/upload', params={'name': BUNDLE}, content=chunks())
    assert answer.status_code == 411 and answer.json()['error_code'] == 'length-required'


def test_a_content_length_that_is_not_a_number_is_refused(client):
    answer = post(client, b'abc', headers={'Content-Length': '1e3'})
    assert answer.status_code == 400 and answer.json()['error_code'] == 'bad-length'


# ── the disk ─────────────────────────────────────────────────────────────────

def test_a_disk_without_room_is_refused_before_the_body_is_read(client, monkeypatch, upload_folder):
    monkeypatch.setattr(uu.os, 'statvfs', lambda path: SimpleNamespace(f_bavail=10, f_frsize=4096))
    answer = post(client, b'x' * 1000)
    assert answer.status_code == 507 and answer.json()['error_code'] == 'no-space'
    assert listing(upload_folder.folder) == []


def test_room_for_the_file_and_the_margin_is_enough(client, monkeypatch, upload_folder):
    size = 1000
    room = (size + uu.FREE_MARGIN) // 4096 + 2
    monkeypatch.setattr(uu.os, 'statvfs', lambda path: SimpleNamespace(f_bavail=room, f_frsize=4096))
    assert post(client, b'x' * size).status_code == 200


# ── who and when ─────────────────────────────────────────────────────────────

def test_a_user_without_admin_is_refused(client, current, upload_folder):
    current['user'] = SimpleNamespace(name='bob', sid='s2', has_perm=SimpleNamespace(admin=False))
    assert post(client).status_code == 403
    assert not os.path.exists(upload_folder.folder)


def test_an_anonymous_visitor_is_refused(client, current):
    current['user'] = None
    assert post(client).status_code == 401


def test_an_update_operation_that_is_running_refuses_the_upload(client, monkeypatch, upload_folder):
    async def running():
        return {'supported': True, 'op': {'pid': 1, 'progress': {'op': 'fetch', 'phase': 'download'}}}

    monkeypatch.setattr(updater, 'status', running)
    answer = post(client)
    assert answer.status_code == 409 and answer.json()['error_code'] == 'busy'
    assert not os.path.exists(upload_folder.folder)


def test_a_second_upload_while_one_is_held_gets_409(current, monkeypatch, upload_folder):
    """The first upload is held in the updater (its install waits); a second one is refused until the first ends."""
    release = asyncio.Event()
    started = asyncio.Event()

    async def held(path):
        started.set()
        await release.wait()
        return {'supported': True, 'started': True, 'returncode': 0}

    monkeypatch.setattr(updater, 'install_bundle', held)

    async def scenario():
        app = build_app(current)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url='http://test') as http:
            first = asyncio.create_task(http.post('/update/upload', params={'name': BUNDLE}, content=b'x' * 10))
            await asyncio.wait_for(started.wait(), 5)
            second = await http.post('/update/upload', params={'name': BUNDLE}, content=b'y' * 10)
            release.set()
            done = await asyncio.wait_for(first, 5)
            return second, done

    second, done = asyncio.run(scenario())
    assert second.status_code == 409 and second.json()['error_code'] == 'busy'
    assert done.status_code == 200
    assert uu._busy is False


def test_the_flag_is_cleared_after_a_refused_upload(client, monkeypatch):
    assert post(client, b'').status_code == 400
    assert uu._busy is False
    assert post(client, b'x').status_code == 200


# ── a body that does not match its length, or stops ──────────────────────────

def test_a_body_shorter_than_its_content_length_leaves_nothing_behind(client, upload_folder):
    answer = post(client, b'x' * 10, headers={'Content-Length': '100'})
    assert answer.status_code == 400 and answer.json()['error_code'] == 'incomplete'
    assert not [n for n in listing(upload_folder.folder) if n.endswith(('.part', '.update'))]


def test_a_body_longer_than_its_content_length_leaves_nothing_behind(client, upload_folder):
    answer = post(client, b'x' * 10, headers={'Content-Length': '5'})
    assert answer.status_code == 400 and answer.json()['error_code'] == 'incomplete'
    assert not [n for n in listing(upload_folder.folder) if n.endswith(('.part', '.update'))]


class CutRequest:
    """A request whose body stops after `chunks`, then fails with `error` (a disconnect or any other exception)."""

    def __init__(self, chunks, error):
        self.chunks, self.error = chunks, error

    async def stream(self):
        for chunk in self.chunks:
            yield chunk
        raise self.error


def test_a_client_that_disconnects_leaves_no_part_file(upload_folder):
    os.makedirs(upload_folder.folder)
    with pytest.raises(uu.Refusal) as refusal:
        asyncio.run(uu.receive(CutRequest([b'abc'], ClientDisconnect()), str(upload_folder.folder), 100))
    assert refusal.value.code == 'incomplete'
    assert listing(upload_folder.folder) == []


def test_any_error_while_receiving_leaves_no_part_file(upload_folder):
    os.makedirs(upload_folder.folder)
    with pytest.raises(RuntimeError):
        asyncio.run(uu.receive(CutRequest([b'abc'], RuntimeError('boom')), str(upload_folder.folder), 100))
    assert listing(upload_folder.folder) == []


def test_a_received_file_is_named_with_a_token_and_is_complete(upload_folder):
    os.makedirs(upload_folder.folder)
    path = asyncio.run(uu.receive(_Ok([b'ab', b'cd']), str(upload_folder.folder), 4))
    assert path.endswith('.update') and os.path.exists(path)
    with open(path, 'rb') as fh:
        assert fh.read() == b'abcd'


class _Ok:
    def __init__(self, chunks):
        self.chunks = chunks

    async def stream(self):
        for chunk in self.chunks:
            yield chunk


# ── stale partial files ──────────────────────────────────────────────────────

def test_partial_files_older_than_a_day_are_removed_and_the_rest_kept(upload_folder):
    folder = str(upload_folder.folder)
    os.makedirs(folder)
    old = os.path.join(folder, 'a' * 32 + '.part')
    fresh = os.path.join(folder, 'b' * 32 + '.part')
    done = os.path.join(folder, 'c' * 32 + '.update')
    for path in (old, fresh, done):
        with open(path, 'wb') as fh:
            fh.write(b'x')
    two_days = time.time() - 2 * 24 * 3600
    os.utime(old, (two_days, two_days))
    os.utime(done, (two_days, two_days))
    uu.prepare_dir(folder)
    assert not os.path.exists(old)
    assert os.path.exists(fresh) and os.path.exists(done)


# ── the updater call ─────────────────────────────────────────────────────────

def test_install_bundle_runs_the_updater_with_the_file_as_one_argument(monkeypatch):
    argv_seen = []

    class Proc:
        returncode = 0

        async def communicate(self):
            return (b'{"started": true}\n', b'')

    async def fake_exec(*argv, **kwargs):
        argv_seen.append(argv)
        return Proc()

    monkeypatch.setattr(asyncio, 'create_subprocess_exec', fake_exec)
    path = '/var/lib/unitotem-update/upload/' + 'a' * 32 + '.update'
    result = asyncio.run(REAL_INSTALL_BUNDLE(path))
    assert argv_seen == [(updater.UPDATER, '--json', 'install-bundle', path)]
    assert result['started'] is True
