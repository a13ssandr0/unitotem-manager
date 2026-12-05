"""
What video each kind of board plays without dropping frames, as data for the upload check of the web UI.

Source: `tools/decode-bench` runs through the viewer (software decode; hardware decode is not used on these boards), see
docs/manager/viewer.md "Video decode measurements" and "Hardware decode and 4K60". A codec/size/rate combination that is
not in `ok` was either measured with dropped frames or not measured: the check says "may drop frames" for both, it never
claims a measurement it does not have. `fail` lists codecs that do not play at all on the board. A PC (VA-API or a fast
CPU) and an unknown machine get no rules.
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


# codec -> list of (pixels, fps) combinations measured without dropped frames; an empty list = never measured clean
_PI_FAIL = ['hevc']

_RULES: Dict[str, Dict[str, list]] = {
    # 720p30 H.264: 14 of 357 frames dropped, 3.4 of 4 cores; 1080p30 half of the frames dropped
    'pi3': {'h264': [_step(PX_720P, 30)], 'vp9': [], 'av1': []},
    # 1080p30 H.264, VP9 and AV1: 0 dropped; 1080p60 H.264: 35 of 600 dropped
    'pi4': {'h264': [_step(PX_1080P, 30)], 'vp9': [_step(PX_1080P, 30)], 'av1': [_step(PX_1080P, 30)]},
    # 1080p60 H.264 59 fps and 2160p30 H.264 0 dropped on a 1080p output; VP9 and AV1 1080p30 0 dropped
    'pi5': {'h264': [_step(PX_1080P, 60), _step(PX_2160P, 30)], 'vp9': [_step(PX_1080P, 30)],
            'av1': [_step(PX_1080P, 30)]},
}

# What a board holds when its output is larger than 1080p (3840x2160@60 measured): a Pi 4 dropped 33-39 % of every clip,
# a Pi 5 kept 1080p30 clean and dropped on 1080p60 and 2160p30. A Pi 3 has no such output.
_RULES_BIG_OUTPUT: Dict[str, Dict[str, list]] = {
    'pi4': {'h264': [], 'vp9': [], 'av1': []},
    'pi5': {'h264': [_step(PX_1080P, 30)], 'vp9': [_step(PX_1080P, 30)], 'av1': [_step(PX_1080P, 30)]},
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
