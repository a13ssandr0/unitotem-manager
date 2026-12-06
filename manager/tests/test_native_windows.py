"""The windows of the native viewer: what each manager command means for a window (`WindowState`, against a stub stage with the
slots of the real controller), the screensaver settings and the idle logic, and a real `QQuickView` window on Qt's offscreen platform
(title, fullscreen, the stage as context property, first frame, the scene turned and mirrored)."""
import asyncio
import os
import sys

import pytest

from unitotem_viewer.native import protocol, screensaver
from unitotem_viewer.native.windows import StageHooks, WindowState


class StubStage:
    """The slots of StageController, recording each call."""

    def __init__(self, extra=False):
        self.calls = []
        if extra:
            self.configureSaver = lambda enabled, home: self.calls.append(('configureSaver', enabled, home))
            self.showSaver = lambda: self.calls.append(('showSaver',)) or True
            self.refreshPages = lambda: self.calls.append(('refreshPages',)) or True
            self.touchSetup = lambda state: self.calls.append(('touchSetup', state))
            self.setKeyboard = lambda config: self.calls.append(('setKeyboard', config))

    def __getattr__(self, name):
        if name.startswith('_'):
            raise AttributeError(name)
        if name not in ('showAsset', 'setLayout', 'setTicker', 'setAssetAudio', 'setAudioOutput', 'setActive', 'identify', 'setIdle'):
            raise AttributeError(name)
        return lambda *args: self.calls.append((name, *args))


def names(stage):
    return [c[0] for c in stage.calls]


@pytest.fixture
def stage():
    return StubStage()


@pytest.fixture
def state(stage):
    s = WindowState(2, stage)
    s.start()
    stage.calls.clear()
    return s


def test_start_installs_the_default_layout(stage):
    WindowState(0, stage).start()
    assert stage.calls[0] == ('setLayout', {'area': protocol.DEFAULT_AREA, 'tree': protocol.DEFAULT_TREE})
    assert stage.calls[1] == ('setActive', True)


def test_show_asset_goes_to_the_pane_with_a_clean_payload(state, stage):
    state.show({'src': 'https://x/v.mp4', 'container': 3, 'volume': 9, 'pane': 3, 'window_id': 99})
    (_, pane, payload), = stage.calls
    assert pane == 3 and payload['volume'] == 1.0 and payload['window_id'] == 2 and 'idle_kind' not in payload


def test_show_without_pane_is_the_main_pane_zero(state, stage):
    state.show({'src': 'a', 'container': 2})
    assert stage.calls[0][1] == 0


def test_bad_show_is_refused_without_touching_the_stage(state, stage):
    state.show({'src': 7})
    state.show({'src': 'a', 'pane': -3})
    assert stage.calls == []


def test_idle_show_hands_the_scene_its_information(state, stage):
    state.set_sysinfo({'version': '1.2', 'osVersion': 'Debian', 'hostname': 'h', 'ip': '192.0.2.10'})
    state.set_address('192.0.2.11')
    assert stage.calls == []                      # nothing is idle yet
    state.show({'src': 'https://localhost/unitotem-no-assets', 'container': 2, 'idle': True})
    (name, kind, info, address, index, count), shown = stage.calls
    assert (name, kind, address, index, count) == ('setIdle', 'no_assets', '192.0.2.11', 0, 1)
    assert info['ip'] == '192.0.2.11' and info['screenLabel'] == '' and info['version'] == '1.2'
    assert shown[0] == 'showAsset' and shown[2]['idle_kind'] == 'no_assets'


def test_idle_kinds(state, stage):
    state.show({'src': 'https://localhost/unitotem-first-boot', 'container': 2, 'idle': True})
    assert stage.calls[0][1] == 'first_boot'
    state.show({'src': '', 'container': 0})
    assert [c[1] for c in stage.calls if c[0] == 'setIdle'] == ['first_boot', 'boot']


def test_idle_scene_follows_address_and_screen_label(state, stage):
    state.show({'src': 'https://localhost/unitotem-no-assets', 'idle': True})
    stage.calls.clear()
    state.set_address('192.0.2.20')
    state.set_address('192.0.2.20')               # unchanged: nothing
    assert names(stage) == ['setIdle']
    state.set_screen(2, 3, 'DP-1')
    last = stage.calls[-1]
    assert last[2]['screenLabel'] == 'Screen 2: DP-1' and last[4:] == (2, 3)
    stage.calls.clear()
    state.set_screen(None, 1, 'DP-1')             # back to one screen: the label goes
    assert stage.calls[-1][2]['screenLabel'] == '' and stage.calls[-1][4:] == (0, 1)


def test_a_real_asset_stops_idle_updates(state, stage):
    state.show({'src': 'https://localhost/unitotem-no-assets', 'idle': True})
    state.show({'src': 'https://x/a.png', 'container': 2})
    stage.calls.clear()
    state.set_address('192.0.2.30')
    assert stage.calls == []


def test_layout_is_sanitised_and_a_bad_one_keeps_the_old(state, stage):
    tree = {'kind': 'split', 'dir': 'h', 'ratio': 0.5, 'a': {'kind': 'leaf', 'id': 1}, 'b': {'kind': 'leaf', 'id': 2}}
    state.set_layout({'area': {'width': 1, 'left': 99}, 'tree': tree})
    assert stage.calls[0][1]['area']['width'] == 5 and stage.calls[0][1]['area']['left'] == 95
    stage.calls.clear()
    state.set_layout({'area': {}, 'tree': {'kind': 'leaf', 'id': 0}})
    assert stage.calls == []


def test_ticker_config_and_items_are_combined(state, stage):
    state.set_ticker_items([{'title': 'early'}])
    assert stage.calls == []                      # no bar configured yet
    state.set_ticker({'target': 'SetTicker', 'window_id': 2, 'enabled': True, 'mode': 'reserve'})
    assert stage.calls[-1] == ('setTicker', {'enabled': True, 'mode': 'reserve', 'items': [{'title': 'early'}]})
    state.set_ticker_items([{'title': 'a'}, {'title': 'b'}])
    assert stage.calls[-1][1]['items'] == [{'title': 'a'}, {'title': 'b'}]
    state.set_ticker_items('hostile')
    assert stage.calls[-1][1]['items'] == []


def test_asset_audio_and_output(state, stage):
    state.set_asset_audio({'volume': 3, 'muted': 1, 'pane': 2})
    state.set_asset_audio({'volume': 0.5})
    state.set_asset_audio({'volume': 0.5, 'pane': 0})        # not a pane
    state.set_audio_output('alsa_output.hdmi')
    state.set_audio_output(None)
    state.set_audio_output(5)
    assert stage.calls == [('setAssetAudio', 2, 1.0, True), ('setAssetAudio', 0, 0.5, False),
                           ('setAudioOutput', 'alsa_output.hdmi'), ('setAudioOutput', ''), ('setAudioOutput', '')]


def test_identify(state, stage):
    state.identify('HDMI-A-2', 2)
    state.identify('HDMI-A-1', None)
    assert stage.calls == [('identify', {'name': 'HDMI-A-2', 'caption': 'Screen 2', 'ms': 5000}),
                           ('identify', {'name': 'HDMI-A-1', 'caption': '', 'ms': 5000})]


def test_reload_page_names_the_pane_or_the_main_one(stage):
    reloads = []
    stage.reloadPane = lambda pane: reloads.append(pane) or True
    state = WindowState(2, stage)
    assert state.reload_page({'target': 'ReloadPage', 'window_id': 2}) is True
    assert state.reload_page({'target': 'ReloadPage', 'window_id': 2, 'pane': 2}) is True
    assert reloads == [0, 2]


@pytest.mark.parametrize('pane', [True, 0, -3, 'x', 1.5])
def test_reload_page_refuses_an_invalid_pane(stage, pane):
    reloads = []
    stage.reloadPane = lambda value: reloads.append(value) or True
    assert WindowState(2, stage).reload_page({'pane': pane}) is False
    assert reloads == []


def test_reload_page_without_the_stage_slot_is_refused(stage):
    assert WindowState(2, stage).reload_page({'pane': 2}) is False      # the stub has no reloadPane
    assert WindowState(2, object()).reload_page({}) is False
    assert stage.calls == []


def test_turn_is_the_compositors_or_the_windows(stage):
    turns = []
    state = WindowState(0, stage, turn_view=lambda q, f: turns.append((q, f)))
    state.set_turn(orientation=5)
    state.set_turn(flip=2)
    assert (state.orientation, state.flip) == (1, 2)
    state.show_turn()
    assert turns == [(1, 2)]                      # the compositor did not turn it: the window does
    state.turned_by_output = True
    state.show_turn()
    assert turns[-1] == (0, 0)
    state.set_turn(flip=7)
    assert state.flip == 0
    state.set_turn(orientation=-1)
    assert state.orientation == 3


def test_optional_stage_slots(stage):
    plain = WindowState(0, stage)
    plain.touch_setup({'phase': 'idle'})
    plain.set_keyboard({'enabled': True})
    plain.configure_saver({'enabled': True, 'home_url': 'https://h/', 'idle_timeout': 60})
    assert plain.show_saver() is False and plain.refresh_pages() is False
    assert stage.calls == []

    rich = StubStage(extra=True)
    state = WindowState(0, rich)
    state.touch_setup({'phase': 'running'})
    state.set_keyboard({'enabled': 1, 'layout': 'italian'})
    state.configure_saver({'enabled': True, 'home_url': 'https://h/', 'idle_timeout': 60})
    state.configure_saver({'enabled': True, 'home_url': 'file:///etc/passwd'})
    assert state.show_saver() and state.refresh_pages()
    assert rich.calls == [('touchSetup', {'phase': 'running'}),
                          ('setKeyboard', {'enabled': True, 'button_position': 'bottom-right', 'layout': 'italian'}),
                          ('configureSaver', True, 'https://h/'), ('configureSaver', False, ''), ('showSaver',), ('refreshPages',)]


def test_stage_hooks_report_missing_slots_once(stage):
    hooks = StageHooks(stage)
    assert not hooks.has('nothing') and hooks.call('nothing', default=5) == 5 and hooks.call('nothing') is None


def test_web_urls_are_tracked_per_pane(state):
    state.show({'src': 'https://example.com/a', 'container': 1, 'pane': 2})
    state.show({'src': 'https://x/a.png', 'container': 2})
    state.show({'src': 'https://example.com/b', 'container': -1})
    assert state.web_urls == {2: 'https://example.com/a', 0: 'https://example.com/b'}
    state.show({'src': 'https://x/v.mp4', 'container': 3, 'pane': 2})
    assert state.web_urls == {0: 'https://example.com/b'}


# ── screensaver settings and idle logic ──

def test_saver_settings():
    assert screensaver.parse_saver({'enabled': True, 'home_url': 'https://h/', 'idle_timeout': 1}) == \
        {'enabled': True, 'home_url': 'https://h/', 'idle_timeout': 5}
    assert screensaver.parse_saver({'enabled': True, 'home_url': ''})['enabled'] is False
    assert screensaver.parse_saver({'enabled': True, 'home_url': 'javascript:alert(1)'})['enabled'] is False
    assert screensaver.parse_saver({'enabled': False, 'home_url': 'https://h/', 'idle_timeout': 'x'}) == \
        {'enabled': False, 'home_url': '', 'idle_timeout': 120}
    assert screensaver.parse_saver({'enabled': True, 'home_url': 'http://h', 'idle_timeout': 10 ** 9})['idle_timeout'] == 86400


def test_refresh_settings():
    assert screensaver.parse_refresh({'refresh_after_idle': 1, 'refresh_schedules': ['* * * * *', 5, 'x' * 500]}) == \
        {'refresh_after_idle': 10, 'refresh_schedules': ['* * * * *']}
    assert screensaver.parse_refresh({'refresh_after_idle': 0}) == {'refresh_after_idle': None, 'refresh_schedules': []}
    assert screensaver.parse_refresh({'refresh_schedules': 'bad'})['refresh_schedules'] == []
    assert len(screensaver.parse_refresh({'refresh_schedules': ['* * * * *'] * 80})['refresh_schedules']) == 50


def test_idle_logic_raises_the_saver_and_a_dismissal_rearms_it():
    async def scenario():
        calls = []

        async def call_qt(function):
            return function()

        class State:
            def show_saver(self):
                calls.append('saver')
                return True

            def refresh_pages(self):
                calls.append('refresh')
                return True

        controller = screensaver.ScreensaverController(call_qt, lambda window: State() if window == 1 else None)
        await controller.set_saver(1, {'enabled': True, 'home_url': 'https://h/', 'idle_timeout': 5})
        watch = controller._watches[1]
        watch.state.saver_timeout = 0.05          # the clock of the idle logic is real: shorten it
        watch.configure(0.05, None)
        await asyncio.sleep(0.2)
        assert calls == ['saver'] and watch.state.overlay
        controller.on_dismissed(1)
        assert not watch.state.overlay
        await asyncio.sleep(0.2)
        assert calls == ['saver', 'saver']
        controller.on_activity(2)                 # a window with no watch: nothing
        controller.drop(1)
        assert 1 not in controller._watches
    asyncio.run(scenario())


def test_a_window_without_a_saver_refreshes_on_idle():
    async def scenario():
        calls = []

        async def call_qt(function):
            return function()

        class State:
            def refresh_pages(self):
                calls.append('refresh')
                return True

        controller = screensaver.ScreensaverController(call_qt, lambda window: State())
        await controller.set_refresh(1, {'refresh_after_idle': 10})
        watch = controller._watches[1]
        watch.configure(None, 0.05)
        await asyncio.sleep(0.2)
        assert calls and calls[0] == 'refresh'
        controller.drop(1)
    asyncio.run(scenario())


# ── a real window (Qt offscreen) ──

STAGE_QML = """
import QtQuick
Rectangle {
    color: "#102030"
    property string seen: stage.marker
    Rectangle { width: parent.width / 4; height: parent.height / 4; color: "#ff0000" }
    Rectangle { width: parent.width / 4; height: parent.height / 4; color: "#00ff00"; anchors.right: parent.right }
    Rectangle { width: parent.width / 4; height: parent.height / 4; color: "#0000ff"; anchors.bottom: parent.bottom }
}
"""


@pytest.fixture(scope='module')
def qt():
    pytest.importorskip('PySide6.QtQuick')
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ['QT_QUICK_BACKEND'] = 'software'
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    yield app


def process(app, seconds=0.3):
    import time
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)


def make_window(qt, tmp_path, frames, turn=False):
    from PySide6.QtCore import Property, QObject, Signal
    from unitotem_viewer.native.windows import NativeWindow

    class Controller(StubStage, QObject):
        reloaded = Signal()

        def __init__(self):
            QObject.__init__.__get__(self)()
            StubStage.__init__(self)

        @Property(str, constant=True)
        def marker(self):
            return 'hello'

    (tmp_path / 'Stage.qml').write_text(STAGE_QML)
    controllers = []

    def factory(window_id):
        controller = Controller.__new__(Controller)
        QObject.__init__(controller)
        StubStage.__init__(controller)
        controllers.append(controller)
        return controller

    reloaded = []
    window = NativeWindow(5, qt.primaryScreen(), factory, frames.append, lambda: None, reloaded.append, qml_dir=tmp_path)
    return window, controllers[0], reloaded


def test_window_is_titled_fullscreen_and_shows_the_stage(qt, tmp_path):
    frames = []
    window, controller, reloaded = make_window(qt, tmp_path, frames)
    window.show()
    process(qt)
    from PySide6.QtCore import Qt
    assert window.view.title() == 'unitotem-5'
    assert window.view.visibility() == window.view.Visibility.FullScreen
    assert window.view.status().name == 'Ready', window.view.errors()
    assert window.view.rootObject().property('seen') == 'hello'
    assert window.view.screen() == qt.primaryScreen()
    assert frames == [5]                                     # reported once
    assert names(controller)[:2] == ['setLayout', 'setActive']
    controller.reloaded.emit()
    assert reloaded == [5]
    window.close()
    assert window.closed


def test_window_turns_and_mirrors_its_scene(qt, tmp_path):
    window, _, _ = make_window(qt, tmp_path, [])
    window.show()
    process(qt)
    root = window.view.rootObject()
    width, height = window.view.width(), window.view.height()
    assert (root.width(), root.height()) == (width, height)
    window.state.set_turn(orientation=1)
    window.state.show_turn()
    process(qt, 0.1)
    assert (root.width(), root.height()) == (height, width)                  # a quarter turn swaps the scene's size
    turn = window._turn_item
    assert turn.property('quarter') == 1
    window.state.set_turn(orientation=2, flip=1)
    window.state.show_turn()
    process(qt, 0.1)
    assert (root.width(), root.height()) == (width, height)
    assert turn.property('flip') == 1
    window.state.turned_by_output = True                                     # the compositor took over
    window.state.show_turn()
    assert turn.property('quarter') == 0 and turn.property('flip') == 0
    window.close()


def corners(window):
    """The colours at the four corners of the window (red, green, blue squares are at the content's top-left, top-right, bottom-left)."""
    image = window.view.grabWindow()
    w, h = image.width(), image.height()
    names = {'#ff0000': 'red', '#00ff00': 'green', '#0000ff': 'blue', '#102030': 'none'}
    return [names.get(image.pixelColor(x, y).name(), image.pixelColor(x, y).name()) for x, y in ((2, 2), (w - 3, 2), (2, h - 3), (w - 3, h - 3))]


@pytest.mark.parametrize('quarter, flip, expected', [
    (0, 0, ['red', 'green', 'blue', 'none']),
    (1, 0, ['blue', 'red', 'none', 'green']),            # a quarter turn clockwise: the top-left goes to the top-right
    (2, 0, ['none', 'blue', 'green', 'red']),
    (3, 0, ['green', 'none', 'red', 'blue']),
    (0, 1, ['green', 'red', 'none', 'blue']),            # horizontal mirror
    (0, 2, ['blue', 'none', 'red', 'green']),            # vertical mirror
    (1, 1, ['none', 'green', 'blue', 'red']),            # the mirror is the content's, the quarter turn comes after it
])
def test_turned_scene_has_its_corners_where_the_page_put_them(qt, tmp_path, quarter, flip, expected):
    window, _, _ = make_window(qt, tmp_path, [])
    window.show()
    process(qt)
    window.state.set_turn(orientation=quarter, flip=flip)
    window.state.show_turn()
    process(qt, 0.2)
    assert corners(window) == expected
    window.close()
