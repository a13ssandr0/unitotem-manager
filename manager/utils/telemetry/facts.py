"""What the node reports about itself: versions and a coarse class of hardware. Nothing that tells one device from another."""
from __future__ import annotations

import platform
import re
from typing import Optional

from utils import release
from utils.system import machine

_ARCH = {'x86_64': 'amd64', 'amd64': 'amd64', 'aarch64': 'arm64', 'arm64': 'arm64'}
_PI_RE = re.compile(r'Raspberry Pi (Zero|[0-9]+)')
_GEN_RE = re.compile(r'\b([0-9]{1,2})(?:st|nd|rd|th) Gen\b')
_INTEL_CORE_RE = re.compile(r'\bCore\b.*?\bi[3579]-([0-9]{4,5})')
_RYZEN_RE = re.compile(r'\bRyzen(?: AI)?(?: [3579])? ([0-9])[0-9]{3}')


def hardware_class(model: Optional[str], cpu: Optional[str]) -> str:
    """'Raspberry Pi 4' for a Raspberry Pi, 'Intel Core gen 11' or 'AMD Ryzen 5000' style for a PC, else the vendor alone."""
    if model and (pi := _PI_RE.search(model)):
        return f'Raspberry Pi {pi.group(1)}'
    cpu = cpu or ''
    if 'Intel' in cpu:
        if 'Core Ultra' in cpu or 'Core(TM) Ultra' in cpu:
            return 'Intel Core Ultra'
        if gen := _GEN_RE.search(cpu):
            return f'Intel Core gen {int(gen.group(1))}'
        if core := _INTEL_CORE_RE.search(cpu):
            digits = core.group(1)
            return f'Intel Core gen {int(digits[:2] if len(digits) == 5 else digits[:1])}'
        for family in ('Celeron', 'Pentium', 'Atom', 'Xeon'):
            if family in cpu:
                return f'Intel {family}'
        return 'Intel'
    if 'AMD' in cpu:
        if ryzen := _RYZEN_RE.search(cpu):
            return f'AMD Ryzen {ryzen.group(1)}000'
        for family in ('Athlon', 'EPYC'):
            if family in cpu:
                return f'AMD {family}'
        return 'AMD'
    return 'Other'


def _os_major() -> str:
    try:
        version = platform.freedesktop_os_release().get('VERSION_ID', '')
    except OSError:
        return '0'
    major = version.split('.')[0]
    return major if major.isdigit() and len(major) <= 3 else '0'


def _kernel() -> str:
    match = re.match(r'([0-9]{1,2})\.([0-9]{1,3})', platform.release())
    return f'{match.group(1)}.{match.group(2)}' if match else '0.0'


def _build_date() -> str:
    """The date part of the image's build stamp (a package install has none)."""
    stamp = str(release.info().get('BUILD_ID', ''))
    return stamp[:10] if re.fullmatch(r'20[0-9]{2}-[0-9]{2}-[0-9]{2}.*', stamp) else '2000-01-01'


def gather() -> dict:
    """The facts of this node, in the form schema.build takes."""
    info = machine.machine_info()
    return {
        'version': release.version(),
        'build': _build_date(),
        'arch': _ARCH.get(platform.machine(), 'other'),
        'hardware': hardware_class(info.get('machine'), info.get('cpu_name')),
        'os': _os_major(),
        'kernel': _kernel(),
    }
