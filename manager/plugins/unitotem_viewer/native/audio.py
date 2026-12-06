"""Audio output selection for VideoView and AudioView.

The manager names an output by its sink description, the label the browser listed (`SetAudioOutput`, `boot-screen.html`
`routeToOutput`). Qt's QAudioDevice.description() is the same PulseAudio/PipeWire sink description."""
from typing import Optional, Sequence

from PySide6.QtCore import Property, QObject, Signal
from PySide6.QtMultimedia import QAudioDevice, QMediaDevices
from PySide6.QtQml import QmlElement

QML_IMPORT_NAME = 'UniTotem.Native'
QML_IMPORT_MAJOR_VERSION = 1


def pick_output(outputs: Sequence[QAudioDevice], default: QAudioDevice, name: Optional[str]) -> QAudioDevice:
    """The output whose description is `name`; the default output when `name` is empty or matches none (a missing device falls
    back to the system default, as the page did)."""
    if name:
        for device in outputs:
            if device.description() == name:
                return device
    return default


@QmlElement
class AudioRoute(QObject):
    """`device` (QAudioDevice for AudioOutput.device) follows `name` and the outputs that come and go (HDMI sinks appear late)."""

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._name = ''
        self._devices = QMediaDevices(self)
        self._devices.audioOutputsChanged.connect(self.changed)

    def _get_name(self) -> str:
        return self._name

    def _set_name(self, value: str):
        if value != self._name:
            self._name = value or ''
            self.changed.emit()

    def _get_device(self) -> QAudioDevice:
        return pick_output(QMediaDevices.audioOutputs(), QMediaDevices.defaultAudioOutput(), self._name)

    name = Property(str, _get_name, _set_name, notify=changed)
    device = Property(QAudioDevice, _get_device, notify=changed)
    description = Property(str, lambda self: self._get_device().description(), notify=changed)
