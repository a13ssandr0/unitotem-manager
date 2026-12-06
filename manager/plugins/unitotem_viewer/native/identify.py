"""What the overlays of a window show: the Identify caption and the system information of the idle pages (Welcome, No Assets).
The drawing is the scene's (IdleView and the Identify overlay); this module only gathers and formats the values."""
import socket
from platform import freedesktop_os_release
from typing import Optional

from loguru import logger

IDENTIFY_MS = 5000      # how long the name of a screen stays on it (Identify from the manager)
_IDLE_KINDS = (('unitotem-first-boot', 'first_boot'), ('unitotem-no-assets', 'no_assets'))


def screen_label(number: Optional[int], name: str) -> str:
    """'Screen N: NAME' while more than one screen is connected (the idle pages show it), else an empty string."""
    return f'Screen {number}: {name}' if number and name else ''


def identify_info(name: str, number: Optional[int], ms: int = IDENTIFY_MS) -> dict:
    """The argument of `StageController.identify`: the output name, the caption ('Screen N' or empty) and the time to show it."""
    return {'name': str(name), 'caption': f'Screen {number}' if number else '', 'ms': ms}


def idle_kind(src: str, container: int) -> str:
    """The idle scene of a `Show`: `boot` for the boot container, else the page the manager names (Welcome or No Assets)."""
    if container == 0:
        return 'boot'
    for marker, kind in _IDLE_KINDS:
        if marker in src:
            return kind
    return 'no_assets'


def system_info() -> dict:
    """version, osVersion, hostname, ip: the values the idle pages print. Read from the manager's own modules; a value that
    cannot be read is an empty string (a development run outside the manager)."""
    info = {'version': '', 'osVersion': '', 'hostname': socket.gethostname(), 'ip': ''}
    try:
        from utils import release
        info['version'] = release.version()
    except Exception as exc:
        logger.debug('No release version: {}', exc)
    try:
        info['osVersion'] = freedesktop_os_release()['PRETTY_NAME']
    except (OSError, KeyError):
        pass
    info['ip'] = address()
    return info


def address() -> str:
    try:
        from utils.system.ip import address_text
        return address_text()
    except Exception as exc:
        logger.debug('No address: {}', exc)
        return ''


async def first_boot_extra() -> dict:
    """What plugins add to the Welcome page (the hotspot's network and QR code): {'wifi': {...} | None}. Empty when there is none."""
    try:
        import utils.plugins as plugins
    except ImportError:
        return {}
    extra: dict = {}
    for plugin, hook in plugins.each('first_boot_context'):
        try:
            extra.update(await hook())
        except Exception:
            logger.exception('Plugin {} could not provide the first-boot context', plugin.name)
    return extra
