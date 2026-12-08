"""A page that loads again (reload, crash recovery) gets its content back; the developer tools channel; the language of the pages."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from test_layout_controller import VIEWER, make_manager, run, settle


def test_a_page_that_loads_again_gets_its_playlist_and_settings_back(tmp_path, monkeypatch):
    async def go():
        mgr, ws = make_manager(tmp_path, monkeypatch)
        mgr.assign(VIEWER, 0, 'A')
        await settle()
        ws.sent.clear()
        mgr.window_reloaded(VIEWER, 0)
        await settle()
        assert [s['src'] for s in ws.shows(0)] == ['https://A.test/']
        assert ws.commands('SetWindowLayout')
    run(go())


def test_a_reloaded_idle_window_is_parked_on_the_idle_page_again(tmp_path, monkeypatch):
    async def go():
        mgr, ws = make_manager(tmp_path, monkeypatch)
        await settle()
        ws.sent.clear()
        mgr.window_reloaded(VIEWER, 0)
        await settle()
        assert ws.shows(0)[0]['idle'] is True
    run(go())


# ── the developer tools channel ──────────────────────────────────────────

def test_a_devtools_token_opens_only_its_page_and_only_once():
    from plugins.unitotem_node.ws_token import new_token, take_token
    page = 'A' * 32
    token = new_token('admin', 'sid1', scope=page)
    assert not take_token(token, 'admin', 'sid1')                       # no scope: the terminal and the screen cannot use it
    token = new_token('admin', 'sid1', scope=page)
    assert not take_token(token, 'admin', 'sid1', scope='B' * 32)       # another page
    token = new_token('admin', 'sid1', scope=page)
    assert not take_token(token, 'admin', 'sid2', scope=page)           # another session
    token = new_token('admin', 'sid1', scope=page)
    assert take_token(token, 'admin', 'sid1', scope=page)
    assert not take_token(token, 'admin', 'sid1', scope=page)           # spent


def test_a_terminal_token_does_not_open_the_developer_tools():
    from plugins.unitotem_node.ws_token import new_token, take_token
    token = new_token('admin', 'sid1')
    assert not take_token(token, 'admin', 'sid1', scope='A' * 32)


def test_only_files_of_the_front_end_are_served():
    import asyncio
    asyncio.set_event_loop(asyncio.new_event_loop())        # importing the login router arms a lock; earlier tests closed the loop
    from plugins.unitotem_node.devtools import _FILE
    for good in ('inspector.html', 'front_end/core/common/common.js', 'a-b_c/d.e'):
        assert _FILE.fullmatch(good), good
    for bad in ('../etc/passwd', 'a/../b', 'a b', 'a\n', 'a?x=1', '', 'a%2e%2e/b'):
        assert not _FILE.fullmatch(bad), bad


def test_the_targets_list_and_the_protocol_are_not_files():
    import asyncio
    asyncio.set_event_loop(asyncio.new_event_loop())
    from plugins.unitotem_node.devtools import _NOT_FILES
    assert {'json', 'page', 'browser', 'ws'} <= set(_NOT_FILES)


# ── the language of the pages ────────────────────────────────────────────

def test_the_node_language_comes_from_the_environment_then_the_locale_file(tmp_path):
    from plugins.unitotem_viewer.language import default_language
    nofile = tmp_path / 'none'
    assert default_language({'LANG': 'it_IT.UTF-8'}, nofile) == 'it-IT'
    assert default_language({'LC_ALL': 'de_DE.UTF-8', 'LANG': 'it_IT.UTF-8'}, nofile) == 'de-DE'
    assert default_language({'LANG': 'pt'}, nofile) == 'pt'
    assert default_language({'LANG': 'C.UTF-8'}, nofile) == 'en-US'
    assert default_language({'LANG': 'POSIX'}, nofile) == 'en-US'
    assert default_language({}, nofile) == 'en-US'
    locale = tmp_path / 'locale'
    locale.write_text('LANG="fr_FR.UTF-8"\n')
    assert default_language({'LANG': 'C'}, locale) == 'fr-FR'


def test_only_language_tags_are_accepted():
    from utils.models.viewer import valid_language
    for good in ('it', 'pt-BR', 'zh-Hant-TW', 'en-US'):
        assert valid_language(good), good
    for bad in ('', 'i', 'it\\n', 'it,fr', 'it;q=1', 'it_IT', 'x' * 40, 'it-', None, 5, 'it-IT-\\r\\nX: y'):
        assert not valid_language(bad), bad


def test_the_accept_language_list_of_a_tag():
    from plugins.unitotem_viewer.cdp import Cdp
    assert Cdp.accept_language('it') == 'it'
    assert Cdp.accept_language('pt-BR') == 'pt-BR,pt'


def test_a_window_language_reaches_the_viewer_and_survives_a_restart(tmp_path, monkeypatch):
    from utils.models.viewer import viewer_settings
    async def go():
        mgr, ws = make_manager(tmp_path, monkeypatch)
        viewer_settings.languages = {}
        monkeypatch.setattr(type(viewer_settings), 'save', lambda self: None)
        await mgr.set_language(VIEWER, 0, 'it')
        assert ws.commands('SetLanguage')[-1]['language'] == 'it' and ws.commands('SetLanguage')[-1]['reload'] is True
        assert mgr.get_language(VIEWER, 0) == 'it'
        assert mgr.get_webviews()[VIEWER]['windows'][0]['language'] == 'it'
        ws.sent.clear()
        mgr.window_reloaded(VIEWER, 0)              # what a window that appears (or loads again) is told
        await settle()
        assert ws.commands('SetLanguage')[-1]['language'] == 'it' and 'reload' not in ws.commands('SetLanguage')[-1]
        await mgr.set_language(VIEWER, 0, '')
        assert mgr.get_language(VIEWER, 0) == ''
        try:
            await mgr.set_language(VIEWER, 0, 'it\\r\\nX: y')
            assert False, 'a header-splitting tag was accepted'
        except ValueError:
            pass
    run(go())
