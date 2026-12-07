"""Run state file in tmpfs: tells the next manager start that a run was interrupted.

begin() writes state "running"; end() rewrites it as "ended" (the run reached its end, the report may still be
unsaved); clear() removes it. pending() returns the record only while it says "running". A corrupt or unknown
file reads as no pending run. Writes go to a sibling file that is renamed over the old one.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from loguru import logger

DEFAULT_PATH = Path('/run/unitotem/bench/state.json')
FILE_VERSION = 1


class RecoveryFile:
    def __init__(self, path: Path | str = DEFAULT_PATH):
        self._path = Path(path)

    @property
    def path(self) -> Path:
        return self._path

    def _write(self, record: dict) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(self._path.name + '.tmp')
        tmp.write_text(json.dumps(record, sort_keys=True), encoding='utf-8')
        os.replace(tmp, self._path)

    def _read(self) -> dict | None:
        try:
            data = json.loads(self._path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            logger.warning(f'benchmark state file unreadable, ignored: {exc}')
            return None
        if not isinstance(data, dict) or data.get('version') != FILE_VERSION:
            return None
        return data

    def begin(self, info: dict) -> None:
        """Record a run as started. `info` holds numbers and short strings only (for example the run id)."""
        started = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        self._write({'version': FILE_VERSION, 'state': 'running', 'started': started, 'info': dict(info)})

    def end(self) -> None:
        """Mark the run as having reached its end; no longer pending."""
        data = self._read() or {'version': FILE_VERSION, 'info': {}}
        data['state'] = 'ended'
        self._write(data)

    def pending(self) -> dict | None:
        """The record of a run that began and did not end, or None."""
        data = self._read()
        if data is None or data.get('state') != 'running':
            return None
        return data

    def clear(self) -> None:
        try:
            self._path.unlink()
        except FileNotFoundError:
            pass
