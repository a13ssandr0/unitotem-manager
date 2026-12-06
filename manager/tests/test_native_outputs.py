"""Outputs of the native viewer: real screens against Qt's placeholder, numbering, the WebviewInfo description, waiting for an
output that is not complete yet, turning an output (the compositor tools are mocked: nothing here touches a real system),
and the Qt platform choices."""
import asyncio
import os
import sys
import types
from types import SimpleNamespace

import pytest

from unitotem_viewer.native import outputs, platform


class Geometry:
    def __init__(self, x=0, y=0, w=1920, h=1080):
        self._v = (x, y, w, h)

    def x(self): return self._v[0]
    def y(self): return self._v[1]
    def width(self): return self._v[2]
    def height(self): return self._v[3]
    def isEmpty(self): return self._v[2] <= 0 or self._v[3] <= 0


class Screen:
    def __init__(self, name, geometry=None):
        self._name, self._geometry = name, geometry or Geometry()

    def name(self): return self._name
    def geometry(self): return self._geometry


HDMI1, HDMI2 = Screen('HDMI-A-1'), Screen('HDMI-A-2', Geometry(1920, 0))


@pytest.mark.parametrize('screen', [Screen(''), Screen(':0.0'), Screen('HDMI-A-1', Geometry(0, 0, 0, 0))])
def test_placeholders_are_not_outputs(screen):
    assert outputs.is_placeholder(screen)
    assert outputs.real_screens([screen, HDMI1]) == [HDMI1]


def test_numbers_follow_the_reported_order():
    screens = [Screen(''), HDMI1, HDMI2]
    assert outputs.screen_number(screens, HDMI1) == 1
    assert outputs.screen_number(screens, HDMI2) == 2
    assert outputs.screen_number(screens, Screen('DP-1')) is None


def test_screens_and_windows_description():
    assert outputs.screens_info([Screen(''), HDMI1, HDMI2]) == [
        {'index': 0, 'name': 'HDMI-A-1', 'x': 0, 'y': 0, 'width': 1920, 'height': 1080},
        {'index': 1, 'name': 'HDMI-A-2', 'x': 1920, 'y': 0, 'width': 1920, 'height': 1080}]
    assert outputs.window_info(3, 'HDMI-A-2', 1920, 0, 1080, 1920, 1, 0, True) == {
        'window_id': 3, 'screen_name': 'HDMI-A-2', 'x': 1920, 'y': 0, 'width': 1080, 'height': 1920,
        'orientation': 1, 'flip': 0, 'turned_by_output': True}


def test_pick_screen_for_add_window():
    screens = [HDMI1, HDMI2]
    assert outputs.pick_screen(screens, 0) is HDMI1
    assert outputs.pick_screen(screens, 1) is HDMI2
    assert outputs.pick_screen(screens, 9) is HDMI2
    assert outputs.pick_screen(screens, -4) is HDMI1
    assert outputs.pick_screen(screens, 'x') is HDMI1
    assert outputs.pick_screen([Screen('')], 0) is None


# ── tracker ──

class Signal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class FakeApp:
    def __init__(self, screens):
        self._screens = screens
        self.screenAdded, self.screenRemoved = Signal(), Signal()

    def screens(self):
        return self._screens


@pytest.fixture(scope='module')
def core():
    pytest.importorskip('PySide6.QtGui')
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    from PySide6.QtGui import QGuiApplication
    return QGuiApplication.instance() or QGuiApplication(sys.argv[:1])


def pump(core, seconds):
    import time
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        core.processEvents()
        time.sleep(0.002)


def test_tracker_opens_a_complete_output_at_once_and_reports_removal(core):
    added, removed = [], []
    app = FakeApp([])
    outputs.OutputTracker(app, added.append, removed.append)
    app._screens.append(HDMI1)
    app.screenAdded.emit(HDMI1)
    assert added == [HDMI1]
    app.screenRemoved.emit(HDMI1)
    assert removed == [HDMI1]


def test_tracker_waits_for_an_output_that_is_not_complete(core, monkeypatch):
    monkeypatch.setattr(outputs, 'DISPLAY_WAIT_MS', 5)
    added = []
    late = Screen('', Geometry(0, 0, 0, 0))
    app = FakeApp([late])
    outputs.OutputTracker(app, added.append, lambda s: None)
    app.screenAdded.emit(late)
    pump(core, 0.05)
    assert added == []
    late._name, late._geometry = 'HDMI-A-1', Geometry()          # the compositor finished describing it
    pump(core, 0.1)
    assert added == [late]


def test_tracker_gives_up_on_an_output_that_never_completes(core, monkeypatch):
    monkeypatch.setattr(outputs, 'DISPLAY_WAIT_MS', 1)
    monkeypatch.setattr(outputs, 'DISPLAY_WAIT_TRIES', 3)
    added = []
    never = Screen('')
    app = FakeApp([never])
    tracker = outputs.OutputTracker(app, added.append, lambda s: None)
    app.screenAdded.emit(never)
    pump(core, 0.1)
    assert added == [] and tracker._attempts == {}


def test_tracker_forgets_an_output_that_left_while_waiting(core, monkeypatch):
    monkeypatch.setattr(outputs, 'DISPLAY_WAIT_MS', 2)
    added = []
    gone = Screen('')
    app = FakeApp([gone])
    outputs.OutputTracker(app, added.append, lambda s: None)
    app.screenAdded.emit(gone)
    app._screens.clear()
    gone._name = 'HDMI-A-1'
    pump(core, 0.05)
    assert added == []


# ── turning an output through a mocked compositor ──

def install_compositor(monkeypatch, current='normal', outputs_list=None, fail_set=False, boot_fail=False):
    calls = []
    wayland = types.ModuleType('unitotem_node.system.screens.wayland')
    wayland.transform_for = lambda turn, flip: {(0, 0): 'normal', (1, 0): '270', (3, 1): 'flipped-90'}[(turn, flip)]

    async def list_outputs():
        return outputs_list if outputs_list is not None else [SimpleNamespace(name='HDMI-A-1', transform=current)]

    async def set_transform(name, transform):
        calls.append(('set_transform', name, transform))
        if fail_set:
            raise RuntimeError('refused')
    wayland.outputs, wayland.set_transform = list_outputs, set_transform
    boot = types.ModuleType('unitotem_node.system.boot_orientation')

    async def set_turn(name, turn):
        calls.append(('boot', name, turn))
        if boot_fail:
            raise OSError('read-only')
    boot.set_turn = set_turn
    system = types.ModuleType('unitotem_node.system')
    system.boot_orientation = boot
    screens = types.ModuleType('unitotem_node.system.screens')
    screens.wayland = wayland
    root = types.ModuleType('unitotem_node')
    root.system = system
    system.screens = screens
    for name, module in (('unitotem_node', root), ('unitotem_node.system', system), ('unitotem_node.system.screens', screens),
                         ('unitotem_node.system.screens.wayland', wayland), ('unitotem_node.system.boot_orientation', boot)):
        monkeypatch.setitem(sys.modules, name, module)
    return calls


def test_turn_output_sets_the_transform_and_records_it(monkeypatch):
    calls = install_compositor(monkeypatch)
    assert asyncio.run(outputs.turn_output('HDMI-A-1', 1, 0)) is True
    assert calls == [('set_transform', 'HDMI-A-1', '270'), ('boot', 'HDMI-A-1', 1)]


def test_turn_output_leaves_an_already_turned_output_alone(monkeypatch):
    calls = install_compositor(monkeypatch, current='270')
    assert asyncio.run(outputs.turn_output('HDMI-A-1', 1, 0)) is True
    assert calls == [('boot', 'HDMI-A-1', 1)]


def test_turn_output_reports_false_when_the_compositor_cannot(monkeypatch):
    install_compositor(monkeypatch, fail_set=True)
    assert asyncio.run(outputs.turn_output('HDMI-A-1', 1, 0)) is False
    install_compositor(monkeypatch, outputs_list=[])
    assert asyncio.run(outputs.turn_output('HDMI-A-1', 1, 0)) is False


def test_a_failed_boot_record_does_not_undo_the_turn(monkeypatch):
    install_compositor(monkeypatch, boot_fail=True)
    assert asyncio.run(outputs.turn_output('HDMI-A-1', 1, 0)) is True


# ── platform setup ──

def test_es_board_is_read_from_the_device_tree(tmp_path):
    path = tmp_path / 'compatible'
    path.write_bytes(b'raspberrypi,3-model-b\0brcm,bcm2837\0')
    assert platform.is_es_board(str(path))
    path.write_bytes(b'raspberrypi,4-model-b\0brcm,bcm2711\0')
    assert platform.is_es_board(str(path))
    path.write_bytes(b'raspberrypi,5-model-b\0brcm,bcm2712\0')
    assert not platform.is_es_board(str(path))
    assert not platform.is_es_board(str(tmp_path / 'missing'))


def test_es_context_choice():
    assert platform.wants_gles({}, es_board=True) and not platform.wants_gles({}, es_board=False)
    assert platform.wants_gles({'UNITOTEM_GLES': '1'}, es_board=False)
    assert not platform.wants_gles({'UNITOTEM_GLES': '0'}, es_board=True)
    assert platform.wants_gles({'UNITOTEM_GLES': 'maybe'}, es_board=True)


def test_zero_copy_video_follows_the_es_context():
    from unitotem_viewer.native import platform as plat
    env = {}
    assert plat.limit_zero_copy(env, es_board=True) is False and env == {}
    assert plat.limit_zero_copy(env, es_board=False) is True and env['QT_FFMPEG_DISABLE_DRM_ZEROCOPY'] == '1'
    assert plat.limit_zero_copy({'UNITOTEM_GLES': '1'}, es_board=False) is False   # an ES context is forced
    assert plat.limit_zero_copy({'UNITOTEM_GLES': '0'}, es_board=True) is True     # a desktop context is forced
    assert plat.limit_zero_copy({'QT_FFMPEG_DISABLE_DRM_ZEROCOPY': '0'}, es_board=False) is False   # the environment decides
    assert plat.limit_zero_copy({'QT_FFMPEG_DISABLE_DRM_ZEROCOPY': '1'}, es_board=True) is True
