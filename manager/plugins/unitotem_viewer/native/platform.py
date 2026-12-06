"""
Qt platform setup of the native viewer, done before the application object exists (Qt reads all of it at construction):

  - the Wayland platform plugin (`QT_QPA_PLATFORM`, unless the caller chose another, as the tests do with `offscreen`);
  - `Qt.AA_ShareOpenGLContexts`, which QtWebEngine requires, and `QtWebEngineQuick.initialize()` before the application;
  - an OpenGL ES 2.0 surface format on a VC4 GPU (Pi 3 and older): its driver has no one- or two-channel textures, so planar
    YUV video is black in a desktop GL context and correct in an ES context (docs/manager/native-viewer.md).
`UNITOTEM_GLES=1` or `0` forces the ES context on or off.
"""
import os
from typing import Optional

from loguru import logger

# device-tree compatible strings of the SoCs whose GPU is the VC4 (Pi 1 to Pi 3); the Pi 4 and Pi 5 have V3D and no such limit
_VC4_SOCS = (b'brcm,bcm2835', b'brcm,bcm2836', b'brcm,bcm2837', b'brcm,bcm2710')


def is_vc4(compatible_path: str = '/proc/device-tree/compatible') -> bool:
    """Whether this board has the VC4 GPU, from the device tree (no GL context is needed to ask)."""
    try:
        with open(compatible_path, 'rb') as file:
            listed = file.read().split(b'\0')
        return any(soc in listed for soc in _VC4_SOCS)
    except OSError:
        return False


def wants_gles(environ: Optional[dict] = None, vc4: Optional[bool] = None) -> bool:
    """Whether to ask for an OpenGL ES 2.0 context: forced by UNITOTEM_GLES, otherwise on a VC4 GPU."""
    environ = os.environ if environ is None else environ
    forced = environ.get('UNITOTEM_GLES', '')
    if forced in ('0', '1'):
        return forced == '1'
    return is_vc4() if vc4 is None else vc4


def limit_zero_copy(environ: Optional[dict] = None, vc4: Optional[bool] = None) -> bool:
    """The DRM_PRIME zero-copy video path of the Qt Multimedia patches is built for the VC4 (Pi 3); on a V3D GPU (Pi 4) it
    shows a solid red picture, so it is switched off there unless the environment already decides. True when it is off."""
    environ = os.environ if environ is None else environ
    if 'QT_FFMPEG_DISABLE_DRM_ZEROCOPY' in environ:
        return environ['QT_FFMPEG_DISABLE_DRM_ZEROCOPY'] not in ('', '0')
    if is_vc4() if vc4 is None else vc4:
        return False
    environ['QT_FFMPEG_DISABLE_DRM_ZEROCOPY'] = '1'
    return True


def configure():
    """Platform, GL context, QtWebEngine: call once, before QApplication is created."""
    os.environ.setdefault('QT_QPA_PLATFORM', 'wayland')
    limit_zero_copy()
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
