"""
What video each kind of board plays without dropping frames, as data for the upload check of the web UI.

Source: the native viewer (Qt Multimedia, FFmpeg) format matrix of docs/manager/native-viewer.md "Format matrix": 5 s clips
looped for 12 s on a Pi 3, Pi 4 and Pi 5. A combination is in `ok` when the frame rate reached at least 95 % of the clip's and the
load stayed under 2.5 of the 4 cores (headroom for a ticker or a second pane). A codec/size/rate combination that is not in `ok` was
either measured below that or not measured: the check says "may drop frames" for both, it never claims a measurement it does not
have. `fail` lists codecs that do not play at all on the board (none in the matrix: every codec played, the limits are CPU).
A PC (VA-API or a fast CPU) and an unknown machine get no rules.
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional

DEVICE_TREE_MODEL = Path('/proc/device-tree/model')

PX_720P = 1280 * 720
PX_1080P = 1920 * 1080
PX_2160P = 3840 * 2160


def board_class(device_tree: Path = DEVICE_TREE_MODEL, machine: str = '') -> str:
    """'pi3', 'pi4', 'pi5' (a Raspberry Pi of that generation), 'pc' (x86), or 'unknown'."""
    try:
        model = device_tree.read_bytes().decode('utf-8', 'replace').strip('\0 \n')
    except OSError:
        model = ''
    for gen in ('3', '4', '5'):
        if model.startswith(f'Raspberry Pi {gen}') or model.startswith(f'Raspberry Pi Compute Module {gen}'):
            return f'pi{gen}'
    if model.startswith('Raspberry Pi 400'):
        return 'pi4'
    if model.startswith('Raspberry Pi 500'):
        return 'pi5'
    if not model:
        import platform
        return 'pc' if (machine or platform.machine()) in ('x86_64', 'AMD64', 'i686') else 'unknown'
    return 'unknown'


def _step(pixels: int, fps: int) -> Dict[str, int]:
    return {'pixels': pixels, 'fps': fps}


_PI_FAIL: list = []

# codec -> list of (pixels, fps) combinations measured clean; a size is covered by a step when it has at most that many pixels
# and at most that rate. An empty list = never measured clean.
_RULES: Dict[str, Dict[str, list]] = {
    # H.264 V4L2 with zero copy: 1080p50 0.42 cores, 1080p60 55 fps; HEVC, VP9, AV1 in software: 720p30 1.9-2.3 cores
    'pi3': {'h264': [_step(PX_1080P, 50)], 'hevc': [_step(PX_720P, 30)], 'vp9': [_step(PX_720P, 30)], 'av1': [_step(PX_720P, 30)],
            'vp8': [_step(PX_720P, 30)], 'mpeg2': [_step(PX_1080P, 30)], 'mpeg4': [_step(PX_1080P, 30)],
            'wmv': [_step(PX_720P, 30)], 'mjpeg': [_step(PX_720P, 30)]},
    # H.264 and HEVC in hardware (H.264 1080p60 0.69 cores, HEVC 2160p30 1.21), VP9 1080p60 2.24, AV1 1080p30 1.4; 2160p H.264 23 fps
    'pi4': {'h264': [_step(PX_1080P, 60)], 'hevc': [_step(PX_2160P, 30), _step(PX_1080P, 60)], 'vp9': [_step(PX_1080P, 60)],
            'av1': [_step(PX_1080P, 30)],
            'vp8': [_step(PX_1080P, 30)], 'mpeg2': [_step(PX_1080P, 30)], 'mpeg4': [_step(PX_1080P, 30)],
            'wmv': [_step(PX_1080P, 30)], 'mjpeg': [_step(PX_1080P, 30)]},
    # HEVC in hardware 1080p60 0.28 cores (2160p30 did not run: the viewer stopped); H.264, VP9, AV1 in software 2160p30 1.7 cores
    'pi5': {'h264': [_step(PX_2160P, 30), _step(PX_1080P, 60)], 'hevc': [_step(PX_1080P, 60)],
            'vp9': [_step(PX_2160P, 30), _step(PX_1080P, 60)], 'av1': [_step(PX_2160P, 30), _step(PX_1080P, 60)],
            'vp8': [_step(PX_1080P, 30)], 'mpeg2': [_step(PX_1080P, 30)], 'mpeg4': [_step(PX_1080P, 30)],
            'wmv': [_step(PX_1080P, 30)], 'mjpeg': [_step(PX_1080P, 30)]},
}

# What a board holds when its output is larger than 1080p. Measured only with the retired browser viewer at 3840x2160@60 (a Pi 4
# dropped 33-39 % of every clip, a Pi 5 kept 1080p30 clean); the native viewer was not measured on such an output, so the stricter
# rules stay. A Pi 3 has no such output.
_RULES_BIG_OUTPUT: Dict[str, Dict[str, list]] = {
    'pi4': {'h264': [], 'hevc': [], 'vp9': [], 'av1': []},
    'pi5': {'h264': [_step(PX_1080P, 30)], 'hevc': [_step(PX_1080P, 30)], 'vp9': [_step(PX_1080P, 30)],
            'av1': [_step(PX_1080P, 30)]},
}

_RECOMMENDED = {
    'pi3': {'codec': 'h264', 'width': 1280, 'height': 720, 'fps': 30},
    'pi4': {'codec': 'h264', 'width': 1920, 'height': 1080, 'fps': 30},
    'pi5': {'codec': 'h264', 'width': 1920, 'height': 1080, 'fps': 30},
}


def limits(board: str, output_pixels: Optional[int] = None) -> dict:
    """The rules for one board: {'board', 'fail': [codec], 'ok': {codec: [{'pixels', 'fps'}]}, 'recommended'}.
    `ok` and `fail` are empty for a board without rules. `output_pixels`: the largest output of the viewer, if known."""
    if board not in _RULES:
        return {'board': board, 'fail': [], 'ok': {}, 'recommended': None}
    big = output_pixels is not None and output_pixels > PX_1080P and board in _RULES_BIG_OUTPUT
    return {'board': board, 'fail': list(_PI_FAIL),
            'ok': _RULES_BIG_OUTPUT[board] if big else _RULES[board], 'recommended': _RECOMMENDED[board]}
