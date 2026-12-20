"""The page icon is public; a path that names a file the server does not have is a 404 for everyone, not a redirect to the login."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import scheduler
from routers.login import LOGMAN
from utils import constants as const


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(const, 'static_folder', tmp_path)
    app = FastAPI()
    app.include_router(scheduler.router)
    calls = []

    async def fake_login():
        calls.append(1)
        raise AssertionError('the session check ran')

    app.dependency_overrides[LOGMAN] = fake_login
    c = TestClient(app, follow_redirects=False)
    c.session_checks = calls
    c.static = tmp_path
    return c


def test_favicon_is_served_without_a_session(client):
    client.static.joinpath('favicon.ico').write_bytes(b'\x00\x00\x01\x00icon')
    r = client.get('/favicon.ico')
    assert r.status_code == 200 and r.headers['content-type'] == 'image/x-icon' and r.content == b'\x00\x00\x01\x00icon'
    assert client.session_checks == []


def test_missing_favicon_is_404(client):
    assert client.get('/favicon.ico').status_code == 404
    assert client.session_checks == []


@pytest.mark.parametrize('path', ['/missing.png', '/static/favicon.svg', '/a/b/robots.txt', '/x.js'])
def test_a_file_that_does_not_exist_is_404_before_the_session_check(client, path):
    assert client.get(path).status_code == 404
    assert client.session_checks == []
