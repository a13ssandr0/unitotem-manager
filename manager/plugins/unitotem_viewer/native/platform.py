"""
Qt platform setup of the native viewer, done before the application object exists (Qt reads all of it at construction):

  - the VA-API render node of the display GPU on hybrid-GPU PCs (`select_vaapi_device`, docs/manager/native-viewer.md);
  - the Wayland platform plugin (`QT_QPA_PLATFORM`, unless the caller chose another, as the tests do with `offscreen`);
  - `Qt.AA_ShareOpenGLContexts`, which QtWebEngine requires, and `QtWebEngineQuick.initialize()` before the application;
  - an OpenGL ES surface format on a Raspberry Pi 4 or older: VC4 (Pi 3 and older) has no one- or two-channel textures, so planar
    YUV video is black in a desktop GL context; on every such board the V4L2 decoder's DRM_PRIME frames are shown as external
    textures, which exist in ES contexts only (docs/manager/native-viewer.md).
`UNITOTEM_GLES=1` or `0` forces the ES context on or off.
"""
import os
from typing import Optional

from loguru import logger

# device-tree compatible strings of the SoCs whose GPU is the VC4 (Pi 1 to Pi 3)
_VC4_SOCS = (b'brcm,bcm2835', b'brcm,bcm2836', b'brcm,bcm2837', b'brcm,bcm2710')


# Pi 4 (V3D): H.264 through the V4L2 decoder; no single-channel texture limit, but the zero-copy path needs an ES context
_V4L2_ES_SOCS = _VC4_SOCS + (b'brcm,bcm2711',)


def is_es_board(compatible_path: str = '/proc/device-tree/compatible') -> bool:
    """Whether this board decodes H.264 with a V4L2 decoder and shows it zero-copy: Pi 4 and older (the Pi 5 has no H.264 decoder)."""
    try:
        with open(compatible_path, 'rb') as file:
            listed = file.read().split(b'\0')
        return any(soc in listed for soc in _V4L2_ES_SOCS)
    except OSError:
        return False


def wants_gles(environ: Optional[dict] = None, es_board: Optional[bool] = None) -> bool:
    """Whether to ask for an OpenGL ES context: forced by UNITOTEM_GLES, otherwise on a Pi 4 or older."""
    environ = os.environ if environ is None else environ
    forced = environ.get('UNITOTEM_GLES', '')
    if forced in ('0', '1'):
        return forced == '1'
    return is_es_board() if es_board is None else es_board


def limit_zero_copy(environ: Optional[dict] = None, es_board: Optional[bool] = None) -> bool:
    """The DRM_PRIME zero-copy video path of the Qt Multimedia patches needs the ES context of `wants_gles`; elsewhere it is
    switched off unless the environment already decides. True when it is off."""
    environ = os.environ if environ is None else environ
    if 'QT_FFMPEG_DISABLE_DRM_ZEROCOPY' in environ:
        return environ['QT_FFMPEG_DISABLE_DRM_ZEROCOPY'] not in ('', '0')
    if wants_gles(environ, es_board):
        return False
    environ['QT_FFMPEG_DISABLE_DRM_ZEROCOPY'] = '1'
    return True


def select_vaapi_device(environ: Optional[dict] = None, sys_drm: str = '/sys/class/drm',
                        pi_board_path: str = '/proc/device-tree/compatible') -> Optional[str]:
    """On a PC with several render nodes, tell Qt Multimedia's FFmpeg backend (patch 0004) to open the VA-API node of the GPU
    that drives the screen: UNITOTEM_VAAPI_KERNEL_DRIVER. Sysfs only, no GPU is opened. An explicit value is kept; nothing is
    set on a single-GPU PC, a Raspberry Pi or when the display GPU cannot be told apart. Returns the driver set, or None."""
    environ = os.environ if environ is None else environ
    if environ.get('UNITOTEM_VAAPI_KERNEL_DRIVER') or environ.get('UNITOTEM_VAAPI_VENDOR_ID'):
        return None
    try:
        with open(pi_board_path, 'rb') as file:
            if b'raspberrypi' in file.read():
                return None
    except OSError:
        pass
    from utils.system.vaapi import display_kernel_driver
    driver, reason = display_kernel_driver(sys_drm)
    if driver is None:
        if reason.startswith('several'):
            logger.info(f'VA-API device left to FFmpeg: {reason}')
        return None
    environ['UNITOTEM_VAAPI_KERNEL_DRIVER'] = driver
    logger.info(f'VA-API device: the render node of the display GPU (kernel driver {driver})')
    return driver


def configure():
    """Platform, GL context, QtWebEngine: call once, before QApplication is created."""
    os.environ.setdefault('QT_QPA_PLATFORM', 'wayland')
    limit_zero_copy()
    select_vaapi_device()
    from PySide6.QtCore import QCoreApplication, Qt
    from PySide6.QtGui import QSurfaceFormat
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    if wants_gles():
        fmt = QSurfaceFormat()
        fmt.setRenderableType(QSurfaceFormat.RenderableType.OpenGLES)
        QSurfaceFormat.setDefaultFormat(fmt)
        logger.info('OpenGL ES 2.0 context requested')
    try:
        from . import webengine
        prepare = getattr(webengine, 'prepare_environment', None)
        if callable(prepare):
            prepare()           # Chromium flags and the remote debugging port, in the environment before the engine starts
    except ImportError:
        pass
    try:
        from PySide6.QtWebEngineQuick import QtWebEngineQuick
    except ImportError:
        logger.warning('QtWebEngine is not installed: web pages cannot be shown')
        return
    QtWebEngineQuick.initialize()
