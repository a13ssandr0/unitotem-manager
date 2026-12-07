"""Measurements for the benchmark: CPU use from /proc/stat, temperature and throttling from sysfs, the decoder path of
Qt Multimedia's FFmpeg backend from its log lines and from the device nodes a process holds open, and the hardware
summary of the report. Every source is a parameter with the real path as default, so tests point it at fixtures.
Nothing here runs a command. A source that cannot be read gives None, never 0.
"""
from __future__ import annotations

import os
import platform
import re
from pathlib import Path
from typing import Callable, Iterable, Optional

from utils.system import machine
from utils.system.gpu import detect_gpu
from utils.system.media_limits import DEVICE_TREE_MODEL, board_class
from utils.system.procfs import cat

PROC_STAT = '/proc/stat'
PROC = Path('/proc')
PROC_MEMINFO = Path('/proc/meminfo')
SYS_HWMON = Path('/sys/class/hwmon')
SYS_THERMAL = Path('/sys/class/thermal')

# Raspberry Pi firmware driver: the get_throttled bit mask (hex text, e.g. "0x50005").
THROTTLE_FILE = Path('/sys/devices/platform/soc/soc:firmware/get_throttled')

# hwmon chips and thermal zone types that report the processor (x86 coretemp/k10temp, Pi cpu-thermal).
CPU_HWMON_NAMES = ('coretemp', 'k10temp', 'zenpower', 'cpu_thermal')
CPU_THERMAL_TYPES = ('cpu-thermal', 'cpu_thermal', 'x86_pkg_temp')
# hwmon chip of the Raspberry Pi under-voltage detector (rpi-hwmon driver), attribute in0_lcrit_alarm.
RPI_VOLT_NAME = 'rpi_volt'

# get_throttled bits: 0 under-voltage now, 2 throttled now; 16 under-voltage and 18 throttled since boot.
_BIT_UNDERVOLTAGE_NOW = 0
_BIT_THROTTLED_NOW = 2
_BIT_UNDERVOLTAGE_SINCE_BOOT = 16
_BIT_THROTTLED_SINCE_BOOT = 18

_HEX = re.compile(r'0x[0-9a-fA-F]{1,8}')
_DEVICE_NODES = (
    re.compile(r'/dev/video\d+'),
    re.compile(r'/dev/dri/[A-Za-z0-9_.-]+'),
    re.compile(r'/dev/media\d+'),
)
_PID = re.compile(r'\d+|self')

# Qt log lines (qtmultimedia 6.12.1 ffmpeg plugin, source tree of the build server). Matched as substrings.
# Category of each line is in the comments; the caller captures the categories qt.multimedia.ffmpeg* and
# qt.multimedia.playbackengine.* (the codec choice is logged by the playbackengine category, not ffmpeg).
#
# "found decoder <name> for id <n>"          playbackengine/qffmpegcodeccontext.cpp:81-82, category
#                                            qt.multimedia.playbackengine.codec (qCDebug). The decoder that
#                                            was opened: h264_v4l2m2m, h264, hevc, libdav1d, ...
# "No HW decoder found"                      playbackengine/qffmpegcodeccontext.cpp:78 via :42, qCInfo (printed
#                                            by default): the hardware attempt failed, a software one follows.
# "Failed to open FFmpeg codec context"      playbackengine/qffmpegcodeccontext.cpp:134 via :42 (qCInfo).
# "Found potential codec <name> for hw accel" qffmpeghwaccel.cpp:282, category qt.multimedia.ffmpeg.hwaccel (qCDebug).
# "HW device is OK"                          qffmpeghwaccel.cpp:290, same category (qCDebug): a hardware device
#                                            context was created; its type is printed as a number only.
# "No hw acceleration found for codec id"    qffmpeghwaccel.cpp:295, same category (qCDebug).
# "Creating VAAPI HW accelerator"            qffmpeghwaccel_vaapi.cpp:44, category qt.multimedia.ffmpeg.hwaccelvaapi
#                                            (qCDebug): VA-API frames are shown (the texture converter is built).
# "Creating DRM PRIME zero-copy converter"   qffmpeghwaccel_drm.cpp:143, category qt.multimedia.ffmpeg.hwaccel.drm
#                                            (qCDebug). Not upstream: added by tools/qt-build/patches/qtmultimedia/
#                                            0002-ffmpeg-drm-prime-external-texture.patch.
# "Selected format ... for zero-copy display" qffmpeghwaccel.cpp:369 (same patch), category qt.multimedia.ffmpeg.hwaccel
#                                            (qCDebug): DRM PRIME frames are kept on the GPU (V4L2 decoder output).
_DECODER = re.compile(r'found decoder\s+"?([A-Za-z0-9_.-]+)')
_OPEN_FAILED = 'Failed to open FFmpeg codec context'
_VAAPI_LINE = 'Creating VAAPI HW accelerator'
_DRM_LINES = ('Creating DRM PRIME zero-copy converter', 'for zero-copy display')
_NO_HW_LINES = ('No HW decoder found', 'No hw acceleration found for codec id')
_HW_DEVICE_OK = 'HW device is OK'
_HW_SUFFIXES = ('_cuvid', '_nvdec', '_qsv', '_vdpau', '_mmal', '_omx', '_rkmpp', '_amf', '_vulkan', '_d3d11va',
                '_videotoolbox', '_mediacodec')


def _int(text: str) -> Optional[int]:
    try:
        return int(text.strip())
    except ValueError:
        return None


def _text(path: Path) -> str:
    return cat(path, fallback='')


def read_cpu_times(path: str | Path = PROC_STAT) -> Optional[tuple[int, int]]:
    """(busy, total) jiffies from the 'cpu' line of /proc/stat; None when it cannot be read.

    Total is user..steal (guest time is already inside user); busy is total minus idle and iowait.
    """
    for line in _text(Path(path)).splitlines():
        if line.startswith('cpu ') or line.startswith('cpu\t'):
            values = [_int(v) for v in line.split()[1:9]]
            if len(values) < 8 or any(v is None for v in values):
                return None
            total = sum(values)
            idle = values[3] + values[4]
            return total - idle, total
    return None


def cpu_cores_used(a: Optional[tuple[int, int]], b: Optional[tuple[int, int]], n_cpus: int) -> Optional[float]:
    """Cores busy on average between two read_cpu_times() samples (0..n_cpus); None when not computable."""
    if a is None or b is None or n_cpus <= 0:
        return None
    total = b[1] - a[1]
    busy = b[0] - a[0]
    if total <= 0 or busy < 0:
        return None
    return round(min(float(n_cpus), max(0.0, n_cpus * busy / total)), 2)


def read_temperature(hwmon: Path = SYS_HWMON, thermal: Path = SYS_THERMAL) -> Optional[float]:
    """Hottest processor sensor in degrees Celsius (hwmon temp*_input of CPU chips, thermal zones of CPU types)."""
    readings: list[int] = []
    for chip in sorted(Path(hwmon).glob('hwmon*')):
        if _text(chip / 'name').strip() not in CPU_HWMON_NAMES:
            continue
        for sensor in chip.glob('temp*_input'):
            value = _int(_text(sensor))
            if value is not None:
                readings.append(value)
    for zone in sorted(Path(thermal).glob('thermal_zone*')):
        if _text(zone / 'type').strip() not in CPU_THERMAL_TYPES:
            continue
        value = _int(_text(zone / 'temp'))
        if value is not None:
            readings.append(value)
    if not readings:
        return None
    return round(max(readings) / 1000.0, 1)


def read_throttle(firmware: Path = THROTTLE_FILE, hwmon: Path = SYS_HWMON, since_boot: bool = False) -> dict:
    """{"throttled", "undervoltage"} as booleans or None.

    Firmware mask (Raspberry Pi): the 'now' bits by default, the 'since boot' bits when since_boot is True.
    Fallback (no mask): the rpi_volt hwmon in0_lcrit_alarm gives the under-voltage state now only, so
    throttled is None and, with since_boot, both are None.
    """
    unknown = {'throttled': None, 'undervoltage': None}
    raw = _text(Path(firmware)).strip()
    if _HEX.fullmatch(raw):
        mask = int(raw, 16)
        if since_boot:
            return {'throttled': bool(mask >> _BIT_THROTTLED_SINCE_BOOT & 1),
                    'undervoltage': bool(mask >> _BIT_UNDERVOLTAGE_SINCE_BOOT & 1)}
        return {'throttled': bool(mask >> _BIT_THROTTLED_NOW & 1),
                'undervoltage': bool(mask >> _BIT_UNDERVOLTAGE_NOW & 1)}
    if since_boot:
        return unknown
    for chip in sorted(Path(hwmon).glob('hwmon*')):
        if _text(chip / 'name').strip() != RPI_VOLT_NAME:
            continue
        alarm = _text(chip / 'in0_lcrit_alarm').strip()
        if alarm in ('0', '1'):
            return {'throttled': None, 'undervoltage': alarm == '1'}
    return unknown


def open_decoder_devices(pid: int | str = 'self', proc: Path = PROC) -> list[str]:
    """Video, DRM render and media device nodes the process holds open (sorted, unique).

    Read from /proc/PID/fd symlinks. A process that cannot be read gives an empty list.
    """
    if not _PID.fullmatch(str(pid)):
        return []
    fd_dir = Path(proc) / str(pid) / 'fd'
    try:
        entries = os.listdir(fd_dir)
    except OSError:
        return []
    found = set()
    for entry in entries:
        try:
            target = os.readlink(fd_dir / entry)
        except OSError:
            continue
        if any(pattern.fullmatch(target) for pattern in _DEVICE_NODES):
            found.add(target)
    return sorted(found)


def classify_decoder_path(log_lines: Optional[Iterable[str]], open_devices: Optional[Iterable[str]]) -> str:
    """'v4l2', 'vaapi', 'drm', 'software' or 'unknown' for the decoder a video test used.

    Evidence, strongest first (strings are listed in the module header with their source lines):
    1. the decoder name ("found decoder <name>"): *_v4l2m2m -> 'v4l2', *_vaapi -> 'vaapi';
    2. a /dev/video* node open in the process -> 'v4l2';
    3. "Creating VAAPI HW accelerator" -> 'vaapi';
    4. "Creating DRM PRIME zero-copy converter" or "for zero-copy display" -> 'drm';
    5. a decoder with another hardware suffix -> 'unknown';
    6. a software decoder chosen after a hardware decoder failed to open ("Failed to open FFmpeg codec context") -> 'software';
    7. "HW device is OK" (a hardware device exists, its type is not named) -> 'unknown'; a software decoder and
       "No HW decoder found" / "No hw acceleration found for codec id" -> 'software';
    8. otherwise 'unknown'.
    The hardware lines are qCDebug output: without debug logging of the ffmpeg categories, a 'software' result
    cannot be told apart from a hardware decode that was not logged, so the caller must enable the debug level.
    """
    lines = [str(line) for line in (log_lines or [])]
    text = '\n'.join(lines)
    devices = [str(d) for d in (open_devices or [])]

    decoder = None
    fell_back = False                      # the last decoder was chosen after a hardware decoder failed to open
    failed = False
    for line in lines:
        match = _DECODER.search(line)
        if match:
            decoder = match.group(1)
            fell_back = failed
        elif _OPEN_FAILED in line:
            failed = True

    if decoder:
        if decoder.endswith('_v4l2m2m'):
            return 'v4l2'
        if decoder.endswith('_vaapi'):
            return 'vaapi'
    if any(_DEVICE_NODES[0].fullmatch(d) for d in devices):
        return 'v4l2'
    if _VAAPI_LINE in text:
        return 'vaapi'
    if any(line in text for line in _DRM_LINES):
        return 'drm'
    if decoder and decoder.endswith(_HW_SUFFIXES):
        return 'unknown'
    if decoder and fell_back:
        return 'software'
    if _HW_DEVICE_OK in text:
        return 'unknown'
    if decoder and any(line in text for line in _NO_HW_LINES):
        return 'software'
    return 'unknown'


_ARCH = {'aarch64': 'arm64', 'arm64': 'arm64', 'x86_64': 'amd64', 'amd64': 'amd64'}


def _ram_mb(meminfo: Path) -> Optional[int]:
    for line in _text(Path(meminfo)).splitlines():
        if line.startswith('MemTotal:'):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1]) // 1024
    return None


def hardware(device_tree: Path = DEVICE_TREE_MODEL, dmi: Path = machine.DMI, cpuinfo: Path = machine.CPUINFO,
             meminfo: Path = PROC_MEMINFO, machine_arch: Optional[str] = None, cpu_count: Optional[int] = None,
             gpu_profile: Optional[Callable[[], object]] = None) -> dict:
    """The report's 'hardware' object. gpu_driver is the profile name of utils/system/gpu.py."""
    arch_raw = machine_arch or platform.machine()
    profile = (gpu_profile or detect_gpu)()
    count = cpu_count if cpu_count is not None else os.cpu_count()
    return {
        'board': board_class(Path(device_tree), arch_raw),
        'arch': _ARCH.get(arch_raw.lower(), 'other'),
        'cpu_cores': count,
        'cpu_name': machine.cpu_name(Path(cpuinfo)),
        'ram_mb': _ram_mb(meminfo),
        'gpu_driver': profile.name,
        'machine': machine.machine_model(Path(dmi), Path(device_tree)),
    }
