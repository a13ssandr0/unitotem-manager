"""The viewer's <video> must not offer to be cast: without `disableremoteplayback` Chromium overlays its cast button on the playing
video when it knows of a cast device on the network (seen on a Pi 3 playing a clip)."""
import re
from pathlib import Path

PAGE = Path(__file__).resolve().parents[1] / 'plugins' / 'unitotem_viewer' / 'static' / 'boot-screen.html'


def test_the_video_element_disables_remote_playback():
    tags = re.findall(r'<video\b[^>]*>', PAGE.read_text(), re.S)
    assert tags, 'the viewer page has a video element'
    for tag in tags:
        assert re.search(r'\bdisableremoteplayback\b', tag, re.I), tag


def test_every_video_element_made_by_a_script_disables_it_too():
    text = PAGE.read_text()
    made = re.findall(r"createElement\(['\"]video['\"]\)", text)
    assert not made or 'disableRemotePlayback' in text
