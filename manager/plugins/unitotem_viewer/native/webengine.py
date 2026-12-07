"""QtWebEngine setup of the native viewer: Chromium switches, the remote debugging port and the user data directories.

`prepare_environment()` runs before the application object exists (`platform.configure`), because Chromium reads
`QTWEBENGINE_CHROMIUM_FLAGS` and the debugging port when the engine starts. The switches follow `app.py` of the CEF viewer and the GPU
profile table of `utils/system/gpu.py`: where the CEF viewer needs a switch for the same reason, it is passed here; switches of the
CEF patches (`unitotem-allow-framing`, `UNITOTEM_NO_SCANOUT_BUFFERS`) have no meaning here: pages are top-level pages.
"""
from __future__ import annotations

import os
from typing import Mapping, Optional

DEFAULT_DEBUG_PORT = 9223                       # the port of the CEF viewer: cdp.py keeps working unchanged
DEFAULT_PROFILE_DIR = '/var/lib/unitotem/browser-qt'
DEFAULT_CACHE_DIR = '/var/cache/unitotem-qt-web'

# Switches every profile gets (the CEF viewer's set that applies to a QtWebEngine page).
BASE_FLAGS = (
    '--autoplay-policy=no-user-gesture-required',
    '--no-proxy-server',
    '--disable-renderer-backgrounding',
    '--disable-backgrounding-occluded-windows',
    '--disable-features=CalculateNativeWinOcclusion,NativeWindowOcclusion',
    '--enable-features=ResamplingInputEvents',
    '--disable-component-update',
    '--disable-background-networking',
    '--hide-scrollbars',
    '--deny-permission-prompts',
    '--enable-pinch',
)

# GPU profile (`utils/system/gpu.py`) -> switches. Only the profiles measured with this engine pass their table: `pi` (ANGLE on the
# Mesa GLES driver, as in the spike on a Pi 4 and Pi 5), `pi3` (the table's `disable-gpu`), `software` (nothing); every other profile
# gets the blocklist override alone, never a decoder feature that was measured only on the CEF build.
_PROFILE_TABLE_PASSES = ('pi', 'pi3', 'software')
_BLOCKLIST_ONLY = ('--ignore-gpu-blocklist',)

_state = {'port': 0, 'profile_dir': DEFAULT_PROFILE_DIR, 'cache_dir': DEFAULT_CACHE_DIR, 'flags': ''}


def profile_flags(name: str, switches: Optional[Mapping[str, str]] = None) -> list[str]:
    """The Chromium switches of a GPU profile; `switches` is the profile's table entry (read from `utils/system/gpu.py` when omitted)."""
    if name not in _PROFILE_TABLE_PASSES:
        return list(_BLOCKLIST_ONLY) if name != 'unknown' else []
    if switches is None and name == 'software':
        switches = {}
    if switches is None:
        try:
            from utils.system.gpu import PROFILES
            switches = PROFILES.get(name, {})
        except ImportError:
            switches = {}
    return [f'--{key}={value}' if value else f'--{key}' for key, value in switches.items()]


def chromium_flags(profile: str = 'unknown', *, root: Optional[bool] = None, spki: str = '', insecure: bool = False,
                   extra: str = '', switches: Optional[Mapping[str, str]] = None) -> str:
    """The value of `QTWEBENGINE_CHROMIUM_FLAGS`. `root`: running as root, which Chromium refuses to sandbox (`--no-sandbox`);
    `spki`: base64 SHA-256 of the node's own certificate (`--ignore-certificate-errors-spki-list`); `insecure`: the operator turned
    certificate validation off; `extra`: space-separated switches from `UNITOTEM_WEB_FLAGS`."""
    flags = list(BASE_FLAGS) + profile_flags(profile, switches)
    if (os.geteuid() == 0) if root is None else root:
        flags.append('--no-sandbox')
    if spki and all(c.isalnum() or c in '+/=,' for c in spki):
        flags.append(f'--ignore-certificate-errors-spki-list={spki}')
    if insecure:
        flags.append('--ignore-certificate-errors')
    flags += [part for part in extra.split() if part.startswith('--')]
    seen, unique = set(), []
    for flag in flags:
        if flag not in seen:
            seen.add(flag)
            unique.append(flag)
    return ' '.join(unique)


def debug_address(port: int) -> str:
    """The `QTWEBENGINE_REMOTE_DEBUGGING` value: loopback only, like the CEF viewer's `remote-debugging-address`."""
    return f'127.0.0.1:{int(port)}'


def prepare_environment(environ: Optional[dict] = None, *, debug_port: Optional[int] = None, profile: Optional[str] = None,
                        spki: str = '', insecure: bool = False) -> dict:
    """Puts the engine's switches and debugging port in the environment (`os.environ` unless a mapping is given) and returns what was set.
    Nothing set by the operator is overwritten: `QTWEBENGINE_CHROMIUM_FLAGS` already in the environment is kept in front."""
    env = os.environ if environ is None else environ
    if profile is None:
        try:
            from utils.system.gpu import detect_gpu
            profile = detect_gpu().name
        except Exception:       # a probe that cannot run must not stop the viewer: the blocklist-only set is safe
            profile = 'software'
    port = DEFAULT_DEBUG_PORT if debug_port is None else int(debug_port)
    flags = chromium_flags(profile, spki=spki, insecure=insecure, extra=env.get('UNITOTEM_WEB_FLAGS', ''))
    existing = env.get('QTWEBENGINE_CHROMIUM_FLAGS', '').strip()
    env['QTWEBENGINE_CHROMIUM_FLAGS'] = f'{existing} {flags}'.strip()
    if port > 0:
        env.setdefault('QTWEBENGINE_REMOTE_DEBUGGING', debug_address(port))
    if os.geteuid() == 0:
        env.setdefault('QTWEBENGINE_DISABLE_SANDBOX', '1')
    _state.update(port=port if port > 0 else 0, flags=env['QTWEBENGINE_CHROMIUM_FLAGS'],
                  profile_dir=env.get('UNITOTEM_WEB_PROFILE', DEFAULT_PROFILE_DIR), cache_dir=env.get('UNITOTEM_WEB_CACHE', DEFAULT_CACHE_DIR))
    return dict(_state, profile=profile)


def debug_port() -> int:
    """The remote debugging port the engine was started with (0: none)."""
    return _state['port']


def directories() -> tuple[str, str]:
    """(persistent profile directory, HTTP cache directory) of the web engine."""
    return _state['profile_dir'], _state['cache_dir']


_shared: dict = {}


def shared_profile(profile_dir: str = '', cache_dir: str = ''):
    """The one `QQuickWebEngineProfile` of the process, created on first use (Qt allows a single profile per storage name: a second
    one yields no instance). Persistent cookies and disk HTTP cache in the given directories; downloads are cancelled. Needs
    `QtWebEngineQuick.initialize()` and the application object."""
    profile = _shared.get('profile')
    if profile is None:
        from PySide6.QtWebEngineQuick import QQuickWebEngineProfile
        default_profile, default_cache = directories()
        profile = QQuickWebEngineProfile()
        profile.setStorageName('unitotem')
        profile.setPersistentStoragePath(profile_dir or default_profile)
        profile.setCachePath(cache_dir or default_cache)
        profile.setHttpCacheType(QQuickWebEngineProfile.HttpCacheType.DiskHttpCache)
        profile.setPersistentCookiesPolicy(QQuickWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
        profile.downloadRequested.connect(lambda download: download.cancel())
        _shared['profile'] = profile
    return profile


def release_profile() -> None:
    """Destroys the shared profile. Qt requires it to outlive every view and page and to go before the application object: the caller
    deletes the windows first. Left to the interpreter's exit, the profile is destroyed before the views and the `profile` binding of
    a web view then calls `setProfile` on a deleted object (SIGSEGV in `QQuickWebEngineView::setProfile`)."""
    profile = _shared.pop('profile', None)
    if profile is not None:
        from shiboken6 import delete, isValid
        if isValid(profile):
            delete(profile)
