"""The reload button: which panes get `ReloadPage` (web pages only, never a PDF, image, video or empty playlist), the
restart of the asset's duration, the rate limit of RELOAD_GAP_S, and the API answer (count or error)."""
import asyncio
from types import SimpleNamespace

import pytest

from api.ws.endpoints import WS  # noqa: F401  (the endpoints module must load first: api.scheduler imports it)
from api.scheduler import Scheduler
from utils.models.assets import AssetsManager
from utils.models.command_line import cmdargs
from utils.models.playlists import playlists_manager
from webview import controller
from webview.controller import RELOAD_GAP_S, PlaylistLoop, WebviewManager

VIEWER = 'reload-viewer'
OTHER_VIEWER = 'reload-viewer-2'


class FakeWS:
    """Stands in for the websocket manager: records every multicast with its nocache flag."""

    def __init__(self):
        self.sent = []

    async def multicast(self, users, target, nocache=False, **kwargs):
        self.sent.append((users, target, nocache, kwargs))

    def reloads(self):
        return [(users, kw) for users, target, _, kw in self.sent if target == 'ReloadPage']

    def targets(self):
        return {(users, kw['window_id'], kw['pane']) for users, kw in self.reloads()}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    asyncio.set_event_loop(asyncio.new_event_loop())
    monkeypatch.setitem(cmdargs.__dict__, 'assets_file', tmp_path / 'assets.json')
    monkeypatch.setattr(PlaylistLoop, 'start', lambda self: None)       # no playback loop runs
    monkeypatch.setattr(playlists_manager, '_playlists', {})
    monkeypatch.setattr(playlists_manager, '_default_id', None)
    monkeypatch.setattr(playlists_manager, '_binder', None)            # no client push in these tests
    monkeypatch.setattr(WebviewManager, '_instance', None)
    monkeypatch.setattr(WebviewManager, '_assignments_path', staticmethod(lambda: tmp_path / 'viewer_assignments.json'))
    yield


def playlist(tmp_path, pid, *assets):
    """A real AssetsManager, saved in tmp, holding the given asset dicts."""
    am = AssetsManager(playlist_id=pid, name=pid)
    am._filepath = tmp_path / f'playlist_{pid}.json'
    for asset in assets:
        am.append({'enabled': True, **asset})      # assets are disabled by default; a test disables one explicitly
    am.revalidate_current()                 # what the app does after the set of assets changes: picks the one on screen
    return am


def manager(tmp_path, playlists):
    """A WebviewManager whose loops play the given real playlists (none started), and the fake ws they send to."""
    ws = FakeWS()
    mgr = WebviewManager(ws)
    for am in playlists:
        mgr._loops[am.playlist_id] = PlaylistLoop(am, ws)
        playlists_manager._playlists[am.playlist_id] = am
    return mgr, ws


WEB = {'url': 'https://web.test/', 'media_type': 'text/html'}


# ── which panes are asked ───────────────────────────────────────────────

def test_a_web_page_reloads_every_pane_of_its_playlist_including_the_pane_playlists(tmp_path):
    async def go():
        am = playlist(tmp_path, 'A', WEB)
        other = playlist(tmp_path, 'B', WEB)
        mgr, ws = manager(tmp_path, [am, other])
        loop_a, loop_b = mgr._loops['A'], mgr._loops['B']
        loop_a.assign(VIEWER, 0, 0)                 # the main pane of window 0
        loop_a.assign(VIEWER, 0, 1)                 # a pane of window 0
        loop_a.assign(OTHER_VIEWER, 2, 3)           # a pane of another viewer
        loop_b.assign(VIEWER, 1, 0)                 # playlist B: must not be asked
        count = await mgr.reload_pages('A')
        assert count == 3
        assert ws.targets() == {(VIEWER, 0, 0), (VIEWER, 0, 1), (OTHER_VIEWER, 2, 3)}
        assert all(set(kw) == {'window_id', 'pane'} for _, kw in ws.reloads())
        assert [(t, n) for _, t, n, _ in ws.sent] == [('ReloadPage', True)] * 3     # nocache=True on every one
    asyncio.run(go())


def test_only_the_asked_playlist_panes_receive_the_command(tmp_path):
    async def go():
        am, other = playlist(tmp_path, 'A', WEB), playlist(tmp_path, 'B', WEB)
        mgr, ws = manager(tmp_path, [am, other])
        mgr._loops['B'].assign(VIEWER, 0, 2)
        assert await mgr.reload_pages('A') == 0
        assert ws.sent == []
        assert await mgr.reload_pages('B') == 1
        assert ws.targets() == {(VIEWER, 0, 2)}
    asyncio.run(go())


@pytest.mark.parametrize('asset', [
    {'url': 'https://img.test/a.png', 'media_type': 'image/png'},
    {'url': 'https://vid.test/a.mp4', 'media_type': 'video/mp4'},
    {'url': 'file:doc.pdf', 'media_type': 'application/pdf'},
    {'url': 'file:DOC.PDF', 'media_type': 'web'},
], ids=['image', 'video', 'pdf', 'pdf-uppercase-web-typed'])
def test_a_non_web_current_asset_asks_nobody(tmp_path, asset):
    async def go():
        am = playlist(tmp_path, 'A', asset)
        mgr, ws = manager(tmp_path, [am])
        mgr._loops['A'].assign(VIEWER, 0, 0)
        assert await mgr.reload_pages('A') == 0
        assert ws.sent == []
    asyncio.run(go())


def test_an_undefined_media_type_counts_as_a_web_page(tmp_path):
    async def go():
        am = playlist(tmp_path, 'A', {'url': 'https://untyped.test/'})
        mgr, ws = manager(tmp_path, [am])
        mgr._loops['A'].assign(VIEWER, 0, 0)
        assert am.current.media_type == -1
        assert await mgr.reload_pages('A') == 1
        assert ws.targets() == {(VIEWER, 0, 0)}
    asyncio.run(go())


def test_a_disabled_only_playlist_asks_nobody(tmp_path):
    async def go():
        am = playlist(tmp_path, 'A', {**WEB, 'enabled': False})
        mgr, ws = manager(tmp_path, [am])
        mgr._loops['A'].assign(VIEWER, 0, 0)
        assert await mgr.reload_pages('A') == 0
        assert ws.sent == []
    asyncio.run(go())


def test_an_empty_playlist_asks_nobody(tmp_path):
    async def go():
        am = playlist(tmp_path, 'A')
        mgr, ws = manager(tmp_path, [am])
        mgr._loops['A'].assign(VIEWER, 0, 0)
        assert await mgr.reload_pages('A') == 0
        assert ws.sent == []
    asyncio.run(go())


def test_a_web_page_with_no_pane_assigned_answers_zero(tmp_path):
    async def go():
        am = playlist(tmp_path, 'A', WEB)
        mgr, ws = manager(tmp_path, [am])
        assert await mgr.reload_pages('A') == 0
        assert ws.sent == []
    asyncio.run(go())


# ── the duration starts over ─────────────────────────────────────────────

def test_restart_current_runs_once_when_panes_were_asked_and_only_for_this_playlist(tmp_path, monkeypatch):
    async def go():
        calls = []
        original = AssetsManager.restart_current

        def spy(self):
            calls.append(self.playlist_id)
            original(self)

        monkeypatch.setattr(AssetsManager, 'restart_current', spy)
        am, other = playlist(tmp_path, 'A', WEB), playlist(tmp_path, 'B', WEB)
        mgr, ws = manager(tmp_path, [am, other])
        mgr._loops['A'].assign(VIEWER, 0, 0)
        mgr._loops['A'].assign(VIEWER, 0, 1)
        other_before = other._last_change_time
        assert await mgr.reload_pages('A') == 2
        assert calls == ['A']
        assert other._last_change_time == other_before
    asyncio.run(go())


def test_restart_current_is_not_called_when_no_pane_was_asked(tmp_path, monkeypatch):
    async def go():
        calls = []
        monkeypatch.setattr(AssetsManager, 'restart_current', lambda self: calls.append(self.playlist_id))
        web = playlist(tmp_path, 'A', WEB)
        image = playlist(tmp_path, 'B', {'url': 'https://img.test/a.png', 'media_type': 'image/png'})
        empty = playlist(tmp_path, 'C')
        mgr, ws = manager(tmp_path, [web, image, empty])
        mgr._loops['A'].assign(VIEWER, 0, 0)
        mgr._loops['B'].assign(VIEWER, 0, 1)
        mgr._loops['C'].assign(VIEWER, 0, 2)
        assert await mgr.reload_pages('A') == 1 and calls == ['A']        # the web one restarts, once
        calls.clear()
        assert await mgr.reload_pages('B') == 0 and calls == []           # the image does not
        assert await mgr.reload_pages('C') == 0 and calls == []           # the empty playlist does not
    asyncio.run(go())


def test_restart_current_keeps_the_position_and_moves_the_timestamp(tmp_path):
    async def go():
        am = playlist(tmp_path, 'A', WEB, {'url': 'https://second.test/', 'media_type': 'text/html'})
        am.next_a()
        uuid_before = am.current.uuid
        am._last_change_time = 0.0
        mgr, ws = manager(tmp_path, [am])
        mgr._loops['A'].assign(VIEWER, 0, 0)
        assert await mgr.reload_pages('A') == 1
        assert am.current.uuid == uuid_before and am.current.url == 'https://second.test/'
        assert am._last_change_time > 0.0
    asyncio.run(go())


def test_assets_manager_restart_current_keeps_the_current_asset(tmp_path):
    am = playlist(tmp_path, 'A', WEB, {'url': 'https://second.test/', 'media_type': 'text/html'})
    am.next_a()
    current = am.current
    am._last_change_time = 0.0
    am.restart_current()
    assert am.current is current
    assert am._last_change_time > 0.0


# ── rate limit ───────────────────────────────────────────────────────────

def test_a_call_within_the_gap_is_ignored_and_answers_the_previous_count(tmp_path, monkeypatch):
    async def go():
        calls = []
        monkeypatch.setattr(AssetsManager, 'restart_current', lambda self: calls.append(self.playlist_id))
        am = playlist(tmp_path, 'A', WEB)
        mgr, ws = manager(tmp_path, [am])
        mgr._loops['A'].assign(VIEWER, 0, 0)
        clock = {'now': 100.0}
        monkeypatch.setattr(controller.time, 'monotonic', lambda: clock['now'])
        assert await mgr.reload_pages('A') == 1
        sent_after_first = len(ws.sent)
        mgr._loops['A'].assign(VIEWER, 0, 1)                  # a second pane appears inside the gap
        clock['now'] = 100.0 + RELOAD_GAP_S / 2
        assert await mgr.reload_pages('A') == 1               # the previous answer, not 2
        assert len(ws.sent) == sent_after_first               # nothing sent again
        assert calls == ['A']                                 # the duration did not restart again
    asyncio.run(go())


def test_a_call_after_the_gap_is_served_again(tmp_path, monkeypatch):
    async def go():
        am = playlist(tmp_path, 'A', WEB)
        mgr, ws = manager(tmp_path, [am])
        mgr._loops['A'].assign(VIEWER, 0, 0)
        clock = {'now': 100.0}
        monkeypatch.setattr(controller.time, 'monotonic', lambda: clock['now'])
        assert await mgr.reload_pages('A') == 1
        mgr._loops['A'].assign(VIEWER, 0, 1)
        clock['now'] = 100.0 + RELOAD_GAP_S
        assert await mgr.reload_pages('A') == 2
        assert len(ws.reloads()) == 3
    asyncio.run(go())


def test_the_rate_limit_is_per_playlist(tmp_path, monkeypatch):
    async def go():
        a, b = playlist(tmp_path, 'A', WEB), playlist(tmp_path, 'B', WEB)
        mgr, ws = manager(tmp_path, [a, b])
        mgr._loops['A'].assign(VIEWER, 0, 0)
        mgr._loops['B'].assign(VIEWER, 0, 1)
        clock = {'now': 50.0}
        monkeypatch.setattr(controller.time, 'monotonic', lambda: clock['now'])
        assert await mgr.reload_pages('A') == 1
        assert await mgr.reload_pages('B') == 1               # B was never asked: not limited by A
    asyncio.run(go())


# ── unknown playlist ─────────────────────────────────────────────────────

def test_an_unknown_playlist_raises_key_error(tmp_path):
    async def go():
        mgr, ws = manager(tmp_path, [])
        with pytest.raises(KeyError):
            await mgr.reload_pages('nope')
        assert ws.sent == []
    asyncio.run(go())


# ── API command ──────────────────────────────────────────────────────────

def _api_manager(tmp_path, monkeypatch, playlists):
    mgr, ws = manager(tmp_path, playlists)
    monkeypatch.setattr(WebviewManager, '_instance', mgr)
    return mgr, ws


def test_api_answers_the_number_of_panes_asked(tmp_path, monkeypatch):
    async def go():
        am = playlist(tmp_path, 'A', WEB)
        mgr, ws = _api_manager(tmp_path, monkeypatch, [am])
        mgr._loops['A'].assign(VIEWER, 0, 0)
        mgr._loops['A'].assign(VIEWER, 0, 1)
        response = await Scheduler.reload_pages(SimpleNamespace(), 'A')
        assert response.kwargs == {'playlist_id': 'A', 'count': 2}
        assert ws.targets() == {(VIEWER, 0, 0), (VIEWER, 0, 1)}
    asyncio.run(go())


def test_api_answers_zero_for_a_non_web_playlist(tmp_path, monkeypatch):
    async def go():
        am = playlist(tmp_path, 'A', {'url': 'https://img.test/a.png', 'media_type': 'image/png'})
        mgr, ws = _api_manager(tmp_path, monkeypatch, [am])
        mgr._loops['A'].assign(VIEWER, 0, 0)
        response = await Scheduler.reload_pages(SimpleNamespace(), 'A')
        assert response.kwargs == {'playlist_id': 'A', 'count': 0}
        assert ws.sent == []
    asyncio.run(go())


def test_api_answers_an_error_for_an_unknown_playlist(tmp_path, monkeypatch):
    async def go():
        mgr, ws = _api_manager(tmp_path, monkeypatch, [])
        response = await Scheduler.reload_pages(SimpleNamespace(), 'nope')
        assert response.kwargs['count'] == 0
        assert 'nope' in response.kwargs['error']
        assert ws.sent == []
    asyncio.run(go())
