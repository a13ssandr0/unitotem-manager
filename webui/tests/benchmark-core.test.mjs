// node --test webui/tests   (pure logic of the Settings > Benchmark page)
import test from 'node:test'
import assert from 'node:assert/strict'

import {
  buildRows, compareInfo, countsText, finishText, formatNumber, formatStarted, hardwareLine, modeRows, modeText,
  outputText, progressView, reportFileName, reportListItem, reportPath, resultText, startState, testLabel, verdictChip,
} from '../src/benchmark-core.js'

test('test ids have names, unknown ids are shown as they are', () => {
  assert.equal(testLabel('video.h264_1080p30'), 'H.264 1080p30')
  assert.equal(testLabel('video.unknown'), 'video.unknown')
  assert.equal(testLabel(null), '')
})

test('numbers: two decimals for cores, one for fps, dash when not measured', () => {
  assert.equal(formatNumber(0.7, 2), '0.70')
  assert.equal(formatNumber(30.06), '30.1')
  assert.equal(formatNumber(null), '-')
  assert.equal(formatNumber(Number.NaN), '-')
})

test('counts text lists every verdict, missing counts are zero', () => {
  assert.equal(countsText({smooth: 9, marginal: 1, not_recommended: 0, skipped: 2}),
    '9 smooth · 1 marginal · 0 not recommended · 2 skipped')
  assert.equal(countsText(undefined), '0 smooth · 0 marginal · 0 not recommended · 0 skipped')
})

test('start time is shown as local date and time, a bad date is empty', () => {
  // no zone in the string: parsed as local time, so the check does not depend on the machine zone
  assert.equal(formatStarted('2026-12-06T21:30:00'), '2026-12-06 21:30')
  assert.equal(formatStarted('nope'), '')
  assert.deepEqual(reportListItem({id: '20261206T213000Z', started: '2026-12-06T21:30:00', state: 'aborted',
    verdict_counts: {smooth: 2}}), {id: '20261206T213000Z', title: '2026-12-06 21:30',
    subtitle: 'Aborted · 2 smooth · 0 marginal · 0 not recommended · 0 skipped'})
})

test('verdict chips use the theme colours; a test without verdict says why', () => {
  assert.deepEqual(verdictChip({verdict: 'smooth'}), {color: 'green', label: 'Smooth'})
  assert.deepEqual(verdictChip({verdict: 'marginal'}), {color: 'warning', label: 'Marginal'})
  assert.deepEqual(verdictChip({verdict: 'not_recommended'}), {color: 'error', label: 'Not recommended'})
  assert.deepEqual(verdictChip({status: 'skipped', verdict: null}), {color: 'grey', label: 'Skipped'})
  assert.deepEqual(verdictChip({status: 'failed', verdict: null}), {color: 'error', label: 'Failed'})
  assert.deepEqual(verdictChip({status: 'ok', verdict: null}), {color: 'grey', label: 'Info'})
})

test('result: load time for an image, presented fps for graphics, reason for a skipped test', () => {
  assert.equal(resultText({status: 'ok', group: 'graphics', metrics: {load_ms: 420.4}}), '420 ms')
  assert.equal(resultText({status: 'ok', group: 'video', metrics: {fps: 30.06, present_fps: 60}}), '30.1 fps')
  assert.equal(resultText({status: 'ok', group: 'graphics', metrics: {fps: 10, present_fps: 59.9}}), '59.9 fps')
  assert.equal(resultText({status: 'skipped', reason: 'no_clip', metrics: {}}), 'No clip installed')
  assert.equal(resultText({status: 'ok', group: 'baseline', metrics: {}}), '-')
})

test('reference comparison maps to icon, colour and text', () => {
  assert.equal(compareInfo({compare: 'better'}).text, 'Better than reference')
  assert.equal(compareInfo({compare: 'similar'}).icon, 'mdi-equal')
  assert.equal(compareInfo({compare: 'worse'}).color, 'warning')
  assert.equal(compareInfo(null), null)
  assert.equal(compareInfo({compare: 'other'}), null)
})

test('rows: one per test with cores, path name, verdict and reference', () => {
  const rows = buildRows({tests: [{
    id: 'video.h264_720p30', group: 'video', status: 'ok', path: 'v4l2', verdict: 'smooth',
    metrics: {fps: 30, cpu_cores: 0.3}, reference: {compare: 'similar'},
  }, {id: 'graphics.scene', group: 'graphics', status: 'skipped', reason: 'no_output', path: null, verdict: null,
    metrics: {cpu_cores: null}, reference: null}]})
  assert.equal(rows.length, 2)
  assert.deepEqual(rows[0], {id: 'video.h264_720p30', label: 'H.264 720p30', result: '30.0 fps', cores: '0.30',
    path: 'V4L2', verdict: {color: 'green', label: 'Smooth'}, reference: compareInfo({compare: 'similar'})})
  assert.equal(rows[1].cores, '-')
  assert.equal(rows[1].path, '-')
  assert.equal(rows[1].result, 'No output connected')
  assert.equal(rows[1].reference, null)
  assert.deepEqual(buildRows({}), [])
})

test('hardware line: board, cpu name when known, output with refresh', () => {
  const report = {hardware: {board: 'pi4', cpu_name: 'Cortex-A72'}, output: {present: true, width: 1920, height: 1080, refresh_hz: 59.94}}
  assert.equal(hardwareLine(report), 'Raspberry Pi 4 · Cortex-A72 · 1920x1080 @ 59.94 Hz')
  assert.equal(hardwareLine({hardware: {board: 'mystery'}, output: {present: false}}), 'Unknown board · No output')
  assert.equal(outputText({present: true, width: 1280, height: 720, refresh_hz: null}), '1280x720')
})

test('output modes: text, current flag, at most 64', () => {
  assert.equal(modeText({width: 1920, height: 1080, refresh_hz: 60}), '1920x1080 @ 60 Hz')
  const modes = Array.from({length: 70}, (_, i) => ({width: i, height: 1, refresh_hz: null, current: i === 0}))
  const rows = modeRows({modes})
  assert.equal(rows.length, 64)
  assert.deepEqual(rows[0], {text: '0x1', current: true})
  assert.deepEqual(modeRows(null), [])
})

test('start button: running, no output, viewer, permission and the no-clips note', () => {
  assert.deepEqual(startState(null), {disabled: true, reason: ''})
  assert.deepEqual(startState({running: false, reason_unavailable: null, available: {output: {}}}),
    {disabled: false, reason: ''})
  assert.deepEqual(startState({running: true, available: {output: {}}}), {disabled: true, reason: 'A benchmark is running'})
  assert.equal(startState({reason_unavailable: 'no_output'}).reason, 'No output connected')
  assert.equal(startState({reason_unavailable: 'viewer_unavailable'}).reason, 'Viewer unavailable')
  assert.equal(startState({available: {output: null}}).reason, 'No output connected')
  assert.equal(startState({supported: false}).disabled, true)
  assert.deepEqual(startState({reason_unavailable: null, available: {output: {}}}, false),
    {disabled: true, reason: 'Not allowed'})
  assert.deepEqual(startState({reason_unavailable: 'no_clips', available: {output: {}}}),
    {disabled: false, reason: 'No test clips installed'})
})

test('progress: test name as label, "Step i of n" from a zero-based index, clamped', () => {
  assert.deepEqual(progressView({id: 'video.h264_1080p30', index: 1, count: 12, percent: 42.5}),
    {percent: 42.5, label: 'H.264 1080p30', caption: 'Step 2 of 12'})
  assert.deepEqual(progressView({id: 'graphics.scene', index: 11, count: 12, percent: 140}),
    {percent: 100, label: 'Welcome screen', caption: 'Step 12 of 12'})
  assert.deepEqual(progressView({id: 'x', index: 99, count: 3, percent: null}),
    {percent: null, label: 'x', caption: 'Step 3 of 3'})
  assert.deepEqual(progressView(null), {percent: null, label: 'Starting', caption: ''})
})

test('finish text only for a report that did not complete', () => {
  assert.equal(finishText({state: 'complete', reason: null}), '')
  assert.equal(finishText({state: 'aborted', reason: 'user'}), 'Aborted: Stopped by you')
  assert.equal(finishText({state: 'failed', reason: 'no_output'}), 'Failed: No output connected')
  assert.equal(finishText({state: 'failed', reason: 'unknown_enum'}), 'Failed')
  assert.equal(finishText(null), '')
})

test('download path only for a well-formed report id', () => {
  assert.equal(reportPath('20261206T213000Z'), '/benchmark/report/20261206T213000Z')
  assert.equal(reportPath('20261206T213000Z/../x'), null)
  assert.equal(reportPath('20261206T213000Zx'), null)
  assert.equal(reportPath(undefined), null)
  assert.equal(reportFileName('20261206T213000Z'), 'unitotem-benchmark-20261206T213000Z.json')
  assert.equal(reportFileName('bad'), '')
})
