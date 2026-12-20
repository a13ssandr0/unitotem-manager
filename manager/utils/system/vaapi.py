"""Hardware video decoders the way the native viewer reaches them: VA-API through libva.

Qt Multimedia's FFmpeg backend opens a VA-API display on a DRM render node, so the question "can this node decode H.264?"
is answered by asking libva itself (libva.so.2 + libva-drm.so.2 through ctypes, no `vainfo` subprocess): per render node
`vaInitialize`, `vaQueryVendorString`, `vaQueryConfigProfiles` and, per profile, `vaQueryConfigEntrypoints`, keeping the
VAEntrypointVLD ones (decoding). Debian ships the same libraries and drivers (libva2, libva-drm2, intel-media-va-driver,
i965-va-driver, mesa-va-drivers); this module only calls them.

Probing wakes the GPU and may hang on a broken node, so every node is probed in its own daemon thread with a timeout, and
the result is cached for the whole manager run: `probe_nodes(refresh=True)` repeats it on user request. A node whose GPU
is runtime-suspended and does not drive the screen is never opened, refresh included: waking such a GPU (a hybrid laptop's
second GPU) can log a failed resume; it is reported with `suspended: true`.
Enum values are ported from libva's va/va.h (https://github.com/intel/libva/blob/master/va/va.h).
"""

__all__ = ["probe_nodes", "is_suspended", "codecs_from_profiles", "describe_node", "display_kernel_driver", "VAEntrypointVLD"]

import ctypes
import os
import threading
from glob import glob
from typing import Callable, Dict, List, Optional

from loguru import logger

_SYS_DRM = "/sys/class/drm"
_DEV_DRI = "/dev/dri"
_NODE_TIMEOUT = 4.0
_MAX_PROFILES = 256  # bound on what a driver may report

VA_STATUS_SUCCESS = 0
VAEntrypointVLD = 1

# VAProfile (va.h) -> codec name. Encode-only and protected profiles are not decoders and are not listed.
PROFILE_CODEC: Dict[int, str] = {
    0: "MPEG-2", 1: "MPEG-2",                     # MPEG2Simple, MPEG2Main
    6: "H.264", 7: "H.264", 13: "H.264",          # H264Main, H264High, H264ConstrainedBaseline
    5: "H.264",                                   # H264Baseline (deprecated)
    15: "H.264", 16: "H.264",                     # H264MultiviewHigh, H264StereoHigh
    36: "H.264", 40: "H.264", 41: "H.264",        # H264High10, High422, High444Predictive
    8: "VC-1", 9: "VC-1", 10: "VC-1",             # VC1Simple, Main, Advanced
    12: "MJPEG",                                  # JPEGBaseline
    14: "VP8",                                    # VP8Version0_3
    17: "HEVC", 18: "HEVC", 23: "HEVC", 24: "HEVC", 25: "HEVC", 26: "HEVC", 27: "HEVC", 28: "HEVC",
    29: "HEVC", 30: "HEVC", 31: "HEVC", 34: "HEVC",
    19: "VP9", 20: "VP9", 21: "VP9", 22: "VP9",
    32: "AV1", 33: "AV1", 39: "AV1",
}
_CODEC_ORDER = ("H.264", "HEVC", "VP9", "AV1", "MPEG-2", "VP8", "MJPEG", "VC-1")

# PCI ids that name a vendor (pci.ids)
_PCI_VENDORS = {"0x8086": "Intel", "0x1002": "AMD", "0x10de": "NVIDIA", "0x1af4": "Virtio"}


def codecs_from_profiles(decode_profiles) -> List[str]:
    """Codec names, in a fixed order, for the VAProfile numbers that have a VLD entrypoint."""
    found = {PROFILE_CODEC[p] for p in decode_profiles if p in PROFILE_CODEC}
    return [c for c in _CODEC_ORDER if c in found]


def _load_libva() -> Optional[object]:
    """The two libva libraries as one object with the functions of both; None when libva is not installed."""
    try:
        va = ctypes.CDLL("libva.so.2")
        drm = ctypes.CDLL("libva-drm.so.2")
    except OSError:
        return None
    drm.vaGetDisplayDRM.restype = ctypes.c_void_p
    drm.vaGetDisplayDRM.argtypes = [ctypes.c_int]
    va.vaInitialize.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]
    va.vaTerminate.argtypes = [ctypes.c_void_p]
    va.vaQueryVendorString.restype = ctypes.c_char_p
    va.vaQueryVendorString.argtypes = [ctypes.c_void_p]
    va.vaMaxNumProfiles.argtypes = [ctypes.c_void_p]
    va.vaMaxNumEntrypoints.argtypes = [ctypes.c_void_p]
    va.vaQueryConfigProfiles.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]
    va.vaQueryConfigEntrypoints.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_int),
                                            ctypes.POINTER(ctypes.c_int)]

    class Lib:
        vaGetDisplayDRM = staticmethod(drm.vaGetDisplayDRM)
        vaInitialize = staticmethod(va.vaInitialize)
        vaTerminate = staticmethod(va.vaTerminate)
        vaQueryVendorString = staticmethod(va.vaQueryVendorString)
        vaMaxNumProfiles = staticmethod(va.vaMaxNumProfiles)
        vaMaxNumEntrypoints = staticmethod(va.vaMaxNumEntrypoints)
        vaQueryConfigProfiles = staticmethod(va.vaQueryConfigProfiles)
        vaQueryConfigEntrypoints = staticmethod(va.vaQueryConfigEntrypoints)

    return Lib


def _query_node(lib, dev_path: str) -> dict:
    """libva questions for one render node: {vendor, decode_profiles}; raises RuntimeError with a short text."""
    # O_RDWR like vainfo: the Intel drivers issue ioctls that need it
    fd = os.open(dev_path, os.O_RDWR | getattr(os, "O_CLOEXEC", 0))
    dpy, dpy_ok = None, False
    try:
        dpy = lib.vaGetDisplayDRM(fd)
        if not dpy:
            raise RuntimeError("no VA display")
        major, minor = ctypes.c_int(), ctypes.c_int()
        if lib.vaInitialize(dpy, ctypes.byref(major), ctypes.byref(minor)) != VA_STATUS_SUCCESS:
            raise RuntimeError("VA-API init failed")
        dpy_ok = True
        raw = lib.vaQueryVendorString(dpy)
        vendor = raw.decode("utf-8", "replace") if raw else ""
        n_max = min(max(int(lib.vaMaxNumProfiles(dpy)), 0), _MAX_PROFILES)
        profiles = (ctypes.c_int * max(n_max, 1))()
        n = ctypes.c_int(0)
        if lib.vaQueryConfigProfiles(dpy, profiles, ctypes.byref(n)) != VA_STATUS_SUCCESS:
            raise RuntimeError("profile query failed")
        e_max = min(max(int(lib.vaMaxNumEntrypoints(dpy)), 0), _MAX_PROFILES)
        decode = []
        for i in range(min(n.value, n_max)):
            eps = (ctypes.c_int * max(e_max, 1))()
            ne = ctypes.c_int(0)
            if lib.vaQueryConfigEntrypoints(dpy, profiles[i], eps, ctypes.byref(ne)) != VA_STATUS_SUCCESS:
                continue
            if VAEntrypointVLD in list(eps)[:min(ne.value, e_max)]:
                decode.append(profiles[i])
        return {"vendor": vendor, "decode_profiles": decode}
    finally:
        if dpy and dpy_ok:
            try:
                lib.vaTerminate(dpy)
            except Exception:  # noqa: BLE001
                pass
        os.close(fd)


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def describe_node(node: str, sys_drm: str = _SYS_DRM) -> dict:
    """Kernel driver, PCI ids, name and whether the node's GPU drives a connected output, all from sysfs."""
    dev = os.path.join(sys_drm, node, "device")
    try:
        driver = os.path.basename(os.path.realpath(os.path.join(dev, "driver"))) if os.path.islink(
            os.path.join(dev, "driver")) else ""
    except OSError:
        driver = ""
    vendor, device = _read(os.path.join(dev, "vendor")), _read(os.path.join(dev, "device"))
    name = _PCI_VENDORS.get(vendor.lower(), vendor)
    if device:
        name = f"{name} {device}".strip()
    drives = False
    try:
        mine = os.path.realpath(dev)
        for status in glob(os.path.join(sys_drm, "card[0-9]*-*", "status")):
            connector = os.path.dirname(status)
            card = os.path.basename(connector).split("-", 1)[0]
            if _read(status) == "connected" and os.path.realpath(os.path.join(sys_drm, card, "device")) == mine:
                drives = True
                break
    except OSError:
        pass
    return {"kernel_driver": driver, "pci_vendor": vendor, "pci_device": device, "name": name, "drives_screen": drives}


# Kernel drivers whose sysfs name equals the DRM driver name that FFmpeg's `kernel_driver` option compares (drmGetVersion);
# others (nvidia: "nvidia-drm", virtio: "virtio_gpu") would match no node.
_FFMPEG_DRIVER_NAMES = ("i915", "xe", "amdgpu", "radeon", "nouveau")


def display_kernel_driver(sys_drm: str = _SYS_DRM) -> tuple:
    """(kernel driver, reason) for FFmpeg's VA-API node choice on a PC with several render nodes, from sysfs only.

    The driver is the one of the GPU behind a connected connector (boot_vga=1 first when several are connected); None, with
    the reason, when there is a single render node, no connected connector has a render node, the driver is not in
    `_FFMPEG_DRIVER_NAMES`, or another render node uses the same driver (the driver name cannot tell them apart)."""
    try:
        nodes = sorted(os.path.basename(p) for p in glob(os.path.join(sys_drm, "renderD[0-9]*")))
        if len(nodes) < 2:
            return None, "fewer than two render nodes"
        pci = {n: os.path.realpath(os.path.join(sys_drm, n, "device")) for n in nodes}
        drivers = {n: describe_node(n, sys_drm)["kernel_driver"] for n in nodes}
        connected = []
        for status in sorted(glob(os.path.join(sys_drm, "card[0-9]*-*", "status"))):
            card = os.path.basename(os.path.dirname(status)).split("-", 1)[0]
            if _read(status) == "connected":
                connected.append(os.path.realpath(os.path.join(sys_drm, card, "device")))
        shown = [n for n in nodes if pci[n] in connected]
        if not shown:
            return None, "no connected connector on a render node"
        shown.sort(key=lambda n: _read(os.path.join(pci[n], "boot_vga")) != "1")
        driver = drivers[shown[0]]
        if driver not in _FFMPEG_DRIVER_NAMES:
            return None, f"driver '{driver}' is not selectable by name"
        if sum(1 for d in drivers.values() if d == driver) > 1:
            return None, f"several render nodes use {driver}"
        return driver, ""
    except OSError as exc:
        return None, f"sysfs unreadable: {exc.__class__.__name__}"


def is_suspended(node: str, sys_drm: str = _SYS_DRM) -> bool:
    """Whether the node's GPU is runtime-suspended (sysfs power/runtime_status); reading it does not wake the device."""
    return _read(os.path.join(sys_drm, node, "device", "power", "runtime_status")) == "suspended"


def _probe_one(lib, node: str, dev_dir: str, sys_drm: str, timeout: float) -> dict:
    entry = {"node": node, **describe_node(node, sys_drm), "va_driver": "", "codecs": [], "suspended": False}
    if not entry["drives_screen"] and is_suspended(node, sys_drm):
        entry["suspended"] = True
        return entry
    box: dict = {}

    def work():
        try:
            box["r"] = _query_node(lib, os.path.join(dev_dir, node))
        except (OSError, RuntimeError) as exc:
            box["e"] = str(exc) or exc.__class__.__name__
        except Exception as exc:  # noqa: BLE001 - a driver failure must not reach the API
            box["e"] = exc.__class__.__name__

    t = threading.Thread(target=work, daemon=True, name=f"vaapi-probe-{node}")
    t.start()
    t.join(timeout)
    if t.is_alive():
        entry["error"] = "timeout"
    elif "e" in box:
        entry["error"] = box["e"]
    else:
        entry["va_driver"] = box["r"]["vendor"]
        entry["codecs"] = codecs_from_profiles(box["r"]["decode_profiles"])
    return entry


_cache: Optional[List[dict]] = None
_lock = threading.Lock()


def probe_nodes(refresh: bool = False, *, loader: Callable = _load_libva, dev_dir: str = _DEV_DRI,
                sys_drm: str = _SYS_DRM, timeout: float = _NODE_TIMEOUT, use_cache: bool = True) -> List[dict]:
    """Decoder report for every render node; never raises. Cached for the manager run unless `refresh`."""
    global _cache
    with _lock:
        if use_cache and _cache is not None and not refresh:
            return _cache
        nodes = sorted(os.path.basename(p) for p in glob(os.path.join(dev_dir, "renderD[0-9]*")))
        lib = None
        try:
            lib = loader()
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"libva not usable: {exc}")
        result = []
        for node in nodes:
            if lib is None:
                result.append({"node": node, **describe_node(node, sys_drm), "va_driver": "", "codecs": [],
                               "suspended": False, "error": "libva missing"})
            else:
                result.append(_probe_one(lib, node, dev_dir, sys_drm, timeout))
        if use_cache:
            _cache = result
        return result
