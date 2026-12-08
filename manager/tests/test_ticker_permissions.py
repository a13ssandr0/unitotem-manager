"""The ticker follows the playlist: whoever has the `scheduler` permission manages the feeds and the bar of a window."""
import asyncio

import pytest

import api.ws.endpoints  # noqa: F401  (the endpoint registry imports api.ticker: load it first, as the app does)
import api.ticker as ticker_api
from api.ticker import Ticker
from api.ws.permissions import APIPermissionError, check_permissions
from utils.models.user import User, UserPerms

NAMES = ['sources', 'add_source', 'edit_source', 'enable_source', 'delete_source', 'fetch_now', 'preview', 'settings',
          'set_settings']
SCHEDULER_ONLY = [Ticker.sources, Ticker.add_source, Ticker.edit_source, Ticker.enable_source, Ticker.delete_source,
                  Ticker.fetch_now, Ticker.preview, Ticker.settings, Ticker.set_settings]


def user(*perms) -> User:
    return User('u', {UserPerms[p] for p in perms})


def allowed(func, who) -> bool:
    try:
        check_permissions(func, who)
    except APIPermissionError:
        return False
    return True


def test_every_ticker_function_needs_the_scheduler_permission_like_the_playlist():
    for name in NAMES:
        assert getattr(Ticker, name).perms == {UserPerms.scheduler}, name
    from api.viewers import Viewers
    assert Viewers.assign_playlist.perms == {UserPerms.scheduler}     # the same permission


@pytest.mark.parametrize('func', SCHEDULER_ONLY, ids=lambda f: f.__name__)
def test_who_may_call_the_ticker(func):
    assert allowed(func, user('scheduler'))
    assert allowed(func, user('admin'))
    assert not allowed(func, user())
    assert not allowed(func, user('audio', 'power'))


def test_the_tree_of_panes_stays_for_administrators():
    from api.viewers import Viewers
    for f in (Viewers.set_area, Viewers.split_pane, Viewers.close_pane, Viewers.set_split_ratio):
        assert allowed(f, user('admin')) and not allowed(f, user('scheduler')), f.__name__


class Socket:
    def __init__(self):
        self.sent = []

    async def send_text(self, text):
        self.sent.append(text)


def test_pushes_reach_the_scheduler_users_and_administrators_only(monkeypatch):
    from api.ws.wsmanager import WSManager
    ws = WSManager()
    sockets = {n: Socket() for n in ('boss', 'editor', 'plain', 'gone')}
    for n, s in sockets.items():
        if n != 'gone':
            ws.active_users[n].append(s)
    perms = {'boss': {UserPerms.admin}, 'editor': {UserPerms.scheduler}, 'plain': {UserPerms.audio}, 'gone': {UserPerms.admin}}
    monkeypatch.setattr(ticker_api, 'WS', ws)
    class Users:
        get_user = staticmethod(lambda name: User(name, perms[name]))

    monkeypatch.setattr(ticker_api, 'user_manager', Users)
    asyncio.run(ticker_api._to_editors('Ticker/sources', sources=[]))
    assert [bool(sockets[n].sent) for n in ('boss', 'editor', 'plain', 'gone')] == [True, True, False, False]
