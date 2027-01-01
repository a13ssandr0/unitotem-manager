from pulsectl import Pulse


def get_audio_devices() -> list[dict[str, str | bool | float]]:
    with Pulse() as pulse:
        return [{'name': sink.name, 'description': sink.description, 'muted': bool(sink.mute),
                 'volume': sink.volume.value_flat} for sink in pulse.sink_list()]


def get_default_audio_device() -> str:
    with Pulse() as pulse:
        return pulse.server_info().default_sink_name


def set_default_audio_device(dev: str):
    with Pulse() as pulse:
        pulse.default_set(pulse.get_sink_by_name(dev))


def set_volume(dev: str | None, volume: float):
    with Pulse() as pulse:
        pulse.volume_set_all_chans(pulse.get_sink_by_name(
            dev or pulse.server_info().default_sink_name), volume)


def set_mute(dev: str | None, mute: bool):
    with Pulse() as pulse:
        pulse.mute(pulse.get_sink_by_name(
            dev or pulse.server_info().default_sink_name), mute)


def save_audio_state() -> dict:
    """Default sink and, per sink, its index (new after the node is created again), volume and mute."""
    with Pulse() as pulse:
        return {'default': pulse.server_info().default_sink_name,
                'sinks': {sink.name: (sink.index, sink.volume, sink.mute) for sink in pulse.sink_list()}}


def restore_audio_state(state: dict, partial: bool = False) -> bool:
    """Puts a saved state back on the re-created sinks. False (nothing done) while some are still missing or still the old
    ones, unless `partial`."""
    with Pulse() as pulse:
        sinks = {sink.name: sink for sink in pulse.sink_list()}
        back = {name: sinks[name] for name, (index, _, _) in state['sinks'].items()
                if name in sinks and sinks[name].index != index}
        if len(back) < len(state['sinks']) and not partial:
            return False
        for name, sink in back.items():
            _, volume, mute = state['sinks'][name]
            pulse.volume_set(sink, volume)
            pulse.mute(sink, bool(mute))
        default = state['default']
        if default in sinks and pulse.server_info().default_sink_name != default:
            pulse.default_set(sinks[default])
        return True
