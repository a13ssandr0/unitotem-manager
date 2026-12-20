"""Brightness: VCP 10 parsing, backlight discovery in a fixture tree, range mapping, write coalescing, persistence and the API."""
import asyncio
import dataclasses

import pytest

from api.ws.responses import WSBroadcast, WSResponse
from unitotem_node.api.display_screens import Screens
from utils.models.user import UserPerms
from unitotem_node.models.screen_control import OutputConfig, ScreenControl
from unitotem_node.system.screens import brightness, control, ddc_ctl, wayland
from unitotem_node.system.screens.ddc import parse_getvcp_terse


# ── parsing and mapping ──────────────────────────────────────────────────────

def test_vcp10_terse_real_output_and_noise():
    v = parse_getvcp_terse('VCP 10 C 20 100\n')
    assert (v.code, v.kind, v.value, v.max_value) == ('10', 'C', 20, 100)
    noisy = 'DRM connector info not found\nDisplay 1\nVCP 10 C 7 255\n'
    assert parse_getvcp_terse(noisy).max_value == 255
    assert parse_getvcp_terse('VCP 10 ERR') is None


def test_range_mapping_and_floors():
    assert brightness.to_raw(50, 255, 'ddc') == 128
    assert brightness.to_raw(0, 255, 'ddc') == 0
    assert brightness.to_raw(0, 255, 'backlight') == 1          # never fully off
    assert brightness.to_raw(1, 7, 'backlight') == 1
    assert brightness.to_raw(100, 7, 'backlight') == 7
    assert brightness.to_percent(128, 255) == 50
    assert brightness.to_percent(5, 0) == 0
    assert brightness.clamp_percent(0, 'backlight') == 1
    assert brightness.clamp_percent(0, 'ddc') == 0
    assert brightness.clamp_percent(500, 'ddc') == 100
    assert brightness.clamp_percent(-5, 'ddc') == 0
    for bad in ('50', 5.5, None, True, [1]):
        with pytest.raises(ValueError):
            brightness.clamp_percent(bad, 'ddc')


def _make(root, name, kind, max_, cur, connector=None, actual=True):
    d = root / 'class' / name
    d.mkdir(parents=True)
    (d / 'max_brightness').write_text(f'{max_}\n')
    (d / 'brightness').write_text(f'{cur}\n')
    if actual:
        (d / 'actual_brightness').write_text(f'{cur}\n')
    (d / 'type').write_text(kind + '\n')
    target = root / 'drm' / (f'card0-{connector}' if connector else 'platform-dev')
    target.mkdir(parents=True, exist_ok=True)
    (d / 'device').symlink_to(target)
    return d


def test_discover_and_assign(tmp_path):
    _make(tmp_path, 'intel_backlight', 'raw', 96000, 48000, 'eDP-1')
    _make(tmp_path, 'acpi_video0', 'firmware', 100, 50, 'eDP-1')
    _make(tmp_path, 'rpi_backlight', 'raw', 255, 255)
    (tmp_path / 'class' / 'broken').mkdir()
    found = brightness.discover(tmp_path / 'class')
    assert {b.name for b in found} == {'intel_backlight', 'acpi_video0', 'rpi_backlight'}
    assigned = brightness.assign(['eDP-1', 'HDMI-A-1'], found)
    assert assigned['eDP-1'].name == 'acpi_video0'               # firmware beats raw
    assert 'HDMI-A-1' not in assigned
    # a device naming no connector goes to the single internal output
    only = [b for b in found if b.name == 'rpi_backlight']
    assert brightness.assign(['DSI-1', 'HDMI-A-1'], only)['DSI-1'].name == 'rpi_backlight'
    assert brightness.assign(['HDMI-A-1'], only) == {}
    assert brightness.assign(['DSI-1', 'eDP-1'], only) == {}      # ambiguous: no guess


def _hybrid_tree(root):
    """A hybrid laptop: two ACPI video backlights that name a GPU (not a connector), the panel on the Intel GPU, a VGA connector on the AMD GPU."""
    intel = root / 'devices' / 'pci0000:00' / '0000:00:02.0'
    amd = root / 'devices' / 'pci0000:00' / '0000:00:01.0' / '0000:01:00.0'
    (intel / 'drm' / 'card1' / 'card1-LVDS-1').mkdir(parents=True)
    (amd / 'drm' / 'card0' / 'card0-VGA-1').mkdir(parents=True)
    (root / 'drm').mkdir(parents=True)
    (root / 'drm' / 'card1-LVDS-1').symlink_to(intel / 'drm' / 'card1' / 'card1-LVDS-1')
    (root / 'drm' / 'card0-VGA-1').symlink_to(amd / 'drm' / 'card0' / 'card0-VGA-1')
    for name, gpu in (('acpi_video0', amd), ('acpi_video1', intel)):
        d = root / 'class' / name
        d.mkdir(parents=True)
        (d / 'type').write_text('firmware')
        (d / 'max_brightness').write_text('15')
        (d / 'brightness').write_text('15')
        (d / 'device').symlink_to(gpu)
    return intel, amd


def test_acpi_backlights_naming_a_gpu_go_to_the_panel_of_that_gpu(tmp_path):
    _hybrid_tree(tmp_path)
    found = brightness.discover(tmp_path / 'class')
    assert {b.name: b.pci for b in found} == {'acpi_video0': '0000:01:00.0', 'acpi_video1': '0000:00:02.0'}
    pci = brightness.connector_devices(tmp_path / 'drm')
    assert pci == {'LVDS-1': '0000:00:02.0', 'VGA-1': '0000:01:00.0'}
    assigned = brightness.assign(['LVDS-1', 'VGA-1'], found, pci)
    assert assigned['LVDS-1'].name == 'acpi_video1'
    assert 'VGA-1' not in assigned                      # an external output has no backlight
    assert brightness.assign(['LVDS-1', 'VGA-1'], found) == {}      # without the GPU map nothing is guessed (two unnamed devices)


def test_two_panels_on_one_gpu_are_not_guessed(tmp_path):
    _hybrid_tree(tmp_path)
    found = brightness.discover(tmp_path / 'class')
    pci = {'LVDS-1': '0000:00:02.0', 'eDP-1': '0000:00:02.0'}
    assert brightness.assign(['LVDS-1', 'eDP-1'], found, pci) == {}


def test_missing_drm_dir_gives_no_connectors(tmp_path):
    assert brightness.connector_devices(tmp_path / 'absent') == {}


def test_backlight_read_write_clamps(tmp_path):
    _make(tmp_path, 'bl', 'raw', 10, 4, actual=False)
    bl = brightness.discover(tmp_path / 'class')[0]
    assert brightness.read_backlight(bl) == 4
    brightness.write_backlight(bl, 0)
    assert (bl.path / 'brightness').read_text() == '1'
    brightness.write_backlight(bl, 99)
    assert (bl.path / 'brightness').read_text() == '10'


# ── coalescing with a fake clock ─────────────────────────────────────────────

def test_coalescer_writes_newest_value_and_keeps_interval():
    async def scenario():
        now = [0.0]
        slept = []

        async def sleep(seconds):
            slept.append(seconds)
            now[0] += seconds

        co = brightness.Coalescer(clock=lambda: now[0], sleep=sleep)
        written = []

        async def write(v):
            written.append((v, now[0]))

        co.submit('a', 10, write, 0.25)
        await co.wait('a')
        for v in (20, 30, 40, 50):                  # a drag between two writes
            co.submit('a', v, write, 0.25)
        assert co.busy('a')
        await co.wait('a')
        assert [v for v, _ in written] == [10, 50]
        assert written[1][1] - written[0][1] >= 0.25 - 1e-9
        assert not co.busy('a')

    asyncio.run(scenario())


def test_coalescer_survives_a_failing_write_and_reports_it():
    async def scenario():
        co = brightness.Coalescer()
        seen = []

        async def write(v):
            raise OSError('nope')

        async def done(v, err):
            seen.append((v, str(err)))

        co.submit('a', 1, write, 0, done)
        await co.wait('a')
        assert seen == [(1, 'nope')]

    asyncio.run(scenario())


# ── control: backend choice, persistence, wake, API ──────────────────────────

@pytest.fixture
def rig(monkeypatch, tmp_path):
    monkeypatch.setattr(control, 'STATE_FILE', tmp_path / 'screen_state.json')
    state = {'outputs': [wayland.Output(name='HDMI-A-1', connected=True, active=True, width=1920, height=1080, x=0, y=0,
                                         rotation='normal')],
             'ddc_ok': (True, ''), 'writes': [], 'saves': 0, 'notified': [], 'ddc_fail': None}

    async def outputs():
        return state['outputs']

    async def available():
        return state['ddc_ok']

    async def setvcp(bus, code, value):
        if state['ddc_fail']:
            raise ddc_ctl.DdcError(state['ddc_fail'])
        state['writes'].append((bus, code, value))

    async def tools():
        return {'ddc': state['ddc_ok'], 'cec_devices': []}

    async def listener(name):
        state['notified'].append(name)

    monkeypatch.setattr(wayland, 'outputs', outputs)
    monkeypatch.setattr(ddc_ctl, 'available', available)
    monkeypatch.setattr(ddc_ctl, 'setvcp', setvcp)
    monkeypatch.setattr(control, '_tools', tools)
    monkeypatch.setattr(ScreenControl, 'save', lambda self: state.__setitem__('saves', state['saves'] + 1))
    control.screen_control.outputs['HDMI-A-1'] = OutputConfig(
        ddc_bus=10, ddc_features=['10', 'D6'], ddc_brightness_max=100, ddc_brightness=20)
    control._commanded_off.clear()
    control._brightness_errors.clear()
    control.set_brightness_listener(listener)
    yield state
    control.set_brightness_listener(None)
    control._commanded_off.clear()
    control.screen_control.outputs.pop('HDMI-A-1', None)


@pytest.fixture(autouse=True)
def _discover_fixture(monkeypatch, tmp_path):
    real = brightness.discover
    monkeypatch.setattr(brightness, 'discover', lambda root=None: real(tmp_path / 'class'))
    real_devices = brightness.connector_devices
    monkeypatch.setattr(brightness, 'connector_devices', lambda root=None: {} if root is None else real_devices(root))


def run(coro):
    async def go():
        result = await coro
        await asyncio.sleep(0)
        for name in list(control.screen_control.outputs):
            await control._coalescer.wait(name)
        return result
    return asyncio.run(go())


def test_info_ddc_from_probe_and_unavailable_reasons(rig):
    info = run(control.brightness_info('HDMI-A-1'))
    assert (info['available'], info['backend'], info['percent'], info['raw_max'], info['min']) == (True, 'ddc', 20, 100, 0)
    cfg = control.screen_control.outputs['HDMI-A-1']
    cfg.ddc_features = ['D6']
    assert 'no brightness control' in run(control.brightness_info('HDMI-A-1'))['reason']
    cfg.ddc_bus = None
    assert 'no backlight and no DDC/CI' in run(control.brightness_info('HDMI-A-1'))['reason']
    cfg.ddc_bus, cfg.ddc_features = 10, ['10']
    rig['ddc_ok'] = (False, 'ddcutil is not installed')
    assert run(control.brightness_info('HDMI-A-1'))['reason'] == 'ddcutil is not installed'


def test_set_ddc_scales_to_the_monitor_range_and_persists(rig):
    control.screen_control.outputs['HDMI-A-1'].ddc_brightness_max = 255
    info = run(control.set_brightness('HDMI-A-1', 50))
    assert rig['writes'] == [(10, '10', 128)]
    assert control.screen_control.outputs['HDMI-A-1'].brightness == 50
    assert info['percent'] == 50 and rig['saves'] == 1 and rig['notified'] == ['HDMI-A-1']


def test_a_drag_is_coalesced(rig):
    async def go():
        for v in range(1, 40):
            await control.set_brightness('HDMI-A-1', v)
        await control._coalescer.wait('HDMI-A-1')
    asyncio.run(go())
    values = [w[2] for w in rig['writes']]
    assert values[-1] == 39 and len(values) <= 3
    assert control.screen_control.outputs['HDMI-A-1'].brightness == 39


def test_invalid_input_is_refused(rig):
    for bad in ('5', 3.5, None, True):
        with pytest.raises(control.ScreenControlError):
            run(control.set_brightness('HDMI-A-1', bad))
    assert run(control.set_brightness('HDMI-A-1', 1000))['percent'] == 100
    with pytest.raises(ValueError):
        run(control.set_brightness('../x', 5))
    assert rig['writes'][-1][2] == 100


def test_failed_write_is_reported_not_raised(rig):
    rig['ddc_fail'] = 'DDC communication failed'
    info = run(control.set_brightness('HDMI-A-1', 30))
    assert run(control.brightness_info('HDMI-A-1'))['error'] == 'DDC communication failed'
    assert info['percent'] == 30


def test_monitor_believed_off_is_not_asked_and_gets_the_value_on_wake(rig):
    control._commanded_off['HDMI-A-1'] = {'mechanism': 'ddc', 'at': 0}
    info = run(control.set_brightness('HDMI-A-1', 70))
    assert rig['writes'] == [] and info['deferred'] and info['percent'] == 70
    assert run(control.apply_wanted('HDMI-A-1')) is False and rig['writes'] == []
    control._commanded_off.clear()                           # the wake
    assert run(control.apply_wanted('HDMI-A-1')) is True
    assert rig['writes'] == [(10, '10', 70)]


def test_inactive_output_is_deferred(rig):
    rig['outputs'][0] = dataclasses.replace(rig['outputs'][0], active=False)
    run(control.set_brightness('HDMI-A-1', 10))
    assert rig['writes'] == []


def test_apply_all_at_start_skips_unset_and_off(rig):
    control.screen_control.outputs['DP-9'] = OutputConfig(brightness=40)
    try:
        run(control.apply_all())
        assert rig['writes'] == []                           # HDMI-A-1 has none stored, DP-9 has no backend
        control.screen_control.outputs['HDMI-A-1'].brightness = 33
        run(control.apply_all())
        assert rig['writes'] == [(10, '10', 33)]
    finally:
        control.screen_control.outputs.pop('DP-9', None)


def test_reapply_after_wake_retries_until_it_works(rig, monkeypatch):
    async def fast(_):
        return None
    monkeypatch.setattr(asyncio, 'sleep', fast)
    control.screen_control.outputs['HDMI-A-1'].brightness = 60
    rig['ddc_fail'] = 'DDC communication failed'
    attempts = []
    real = control.apply_wanted

    async def counting(name):
        attempts.append(1)
        if len(attempts) == 3:
            rig['ddc_fail'] = None
        return await real(name)
    monkeypatch.setattr(control, 'apply_wanted', counting)
    asyncio.run(control._reapply('HDMI-A-1'))
    assert len(attempts) == 3 and rig['writes'] == [(10, '10', 60)]


def test_backlight_backend_clamps_to_one_and_writes_sysfs(rig, tmp_path):
    _make(tmp_path, 'intel_backlight', 'raw', 200, 100, 'HDMI-A-1')
    info = run(control.set_brightness('HDMI-A-1', 0))
    assert info['backend'] == 'backlight' and info['min'] == 1 and info['percent'] == 1
    assert (tmp_path / 'class' / 'intel_backlight' / 'brightness').read_text() == '2'
    assert rig['writes'] == []                               # no DDC when a backlight exists
    assert control.screen_control.outputs['HDMI-A-1'].brightness == 1
    run(control.set_brightness('HDMI-A-1', 100))
    assert (tmp_path / 'class' / 'intel_backlight' / 'brightness').read_text() == '200'


def test_screens_carries_brightness_and_backup_keeps_wanted_only(rig):
    control.screen_control.outputs['HDMI-A-1'].brightness = 44
    entry = asyncio.run(control.screens())[0]
    assert entry['brightness']['percent'] == 44 and entry['brightness']['backend'] == 'ddc'
    from unitotem_node import _export_screens
    exported = _export_screens()['HDMI-A-1']
    assert exported['brightness'] == 44 and 'ddc_brightness_max' not in exported and 'ddc_brightness' not in exported


def test_api_commands_answer_on_brightness(rig):
    api = Screens(None, None)
    reply = run(api.set_brightness('HDMI-A-1', 25))
    assert isinstance(reply, WSBroadcast)
    assert reply.kwargs['brightness']['percent'] == 25 and reply.kwargs['name'] == 'HDMI-A-1'
    assert isinstance(run(api.set_brightness('HDMI-A-1', 'x')), WSResponse)
    assert isinstance(run(api.set_brightness('bad name', 5)), WSResponse)
    assert isinstance(run(api.brightness('HDMI-A-1')), WSBroadcast)
    assert Screens.set_brightness.perms == Screens.brightness.perms == {UserPerms.power}
