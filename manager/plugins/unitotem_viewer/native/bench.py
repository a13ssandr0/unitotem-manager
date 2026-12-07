"""
The viewer side of the benchmark (`Settings > Benchmark`): plays the steps of a plan through the real window machinery on the output
of the first real window and measures them.

The hook the manager uses is this object: `start(plan, on_event) -> bool`, `abort()`, `available() -> dict`, all thread safe (the
work happens on the Qt thread through `_Bridge.run_on_qt`). One extra fullscreen `NativeWindow` (id 9000, title `unitotem-bench`,
not in `app.windows`, never reported to the manager) shows the content with the same normalised calls the scheduler makes
(`WindowState.show`, `set_layout`, `set_ticker`); the real windows are paused with `setActive(False)` meanwhile. Every way out
(end, abort, error, hard timer, the output going away) goes through `_finish`: bench window closed, real windows restored,
temporary files removed, `done` sent.

Events (Qt thread, to `on_event`): `progress` {index (0-based), count, id, phase warmup|measure|load, percent}, `result` {test},
`done` {state, reason, idle, thermal}. Measurements: frames presented by the bench window (`frameSwapped`), the 95th percentile of
the frame intervals, frames delivered at the video sink (the `frames` counter of `VideoView.qml`), CPU and temperature from
`utils.bench.sampler`, the decoder path from the Qt multimedia log and the decoder devices the process holds open.
"""
import collections
import concurrent.futures
import math
import os
import re
import sys
import time
from typing import Any, Callable, Optional

from loguru import logger
from PySide6.QtCore import QObject, QThread, QTimer

from . import protocol

BENCH_WINDOW_ID = 9000
BENCH_TITLE = 'unitotem-bench'
DEFAULT_CLIP_ROOT = '/usr/share/unitotem-bench/clips'
DEFAULT_TMP_DIR = '/run/unitotem/bench'
KINDS = ('baseline', 'video', 'scene', 'ticker', 'split4', 'image4k')
MAX_STEPS = 16
HARD_CAP_MIN, HARD_CAP_MAX, HARD_CAP_DEFAULT = 30.0, 660.0, 600.0
SECONDS_MIN, SECONDS_MAX = 0.5, 60.0
WARMUP_MAX = 10.0
FPS_MIN, FPS_MAX = 1.0, 240.0
TICK_S = 0.05                   # step driver granularity: an abort takes effect within this
PROGRESS_S = 0.5                # progress events and thermal samples
FIRST_FRAME_WAIT_S = 8.0        # extra time a video gets to deliver its first frame after the warm-up
IMAGE_LOAD_WAIT_S = 15.0
LOG_LINES = 4000
LOG_BYTES = 4 << 20
FFMPEG_RULES = '\n'.join(f'{c}.debug=true' for c in (
    'qt.multimedia.ffmpeg*', 'qt.multimedia.ffmpeg.hwaccel*', 'qt.multimedia.ffmpeg.hwaccelvaapi', 'qt.multimedia.ffmpeg.hwaccel.drm',
    'qt.multimedia.playbackengine*'))
_ID = re.compile(r'[a-z0-9_.]{1,48}')
_FIRST_BOOT = {'src': 'https://localhost/unitotem-first-boot', 'container': 1, 'idle': True}
_TICKER = {'enabled': True, 'mode': 'overlay', 'position': 'bottom', 'rows': 2, 'font_size': 4.0, 'speed': 2.5,
           'template': '[b]{time:HH:mm}[/b] - {title}', 'select': {'mode': 'count', 'count': 20, 'seconds': 7200}}
_HEADLINES = ('Lorem ipsum dolor sit amet consectetur adipiscing elit sed do eiusmod tempor incididunt ut labore et dolore magna aliqua',
              'Ut enim ad minim veniam quis nostrud exercitation ullamco laboris nisi ut aliquip ex ea commodo consequat duis aute irure',
              'Excepteur sint occaecat cupidatat non proident sunt in culpa qui officia deserunt mollit anim id est laborum curabitur')
_SPLIT4 = {'kind': 'split', 'dir': 'h', 'ratio': 0.5,
           'a': {'kind': 'split', 'dir': 'v', 'ratio': 0.5, 'a': {'kind': 'leaf', 'id': 1}, 'b': {'kind': 'leaf', 'id': 2}},
           'b': {'kind': 'split', 'dir': 'v', 'ratio': 0.5, 'a': {'kind': 'leaf', 'id': 3}, 'b': {'kind': 'leaf', 'id': 4}}}


# ── plan validation (no Qt) ──

def _clamp(value, low: float, high: float, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return default
    return min(high, max(low, float(value)))


def clip_path(path: Any, root: str) -> Optional[str]:
    """The real path of a clip when it lies inside `root` (after resolving every link), else None."""
    if not isinstance(path, str) or not path or len(path) > 4096 or '\0' in path:
        return None
    real_root = os.path.realpath(root)
    real = os.path.realpath(path)
    return real if real.startswith(real_root + os.sep) else None


def validate_plan(plan: Any) -> dict:
    """The plan with every value clamped; ValueError for anything that cannot be run (not a plan, unknown step kind, more than 16
    steps, a clip outside the clip root, a relative or odd temporary directory)."""
    if not isinstance(plan, dict):
        raise ValueError('plan is not an object')
    steps = plan.get('steps')
    if not isinstance(steps, list) or not steps or len(steps) > MAX_STEPS:
        raise ValueError('steps must be a list of 1 to 16')
    clip_root = plan.get('clip_root', DEFAULT_CLIP_ROOT)
    if not isinstance(clip_root, str) or not os.path.isabs(clip_root):
        raise ValueError('clip_root must be an absolute path')
    tmp_dir = plan.get('tmp_dir', DEFAULT_TMP_DIR)
    if not isinstance(tmp_dir, str) or not os.path.isabs(tmp_dir) or '\0' in tmp_dir or os.path.normpath(tmp_dir) == os.sep:
        raise ValueError('tmp_dir must be an absolute path')
    clean_steps = []
    for step in steps:
        if not isinstance(step, dict) or step.get('kind') not in KINDS:
            raise ValueError('unknown step kind')
        ident = step.get('id')
        if not isinstance(ident, str) or _ID.fullmatch(ident) is None:
            raise ValueError('bad step id')
        clip = step.get('clip')
        if clip is not None:
            clip = clip_path(clip, clip_root)
            if clip is None:
                raise ValueError('clip outside the clip root')
        clean_steps.append({'id': ident, 'kind': step['kind'], 'clip': clip,
                            'seconds': _clamp(step.get('seconds'), SECONDS_MIN, SECONDS_MAX, 8.0),
                            'warmup_s': _clamp(step.get('warmup_s'), 0.0, WARMUP_MAX, 0.0),
                            'expected_fps': _clamp(step.get('expected_fps'), FPS_MIN, FPS_MAX, 30.0)})
    return {'hard_cap_s': _clamp(plan.get('hard_cap_s'), HARD_CAP_MIN, HARD_CAP_MAX, HARD_CAP_DEFAULT),
            'tmp_dir': os.path.normpath(tmp_dir), 'clip_root': clip_root, 'steps': clean_steps}


def percentile(values: list, fraction: float) -> Optional[float]:
    """Nearest-rank percentile; None for an empty list."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(fraction * len(ordered)) - 1))]


# ── Qt log capture for the decoder path ──

class LogCapture:
    """Collects the Qt multimedia debug lines (the decoder path) while a video step runs.

    The lines are read from file descriptor 2, which is pointed at an unnamed file for the step: Qt's own handler writes them from
    whatever thread logs, without Python. A Python message handler must not be used: Qt threads call it while the main thread holds
    the interpreter lock inside a blocking Qt call (the first `QMediaDevices` waits for the PipeWire monitor thread, which logs), and
    that deadlocks the manager. Lines that are not multimedia debug lines are written back to the real stderr afterwards."""

    def __init__(self):
        self.lines: collections.deque = collections.deque(maxlen=LOG_LINES)
        self._saved: Optional[int] = None
        self._file = None

    def start(self, directory: str):
        if self._saved is not None:
            return
        import tempfile
        from PySide6.QtCore import QLoggingCategory
        self.lines.clear()
        sys.stderr.flush()
        self._file = tempfile.TemporaryFile(dir=directory)
        self._saved = os.dup(2)
        os.dup2(self._file.fileno(), 2)
        QLoggingCategory.setFilterRules(FFMPEG_RULES)

    def stop(self):
        if self._saved is None:
            return
        from PySide6.QtCore import QLoggingCategory
        QLoggingCategory.setFilterRules(os.environ.get('QT_LOGGING_RULES', '').replace(';', '\n'))
        os.dup2(self._saved, 2)
        os.close(self._saved)
        self._saved = None
        rest = []
        try:
            self._file.seek(0)
            for raw in self._file.read(LOG_BYTES).decode('utf-8', 'replace').splitlines():
                (self.lines if raw.startswith(('qt.multimedia', 'Input #', '[')) or raw.lstrip().startswith(('Stream #', 'Duration')) else rest).append(raw)
        except OSError:
            pass
        finally:
            self._file.close()
            self._file = None
        if rest:
            sys.stderr.write('\n'.join(rest[-LOG_LINES:]) + '\n')


# ── the runner ──

class BenchRunner:
    """One benchmark run at a time on the native viewer `app` (needs `windows`, `qt_app`, `_bridge`, `_stage_factory`, `_qml_dir`,
    `_sysinfo`, `_address`)."""

    def __init__(self, app, clock: Callable[[], float] = time.monotonic, sampler: Any = None):
        self._app = app
        self._clock = clock
        self._sampler_module = sampler
        self._running = False
        self._finishing = False
        self._reset_run()

    def _reset_run(self):
        self._plan: dict = {}
        self._emit: Optional[Callable[[dict], None]] = None
        self._gen = None
        self._driver: Optional[QTimer] = None
        self._hard: Optional[QTimer] = None
        self._win = None
        self._screen = None
        self._paused: dict[int, bool] = {}
        self._files: list[str] = []
        self._made_dir = False
        self._capture = LogCapture()
        self._abort: Optional[tuple] = None
        self._index = 0
        self._current: Optional[dict] = None
        self._recording = False
        self._swaps: list[float] = []
        self._loaded: dict[int, float] = {}
        self._failed: dict[int, str] = {}
        self._temp_max: Optional[float] = None
        self._temp_start: Optional[float] = None
        self._throttled: Optional[bool] = None
        self._undervoltage: Optional[bool] = None
        self._idle = {'cpu_cores': None, 'temp_c': None}
        self._results = 0
        self._shown_at = 0.0

    # ── the hook (any thread) ──

    def available(self) -> dict:
        """`{"viewer": bool, "output": {...} | None, "running": bool}`; no window means no output."""
        def read():
            windows = list(self._app.windows.values())
            if not windows:
                return None
            win = windows[0]
            screen = win.screen
            size = screen.size()
            rate = screen.refreshRate()
            return {'name': screen.name(), 'width': int(size.width()), 'height': int(size.height()),
                    'refresh_hz': round(float(rate), 2) if rate and rate > 0 else None,
                    'transform': int(getattr(win.state, 'orientation', 0)) % 4}
        try:
            output = self._on_qt(read)
        except Exception as exc:
            logger.debug('Benchmark output not read: {}', exc)
            output = None
        return {'viewer': True, 'output': output, 'running': self._running}

    def start(self, plan: dict, on_event: Callable[[dict], None]) -> bool:
        """Validates the plan and starts the run on the Qt thread. False when a run is on, there is no output, the plan is refused or
        the temporary directory cannot be made."""
        try:
            clean = validate_plan(plan)
        except ValueError as exc:
            logger.warning('Benchmark plan refused: {}', exc)
            return False
        if not callable(on_event):
            return False
        try:
            return bool(self._on_qt(lambda: self._start(clean, on_event)))
        except Exception as exc:
            logger.warning('Benchmark not started: {}', exc)
            return False

    def abort(self):
        """Ends the run at once (state aborted, reason user); nothing happens when none runs."""
        if QThread.currentThread() is self._app.qt_app.thread():
            self._abort_now('user')
        else:
            self._app._bridge.run_on_qt.emit(lambda: self._abort_now('user'), concurrent.futures.Future())

    def _on_qt(self, function: Callable[[], Any], timeout: float = 10.0):
        if QThread.currentThread() is self._app.qt_app.thread():
            return function()
        future: concurrent.futures.Future = concurrent.futures.Future()
        self._app._bridge.run_on_qt.emit(function, future)
        return future.result(timeout=timeout)

    # ── start and finish (Qt thread) ──

    def _sampler(self):
        if self._sampler_module is None:
            try:
                from utils.bench import sampler
                self._sampler_module = sampler
            except ImportError as exc:
                logger.warning('Benchmark sampler unavailable: {}', exc)
                self._sampler_module = False
        return self._sampler_module or None

    def _start(self, plan: dict, on_event: Callable[[dict], None]) -> bool:
        if self._running or not self._app.windows:
            return False
        tmp_dir = plan['tmp_dir']
        try:
            existed = os.path.lexists(tmp_dir)
            if not existed:
                os.makedirs(os.path.dirname(tmp_dir), exist_ok=True)
                os.mkdir(tmp_dir, 0o700)
            info = os.lstat(tmp_dir)
            if os.path.islink(tmp_dir) or not os.path.isdir(tmp_dir) or info.st_uid != os.geteuid():
                raise OSError('not a private directory')
        except OSError as exc:
            logger.warning('Benchmark temporary directory {} unusable: {}', tmp_dir, exc)
            return False
        self._reset_run()
        self._made_dir = not existed
        self._plan, self._emit = plan, on_event
        self._running, self._finishing = True, False
        first = next(iter(self._app.windows.values()))
        self._screen = first.screen
        self._paused = {}
        for window_id, win in self._app.windows.items():
            self._paused[window_id] = bool(getattr(win.stage, '_active', True))
            win.stage.setActive(False)
        self._app.qt_app.screenRemoved.connect(self._screen_removed)
        self._driver = QTimer()
        self._driver.setSingleShot(True)
        self._driver.timeout.connect(self._drive)
        self._hard = QTimer()
        self._hard.setSingleShot(True)
        self._hard.timeout.connect(lambda: self._abort_now('time_limit'))
        self._hard.start(int(plan['hard_cap_s'] * 1000))
        self._gen = self._run()
        self._driver.start(0)
        return True

    def _abort_now(self, reason: str):
        if self._running and not self._finishing:
            self._finish('aborted', reason)

    def _screen_removed(self, screen):
        if self._running and screen is self._screen:
            self._finish('failed', 'no_output')

    def _finish(self, state: str, reason: Optional[str]):
        """The one way out: every cleanup runs even when another fails, then `done` is sent."""
        if self._finishing or not self._running:
            return
        self._finishing = True
        self._record_interrupted(state)
        steps = (self._stop_timers, self._close_generator, self._capture.stop, self._close_window, self._restore_windows,
                 self._remove_files)
        try:
            self._note_throttle(since_boot=True)
        except Exception:
            logger.exception('Benchmark throttle flags not read')
        for step in steps:
            try:
                step()
            except Exception:
                logger.exception('Benchmark cleanup step {} failed', getattr(step, '__name__', step))
        thermal = {'start_c': self._temp_start, 'max_c': self._temp_max, 'throttled': self._throttled,
                   'undervoltage': self._undervoltage}
        idle, emit = dict(self._idle), self._emit
        self._running = False
        self._emit = None
        if emit is not None:
            try:
                emit({'event': 'done', 'state': state, 'reason': reason, 'idle': idle, 'thermal': thermal})
            except Exception:
                logger.exception('Benchmark event handler failed')

    def _record_interrupted(self, state: str):
        """The step that was running when the run stopped is reported as aborted (or failed by an error)."""
        step, self._current = self._current, None
        if step is None:
            return
        if state == 'failed':
            self._send_result(self._entry(step, 'failed', 'error', step['seconds'], {}, None))
        else:
            self._send_result(self._entry(step, 'aborted', 'aborted', step['seconds'], {}, None))

    def _stop_timers(self):
        try:
            self._app.qt_app.screenRemoved.disconnect(self._screen_removed)
        except (RuntimeError, TypeError):
            pass
        for timer in (self._driver, self._hard):
            if timer is not None:
                timer.stop()
        self._driver = self._hard = None

    def _close_generator(self):
        gen, self._gen = self._gen, None
        if gen is not None:
            try:
                gen.close()
            except ValueError:      # the generator is the one running this: it ends by itself
                pass

    def _close_window(self):
        win, self._win = self._win, None
        if win is not None:
            self._recording = False
            win.close()

    def _restore_windows(self):
        for window_id, active in self._paused.items():
            win = self._app.windows.get(window_id)
            if win is not None and not win.closed:
                win.stage.setActive(active)
        self._paused = {}

    def _remove_files(self):
        tmp_dir = self._plan.get('tmp_dir')
        for path in self._files:
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
            except OSError as exc:
                logger.warning('Benchmark file {} not removed: {}', path, exc)
        self._files = []
        if self._made_dir and tmp_dir:
            try:
                os.rmdir(tmp_dir)
            except OSError:
                pass

    # ── the step driver ──

    def _drive(self):
        if self._finishing or self._gen is None:
            return
        if self._abort is not None:
            self._finish(*self._abort)
            return
        try:
            delay = next(self._gen)
        except StopIteration:
            self._finish('complete', None)
            return
        except Exception:
            logger.exception('Benchmark step failed')
            self._finish('failed', 'error')
            return
        if self._driver is not None:
            self._driver.start(max(1, int(delay * 1000)))

    def _run(self):
        steps = self._plan['steps']
        self._temp_start = self._read_temperature()
        self._note_temperature(self._temp_start)
        for index, step in enumerate(steps):
            self._index = index
            self._current = step
            started = self._clock()
            outcome = yield from self._step(step)
            status, reason, metrics, path = outcome
            self._current = None
            self._send_result(self._entry(step, status, reason, round(self._clock() - started, 2), metrics, path))
            if step['kind'] == 'baseline' and status == 'ok':
                self._idle = {'cpu_cores': metrics.get('cpu_cores'), 'temp_c': metrics.get('temp_max_c')}

    def _step(self, step: dict):
        kind = step['kind']
        if kind == 'baseline':
            return (yield from self._baseline(step))
        if kind in ('video', 'split4') and (step['clip'] is None or not os.path.isfile(step['clip'])):
            return 'failed', 'no_clip', {}, None
        self._ensure_window()
        yield from self._reset_content()
        return (yield from getattr(self, f'_{kind}')(step))

    # ── steps ──

    def _baseline(self, step):
        raw = yield from self._measure(step, step['seconds'])
        return 'ok', None, {'cpu_cores': raw['cpu_cores'], 'temp_max_c': raw['temp_max_c']}, None

    def _video(self, step):
        self._capture.start(self._plan['tmp_dir'])
        try:
            self._mark_show()
            self._win.state.show({'src': 'file://' + step['clip'], 'container': 3, 'fit': 0, 'muted': True, 'volume': 0.0})
            yield from self._phase(step, 'warmup', step['warmup_s'])
            end = self._clock() + FIRST_FRAME_WAIT_S
            while self._frames_total() == 0 and 1 not in self._failed and self._clock() < end:
                yield TICK_S
            if self._frames_total() == 0 or 1 in self._failed:
                return 'failed', 'decoder_error', {}, None
            before = self._frame_counts()
            raw = yield from self._measure(step, step['seconds'])
            delivered = self._frames_since(before)
            devices = self._decoder_devices()
        finally:
            self._capture.stop()
        lines = list(self._capture.lines)
        sampler = self._sampler()
        path = sampler.classify_decoder_path(lines, devices) if sampler is not None else None
        expected = step['expected_fps'] * raw['elapsed']
        dropped = max(0, round(expected - delivered))
        metrics = {'fps': round(delivered / raw['elapsed'], 1), 'expected_fps': round(step['expected_fps'], 3),
                   'frames': delivered, 'dropped': dropped, 'drop_pct': round(100.0 * dropped / expected, 1) if expected else None,
                   'cpu_cores': raw['cpu_cores'], 'first_frame_ms': self._first_frame_ms(1),
                   'temp_max_c': raw['temp_max_c'], 'present_fps': raw['present_fps'], 'jank_p95_ms': raw['jank_p95_ms']}
        return 'ok', None, metrics, path

    def _scene(self, step):
        self._win.state.show(dict(_FIRST_BOOT))
        yield from self._phase(step, 'warmup', step['warmup_s'])
        return 'ok', None, self._graphics_metrics((yield from self._measure(step, step['seconds']))), None

    def _ticker(self, step):
        background = self._image('ticker-bg.png', 1920, 1080, 0)
        self._show_image(background)
        self._set_ticker()
        yield from self._phase(step, 'warmup', step['warmup_s'])
        return 'ok', None, self._graphics_metrics((yield from self._measure(step, step['seconds']))), None

    def _split4(self, step):
        state = self._win.state
        state.set_layout({'area': {}, 'tree': _SPLIT4})
        state.show({'src': 'file://' + step['clip'], 'container': 3, 'fit': 0, 'muted': True, 'volume': 0.0, 'pane': 1})
        for pane in (2, 3, 4):
            state.show({'src': 'file://' + self._image(f'pane{pane}.png', 960, 540, pane), 'container': 2, 'pane': pane})
        self._set_ticker()
        yield from self._phase(step, 'warmup', step['warmup_s'])
        return 'ok', None, self._graphics_metrics((yield from self._measure(step, step['seconds']))), None

    def _image4k(self, step):
        path = self._image('image4k.png', 3840, 2160, 1)
        self._mark_show()
        self._show_image(path)
        started = self._clock()
        wait = max(step['warmup_s'], 0.001)
        while 1 not in self._loaded and 1 not in self._failed and self._clock() - started < IMAGE_LOAD_WAIT_S:
            self._progress(step, 'load', min(100.0, 100.0 * (self._clock() - started) / wait))
            yield TICK_S
        if 1 not in self._loaded:
            return 'failed', 'load_failed', {}, None
        load_ms = self._first_frame_ms(1)
        yield 0.3
        raw = yield from self._measure(step, step['seconds'])
        metrics = self._graphics_metrics(raw)
        metrics['load_ms'] = load_ms
        return 'ok', None, metrics, None

    # ── helpers: window, content ──

    def _ensure_window(self):
        if self._win is not None:
            return
        from .windows import NativeWindow
        app = self._app
        win = NativeWindow(BENCH_WINDOW_ID, self._screen, app._stage_factory, lambda _id: None, lambda: None, lambda _id: None,
                           **({'qml_dir': app._qml_dir} if getattr(app, '_qml_dir', None) else {}))
        win.view.setTitle(BENCH_TITLE)
        win.state.set_sysinfo(getattr(app, '_sysinfo', {}) or {})
        win.state.set_address(getattr(app, '_address', '') or '')
        win.stage.paneLoaded.connect(lambda pane, _url: self._loaded.setdefault(pane, self._clock()))
        win.stage.paneFailed.connect(lambda pane, _url, reason: self._failed.setdefault(pane, reason))
        win.view.frameSwapped.connect(self._swapped)
        win.show()
        win.view.raise_()
        self._win = win

    def _swapped(self):
        if self._recording:
            self._swaps.append(self._clock())

    def _mark_show(self):
        self._loaded.clear()
        self._failed.clear()
        self._shown_at = self._clock()

    def _first_frame_ms(self, pane: int) -> Optional[int]:
        at = self._loaded.get(pane)
        return None if at is None else int(round((at - self._shown_at) * 1000))

    def _reset_content(self):
        """Back to one black pane and no bar: stops the previous step's media and layout before the next one."""
        state = self._win.state
        state.set_ticker({'enabled': False})
        state.set_layout({'area': dict(protocol.DEFAULT_AREA), 'tree': dict(protocol.DEFAULT_TREE)})
        self._mark_show()
        state.show({'src': 'file://' + self._image('black.png', 16, 16, -1), 'container': 2, 'fit': 2, 'bg_color': '#000000'})
        end = self._clock() + 3.0
        while 1 not in self._loaded and self._clock() < end:
            yield TICK_S

    def _show_image(self, path: str):
        self._win.state.show({'src': 'file://' + path, 'container': 2, 'fit': 0})

    def _set_ticker(self):
        state = self._win.state
        now_ms = int(time.time() * 1000)
        items = [{'time': now_ms - n * 60000, 'source': 'Bench', 'title': _HEADLINES[n % len(_HEADLINES)], 'summary': '', 'link': ''}
                 for n in range(12)]
        state.set_ticker(dict(_TICKER))
        state.set_ticker_items(items)

    def _image(self, name: str, width: int, height: int, variant: int) -> str:
        """A generated test picture in the temporary directory (a gradient with a grid of discs); returns its path."""
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPainter
        path = os.path.join(self._plan['tmp_dir'], name)
        image = QImage(width, height, QImage.Format.Format_RGB32)
        painter = QPainter(image)
        hue = (variant * 67) % 360
        gradient = QLinearGradient(QPointF(0, 0), QPointF(width, height))
        gradient.setColorAt(0.0, QColor.fromHsv(hue, 200, 230))
        gradient.setColorAt(1.0, QColor.fromHsv((hue + 120) % 360, 220, 90))
        painter.fillRect(0, 0, width, height, QBrush(gradient))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 60))
        step = max(8, height // 12)
        for y in range(step // 2, height, step):
            for x in range(step // 2, width, step):
                painter.drawEllipse(QPointF(x, y), step / 4, step / 4)
        painter.end()
        if path not in self._files:
            self._files.append(path)
        if not image.save(path):
            raise OSError(f'cannot write {path}')
        return path

    # ── helpers: measurement ──

    def _read_temperature(self) -> Optional[float]:
        sampler = self._sampler()
        try:
            return sampler.read_temperature() if sampler is not None else None
        except Exception:
            return None

    def _note_temperature(self, value: Optional[float]):
        if value is not None and (self._temp_max is None or value > self._temp_max):
            self._temp_max = value

    def _note_throttle(self, since_boot: bool = False):
        sampler = self._sampler()
        try:
            flags = (sampler.read_throttle(since_boot=since_boot) if since_boot else sampler.read_throttle()) if sampler is not None else {}
        except Exception:
            flags = {}
        for key, attribute in (('throttled', '_throttled'), ('undervoltage', '_undervoltage')):
            value = flags.get(key)
            if value is None:
                continue
            setattr(self, attribute, bool(value) or bool(getattr(self, attribute)))

    def _decoder_devices(self) -> list:
        sampler = self._sampler()
        try:
            return list(sampler.open_decoder_devices(os.getpid())) if sampler is not None else []
        except Exception:
            return []

    def _video_items(self) -> list:
        """The `VideoView` items of the bench window (the ones with a `frames` property)."""
        if self._win is None:
            return []
        found, stack = [], [self._win.view.contentItem()]
        while stack:
            item = stack.pop()
            if item.property('frames') is not None:
                found.append(item)
            stack.extend(item.childItems())
        return found

    def _frame_counts(self) -> dict:
        return {id(item): (item, int(item.property('frames') or 0)) for item in self._video_items()}

    def _frames_total(self) -> int:
        return sum(count for _, count in self._frame_counts().values())

    def _frames_since(self, before: dict) -> int:
        """Frames delivered since `before` by the items alive now (an item created later counts from zero)."""
        total = 0
        for key, (item, count) in self._frame_counts().items():
            total += max(0, count - (before[key][1] if key in before else 0))
        return total

    def _progress(self, step: dict, phase: str, percent: float):
        self._send({'event': 'progress', 'index': self._index, 'count': len(self._plan['steps']), 'id': step['id'], 'phase': phase,
                    'percent': round(max(0.0, min(100.0, percent)), 1)})

    def _phase(self, step: dict, phase: str, seconds: float):
        """Waits `seconds` in small ticks, reporting progress and sampling temperature."""
        end = self._clock() + seconds
        start = self._clock()
        last = -PROGRESS_S
        self._progress(step, phase, 0.0)
        while True:
            now = self._clock()
            if now >= end:
                break
            if now - start - last >= PROGRESS_S:
                last = now - start
                self._progress(step, phase, 100.0 * (now - start) / seconds)
                self._note_temperature(self._read_temperature())
            yield TICK_S
        self._progress(step, phase, 100.0)

    def _measure(self, step: dict, seconds: float):
        """The measure phase: frames presented, jank, CPU, temperature over `seconds`; returns the raw numbers."""
        sampler = self._sampler()
        cpu_a = sampler.read_cpu_times() if sampler is not None else None
        self._swaps = []
        self._recording = True
        started = self._clock()
        yield from self._phase(step, 'measure', seconds)
        elapsed = max(1e-3, self._clock() - started)
        self._recording = False
        cpu = None
        if sampler is not None and cpu_a is not None:
            try:
                cpu = round(float(sampler.cpu_cores_used(cpu_a, sampler.read_cpu_times(), os.cpu_count() or 1)), 3)
            except Exception:
                cpu = None
        temperature = self._read_temperature()
        self._note_temperature(temperature)
        self._note_throttle()
        swaps = list(self._swaps)
        intervals = [(b - a) * 1000.0 for a, b in zip(swaps, swaps[1:])]
        jank = percentile(intervals, 0.95)
        return {'elapsed': elapsed, 'cpu_cores': cpu, 'temp_max_c': self._temp_max,
                'present_fps': round(len(swaps) / elapsed, 1), 'jank_p95_ms': None if jank is None else round(jank, 1)}

    @staticmethod
    def _graphics_metrics(raw: dict) -> dict:
        return {key: raw[key] for key in ('present_fps', 'jank_p95_ms', 'cpu_cores', 'temp_max_c')}

    # ── results ──

    @staticmethod
    def _entry(step: dict, status: str, reason: Optional[str], seconds: float, metrics: dict, path: Optional[str]) -> dict:
        return {'id': step['id'], 'group': {'baseline': 'baseline', 'video': 'video'}.get(step['kind'], 'graphics'),
                'status': status, 'reason': reason, 'seconds': seconds, 'metrics': metrics, 'path': path}

    def _send_result(self, test: dict):
        self._results += 1
        self._send({'event': 'result', 'test': test})

    def _send(self, event: dict):
        if self._emit is None:
            return
        try:
            self._emit(event)
        except Exception:
            logger.exception('Benchmark event handler failed')
