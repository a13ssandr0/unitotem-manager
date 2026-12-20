"""The default playlist is named after the hostname and follows it unless a person chose the name."""
import asyncio
import json

import pytest

import utils.models.playlists as pl
from utils.models.command_line import cmdargs
from utils.models.playlists import PlaylistsManager


@pytest.fixture
def host(tmp_path, monkeypatch):
    asyncio.set_event_loop(asyncio.new_event_loop())
    monkeypatch.setitem(cmdargs.__dict__, 'assets_file', tmp_path / 'assets.json')
    state = {'name': 'unitotem-abc123'}
    monkeypatch.setattr(pl, 'gethostname', lambda: state['name'])
    return state


def fresh():
    m = PlaylistsManager()
    m.load()
    return m


def stored_default(tmp_path, name, manual=None):
    m = PlaylistsManager()
    m.load()
    am = m.default
    am.name, am.name_manual = name, manual
    am.save()
    return fresh()


def test_first_load_uses_hostname(host):
    m = fresh()
    assert m.default.name == 'unitotem-abc123' and m.default.name_manual is False


def test_hostname_change_renames_and_reports(host):
    m = fresh()
    host['name'] = 'lobby'
    assert m.sync_default_name('lobby') is True
    assert m.default.name == 'lobby'
    assert m.sync_default_name('lobby') is False      # idempotent


def test_manual_rename_stops_following(host):
    m = fresh()
    m.rename(m.default.playlist_id, 'Reception')
    assert m.default.name_manual is True
    assert m.sync_default_name('other') is False and m.default.name == 'Reception'
    m.rename(m.default.playlist_id, 'unitotem-abc123')      # typing the hostname hands the name back
    assert m.default.name_manual is False
    assert m.sync_default_name('other') is True and m.default.name == 'other'


@pytest.mark.parametrize('stored,manual_after,name_after', [
    ('Default', False, 'unitotem-abc123'),
    ('Lobby', True, 'Lobby'),
    ('unitotem-abc123', False, 'unitotem-abc123'),
])
def test_adoption_of_a_stored_default(tmp_path, host, stored, manual_after, name_after):
    m = stored_default(tmp_path, stored)
    assert (m.default.name_manual, m.default.name) == (manual_after, name_after)


def test_other_playlists_untouched(host):
    m = fresh()
    other = m.create('Other')
    host['name'] = 'lobby'
    m.sync_default_name('lobby')
    assert other.name == 'Other'


@pytest.mark.parametrize('bad', ['', '   ', 'a b', 'x\ny'])
def test_invalid_hostname_falls_back(host, bad):
    host['name'] = bad
    assert fresh().default.name == 'Default'


def test_persists_across_reload(tmp_path, host):
    m = fresh()
    m.sync_default_name('lobby')
    host['name'] = 'lobby'
    again = fresh()
    assert again.default.name == 'lobby' and again.default.name_manual is False
    again.rename(again.default.playlist_id, 'Reception')
    assert fresh().default.name_manual is True


def test_hostname_change_while_stopped(host):
    fresh()
    host['name'] = 'moved'
    assert fresh().default.name == 'moved'


def test_rename_notifies_the_ui(host):
    m = fresh()
    seen = []

    async def push(items, current):
        seen.append(1)
    m.default.set_on_assets_update(push)

    async def go():
        m.sync_default_name('lobby')
        m.sync_default_name('lobby')
        await asyncio.sleep(0)
    asyncio.get_event_loop().run_until_complete(go())
    assert len(seen) == 1
