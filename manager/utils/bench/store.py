"""Saved benchmark reports: one JSON file per report, the newest 20 kept.

The default directory is `benchmark/` beside the assets file (`/etc/unitotem`), the place of the other
manager state such as `viewer_assignments.json`. Every method takes the directory from the constructor, so
tests use a scratch folder.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from loguru import logger

from utils.bench.schema import validate_report

MAX_REPORTS = 20
_ID_RE = re.compile(r'\d{8}T\d{6}Z')


def default_directory() -> Path:
    return Path('/var/lib/unitotem/benchmark')


def _check_id(report_id) -> str:
    if not isinstance(report_id, str) or not _ID_RE.fullmatch(report_id):
        raise ValueError(f'invalid report id: {report_id!r}')
    return report_id


class ReportStore:
    def __init__(self, directory: Path | str):
        self._dir = Path(directory)

    @property
    def directory(self) -> Path:
        return self._dir

    def path(self, report_id: str) -> Path:
        """The file of a report id. Ids are checked before they become a path."""
        return self._dir / f'{_check_id(report_id)}.json'

    def _ids(self) -> list[str]:
        if not self._dir.is_dir():
            return []
        found = [e.stem for e in self._dir.iterdir() if e.suffix == '.json' and _ID_RE.fullmatch(e.stem)]
        return sorted(found)

    def save(self, report: dict) -> str:
        """Write a valid report and drop the oldest reports beyond MAX_REPORTS. Returns the id."""
        errors = validate_report(report)
        if errors:
            raise ValueError(f'invalid report: {errors[0]}')
        report_id = report['id']
        self._dir.mkdir(parents=True, exist_ok=True)
        target = self.path(report_id)
        tmp = self._dir / f'.{report_id}.json.tmp'
        tmp.write_text(json.dumps(report, indent=1), encoding='utf-8')
        os.replace(tmp, target)
        ids = self._ids()
        for old in ids[:-MAX_REPORTS]:
            if old != report_id:
                self.path(old).unlink(missing_ok=True)
        return report_id

    def list(self) -> list[dict]:
        """Summaries of the stored reports, newest first. Unreadable or invalid files are skipped."""
        out = []
        for report_id in reversed(self._ids()):
            report = self._read(report_id)
            if report is None:
                continue
            summary = report.get('summary', {})
            out.append({
                'id': report_id,
                'started': report['started'],
                'state': report['state'],
                'verdict_counts': {k: summary[k] for k in ('smooth', 'marginal', 'not_recommended')},
            })
        return out

    def _read(self, report_id: str) -> dict | None:
        try:
            report = json.loads(self.path(report_id).read_text(encoding='utf-8'))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            logger.warning(f'benchmark report {report_id} unreadable: {exc}')
            return None
        errors = validate_report(report)
        if errors:
            logger.warning(f'benchmark report {report_id} invalid: {errors[0]}')
            return None
        return report

    def load(self, report_id: str) -> dict | None:
        """The report, or None when it is not stored."""
        return self._read(_check_id(report_id))

    def delete(self, report_id: str) -> bool:
        """Remove a report. True when a file was removed."""
        target = self.path(report_id)
        if not target.is_file():
            return False
        target.unlink()
        return True
