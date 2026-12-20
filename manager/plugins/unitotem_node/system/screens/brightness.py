"""
Monitor brightness: the mechanism side (backlight devices, range mapping, write coalescing). The DDC/CI side is VCP 10 in ddc_ctl.py.

Two backends, one percent scale (0-100):
- `backlight`: /sys/class/backlight/<name>, the kernel interface behind laptops, DSI panels and the official Raspberry Pi touch
  display. The manager runs as root, so it writes `brightness` directly (logind's SetBrightness exists for unprivileged session
  programs; a system service has no session). systemd-backlight@.service saves the value at shutdown and restores it at boot, clamped to
  at least 5 % of the maximum; the wanted value kept by the node is applied again after start.
- `ddc`: VCP 10 of a monitor, range 0..max where max is read from the monitor (not always 100).
A backlight never reaches 0 (some drivers switch the panel off at 0): its lowest percent is 1 and its lowest raw value 1.
DDC allows 0: the monitor decides what 0 means. CEC and the compositor have no brightness.
"""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable, Optional

BACKLIGHT_DIR = Path('/sys/class/backlight')
_NAME_RE = re.compile(r'[A-Za-z0-9_.:-]{1,64}')
# firmware interfaces are preferred over platform, platform over raw (kernel ABI sysfs-class-backlight `type`)
_TYPE_RANK = {'firmware': 0, 'platform': 1, 'raw': 2}
_INTERNAL = ('eDP', 'LVDS', 'DSI')
_CARD_RE = re.compile(r'card\d+-(.+)')
_PCI_RE = re.compile(r'[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]')
DRM_DIR = Path('/sys/class/drm')

DDC_INTERVAL = 0.25         # a DDC write takes 0.1 s to 1 s: at most four per second per monitor
BACKLIGHT_INTERVAL = 0.05
REAPPLY_DELAYS = (1, 4, 10, 30, 60)   # after a wake some monitors answer DDC only seconds later


def clamp_percent(percent, backend: str) -> int:
    """An integer percent inside the backend's range (a backlight never below 1). Anything but an integer is refused."""
    if isinstance(percent, bool) or not isinstance(percent, int):
        raise ValueError('brightness must be a whole number from 0 to 100')
    return max(1 if backend == 'backlight' else 0, min(100, percent))


def to_raw(percent: int, raw_max: int, backend: str) -> int:
    """Percent to the device scale: rounded, a backlight not below 1."""
    raw = round(raw_max * max(0, min(100, percent)) / 100)
    return max(1, raw) if backend == 'backlight' else raw


def to_percent(raw: int, raw_max: int) -> int:
    return max(0, min(100, round(100 * raw / raw_max))) if raw_max > 0 else 0


@dataclass(frozen=True)
class Backlight:
    name: str
    path: Path
    type: str
    max: int
    connector: Optional[str]    # DRM connector the device hangs off, when the kernel says so
    pci: Optional[str] = None   # PCI address of the GPU it belongs to (ACPI video devices name a GPU, not a connector)


def _int(path: Path) -> Optional[int]:
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None


def _pci_of(path: Path) -> Optional[str]:
    """The PCI address of the device a sysfs path belongs to: the last PCI-looking component of its resolved path (a GPU behind a bridge
    has the bridge before it)."""
    try:
        parts = path.resolve().parts
    except OSError:
        return None
    found = [part for part in parts if _PCI_RE.fullmatch(part)]
    return found[-1] if found else None


def connector_devices(root: Optional[Path] = None) -> dict[str, str]:
    """DRM connector name -> PCI address of the GPU that owns it, from /sys/class/drm."""
    root = DRM_DIR if root is None else root
    result = {}
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return result
    for entry in entries:
        match = _CARD_RE.fullmatch(entry.name)
        pci = _pci_of(entry) if match else None
        if match and pci:
            result[match.group(1)] = pci
    return result


def discover(root: Optional[Path] = None) -> list[Backlight]:
    """Every backlight device with a usable range. `device` is a symlink to the DRM connector (`card0-eDP-1`) for panels the graphics
    driver registered itself; other drivers (the Pi touch display) link to a platform or I2C device and carry no connector."""
    root = BACKLIGHT_DIR if root is None else root
    found = []
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return []
    for entry in entries:
        if not _NAME_RE.fullmatch(entry.name):
            continue
        raw_max = _int(entry / 'max_brightness')
        if not raw_max or raw_max < 1:
            continue
        try:
            kind = (entry / 'type').read_text().strip()
        except OSError:
            kind = 'raw'
        connector = None
        try:
            match = _CARD_RE.fullmatch((entry / 'device').resolve().name)
            connector = match.group(1) if match else None
        except OSError:
            pass
        found.append(Backlight(entry.name, entry, kind, raw_max, connector, _pci_of(entry / 'device')))
    return found


def assign(outputs: list[str], backlights: list[Backlight], connector_pci: Optional[dict[str, str]] = None) -> dict[str, Backlight]:
    """The backlight of each output. Matched by connector name; a device that names a GPU (ACPI video) goes to the only internal output
    (eDP, LVDS, DSI) of that GPU (`connector_pci`: connector -> PCI address, from `connector_devices`), the best type when several
    devices name it; a device that names nothing goes to the only internal output when there is exactly one such output and exactly
    one such device. Several devices on one connector: the best type."""
    result: dict[str, Backlight] = {}
    for name in outputs:
        mine = sorted((b for b in backlights if b.connector == name), key=lambda b: (_TYPE_RANK.get(b.type, 3), b.name))
        if mine:
            result[name] = mine[0]
    pci_of_output = connector_pci or {}
    for name in outputs:
        pci = pci_of_output.get(name)
        if name in result or not pci or not name.startswith(_INTERNAL):
            continue
        if sum(1 for n in outputs if n.startswith(_INTERNAL) and pci_of_output.get(n) == pci) != 1:
            continue                    # two panels on one GPU: the device cannot tell which is which
        mine = sorted((b for b in backlights if b.connector is None and b.pci == pci), key=lambda b: (_TYPE_RANK.get(b.type, 3), b.name))
        if mine:
            result[name] = mine[0]
    unnamed = [b for b in backlights if b.connector is None]
    internal = [n for n in outputs if n.startswith(_INTERNAL) and n not in result]
    if len(unnamed) == 1 and len(internal) == 1 and not any(b.connector in outputs for b in backlights if b.connector):
        result[internal[0]] = unnamed[0]
    return result


def read_backlight(bl: Backlight) -> Optional[int]:
    """The raw value the panel shows now (`actual_brightness` when the driver has it), None if unreadable."""
    value = _int(bl.path / 'actual_brightness')
    return value if value is not None else _int(bl.path / 'brightness')


def write_backlight(bl: Backlight, raw: int):
    raw = max(1, min(bl.max, int(raw)))
    (bl.path / 'brightness').write_text(str(raw))


class Coalescer:
    """Per key, only the newest wanted value is written, and writes keep `interval` seconds apart: a slider that fires dozens of
    values a second costs a handful of writes, the last of which is the final value. `clock` and `sleep` are replaceable (tests)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], Awaitable] = asyncio.sleep):
        self.clock = clock
        self.sleep = sleep
        self._pending: dict[str, tuple] = {}
        self._last: dict[str, float] = {}
        self._tasks: dict[str, asyncio.Task] = {}

    def submit(self, key: str, value, write: Callable[[int], Awaitable], interval: float, done: Optional[Callable] = None):
        """`write(value)` is awaited; `done(value, error)` after each write (error None on success), only for values written."""
        self._pending[key] = (value, write, interval, done)
        task = self._tasks.get(key)
        if task is None or task.done():
            self._tasks[key] = asyncio.get_running_loop().create_task(self._run(key), name=f'brightness-{key}')

    def pending(self, key: str) -> bool:
        return key in self._pending

    def busy(self, key: str) -> bool:
        task = self._tasks.get(key)
        return key in self._pending or (task is not None and not task.done())

    async def wait(self, key: str):
        task = self._tasks.get(key)
        if task is not None:
            await task

    async def _run(self, key: str):
        while key in self._pending:
            value, write, interval, done = self._pending[key]
            wait = self._last.get(key, -1e9) + interval - self.clock()
            if wait > 0:
                await self.sleep(wait)
                # a newer value may have arrived while waiting: write that one
                value, write, interval, done = self._pending[key]
            del self._pending[key]
            error = None
            try:
                await write(value)
            except Exception as exc:        # reported to `done`, never kills the worker
                error = exc
            self._last[key] = self.clock()
            if done is not None:
                try:
                    await done(value, error)
                except Exception:
                    pass
