""""Keep output active": the WirePlumber drop-in, its restart, the API and the backup part. Pulse and systemd are fakes."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from pulsectl import PulseError

import unitotem_node as node
from unitotem_node.api import audio as audio_api
from unitotem_node.models import audio_keep as model
from unitotem_node.system import audio as system_audio
from unitotem_node.system import audio_keep

HDMI, USB = 'alsa_output.pci-0000_00_1f.3.hdmi-stereo', 'alsa_output.usb-DAC.analog-stereo'


class Server:
    """A sound server: a restart makes new sinks (new index) that come back with other levels."""

    def __init__(self):
        self.index = 0
        self.restarts = 0
        self.error = None
        self.down = False
        self.sinks = {name: self.sink(name, 0.4, 1) for name in (HDMI, USB)}
        self.default = USB

    def sink(self, name, volume, mute):
        self.index += 1
        return SimpleNamespace(name=name, description=name, index=self.index, mute=mute,
                               volume=SimpleNamespace(value_flat=volume))

    async def restart(self):
        self.restarts += 1
        if self.error:
            raise self.error
        self.sinks = {name: self.sink(name, 1.0, 0) for name in self.sinks}
        self.default = HDMI

    # the pulsectl interface
    def __enter__(self):
        if self.down:
            raise PulseError('connection refused')
        return self

    def __exit__(self, *exc):
        return False

    def sink_list(self):
        return list(self.sinks.values())

    def server_info(self):
        return SimpleNamespace(default_sink_name=self.default)

    def default_set(self, sink):
        self.default = sink.name

    def volume_set(self, sink, volume):
        sink.volume = volume

    def mute(self, sink, mute):
        sink.mute = int(mute)


@pytest.fixture
def server(tmp_path, monkeypatch):
    from utils.models.command_line import cmdargs
    monkeypatch.setitem(cmdargs.__dict__, 'assets_file', tmp_path / 'assets.json')
    fake = Server()
    stored = model.AudioKeep()
    monkeypatch.setattr(model, 'audio_keep', stored)
    monkeypatch.setattr(audio_keep, 'audio_keep', stored)
    monkeypatch.setattr(audio_api, 'audio_keep', stored)
    monkeypatch.setattr(system_audio, 'Pulse', lambda: fake)
    monkeypatch.setattr(audio_api, 'get_audio_devices', system_audio.get_audio_devices)
    monkeypatch.setattr(audio_api, 'get_default_audio_device', system_audio.get_default_audio_device)
    monkeypatch.setattr(audio_keep, '_restart_wireplumber', fake.restart)
    monkeypatch.setattr(audio_keep, '_lock', asyncio.Lock())
    monkeypatch.setattr(audio_keep, 'POLL_INTERVAL', 0)
    monkeypatch.setattr(audio_keep, 'RESTART_TIMEOUT', 0.05)
    return fake


def conf():
    return audio_keep.CONF_FILE.read_text()


def stored_file(tmp_path):
    return json.loads((tmp_path / 'audio.json').read_text())['outputs']


def switch(device, value):
    return asyncio.run(audio_api.Audio(None, None).set_keep_active(device, value))


def kept(reply):
    return {d['name']: d['keep_active'] for d in reply.kwargs['devices']}


def test_the_drop_in_disables_suspend_for_exactly_the_chosen_outputs():
    text = audio_keep.render([USB, HDMI])
    sections = text.split('\n', 1)[1]
    alsa = sections.split('monitor.bluez.rules = ')[0].removeprefix('monitor.alsa.rules = ')
    assert json.loads(alsa) == [{'matches': [{'node.name': HDMI}, {'node.name': USB}],
                                 'actions': {'update-props': {'session.suspend-timeout-seconds': 0,
                                                              'node.always-process': True}}}]
    assert 'monitor.bluez.rules = ' in sections
    assert audio_keep.render([]) is None


@pytest.mark.parametrize('name', ['~alsa.*', '!x', 'a"}]', 'a\nb', '', 5])
def test_a_name_that_is_no_sink_name_never_reaches_the_file(name):
    with pytest.raises(ValueError):
        audio_keep.render([name])


def test_switching_on_and_off_keeps_default_volume_and_mute(server, tmp_path):
    reply = switch(HDMI, True)
    assert kept(reply) == {HDMI: True, USB: False}
    assert HDMI in conf() and USB not in conf()
    assert stored_file(tmp_path) == [HDMI] and server.restarts == 1
    assert server.default == USB == reply.kwargs['default']
    assert {(s.volume.value_flat, s.mute) for s in server.sinks.values()} == {(0.4, 1)}

    assert kept(switch(HDMI, False)) == {HDMI: False, USB: False}
    assert not audio_keep.CONF_FILE.exists() and stored_file(tmp_path) == [] and server.restarts == 2


def test_setting_the_same_value_again_does_not_restart(server):
    switch(HDMI, True)
    switch(HDMI, True)
    assert server.restarts == 1


def test_only_a_listed_output_and_a_boolean_are_accepted(server):
    for args in (('alsa_output.other', True), (HDMI, 'yes')):
        with pytest.raises(ValueError):
            switch(*args)
    assert server.restarts == 0 and not audio_keep.CONF_FILE.exists()


def test_a_failed_restart_stores_nothing_and_leaves_the_previous_file(server):
    switch(HDMI, True)
    before = conf()
    server.error = OSError('no user bus')
    assert kept(switch(USB, True)) == {HDMI: True, USB: False}
    assert conf() == before and model.audio_keep.outputs == [HDMI]


def test_without_a_sound_server_the_switch_changes_nothing(server):
    server.down = True
    reply = switch(HDMI, True)
    assert reply.kwargs['available'] is False
    assert server.restarts == 0 and model.audio_keep.outputs == []


def test_start_up_converges_from_any_file_state(server):
    model.audio_keep.outputs = [HDMI]
    assert asyncio.run(audio_keep.converge()) is True           # missing
    assert asyncio.run(audio_keep.converge()) is False          # already right
    audio_keep.CONF_FILE.write_text('garbage')
    assert asyncio.run(audio_keep.converge()) is True
    assert HDMI in conf()
    model.audio_keep.outputs = []
    assert asyncio.run(audio_keep.converge()) is True           # left over
    assert not audio_keep.CONF_FILE.exists() and server.restarts == 3


def test_start_up_with_nothing_chosen_touches_nothing(server):
    assert asyncio.run(audio_keep.converge()) is False and server.restarts == 0


def test_the_stored_list_loads_back_and_a_damaged_file_gives_the_default(server, tmp_path):
    switch(HDMI, True)
    assert model.AudioKeep.load().outputs == [HDMI]
    for damaged in ('not json', '{"outputs": ["~.*"]}', '[1]'):
        (tmp_path / 'audio.json').write_text(damaged)
        assert model.AudioKeep.load().outputs == []


def test_backup_restore_and_reset(server, tmp_path):
    part = next(p for p in node.BACKUP if p.key == 'audio_keep_active')
    asyncio.run(part.restore([USB, 'alsa_output.absent'], '2026.12'))
    assert part.export() == ['alsa_output.absent', USB] == stored_file(tmp_path)
    assert USB in conf()
    for bad in ('x', [USB, '~.*']):
        with pytest.raises(ValueError):
            asyncio.run(part.restore(bad, '2026.12'))
    asyncio.run(part.reset())
    assert part.export() == [] and not audio_keep.CONF_FILE.exists()
