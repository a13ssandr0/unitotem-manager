"""Native viewer audio output selection: the sink description sent by SetAudioOutput picks the QAudioDevice."""
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).parent.parent))

pytest.importorskip('PySide6.QtMultimedia')
from PySide6.QtCore import QCoreApplication  # noqa: E402

from plugins.unitotem_viewer.native import audio  # noqa: E402


class FakeDevice:
    def __init__(self, description):
        self._description = description

    def description(self):
        return self._description


OUTPUTS = [FakeDevice('Built-in Audio Analog Stereo'), FakeDevice('HDMI / DisplayPort 1'), FakeDevice('HDMI / DisplayPort 2')]
DEFAULT = OUTPUTS[0]


def test_matching_description_is_chosen():
    assert audio.pick_output(OUTPUTS, DEFAULT, 'HDMI / DisplayPort 2') is OUTPUTS[2]


@pytest.mark.parametrize('name', [None, '', 'Unplugged USB Audio', 'hdmi / displayport 1', ' HDMI / DisplayPort 1'])
def test_other_names_fall_back_to_the_default(name):
    assert audio.pick_output(OUTPUTS, DEFAULT, name) is DEFAULT


def test_no_outputs_gives_the_default():
    assert audio.pick_output([], DEFAULT, 'HDMI / DisplayPort 1') is DEFAULT


def test_route_follows_its_name():
    app = QCoreApplication.instance() or QCoreApplication([])
    route = audio.AudioRoute()
    seen = []
    route.changed.connect(lambda: seen.append(1))
    route.setProperty('name', 'no such sink')
    assert route.property('name') == 'no such sink'
    assert seen == [1]
    assert route.property('description') == route.property('device').description()
    route.setProperty('name', 'no such sink')           # same value: no change signal
    assert seen == [1]
    assert app is not None
