"""
Telemetry settings of the node, persisted next to the users (/etc/unitotem/telemetry.json).

choice        None until the administrator answers; True shares anonymous statistics, False does not
last_week     the ISO week of the last successful report: the only memory the node keeps of what it sent
last_attempt  the UTC day of the last attempt (a report is tried at most once a day)
errors        error signatures waiting for the next report (class and location hash, no text)
benchmark     a benchmark report waiting for the next report
Unknown keys are ignored when the file is read.
"""
import json
from pathlib import Path
from typing import Optional

from loguru import logger
from pydantic import BaseModel, Field, field_validator

from utils.models.command_line import cmdargs
from utils.telemetry import schema


class PendingError(BaseModel):
    model_config = {'validate_assignment': True, 'extra': 'ignore', 'populate_by_name': True}

    cls: str = Field(alias='class')
    where: str

    @field_validator('cls')
    @classmethod
    def _cls(cls, v):
        return schema.error_entry({'class': v, 'where': '0' * 16})['class']

    @field_validator('where')
    @classmethod
    def _where(cls, v):
        return schema.error_entry({'class': 'E', 'where': v})['where']

    def entry(self) -> dict:
        return {'class': self.cls, 'where': self.where}


class TelemetrySettings(BaseModel, validate_assignment=True, extra='ignore'):
    choice: Optional[bool] = None
    last_week: str = ''
    last_attempt: str = ''
    errors: list[PendingError] = Field(default_factory=list, max_length=schema.MAX_ERRORS)
    benchmark: Optional[dict] = None

    @field_validator('last_week')
    @classmethod
    def _week(cls, v):
        return v if v == '' or schema.WEEK_RE.fullmatch(v) else ''

    @field_validator('last_attempt')
    @classmethod
    def _day(cls, v):
        return v if v == '' or schema.BUILD_RE.fullmatch(v) else ''

    @field_validator('benchmark')
    @classmethod
    def _benchmark(cls, v):
        return None if v is None else schema.benchmark(v)

    @staticmethod
    def _filepath() -> Path:
        return Path(cmdargs.users_file).parent / 'telemetry.json'

    @classmethod
    def load(cls) -> 'TelemetrySettings':
        try:
            with open(cls._filepath()) as file:
                return cls(**json.load(file))
        except FileNotFoundError:
            return cls()
        except (OSError, ValueError, TypeError) as exc:
            logger.error('Cannot read the telemetry settings ({}), using defaults', exc)
            return cls()

    def save(self):
        path = self._filepath()
        try:
            tmp = path.with_suffix('.tmp')
            with open(tmp, 'w') as file:
                json.dump(self.model_dump(by_alias=True), file, indent=4)
            tmp.replace(path)
        except OSError as exc:
            logger.error('Cannot save the telemetry settings to {}: {}', path, exc)


telemetry_settings = TelemetrySettings.load()
