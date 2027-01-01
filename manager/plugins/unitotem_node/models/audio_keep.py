"""
The audio outputs that are kept active (never suspended), persisted next to the other configuration
(/etc/unitotem/audio.json). Keyed by the sink name (PipeWire `node.name`). Atomic writes.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from loguru import logger
from pydantic import BaseModel, Field, field_validator

from utils.models.command_line import cmdargs

# The characters WirePlumber leaves in a device node name, plus ':' and '+'. No leading '~' or '!' (rule operators).
SINK_NAME_RE = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.:+-]{0,254}')


def check_sink_name(name) -> str:
    if not isinstance(name, str) or not SINK_NAME_RE.fullmatch(name):
        raise ValueError(f'{name!r} is not an audio output name')
    return name


class AudioKeep(BaseModel, validate_assignment=True):
    outputs: list[str] = Field(default_factory=list)

    @field_validator('outputs')
    @classmethod
    def _outputs(cls, v):
        return sorted({check_sink_name(name) for name in v})

    @staticmethod
    def _filepath() -> Path:
        return Path(cmdargs.assets_file).parent / 'audio.json'

    @classmethod
    def load(cls) -> 'AudioKeep':
        path = cls._filepath()
        try:
            with open(path) as file:
                return cls(**json.load(file))
        except FileNotFoundError:
            return cls()
        except (OSError, ValueError, TypeError) as exc:
            logger.error('Cannot read the audio settings from {} ({}), using defaults', path, exc)
            return cls()

    def save(self):
        path = self._filepath()
        try:
            tmp = path.with_suffix('.tmp')
            with open(tmp, 'w') as file:
                json.dump(self.model_dump(), file, indent=4)
                file.flush()
                os.fsync(file.fileno())
            tmp.replace(path)
        except OSError as exc:
            logger.error('Cannot save the audio settings to {}: {}', path, exc)


audio_keep = AudioKeep.load()
