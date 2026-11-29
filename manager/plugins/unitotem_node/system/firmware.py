"""
Thin client for the firmware card, ``/usr/sbin/unitotem-firmware`` (contract: docs/system/firmware.md (unitotem repository)).
The manager only starts it and reads its answers, it never downloads or writes firmware files itself.
"""
import asyncio
import json
from typing import Any

from loguru import logger

FIRMWARE = '/usr/sbin/unitotem-firmware'

# Documented exit codes; every one has a meaning, none is a generic error.
EXIT_OK = 0
EXIT_NOTHING_TO_DO = 10
EXIT_BUSY = 12
EXIT_BLOCKED = 14
EXIT_FAILED = 2
EXIT_ABSENT = 127

TIMEOUT = 150  # a check may have to download and verify the files (at most 120 s in the helper)

# What a failure without a reason of its own is called, per exit code.
DEFAULT_ERRORS = {
    EXIT_FAILED: ('The firmware update failed', 'failed'),
    EXIT_BUSY: ('A firmware operation is already running', 'busy'),
    EXIT_BLOCKED: ('The firmware update is blocked', 'blocked'),
}


def parse_output(returncode: int, stdout: str) -> dict[str, Any]:
    """Turn the helper's (exit code, stdout) pair into a dict the web UI can use."""
    if returncode == EXIT_ABSENT:
        return {'supported': False}
    try:
        data = json.loads(stdout.strip().splitlines()[-1]) if stdout.strip() else {}
    except (ValueError, IndexError):
        return {'supported': True, 'error': 'Unreadable answer from the firmware helper', 'error_code': 'bad-output'}
    if not isinstance(data, dict):
        return {'supported': True, 'error': 'Unreadable answer from the firmware helper', 'error_code': 'bad-output'}
    # the helper says itself when the device has no firmware card (`"supported": false`)
    data.setdefault('supported', True)
    data['returncode'] = returncode
    if returncode in DEFAULT_ERRORS and 'error' not in data:
        data['error'], data['error_code'] = DEFAULT_ERRORS[returncode]
    if data.get('error_code') == 'no-check' and not data.get('error'):
        data['error'] = 'Check first'
    return data


async def run(*args: str) -> dict[str, Any]:
    try:
        proc = await asyncio.create_subprocess_exec(
                FIRMWARE, '--json', *args,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    except FileNotFoundError:
        return parse_output(EXIT_ABSENT, '')
    try:
        out, err = await asyncio.wait_for(proc.communicate(), TIMEOUT)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return {'supported': True, 'error': 'The firmware helper did not answer in time', 'error_code': 'timeout'}
    if err:
        logger.debug('unitotem-firmware {}: {}', ' '.join(args), err.decode(errors='replace').strip())
    return parse_output(proc.returncode, out.decode(errors='replace'))


_restart_requested = False  # set by the apply that asked for a restart; read by firmware_progress when the apply ends


def request_restart(value: bool):
    global _restart_requested
    _restart_requested = bool(value)


async def status() -> dict[str, Any]:
    result = await run('status')
    if result.get('supported') is True:
        result['restart_pending'] = _restart_requested
    return result


CHECK_SOURCES = ('system', 'archive')

_auto_checked = False   # one automatic check per start of the manager (a boot or an update restarts it)


def should_check(status: dict[str, Any]) -> bool:
    """The card always knows what the running system offers: when no check is cached (the cache is in /run: a boot or an update empties
    it), one check against the system image is made without anybody asking. It is made once per start of the manager, whatever it finds,
    so that a check that fails is not repeated at every status."""
    global _auto_checked
    if _auto_checked or status.get('supported') is not True or status.get('op') or status.get('error') \
            or status.get('checked_at') is not None:
        return False
    _auto_checked = True
    return True


async def check(source: str = 'system') -> dict[str, Any]:
    """Looks for newer firmware files and EEPROM images in the given source (the system image or the archive)."""
    if source not in CHECK_SOURCES:
        return {'supported': True, 'error': 'source is system or archive', 'error_code': 'bad-argument'}
    return await run('check', '--source', source)


async def apply(files: bool = True, eeprom: bool = True) -> dict[str, Any]:
    """Starts the update detached and returns at once; progress is read from status(). Only the parts asked for are applied."""
    if not (isinstance(files, bool) and isinstance(eeprom, bool)):
        return {'supported': True, 'error': 'files and eeprom are true or false', 'error_code': 'bad-argument'}
    if not (files or eeprom):
        return {'supported': True, 'error': 'Nothing selected to apply', 'error_code': 'nothing-selected'}
    flags = (['--files'] if files else []) + (['--eeprom'] if eeprom else [])
    return await run('apply', *flags)
