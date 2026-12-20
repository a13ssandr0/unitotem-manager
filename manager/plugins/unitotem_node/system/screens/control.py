"""
The facade of screen control: what can be done to each output, and doing it.

Mechanisms: the compositor's own outputs (always there with a display), DDC/CI, CEC, Wake-on-LAN and serial. The first three are probed;
WOL and serial exist only when configured for the output. See docs/manager/screens-and-touch.md (unitotem repository) for the capability model.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Optional

from loguru import logger

from unitotem_node.models.screen_control import OutputConfig, ScreenControl, screen_control
from . import brightness, cec, ddc_ctl, gpio, serial, wayland, wol
from ._exec import ToolMissing, ToolTimeout
from .ddc import DdcError
from utils.outputs import find_renamed
from .identity import same_output
from .mechanism import NoMechanismAvailable, candidates

_power_locks: dict[str, asyncio.Lock] = {}
_probing: Optional[asyncio.Task] = None

# What WE switched off through a mechanism the compositor cannot see: a monitor put to standby over DDC/CI, CEC or a serial command keeps
# its link and its EDID powered, so the compositor goes on listing the output as driven and a DDC read-back of 0xD6 may still say
# "on" (measured on an LG Ultrafine and on a Realtek board: the panel was dark, the output active, 0xD6 unchanged or 0x02).
# The only truth about such a screen is what was commanded; it is forgotten by a switch-on and when the output disappears
# (the monitor drops its link for an instant when it is switched on by hand). Kept in a state file (not in the configuration, not in
# the backup) so a restart, a resume or a power cut still knows which screens WE put to standby and must wake with the same mechanism.
_BLIND_MECHANISMS = ('ddc', 'cec', 'serial', 'gpio')
STATE_FILE = Path(os.environ.get('UNITOTEM_SCREEN_STATE', '/var/lib/unitotem/screen_state.json'))


def _load_commanded() -> dict[str, dict]:
    try:
        data = json.loads(STATE_FILE.read_text())
        return {k: v for k, v in data.get('commanded_off', {}).items()
                if isinstance(v, dict) and v.get('mechanism') in _BLIND_MECHANISMS}
    except (OSError, ValueError, AttributeError):
        return {}


_commanded_off: dict[str, dict] = _load_commanded()
# Outputs the operator (web UI, timers, API) switched since the manager started: the start-up wake-up must leave them alone
_operator_touched: set[str] = set()


def _save_commanded():
    try:
        tmp = STATE_FILE.with_suffix('.tmp')
        tmp.write_text(json.dumps({'commanded_off': _commanded_off}))
        tmp.replace(STATE_FILE)
    except OSError as exc:
        logger.warning('Cannot save the screen state to {}: {}', STATE_FILE, exc)


class ScreenControlError(Exception):
    """Something the operator can act on: a message for the web UI."""


def _lock(name: str) -> asyncio.Lock:
    return _power_locks.setdefault(name, asyncio.Lock())


async def _tools() -> dict:
    """What is installed and usable right now."""
    ddc_ok, ddc_reason = await ddc_ctl.available()
    return {'ddc': (ddc_ok, ddc_reason), 'cec_devices': await cec.devices()}


async def _cec_device(name: str, cfg: OutputConfig, adapters: list) -> Optional[str]:
    """The CEC adapter of an output: the one chosen for it, else the one wired to its connector."""
    if cfg.cec_device:
        return cfg.cec_device
    return await cec.device_for_output(name, adapters) if adapters else None


def _availability(name: str, cfg: OutputConfig, x_output: Optional[wayland.Output], tools: dict,
                  cec_device: Optional[str] = None) -> dict[str, dict]:
    """{mechanism: {'available': bool, 'reason': str}} for one output."""
    ddc_ok, ddc_reason = tools['ddc']
    adapters = tools['cec_devices']
    result = {
        'output': {'available': x_output is not None,
                   'reason': '' if x_output is not None else 'the output is not connected to the compositor'},
        'ddc': {'available': ddc_ok and cfg.ddc_bus is not None and ddc_ctl.VCP_POWER in cfg.ddc_features,
                'reason': '' if ddc_ok and cfg.ddc_bus is not None and ddc_ctl.VCP_POWER in cfg.ddc_features else
                (ddc_reason or ('no DDC/CI found on this output (run a probe)' if cfg.ddc_bus is None
                                else 'this monitor has DDC/CI but no power control over it'))},
        'cec': {'available': cec_device is not None,
                'reason': '' if cec_device is not None else
                ('no CEC adapter' if not adapters else 'no CEC adapter is wired to this output: choose one')},
        'wol': {'available': cfg.wol is not None, 'reason': '' if cfg.wol else 'no MAC address configured'},
        'serial': {'available': cfg.serial is not None,
                   'reason': '' if cfg.serial else 'no serial port configured'},
        'gpio': dict(zip(('available', 'reason'), gpio.availability(cfg.gpio))),
    }
    return result


def _adopt_renamed(present: list[str]):
    """Settings saved under an output's old name (X server spelling) move to its name under the compositor."""
    changed = False
    for old in list(screen_control.outputs):
        renamed = find_renamed(old, present)
        if renamed is None:
            continue
        if renamed not in screen_control.outputs:
            logger.info('Screen {} is now called {}: its settings follow', old, renamed)
            screen_control.outputs[renamed] = screen_control.outputs.pop(old)
        else:
            logger.info('Screen {} is now called {}, which has settings of its own: the old entry is dropped', old, renamed)
            del screen_control.outputs[old]
        changed = True
    if changed:
        screen_control.save()


async def screens() -> list[dict]:
    """Every output we know about: the ones X reports plus the configured ones that are not connected right now
    (a monitor in deep standby may disappear from X altogether)."""
    x_outputs = {o.name: o for o in await wayland.outputs()}
    _adopt_renamed(list(x_outputs))
    tools = await _tools()
    names = list(x_outputs) + [n for n in screen_control.outputs if n not in x_outputs]
    backlights = brightness.assign(names, await asyncio.to_thread(brightness.discover), await asyncio.to_thread(brightness.connector_devices))
    gone = [n for n in _commanded_off if n not in x_outputs]
    for name in gone:
        _commanded_off.pop(name)        # the link dropped: the monitor was switched on again (or is gone)
    if gone:
        _save_commanded()
    out = []
    for name in names:
        cfg = screen_control.outputs.get(name) or OutputConfig()
        x = x_outputs.get(name)
        out.append({
            'name': name,
            'connected': x is not None,
            'active': bool(x and x.active),
            # switched off by us through DDC/CEC/serial: the compositor cannot know (see _commanded_off)
            'commanded_off': _commanded_off.get(name),
            'geometry': {'x': x.x, 'y': x.y, 'width': x.width, 'height': x.height, 'rotation': x.rotation} if x else None,
            'identity': cfg.identity,
            'mechanisms': _availability(name, cfg, x, tools, await _cec_device(name, cfg, tools['cec_devices'])),
            'ddc_features': cfg.ddc_features,
            'brightness': _brightness_info(name, cfg, tools['ddc'], x, backlights.get(name)),
            'input_sources': {k: v for k, v in cfg.ddc_capabilities.get(ddc_ctl.VCP_INPUT, {}).items()},
            'config': {
                'on_mechanism': cfg.on_mechanism, 'off_mechanism': cfg.off_mechanism,
                'power_on_at_start': cfg.power_on_at_start,
                'wol': cfg.wol.model_dump() if cfg.wol else None,
                'serial': cfg.serial.model_dump() if cfg.serial else None,
                'gpio': cfg.gpio.model_dump() if cfg.gpio else None,
                'cec_device': cfg.cec_device,
            },
            'cec_devices': [d.path for d in tools['cec_devices']],
        })
    return out


async def _probe_brightness(name: str, cfg: OutputConfig):
    """Range and value of VCP 10, read once per probe; a monitor believed off is not asked (the earlier reading stays)."""
    if ddc_ctl.VCP_BRIGHTNESS not in cfg.ddc_features or name in _commanded_off:
        return
    try:
        value = await ddc_ctl.getvcp(cfg.ddc_bus, ddc_ctl.VCP_BRIGHTNESS)
    except (DdcError, ToolTimeout, ToolMissing) as exc:
        logger.warning('Cannot read the brightness of {}: {}', name, exc)
        return
    if value is None or not value.max_value or value.kind != 'C':
        cfg.ddc_features = [c for c in cfg.ddc_features if c != ddc_ctl.VCP_BRIGHTNESS]
        cfg.ddc_brightness_max = cfg.ddc_brightness = None
        return
    cfg.ddc_brightness_max, cfg.ddc_brightness = value.max_value, min(value.value, value.max_value)


async def _probe(only: Optional[str]):
    tools = await _tools()
    x_outputs = {o.name: o for o in await wayland.outputs()}
    identities = await wayland.identities()
    detected = []
    if tools['ddc'][0]:
        try:
            detected = await ddc_ctl.detect()
        except (ToolMissing, ToolTimeout) as exc:
            logger.warning('DDC detection failed: {}', exc)
    for name in x_outputs:
        if only and name != only:
            continue
        cfg = screen_control.output(name)
        cfg.identity = identities.get(name)
        match = next((d for d in detected if d.bus is not None and (
            (d.monitor and cfg.identity and d.monitor == cfg.identity) or
            (d.connector and same_output(name, d.connector)))), None)
        cfg.ddc_bus = match.bus if match else None
        if match:
            try:
                cfg.ddc_capabilities = await ddc_ctl.capabilities(match.bus)
            except (DdcError, ToolTimeout, ToolMissing) as exc:
                logger.warning('Cannot read the capabilities of {}: {}', name, exc)
            cfg.ddc_features = await ddc_ctl.probe_features(match.bus, cfg.ddc_capabilities)
            await _probe_brightness(name, cfg)
        else:
            cfg.ddc_features = []
        logger.info('Probed {}: identity {} ddc bus {}', name, cfg.identity, cfg.ddc_bus)
    screen_control.save()


async def probe(only: Optional[str] = None, on_done=None):
    """Start the probe in the background (capabilities cost ~30 s per monitor) and return at once. `on_done` is
    awaited when it ends, whatever the outcome."""
    global _probing
    if _probing is not None and not _probing.done():
        return

    async def job():
        try:
            await _probe(only)
        except Exception:
            logger.exception('Screen probe failed')
        finally:
            if on_done is not None:
                await on_done()

    _probing = asyncio.get_running_loop().create_task(job(), name='screen_probe')


def probing() -> bool:
    return _probing is not None and not _probing.done()


async def _x_output(name: str) -> Optional[wayland.Output]:
    return next((o for o in await wayland.outputs() if o.name == name), None)


async def _do_power(name: str, mechanism: str, on: bool, cfg: OutputConfig, x: Optional[wayland.Output]):
    if mechanism == 'output':
        await wayland.set_power(name, on, known=x)
    elif mechanism == 'ddc':
        was_off_by_us = _commanded_off.get(name, {}).get('mechanism') == 'ddc'
        await ddc_ctl.set_power(cfg.ddc_bus, on, cfg.ddc_capabilities, wake_reset=was_off_by_us)
    elif mechanism == 'cec':
        device = await _cec_device(name, cfg, await cec.devices())
        if device is None:
            raise ScreenControlError('no CEC adapter is wired to this output')
        await cec.set_power(device, on)
    elif mechanism == 'wol':
        await wol.wake(cfg.wol.mac, cfg.wol.broadcast, cfg.wol.port, cfg.wol.interface, cfg.wol.repeat)
    elif mechanism == 'serial':
        command = cfg.serial.on_command if on else cfg.serial.off_command
        if not command:
            raise ScreenControlError(f'no serial command configured to switch {"on" if on else "off"}')
        await serial.send(cfg.serial.port, cfg.serial.baud, command)
    elif mechanism == 'gpio':
        g = cfg.gpio
        try:
            if g.mode == 'level':
                await gpio.set_level(g.chip, g.line, g.active_low, on)
            elif on and x is not None and name not in _commanded_off:
                # a power button toggles: pressing it on a screen that is on would switch it off
                raise ScreenControlError('the screen is already on')
            else:
                await gpio.pulse(g.chip, g.line, g.active_low, g.pulse_ms)
        except gpio.GpioError as exc:
            raise ScreenControlError(str(exc)) from exc


async def set_power(name: str, state: str, mechanism: str = 'auto', operator: bool = True) -> str:
    """Switch an output on or off. Returns the mechanism that did it. On 'auto' the mechanisms are tried in order
    until one works; an explicit one is the only attempt."""
    if state not in ('on', 'off'):
        raise ScreenControlError("state must be 'on' or 'off'")
    on = state == 'on'
    if operator:
        _operator_touched.add(name)
    async with _lock(name):
        cfg = screen_control.output(name)
        x = await _x_output(name)
        tools = await _tools()
        availability = _availability(name, cfg, x, tools, await _cec_device(name, cfg, tools['cec_devices']))
        available = {m for m, v in availability.items() if v['available']}
        if on:
            # WOL and serial are about waking something the compositor cannot see; it can only switch on what it lists
            pass
        else:
            available.discard('wol')
        preference = mechanism if mechanism != 'auto' else (cfg.on_mechanism if on else cfg.off_mechanism)
        try:
            order = candidates(available, state, preference,  # type: ignore[arg-type]
                               commanded_off=_commanded_off.get(name, {}).get('mechanism'))
        except NoMechanismAvailable as exc:
            raise ScreenControlError(str(exc)) from exc
        errors = []
        for mech in order:
            try:
                logger.info('Screen {}: switching {} with {}', name, state, mech)
                await _do_power(name, mech, on, cfg, x)
                if on or mech not in _BLIND_MECHANISMS:
                    changed = _commanded_off.pop(name, None) is not None
                else:
                    _commanded_off[name] = {'mechanism': mech, 'at': int(time.time())}
                    changed = True
                if changed:
                    _save_commanded()
                if on:
                    reapply_after_wake(name)
                return mech
            except (RuntimeError, DdcError, ToolMissing, ToolTimeout, OSError, ValueError, ScreenControlError) as exc:
                logger.warning('Screen {}: {} failed to switch {}: {}', name, mech, state, exc)
                errors.append(f'{mech}: {exc}')
        raise ScreenControlError('; '.join(errors))


async def power_state(name: str) -> dict:
    """Best-effort: what each mechanism that can tell says about the output. The compositor knows whether the output is driven; DDC and
    CEC are asked only when probed, and many monitors do not answer while off."""
    cfg = screen_control.output(name)
    x = await _x_output(name)
    state = {'output': ('on' if x.active else 'off') if x else None, 'ddc': None, 'cec': None,
             'commanded_off': _commanded_off.get(name)}
    if cfg.ddc_bus is not None and (await ddc_ctl.available())[0]:
        state['ddc'] = await ddc_ctl.power_state(cfg.ddc_bus)
    device = await _cec_device(name, cfg, await cec.devices())
    if device:
        state['cec'] = await cec.power_state(device)
    return state


def _need_ddc(name: str) -> int:
    cfg = screen_control.output(name)
    if cfg.ddc_bus is None:
        raise ScreenControlError('DDC/CI is not available on this output (run a probe)')
    return cfg.ddc_bus


async def set_input(name: str, source: int):
    bus = _need_ddc(name)
    advertised = screen_control.output(name).ddc_capabilities.get(ddc_ctl.VCP_INPUT)
    if advertised and f'{source:02x}' not in advertised:
        # Offering a value the monitor never advertised is a guess; refuse it
        raise ScreenControlError(f'the monitor does not offer input {source:#04x}')
    try:
        await ddc_ctl.setvcp(bus, ddc_ctl.VCP_INPUT, source)
    except DdcError as exc:
        raise ScreenControlError(str(exc)) from exc


async def set_volume(name: str, percent: int):
    bus = _need_ddc(name)
    try:
        current = await ddc_ctl.getvcp(bus, ddc_ctl.VCP_VOLUME)
        if current is None or not current.max_value:
            raise ScreenControlError('this monitor has no volume control over DDC/CI')
        await ddc_ctl.setvcp(bus, ddc_ctl.VCP_VOLUME, round(current.max_value * max(0, min(100, percent)) / 100))
    except DdcError as exc:
        raise ScreenControlError(str(exc)) from exc


async def set_mute(name: str, mute: bool):
    bus = _need_ddc(name)
    try:
        await ddc_ctl.setvcp(bus, ddc_ctl.VCP_MUTE, ddc_ctl.MUTE_ON if mute else ddc_ctl.MUTE_OFF)
    except DdcError as exc:
        raise ScreenControlError(str(exc)) from exc


# ── brightness ────────────────────────────────────────────────────────────────

_coalescer = brightness.Coalescer()
_brightness_errors: dict[str, str] = {}
_reapplying: dict[str, asyncio.Task] = {}
_brightness_listener = None


def set_brightness_listener(callback):
    """`callback(name)` (async) is awaited after a brightness write ended or a wanted value was stored: the node broadcasts it."""
    global _brightness_listener
    _brightness_listener = callback


async def _brightness_changed(name: str):
    if _brightness_listener is not None:
        try:
            await _brightness_listener(name)
        except Exception:
            logger.exception('Brightness update of {} was not delivered', name)


def _deferred(name: str, x: Optional[wayland.Output]) -> bool:
    """A monitor believed off (commanded, or not driven): nothing is sent to it, the wanted value waits for the wake."""
    return name in _commanded_off or x is None or not x.active


def _brightness_backend(cfg: OutputConfig, ddc_state: tuple, bl: Optional[brightness.Backlight]) -> tuple[Optional[str], str]:
    """(backend, reason): the backlight of the output first (kernel interface, fast), else DDC/CI VCP 10."""
    if bl is not None:
        return 'backlight', ''
    if cfg.ddc_bus is None:
        return None, 'no backlight and no DDC/CI on this output'
    if not ddc_state[0]:
        return None, ddc_state[1]
    if ddc_ctl.VCP_BRIGHTNESS not in cfg.ddc_features:
        return None, 'this monitor has no brightness control over DDC/CI (run a probe)'
    if not cfg.ddc_brightness_max:
        return None, 'the brightness range of this monitor is unknown (run a probe)'
    return 'ddc', ''


def _brightness_info(name: str, cfg: OutputConfig, ddc_state: tuple, x: Optional[wayland.Output],
                     bl: Optional[brightness.Backlight]) -> dict:
    backend, reason = _brightness_backend(cfg, ddc_state, bl)
    info = {'available': backend is not None, 'reason': reason, 'backend': backend, 'percent': None,
            'min': 0, 'max': 100, 'raw_max': None, 'deferred': False,
            'pending': _coalescer.busy(name), 'error': _brightness_errors.get(name, '')}
    if backend is None:
        return info
    info['min'] = 1 if backend == 'backlight' else 0
    info['deferred'] = _deferred(name, x)
    if backend == 'backlight':
        info['raw_max'] = bl.max
        raw = brightness.read_backlight(bl)
        info['percent'] = brightness.to_percent(raw, bl.max) if raw is not None else cfg.brightness
        if cfg.brightness is not None and (info['pending'] or info['deferred']):
            info['percent'] = cfg.brightness            # the value on its way is the one to show
    else:
        info['raw_max'] = cfg.ddc_brightness_max
        # DDC is not read on every update (slow): what was wanted, else what the probe read
        if cfg.brightness is not None:
            info['percent'] = cfg.brightness
        elif cfg.ddc_brightness is not None:
            info['percent'] = brightness.to_percent(cfg.ddc_brightness, cfg.ddc_brightness_max)
    if info['percent'] is not None:
        info['percent'] = max(info['min'], info['percent'])
    return info


async def _brightness_context(name: str):
    cfg = screen_control.output(name)
    outputs = await wayland.outputs()
    x = next((o for o in outputs if o.name == name), None)
    names = [o.name for o in outputs] + ([name] if x is None else [])
    bl = brightness.assign(names, await asyncio.to_thread(brightness.discover), await asyncio.to_thread(brightness.connector_devices)).get(name)
    return cfg, x, bl, await ddc_ctl.available()


async def brightness_info(name: str) -> dict:
    cfg, x, bl, ddc_state = await _brightness_context(name)
    return _brightness_info(name, cfg, ddc_state, x, bl)


async def _write_brightness(name: str, backend: str, bl: Optional[brightness.Backlight], percent: int):
    cfg = screen_control.output(name)
    try:
        if backend == 'backlight':
            raw = brightness.to_raw(percent, bl.max, 'backlight')
            await asyncio.to_thread(brightness.write_backlight, bl, raw)
        else:
            raw = brightness.to_raw(percent, cfg.ddc_brightness_max, 'ddc')
            await ddc_ctl.setvcp(cfg.ddc_bus, ddc_ctl.VCP_BRIGHTNESS, raw)
            cfg.ddc_brightness = raw
    except (DdcError, ToolMissing, ToolTimeout, OSError, ValueError) as exc:
        raise ScreenControlError(str(exc)) from exc


def _submit_brightness(name: str, backend: str, bl: Optional[brightness.Backlight], percent: int):
    async def write(value):
        await _write_brightness(name, backend, bl, value)

    async def done(value, error):
        if error is None:
            _brightness_errors.pop(name, None)
        else:
            logger.warning('Screen {}: brightness {} % not written: {}', name, value, error)
            _brightness_errors[name] = str(error)
        if not _coalescer.pending(name):
            screen_control.save()                      # once per burst: the last value
        await _brightness_changed(name)

    interval = brightness.BACKLIGHT_INTERVAL if backend == 'backlight' else brightness.DDC_INTERVAL
    _coalescer.submit(name, percent, write, interval, done)


async def set_brightness(name: str, percent) -> dict:
    """Store the wanted brightness of an output (percent, clamped to the backend's range) and send it, newest value only, unless the
    monitor is believed off: it is then sent when the monitor wakes. Returns the brightness info; the write ends later."""
    cfg, x, bl, ddc_state = await _brightness_context(name)
    backend, reason = _brightness_backend(cfg, ddc_state, bl)
    if backend is None:
        raise ScreenControlError(reason)
    try:
        percent = brightness.clamp_percent(percent, backend)
    except ValueError as exc:
        raise ScreenControlError(str(exc)) from exc
    cfg.brightness = percent
    if _deferred(name, x):
        screen_control.save()
        _brightness_errors.pop(name, None)
        await _brightness_changed(name)
    else:
        _submit_brightness(name, backend, bl, percent)
    return _brightness_info(name, cfg, ddc_state, x, bl)


async def apply_wanted(name: str) -> bool:
    """Send the stored brightness of an output. False when there is nothing to send now (none stored, monitor believed off, no backend)."""
    cfg, x, bl, ddc_state = await _brightness_context(name)
    backend, _ = _brightness_backend(cfg, ddc_state, bl)
    if cfg.brightness is None or backend is None or _deferred(name, x):
        return False
    await _write_brightness(name, backend, bl, brightness.clamp_percent(cfg.brightness, backend))
    _brightness_errors.pop(name, None)
    await _brightness_changed(name)
    return True


async def _reapply(name: str, delays=brightness.REAPPLY_DELAYS):
    """After a wake: many monitors ignore or reset VCP 10 while off and answer DDC late, so the stored value is retried a few times."""
    for delay in delays:
        await asyncio.sleep(delay)
        try:
            await apply_wanted(name)
            return
        except (ScreenControlError, ValueError) as exc:
            logger.info('Screen {}: brightness not applied yet: {}', name, exc)


def reapply_after_wake(name: str):
    if screen_control.outputs.get(name) is None or screen_control.outputs[name].brightness is None:
        return
    task = _reapplying.get(name)
    if task is not None and not task.done():
        task.cancel()
    _reapplying[name] = asyncio.get_running_loop().create_task(_reapply(name), name=f'brightness-reapply-{name}')


async def apply_all():
    """At start and after a resume: every stored brightness that can be sent now, the others wait for their wake."""
    for name, cfg in list(screen_control.outputs.items()):
        if cfg.brightness is None:
            continue
        try:
            await apply_wanted(name)
        except (ScreenControlError, ValueError) as exc:
            logger.warning('Screen {}: stored brightness not applied: {}', name, exc)
            reapply_after_wake(name)


def configure(name: str, **changes):
    """Change the settings of one output (validated by the model) and save them."""
    cfg = screen_control.output(name)
    data = cfg.model_dump()
    for key, value in changes.items():
        if key in ('wol', 'serial', 'gpio') and value is not None and not isinstance(value, dict):
            raise ScreenControlError(f'{key} must be an object')
        data[key] = value
    try:
        screen_control.outputs[name] = OutputConfig(**data)
    except ValueError as exc:
        raise ScreenControlError(str(exc)) from exc
    screen_control.save()


async def wake_all(budget: float = 240, interval: float = 20, on_done=None):
    """After the manager starts: switch on every screen that is not driven, retrying for `budget` seconds. A monitor
    that stayed off after a boot or a power cut needs this, and some take the best part of a minute to show their
    source once woken (55 s measured on a touch panel woken by Wake-on-LAN), so a retry has to leave that much time
    before it counts as failed. Once it is on, the compositor reports it and the viewer opens its window by itself (hot-plug)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + budget
    attempt = 0
    wanted: set[str] = set()
    while True:
        attempt += 1
        x_outputs = {o.name: o for o in await wayland.outputs()}
        _adopt_renamed(list(x_outputs))
        todo = [name for name, cfg in screen_control.outputs.items()
                if cfg.power_on_at_start and not (name in x_outputs and x_outputs[name].active)]
        todo += [name for name, o in x_outputs.items() if not o.active and name not in todo
                 and screen_control.outputs.get(name, OutputConfig()).power_on_at_start]
        # only what was off when the manager started: a screen the operator switched off since is meant to stay off
        todo = [name for name in todo if name not in _operator_touched and (attempt == 1 or name in wanted)]
        wanted.update(todo)
        if attempt == 1:
            # A monitor WE put to standby over DDC/CEC/serial keeps its link, so the compositor lists it as driven and the loop above
            # never wakes it (it is remembered in the state file, see _commanded_off): wake it with the mechanism that switched it off
            for name in list(_commanded_off):
                cfg = screen_control.outputs.get(name, OutputConfig())
                if cfg.power_on_at_start and name in x_outputs and x_outputs[name].active and name not in todo:
                    was = _commanded_off.get(name, {}).get('mechanism')
                    try:
                        await set_power(name, 'on', operator=False)
                        logger.info('Woke screen {} that was switched off over {}', name, was)
                    except ScreenControlError as exc:
                        logger.warning('Cannot wake screen {}: {}', name, exc)
            # A TV switched off with its own remote keeps its link too, and only CEC can tell it is in standby
            for name, o in x_outputs.items():
                cfg = screen_control.outputs.get(name, OutputConfig())
                if (not o.active or name in todo or name in _commanded_off or name in _operator_touched
                        or not cfg.power_on_at_start or cfg.on_mechanism not in ('auto', 'cec')):
                    continue
                device = await _cec_device(name, cfg, await cec.devices())
                if device and await cec.power_state(device) == 'standby':
                    try:
                        await set_power(name, 'on', 'cec', operator=False)
                        logger.info('Woke screen {}: the TV reported standby over CEC', name)
                    except ScreenControlError as exc:
                        logger.warning('Cannot wake screen {}: {}', name, exc)
        if not todo:
            break
        for name in todo:
            try:
                mech = await set_power(name, 'on', operator=False)
                logger.info('Woke screen {} with {} (attempt {})', name, mech, attempt)
            except ScreenControlError as exc:
                logger.warning('Cannot wake screen {} (attempt {}): {}', name, attempt, exc)
        if loop.time() + interval > deadline:
            break
        await asyncio.sleep(interval)
    await apply_all()
    if on_done is not None:
        await on_done()
