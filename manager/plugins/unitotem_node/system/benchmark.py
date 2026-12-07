"""
The performance benchmark: one job at a time that plays the shipped clips and synthetic scenes through the native viewer on this node's
own output, measures them and keeps a JSON report.

The viewer does the playing (the hook of the viewer plugin, `Plugin.bench`); this module plans the run, remembers that it is running
(utils/bench/recovery.py: a manager that dies in the middle leaves the file, the next start records the run as interrupted), follows the
events the viewer sends, tells the pages (`Settings/Benchmark/status`, at most twice a second) and the bell (a persistent notification
with a bar, `benchmark.progress`, like system/update_progress.py), scores the result and stores the report. Nothing is sent anywhere.
"""
import asyncio
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from loguru import logger

from utils import plugins, release
from utils.bench import plan as planner
from utils.bench import reference, sampler, schema, scoring
from utils.bench.plan import clamp_budget
from utils.bench import telemetry as bench_telemetry
from utils.bench.recovery import RecoveryFile
from utils.bench.store import ReportStore
from utils.models.command_line import cmdargs
from utils.notifications import notifications

DEFAULT_BUDGET_S = 180
WATCHDOG_MARGIN_S = 30          # the job gives up this long after the plan's hard cap, even when the viewer never answers
ABORT_GRACE_S = 15              # after abort() the viewer has this long to report before the job ends the run itself
PUSH_INTERVAL = 0.5             # the status goes to the pages at most twice a second
MAX_MODES = 64
CLIPS_ENV = 'UNITOTEM_BENCH_CLIPS'
CLIPS_DIR = Path('/usr/share/unitotem-bench/clips')
KEY = 'benchmark.progress'
PAGE = '/settings/benchmark'

TEST_NAMES = {
    'baseline.idle': 'Idle', 'video.h264_1080p30': 'H.264 1080p30', 'video.h264_720p30': 'H.264 720p30',
    'graphics.scene': 'Welcome scene', 'graphics.ticker': 'Ticker', 'graphics.split4': 'Four panes',
    'video.h264_1080p60': 'H.264 1080p60', 'video.hevc_1080p30': 'HEVC 1080p30', 'video.vp9_1080p30': 'VP9 1080p30',
    'video.av1_1080p30': 'AV1 1080p30', 'video.h264_2160p30': 'H.264 2160p30', 'graphics.image4k': '4K image',
}

Broadcast = Callable[[dict], Awaitable[None]]


def clips_dir() -> Path:
    import os
    return Path(os.environ.get(CLIPS_ENV) or CLIPS_DIR)


def read_clips(directory: Optional[Path] = None) -> dict[str, str]:
    """name -> file of the clips of the manifest that exist with the size the manifest says; a damaged clip is left out.

    The manifest is a list of {"name", "file", "bytes", ...} (the form written by tools/bench/make-clips.sh)."""
    directory = Path(directory) if directory is not None else clips_dir()
    try:
        manifest = json.loads((directory / 'manifest.json').read_text())
    except (OSError, ValueError):
        return {}
    entries = manifest if isinstance(manifest, list) else (manifest.get('clips') if isinstance(manifest, dict) else None)
    if isinstance(entries, dict):
        entries = [{'name': k, **v} for k, v in entries.items() if isinstance(v, dict)]
    found = {}
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        name, file, size = entry.get('name'), entry.get('file'), entry.get('bytes', entry.get('size'))
        if not isinstance(name, str) or not isinstance(file, str) or '/' in file or file.startswith('.'):
            continue
        path = directory / file
        try:
            if path.is_file() and (not isinstance(size, int) or path.stat().st_size == size):
                found[name] = str(path)
        except OSError:
            continue
    return found


def _utc(moment: float) -> str:
    return datetime.fromtimestamp(moment, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def default_store() -> ReportStore:
    from utils.bench.store import default_directory
    return ReportStore(default_directory())


def _hook():
    """The viewer's benchmark hook, or None when no viewer is installed or it offers none."""
    for _plugin, offer in plugins.each('bench'):
        try:
            hook = offer()
        except Exception:
            logger.exception('The viewer benchmark hook failed')
            continue
        if hook is not None:
            return hook
    return None


async def _output_modes(name: str) -> list[dict]:
    """The modes the compositor lists for the output `name` (the node plugin's own screens code, read only)."""
    from unitotem_node.system.screens import wayland
    for output in await wayland.outputs():
        if output.name == name:
            return [{'width': m.width, 'height': m.height, 'refresh_hz': round(m.refresh_mhz / 1000, 3), 'current': bool(m.current)}
                    for m in output.modes[:MAX_MODES]]
    return []


async def _push_to_pages(status: dict):
    from api.ws.endpoints import WS
    await WS.broadcast('Settings/Benchmark/status', status=status)


class Benchmark:
    """The `benchmark` job. Every dependency is an attribute so a test can replace it."""

    def __init__(self):
        self.store: Optional[ReportStore] = None        # default_store() when None
        self.recovery: Optional[RecoveryFile] = None    # RecoveryFile() when None
        self.hook_getter: Callable[[], Any] = _hook
        self.modes_getter: Callable[[str], Awaitable[list]] = _output_modes
        self.clips_getter: Callable[[], dict] = read_clips
        self.hardware_getter: Callable[[], dict] = sampler.hardware
        self.notes = notifications
        self.on_status: Broadcast = _push_to_pages
        self.clock: Callable[[], float] = time.time
        self.version_getter: Callable[[], str] = release.version
        self._run: Optional[dict] = None
        self._last_push = 0.0
        self._push_timer: Optional[asyncio.TimerHandle] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    # ── dependencies ────────────────────────────────────────────────────────

    def _store(self) -> ReportStore:
        if self.store is None:
            self.store = default_store()
        return self.store

    def _recovery(self) -> RecoveryFile:
        if self.recovery is None:
            self.recovery = RecoveryFile()
        return self.recovery

    # ── what can be done now ────────────────────────────────────────────────

    def _available(self, hook) -> dict:
        if hook is None:
            return {'viewer': False, 'output': None, 'running': False}
        try:
            found = hook.available()
        except Exception:
            logger.exception('The viewer benchmark hook failed')
            return {'viewer': False, 'output': None, 'running': False}
        return {'viewer': bool(found.get('viewer')), 'output': found.get('output') or None, 'running': bool(found.get('running'))}

    @staticmethod
    def _reason(available: dict, running: bool, clips: dict) -> Optional[str]:
        if running or available['running']:
            return 'running'
        if not available['viewer']:
            return 'viewer_unavailable'
        if available['output'] is None:
            return 'no_output'
        if not clips:
            return 'no_clips'           # a note: the graphics tests still run
        return None

    def status(self) -> dict:
        hook = self.hook_getter()
        available = self._available(hook)
        run = self._run
        return {
            'supported': hook is not None,
            'available': available,
            'reason_unavailable': self._reason(available, run is not None, self.clips_getter() if hook is not None else {'-': '-'}),
            'running': run is not None,
            'progress': dict(run['progress']) if run and run['progress'] else None,
            'last': self.last_summary(),
            'reports': self.reports(),
        }

    # ── reports ─────────────────────────────────────────────────────────────

    def reports(self) -> list[dict]:
        return self._store().list()

    def last_summary(self) -> Optional[dict]:
        listed = self.reports()
        if not listed:
            return None
        report = self.report(listed[0]['id'])
        if report is None:
            return listed[0]
        return {'id': report['id'], 'started': report['started'], 'state': report['state'], 'reason': report.get('reason'),
                'duration_s': report.get('duration_s'), 'summary': report.get('summary')}

    def report(self, report_id: str = '') -> Optional[dict]:
        """The report `report_id` (the last one when empty), or None when there is none or the id is not one."""
        if not report_id:
            listed = self.reports()
            if not listed:
                return None
            report_id = listed[0]['id']
        try:
            return self._store().load(report_id)
        except (KeyError, ValueError, OSError):
            return None

    def delete(self, report_id: str) -> bool:
        try:
            return self._store().delete(report_id)
        except (KeyError, ValueError, OSError):
            return False

    def _share(self, report: dict):
        """Hands the numbers of a complete report to the usage report; the service refuses before the user chose
        Share, and nothing here ever fails the benchmark."""
        try:
            fields = bench_telemetry.telemetry_fields(report)
            if fields:
                self.share(fields)
        except Exception:
            logger.warning('The benchmark numbers were not handed to the usage report')

    @staticmethod
    def share(fields: dict) -> bool:
        from api.telemetry import telemetry
        return telemetry.set_benchmark(fields)

    def telemetry(self) -> Optional[dict]:
        """The numbers-only subset of the last report that a telemetry report may carry. Nothing here sends it."""
        return bench_telemetry.last_telemetry_subset(self._store())

    def last(self) -> Optional[dict]:
        return self.report()

    # ── start, abort ────────────────────────────────────────────────────────

    async def start(self, budget_s: int = DEFAULT_BUDGET_S) -> dict:
        """Starts a run and returns {'started': True, 'budget_s': n} or {'error': text, 'error_code': reason}."""
        hook = self.hook_getter()
        available = self._available(hook)
        clips = await asyncio.to_thread(self.clips_getter) if hook is not None else {}
        reason = self._reason(available, self._run is not None, clips)
        if reason not in (None, 'no_clips'):
            return {'error': REFUSALS[reason], 'error_code': reason}
        budget_s = clamp_budget(budget_s)
        output = dict(available['output'])
        modes = await self.modes_getter(output.get('name', ''))
        hardware = await asyncio.to_thread(self.hardware_getter)
        plan = planner.build_plan(hardware, output, clips, budget_s)
        loop = asyncio.get_running_loop()
        self._loop = loop
        started = self.clock()
        run = {'plan': plan, 'hook': hook, 'hardware': hardware, 'output': output, 'modes': modes[:MAX_MODES], 'budget_s': budget_s,
               'started': started, 'tests': {}, 'progress': None, 'watchdog': None, 'abort_timer': None, 'aborting': False,
               'steps': len(plan.get('steps') or [])}
        self._run = run
        try:
            self._recovery().begin({'started': _utc(started), 'budget_s': budget_s, 'version': self.version_getter()})
        except Exception:
            logger.exception('Cannot write the benchmark recovery file')
        run['watchdog'] = loop.call_later(plan['hard_cap_s'] + WATCHDOG_MARGIN_S, self._watchdog_fired, run)

        def on_event(event: dict):
            loop.call_soon_threadsafe(self._handle, run, event)      # events come from the Qt thread

        try:
            accepted = hook.start(plan, on_event)
        except Exception:
            logger.exception('The viewer could not start the benchmark')
            accepted = False
        if not accepted:
            await self._conclude(run, 'failed', 'viewer_unavailable', {}, {})
            return {'error': REFUSALS['viewer_unavailable'], 'error_code': 'viewer_unavailable'}
        self._push(force=True)
        return {'started': True, 'budget_s': budget_s}

    def abort(self) -> dict:
        run = self._run
        if run is None:
            return {'aborting': False, 'error': 'No benchmark is running.', 'error_code': 'not-running'}
        if not run['aborting']:
            run['aborting'] = True
            try:
                run['hook'].abort()
            except Exception:
                logger.exception('The viewer benchmark abort failed')
            loop = self._loop or asyncio.get_running_loop()
            run['abort_timer'] = loop.call_later(ABORT_GRACE_S, self._abort_expired, run)
        return {'aborting': True}

    def shutdown(self):
        """The manager is stopping: the viewer is told to stop and the timers go."""
        run = self._run
        if run is None:
            return
        for timer in (run['watchdog'], run['abort_timer'], self._push_timer):
            if timer is not None:
                timer.cancel()
        try:
            run['hook'].abort()
        except Exception:
            logger.exception('The viewer benchmark abort failed')

    # ── events from the viewer ──────────────────────────────────────────────

    def _handle(self, run: dict, event: Any):
        if run is not self._run or not isinstance(event, dict):
            return
        kind = event.get('event')
        if kind == 'progress':
            self._progress(run, event)
        elif kind == 'result':
            test = event.get('test')
            if isinstance(test, dict) and isinstance(test.get('id'), str):
                run['tests'][test['id']] = test
        elif kind == 'done':
            asyncio.ensure_future(self._conclude(run, event.get('state'), event.get('reason'), event.get('idle') or {},
                                                 event.get('thermal') or {}))

    def _progress(self, run: dict, event: dict):
        try:
            index, count = int(event.get('index', 0)), max(1, int(event.get('count', run['steps'] or 1)))
            percent = max(0.0, min(100.0, float(event.get('percent', 0))))
        except (TypeError, ValueError):
            return
        test_id = str(event.get('id', ''))[:64]
        name = TEST_NAMES.get(test_id, test_id)
        phase = {'warmup': 'warming up', 'load': 'loading'}.get(event.get('phase'), 'measuring')
        text = f'{name}, {phase} ({min(index + 1, count)} of {count})'
        run['progress'] = {'index': index, 'count': count, 'id': test_id, 'percent': round(percent, 1), 'text': text}
        overall = max(0.0, min(100.0, (index + percent / 100) / count * 100))
        self._bar(overall, text)
        self._push()

    def _bar(self, overall: float, text: str):
        if not self.notes.set_progress(KEY, overall, text):
            self.notes.notify(KEY, 'info', 'Benchmark', text, source='benchmark', audience='admin', link=PAGE,
                              progress=overall, persistent=True)

    def _watchdog_fired(self, run: dict):
        if run is self._run:
            logger.warning('The benchmark did not end in time: stopping it')
            self._abort_viewer(run)
            asyncio.ensure_future(self._conclude(run, 'aborted', 'time_limit', {}, {}))

    def _abort_expired(self, run: dict):
        if run is self._run:
            logger.warning('The viewer did not report the end of the aborted benchmark')
            asyncio.ensure_future(self._conclude(run, 'aborted', 'user', {}, {}))

    @staticmethod
    def _abort_viewer(run: dict):
        try:
            run['hook'].abort()
        except Exception:
            logger.exception('The viewer benchmark abort failed')

    # ── the end ─────────────────────────────────────────────────────────────

    def _context(self, run: dict, thermal: dict) -> dict:
        hw, out = run['hardware'], run['output']
        return {'cpu_count': hw.get('cpu_cores') or 1, 'refresh_hz': out.get('refresh_hz'), 'board': hw.get('board'),
                'throttled': thermal.get('throttled')}

    def _assemble(self, run: dict, state: str, reason: Optional[str], idle: dict, thermal: dict) -> dict:
        plan, tests = run['plan'], dict(run['tests'])
        if 'baseline.idle' not in tests and any(s.get('id') == 'baseline.idle' for s in plan.get('steps', [])) and idle:
            tests['baseline.idle'] = {'id': 'baseline.idle', 'group': 'baseline', 'status': 'ok', 'reason': None, 'seconds': 3.0,
                                      'metrics': {'cpu_cores': idle.get('cpu_cores'), 'temp_max_c': idle.get('temp_c')}, 'path': None}
        for step in plan.get('steps', []):
            if step['id'] not in tests:
                tests[step['id']] = {'id': step['id'], 'group': step['id'].split('.')[0], 'status': 'aborted' if state != 'complete'
                                     else 'failed', 'reason': 'aborted' if state != 'complete' else 'error', 'seconds': 0.0,
                                     'metrics': {}, 'path': None}
        for skipped in plan.get('skipped', []):
            tests.setdefault(skipped['id'], {'id': skipped['id'], 'group': skipped['id'].split('.')[0], 'status': 'skipped',
                                             'reason': skipped.get('reason'), 'seconds': 0.0, 'metrics': {}, 'path': None})
        ctx = self._context(run, thermal)
        ordered = []
        for test_id in schema.TEST_IDS:
            test = tests.get(test_id)
            if test is None:
                continue
            test = dict(test)
            test['verdict'] = scoring.verdict_for(test, ctx) if test.get('status') == 'ok' else None
            ref = reference.reference_test(run['hardware'].get('board'), test_id)
            test['reference'] = scoring.compare(test, ref, ctx) if test.get('status') == 'ok' else None
            ordered.append(test)
        out = run['output']
        report = schema.new_report(datetime.fromtimestamp(run['started'], timezone.utc), self.version_getter(), run['hardware'],
                                   {'present': bool(out), 'width': out.get('width'), 'height': out.get('height'),
                                    'refresh_hz': out.get('refresh_hz'), 'transform': out.get('transform', 0),
                                    'modes': run['modes']}, run['budget_s'])
        report.update(state=state, reason=reason, duration_s=round(max(0.0, self.clock() - run['started']), 1), tests=ordered,
                      idle={'cpu_cores': idle.get('cpu_cores'), 'temp_c': idle.get('temp_c')},
                      thermal={k: thermal.get(k) for k in ('start_c', 'max_c', 'throttled', 'undervoltage')})
        report['summary'] = scoring.summarize(report)
        return report

    async def _conclude(self, run: dict, state: Any, reason: Any, idle: dict, thermal: dict):
        """Ends the run: the report is built, checked and stored, the recovery file and the bar go, the pages hear it."""
        if run is not self._run:
            return
        self._run = None
        for timer in (run['watchdog'], run['abort_timer'], self._push_timer):
            if timer is not None:
                timer.cancel()
        self._push_timer = None
        if state not in ('complete', 'aborted', 'failed'):
            state, reason = 'failed', 'error'
        if run['aborting'] and state == 'complete':
            state, reason = 'aborted', 'user'
        saved = None
        try:
            report = self._assemble(run, state, reason, idle if isinstance(idle, dict) else {},
                                    thermal if isinstance(thermal, dict) else {})
            problems = schema.validate_report(report)
            if problems:
                logger.error('The benchmark report does not validate: {}', problems)
                report.update(state='failed', reason='error', tests=[])
                report['summary'] = scoring.summarize(report)
            saved = self._store().save(report)
            state, reason = report['state'], report['reason']
            self._share(report)
        except Exception:
            logger.exception('The benchmark report could not be made')
            state, reason = 'failed', 'error'
        try:
            self._recovery().clear()
        except Exception:
            logger.exception('Cannot clear the benchmark recovery file')
        self.notes.resolve(KEY)
        self._tell_result(state, reason, saved)
        await self._send()

    def _tell_result(self, state: str, reason: Optional[str], saved: Optional[str]):
        if state == 'failed':
            self.notes.notify('benchmark.failed', 'error', 'Benchmark failed', FAILURE_TEXT.get(reason or '', FAILURE_TEXT['error']),
                              source='benchmark', audience='admin', link=PAGE)
        else:
            self.notes.resolve('benchmark.failed')
            title = 'Benchmark done' if state == 'complete' else 'Benchmark stopped'
            self.notes.notify('benchmark.done', 'info', title, 'The report is ready.' if saved else '', source='benchmark',
                              audience='admin', link=PAGE)

    # ── pushing the status ──────────────────────────────────────────────────

    def _push(self, force: bool = False):
        """Tells the pages: at once when forced or when the last push is old enough, else once more when the interval is over."""
        loop = self._loop
        if loop is None:
            return
        now = loop.time()
        wait = self._last_push + PUSH_INTERVAL - now
        if force or wait <= 0:
            if self._push_timer is not None:
                self._push_timer.cancel()
                self._push_timer = None
            loop.create_task(self._send())
        elif self._push_timer is None:
            self._push_timer = loop.call_later(wait, self._push_due)

    def _push_due(self):
        self._push_timer = None
        self._push(force=True)

    async def _send(self):
        loop = asyncio.get_running_loop()
        self._last_push = loop.time()
        try:
            await self.on_status(self.status())
        except Exception:
            logger.exception('Benchmark status push failed')

    # ── after a restart ─────────────────────────────────────────────────────

    def recover(self) -> bool:
        """A run the previous manager did not finish is recorded as failed (`interrupted`). True when there was one."""
        recovery = self._recovery()
        pending = recovery.pending()
        if not pending:
            return False
        logger.warning('A benchmark was interrupted by a restart: recording it as failed')
        try:
            started = pending.get('started')
            info = pending.get('info') or {}
            moment = datetime.strptime(started, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc).timestamp() \
                if isinstance(started, str) else self.clock()
        except ValueError:
            moment = self.clock()
        try:
            budget = int(info.get('budget_s'))
        except (TypeError, ValueError):
            budget = DEFAULT_BUDGET_S
        try:
            hardware = self.hardware_getter()
            run = {'plan': {'steps': [], 'skipped': []}, 'hardware': hardware, 'output': {}, 'modes': [],
                   'budget_s': clamp_budget(budget), 'started': moment, 'tests': {}}
            report = self._assemble(run, 'failed', 'interrupted', {}, {})
            self._store().save(report)
        except Exception:
            logger.exception('The interrupted benchmark could not be recorded')
        finally:
            recovery.clear()
        return True


REFUSALS = {
    'running': 'A benchmark is already running.',
    'viewer_unavailable': 'The viewer is not available.',
    'no_output': 'There is no screen to test.',
    'no_clips': 'The test clips are missing.',
}
FAILURE_TEXT = {
    'interrupted': 'The manager restarted during the benchmark.',
    'no_output': 'There is no screen to test.',
    'viewer_unavailable': 'The viewer is not available.',
    'error': 'The benchmark did not complete.',
}

benchmark = Benchmark()
