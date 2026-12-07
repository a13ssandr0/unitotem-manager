// Benchmark page logic (plain ES module, no DOM, no Vue; tests in tests/benchmark-core.test.mjs).
// Input is the server's report (schema 1) or its status object.

const TEST_LABELS = {
  'baseline.idle': 'Idle',
  'video.h264_720p30': 'H.264 720p30',
  'video.h264_1080p30': 'H.264 1080p30',
  'video.h264_1080p60': 'H.264 1080p60',
  'video.h264_2160p30': 'H.264 2160p30',
  'video.hevc_1080p30': 'HEVC 1080p30',
  'video.vp9_1080p30': 'VP9 1080p30',
  'video.av1_1080p30': 'AV1 1080p30',
  'graphics.scene': 'Welcome screen',
  'graphics.ticker': 'Ticker',
  'graphics.split4': 'Four panes with ticker',
  'graphics.image4k': 'Image 4K',
}

const BOARDS = {pi3: 'Raspberry Pi 3', pi4: 'Raspberry Pi 4', pi5: 'Raspberry Pi 5', pc: 'PC', unknown: 'Unknown board'}

const PATHS = {v4l2: 'V4L2', vaapi: 'VA-API', drm: 'DRM', software: 'Software', unknown: 'Unknown'}

// Verdict chips: Vuetify theme colours used across the web UI (green, warning, error, grey)
const VERDICTS = {
  smooth: {color: 'green', label: 'Smooth'},
  marginal: {color: 'warning', label: 'Marginal'},
  not_recommended: {color: 'error', label: 'Not recommended'},
}

const COMPARE = {
  better: {icon: 'mdi-arrow-up-bold', color: 'green', text: 'Better than reference'},
  similar: {icon: 'mdi-equal', color: 'grey', text: 'Similar to reference'},
  worse: {icon: 'mdi-arrow-down-bold', color: 'warning', text: 'Worse than reference'},
}

// Why a run or a test did not produce a verdict
const REASONS = {
  user: 'Stopped by you',
  time_limit: 'Time limit reached',
  no_output: 'No output connected',
  no_clip: 'No clip installed',
  no_clips: 'No clips installed',
  time_budget: 'Over the time budget',
  decoder_error: 'Decoder error',
  load_failed: 'Load failed',
  viewer_unavailable: 'Viewer unavailable',
  interrupted: 'Interrupted',
  aborted: 'Aborted',
  error: 'Error',
}

const STATES = {complete: 'Complete', aborted: 'Aborted', failed: 'Failed'}

// Why the start button is off: the server's enum (`reason_unavailable`) and its text
const UNAVAILABLE = {viewer_unavailable: 'Viewer unavailable', no_output: 'No output connected', running: 'A benchmark is running'}

// The report id is the file stem: UTC start time, fixed format
const REPORT_ID = /^\d{8}T\d{6}Z$/

/** Test name on the page; unknown ids are shown as they are. */
export function testLabel(id) {
  return TEST_LABELS[id] ?? String(id ?? '')
}

/** Number with `digits` decimals, or '-' when it is not a finite number (null = not measured). */
export function formatNumber(value, digits = 1) {
  return Number.isFinite(value) ? value.toFixed(digits) : '-'
}

/** Count per verdict, as "9 smooth, 1 marginal, ..."; missing counts are zero. */
export function countsText(counts) {
  const n = key => (Number.isFinite(counts?.[key]) ? counts[key] : 0)
  return `${n('smooth')} smooth · ${n('marginal')} marginal · ${n('not_recommended')} not recommended · ${n('skipped')} skipped`
}

/** Local date and time of an ISO 8601 start time, as "2026-12-06 21:30"; '' when it is not a date. */
export function formatStarted(iso) {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  const p = value => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${p(date.getMonth() + 1)}-${p(date.getDate())} ${p(date.getHours())}:${p(date.getMinutes())}`
}

/** One line of the report list: title = start time, subtitle = state and counts. */
export function reportListItem(item) {
  return {
    id: item.id,
    title: formatStarted(item.started) || String(item.id ?? ''),
    subtitle: [STATES[item.state] ?? String(item.state ?? ''), countsText(item.verdict_counts)].join(' · '),
  }
}

/** Chip of a test: its verdict, or the reason it has none (failed, aborted, skipped; 'Info' for a measurement without verdict). */
export function verdictChip(test) {
  if (test?.verdict && VERDICTS[test.verdict]) return {...VERDICTS[test.verdict]}
  if (test?.status === 'failed') return {color: 'error', label: 'Failed'}
  if (test?.status === 'aborted') return {color: 'grey', label: 'Aborted'}
  if (test?.status === 'ok') return {color: 'grey', label: 'Info'}
  return {color: 'grey', label: 'Skipped'}
}

/** Result cell: load time for an image, else frames per second (the presented rate for graphics); the reason otherwise. */
export function resultText(test) {
  if (test?.status !== 'ok' && test?.status !== 'failed' && test?.status !== 'aborted') return REASONS[test?.reason] ?? '-'
  const m = test?.metrics ?? {}
  if (Number.isFinite(m.load_ms)) return `${Math.round(m.load_ms)} ms`
  const fps = test?.group === 'graphics' ? (m.present_fps ?? m.fps) : (m.fps ?? m.present_fps)
  if (Number.isFinite(fps)) return `${formatNumber(fps)} fps`
  return test?.reason ? (REASONS[test.reason] ?? '-') : '-'
}

/** Comparison with the reference table: icon, colour and text; null when there is no reference. */
export function compareInfo(reference) {
  return reference?.compare && COMPARE[reference.compare] ? {...COMPARE[reference.compare]} : null
}

/** One table row per test of the report. */
export function buildRows(report) {
  const tests = Array.isArray(report?.tests) ? report.tests : []
  return tests.map(test => ({
    id: test.id,
    label: testLabel(test.id),
    result: resultText(test),
    cores: formatNumber(test.metrics?.cpu_cores, 2),
    path: PATHS[test.path] ?? '-',
    verdict: verdictChip(test),
    reference: compareInfo(test.reference),
  }))
}

/** Output mode as "1920x1080 @ 60 Hz". */
export function modeText(mode) {
  const hz = Number.isFinite(mode?.refresh_hz) ? ` @ ${Number(mode.refresh_hz.toFixed(2))} Hz` : ''
  return `${mode?.width}x${mode?.height}${hz}`
}

/** The output of the report as "1920x1080@60 Hz", or 'No output'. */
export function outputText(output) {
  if (!output?.present) return 'No output'
  const hz = Number.isFinite(output.refresh_hz) ? ` @ ${Number(output.refresh_hz.toFixed(2))} Hz` : ''
  return `${output.width}x${output.height}${hz}`
}

/** Compact header line of the report: board, CPU name, output. */
export function hardwareLine(report) {
  const hw = report?.hardware ?? {}
  const parts = [BOARDS[hw.board] ?? BOARDS.unknown]
  if (hw.cpu_name) parts.push(hw.cpu_name)
  parts.push(outputText(report?.output))
  return parts.join(' · ')
}

/** Output modes of the report for the collapsed list (the current one is flagged). */
export function modeRows(output) {
  const modes = Array.isArray(output?.modes) ? output.modes.slice(0, 64) : []
  return modes.map(mode => ({text: modeText(mode), current: !!mode.current}))
}

/**
 * Start button of the page: `disabled` and the short `reason` shown beside it.
 * `status` is null until the server has answered; `allowed` is the permission of the user.
 */
export function startState(status, allowed = true) {
  if (!status) return {disabled: true, reason: ''}
  if (status.supported === false) return {disabled: true, reason: 'Not supported on this system'}
  if (status.running) return {disabled: true, reason: UNAVAILABLE.running}
  const reason = UNAVAILABLE[status.reason_unavailable]
    ?? (status.available && status.available.output == null ? UNAVAILABLE.no_output : '')
  if (reason) return {disabled: true, reason}
  if (!allowed) return {disabled: true, reason: 'Not allowed'}
  // no clips is a note: the graphics tests still run
  return {disabled: false, reason: status.reason_unavailable === 'no_clips' ? 'No test clips installed' : ''}
}

/**
 * Progress line of a running benchmark: label = test name, caption = "Step i of n" (index counts from 0, as
 * the plan's steps), percent = null while unknown.
 */
export function progressView(progress) {
  if (!progress) return {percent: null, label: 'Starting', caption: ''}
  const percent = Number.isFinite(progress.percent) ? Math.min(100, Math.max(0, progress.percent)) : null
  const count = Number.isInteger(progress.count) && progress.count > 0 ? progress.count : 0
  const index = Number.isInteger(progress.index) ? progress.index : 0
  const step = count ? Math.min(Math.max(index + 1, 1), count) : 0
  return {
    percent,
    label: testLabel(progress.id) || String(progress.text ?? ''),
    caption: count ? `Step ${step} of ${count}` : '',
  }
}

/** Text under the report when it did not complete; '' for a complete report. */
export function finishText(report) {
  if (!report || report.state === 'complete') return ''
  const state = STATES[report.state] ?? String(report.state ?? '')
  const reason = REASONS[report.reason]
  return reason ? `${state}: ${reason}` : state
}

/** Path of the download endpoint for a report id, or null for an id that is not a report id. */
export function reportPath(id) {
  return typeof id === 'string' && REPORT_ID.test(id) ? `/benchmark/report/${id}` : null
}

/** File name of the download (the server sends the same name). */
export function reportFileName(id) {
  return reportPath(id) ? `unitotem-benchmark-${id}.json` : ''
}
