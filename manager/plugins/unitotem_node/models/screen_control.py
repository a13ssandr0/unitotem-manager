"""
Settings of the screen power control, persisted next to the playlists (/etc/unitotem/screen_control.json).

Per output: which mechanism to prefer, the configuration of the ones that cannot be probed (Wake-on-LAN, serial) and
what the last probe found (DDC bus, advertised input sources, CEC adapter), so the slow probe runs once per
monitor and not at every start. Atomic writes, like every other file in that directory.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Annotated, Literal, Optional

from loguru import logger
from pydantic import BaseModel, BeforeValidator, Field, field_validator

from utils.models.command_line import cmdargs

def _legacy_mechanism(value):
    """'x' was the name of the output mechanism while the kiosk ran an X server: files written then still say so."""
    return 'output' if value == 'x' else value


MechanismChoice = Annotated[Literal['auto', 'ddc', 'cec', 'output', 'wol', 'serial', 'gpio'], BeforeValidator(_legacy_mechanism)]
OUTPUT_NAME_RE = re.compile(r'^[A-Za-z0-9_.-]{1,64}$')


class WolConfig(BaseModel, validate_assignment=True):
    mac: str
    broadcast: str = '255.255.255.255'
    port: int = Field(default=9, ge=1, le=65535)
    # Interface for the raw Ethernet form (all of them when empty) and how many times the packet is repeated
    interface: Optional[str] = Field(default=None, pattern=r'^[A-Za-z0-9_.:-]{1,15}$')
    repeat: int = Field(default=10, ge=1, le=30)

    @field_validator('mac')
    @classmethod
    def _mac(cls, v: str) -> str:
        from unitotem_node.system.screens.wol import normalise_mac
        return normalise_mac(v)


class SerialConfig(BaseModel, validate_assignment=True):
    port: str
    baud: int = 9600
    on_command: str = ''
    off_command: str = ''

    @field_validator('port')
    @classmethod
    def _port(cls, v: str) -> str:
        from unitotem_node.system.screens.serial import valid_port
        if not valid_port(v):
            raise ValueError(f'{v!r} is not a serial port')
        return v

    @field_validator('on_command', 'off_command')
    @classmethod
    def _command(cls, v: str) -> str:
        from unitotem_node.system.screens.serial import parse_command
        parse_command(v)  # raises on anything that is not ASCII
        return v


class GpioConfig(BaseModel, validate_assignment=True):
    """One line of a GPIO chip that powers the monitor (a relay) or presses its power button. `on` means the line is ASSERTED: high, or low
    with `active_low` (the way a relay board or an optocoupler is wired is the installer's to say)."""
    chip: str = 'gpiochip0'
    line: int = Field(ge=0, le=1023)
    mode: Literal['level', 'pulse'] = 'level'       # level: asserted = powered; pulse: a press of `pulse_ms` for on and for off
    active_low: bool = False
    pulse_ms: int = Field(default=500, ge=50, le=5000)

    @field_validator('chip')
    @classmethod
    def _chip(cls, v: str) -> str:
        from unitotem_node.system.screens.gpio import normalise_chip
        return normalise_chip(v)


class OutputConfig(BaseModel, validate_assignment=True):
    on_mechanism: MechanismChoice = 'auto'
    off_mechanism: MechanismChoice = 'auto'
    # Switch the screen on when the manager starts: a monitor that is off after a boot (or a power cut) is the case
    # this exists for, and the new window appears through the usual hot-plug path once it is on
    power_on_at_start: bool = True
    wol: Optional[WolConfig] = None
    serial: Optional[SerialConfig] = None
    gpio: Optional[GpioConfig] = None
    cec_device: Optional[str] = None

    @field_validator('cec_device')
    @classmethod
    def _cec_device(cls, v):
        # the path is an argument of cec-ctl: a CEC adapter node and nothing else (never an option, never a path elsewhere)
        if v is not None and not re.fullmatch(r'/dev/cec\d{1,3}', v):
            raise ValueError(f'{v!r} is not a CEC adapter')
        return v

    # Cached probe results
    identity: Optional[str] = None
    ddc_bus: Optional[int] = None
    ddc_capabilities: dict[str, dict[str, str]] = Field(default_factory=dict)
    # VCP codes the monitor answers for, from the capabilities string or, when the monitor cannot give one (common),
    # from asking for each code we use. DDC power needs D6; a monitor can have volume and input and no power control.
    ddc_features: list[str] = Field(default_factory=list)
    # VCP 10 (luminance) as read by the last probe: its maximum (not always 100) and the value then
    ddc_brightness_max: Optional[int] = Field(default=None, ge=1, le=65535)
    ddc_brightness: Optional[int] = Field(default=None, ge=0, le=65535)
    # The wanted brightness in percent (what the operator set): applied again after a wake or a start
    brightness: Optional[int] = Field(default=None, ge=0, le=100)


class ScreenControl(BaseModel, validate_assignment=True):
    outputs: dict[str, OutputConfig] = Field(default_factory=dict)

    def output(self, name: str) -> OutputConfig:
        if not OUTPUT_NAME_RE.fullmatch(name):
            raise ValueError(f'{name!r} is not an output name')
        return self.outputs.setdefault(name, OutputConfig())

    @staticmethod
    def _filepath() -> Path:
        return Path(cmdargs.assets_file).parent / 'screen_control.json'

    @classmethod
    def load(cls) -> 'ScreenControl':
        path = cls._filepath()
        try:
            with open(path) as file:
                return cls(**json.load(file))
        except FileNotFoundError:
            return cls()
        except (OSError, ValueError) as exc:
            logger.error('Cannot read the screen control settings from {} ({}), using defaults', path, exc)
            return cls()

    def save(self):
        path = self._filepath()
        try:
            tmp = path.with_suffix('.tmp')
            with open(tmp, 'w') as file:
                json.dump(self.model_dump(), file, indent=4)
                file.flush()
                import os
                os.fsync(file.fileno())
            tmp.replace(path)
        except OSError as exc:
            logger.error('Cannot save the screen control settings to {}: {}', path, exc)


screen_control = ScreenControl.load()
