"""The steps of one run: what is measured, for how long, and what does not fit the budget.

Pure arithmetic: no file, clip or output is opened here. The caller passes the clips that exist.
"""
from __future__ import annotations

import re
import time

from utils.bench.schema import MAX_BUDGET_S, MIN_BUDGET_S, TEST_DEFS, TEST_PRIORITY

DEFAULT_BUDGET_S = 180
HARD_CAP_S = MAX_BUDGET_S
TMP_DIR = '/run/unitotem/bench'
STEP_SETUP_S = 0.5            # window and item setup, counted against the budget of every step

BASELINE_S = 3.0
VIDEO_WARMUP_S = 1.5
VIDEO_MEASURE_S = 8.0
SCENE_S = 8.0
IMAGE_LOAD_S = 2.0
IMAGE_MEASURE_S = 4.0
SPLIT_CLIP = 'h264_720p30'    # the clip shown in the first pane of the four-pane test

_FPS_RE = re.compile(r'p(\d+)$')

# test id -> (kind, seconds, warmup_s)
_SHAPE = {
    'baseline.idle': ('baseline', BASELINE_S, 0.0),
    'graphics.scene': ('scene', SCENE_S, 0.0),
    'graphics.ticker': ('ticker', SCENE_S, 0.0),
    'graphics.split4': ('split4', SCENE_S, VIDEO_WARMUP_S),
    'graphics.image4k': ('image4k', IMAGE_MEASURE_S, IMAGE_LOAD_S),
}


def clamp_budget(value) -> int:
    """The budget in seconds, clamped to 30..600; a non-number gives the default."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return DEFAULT_BUDGET_S
    return int(max(MIN_BUDGET_S, min(HARD_CAP_S, round(value))))


def step_cost(step: dict) -> float:
    """Seconds a step takes from the budget."""
    return step['seconds'] + step['warmup_s'] + STEP_SETUP_S


def _positive_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _candidate(test_id: str, group: str, priority: int, has_output: bool, clips: dict) -> tuple[dict | None, str | None]:
    if group != 'baseline' and not has_output:
        return None, 'no_output'
    if test_id.startswith('video.'):
        clip_name = test_id[len('video.'):]
        kind, seconds, warmup = 'video', VIDEO_MEASURE_S, VIDEO_WARMUP_S
    elif test_id == 'graphics.split4':
        clip_name = SPLIT_CLIP
        kind, seconds, warmup = _SHAPE[test_id]
    else:
        clip_name = None
        kind, seconds, warmup = _SHAPE[test_id]
    clip = None
    if clip_name is not None:
        clip = clips.get(clip_name)
        if not clip:
            return None, 'no_clip'
    expected = None
    if kind == 'video':
        match = _FPS_RE.search(test_id)
        expected = int(match.group(1)) if match else None
    return {
        'id': test_id,
        'kind': kind,
        'group': group,
        'seconds': seconds,
        'warmup_s': warmup,
        'clip': clip,
        'clip_name': clip_name,
        'expected_fps': expected,
        'priority': priority,
    }, None


def build_plan(hw: dict, output: dict | None, clips: dict, budget_s, clock=None) -> dict:
    """Steps in priority order that fit the budget, and the skipped tests with their reason.

    `hw` is recorded as the board of the plan only; the rules do not depend on it in v1.
    `clips` maps a clip name to its file path; a missing or empty path means no clip.
    `clock` (optional) stamps `created` with its value.
    """
    budget = clamp_budget(budget_s)
    has_output = (isinstance(output, dict) and _positive_int(output.get('width'))
                  and _positive_int(output.get('height')))
    candidates = []
    skipped = []
    for test_id, group, priority, _label in TEST_DEFS:
        step, reason = _candidate(test_id, group, priority, has_output, clips or {})
        if reason is not None:
            skipped.append({'id': test_id, 'reason': reason})
        else:
            candidates.append(step)

    # The kept steps are a priority prefix: the first step that does not fit drops every later one.
    steps = []
    used = 0.0
    for step in candidates:
        cost = step_cost(step)
        if used + cost > budget:
            break
        steps.append(step)
        used += cost
    kept = {step['id'] for step in steps}
    skipped.extend({'id': step['id'], 'reason': 'time_budget'} for step in candidates if step['id'] not in kept)
    skipped.sort(key=lambda item: TEST_PRIORITY[item['id']])
    return {
        'board': hw.get('board') if isinstance(hw, dict) else None,
        'budget_s': budget,
        'hard_cap_s': HARD_CAP_S,
        'tmp_dir': TMP_DIR,
        'planned_s': round(used, 2),
        'created': clock() if clock is not None else None,
        'steps': steps,
        'skipped': skipped,
    }


class Scheduler:
    """Budget bookkeeping for a plan. `clock` returns seconds (monotonic); tests inject a fake one."""

    def __init__(self, plan: dict, clock=time.monotonic):
        self._clock = clock
        self._budget = min(plan['budget_s'], plan['hard_cap_s'])
        self._t0: float | None = None

    def begin(self) -> None:
        self._t0 = self._clock()

    def elapsed(self) -> float:
        return 0.0 if self._t0 is None else self._clock() - self._t0

    def remaining(self) -> float:
        return self._budget - self.elapsed()

    def fits(self, step: dict) -> bool:
        return step_cost(step) <= self.remaining()

    def expired(self) -> bool:
        return self.remaining() <= 0
