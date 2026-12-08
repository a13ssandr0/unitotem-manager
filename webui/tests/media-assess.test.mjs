// node --test webui/tests   (pure functions: the codec names and the verdict against the board rules)
import test from 'node:test'
import assert from 'node:assert/strict'

import { assess, looksLikeVideo, normalizeCodec, worst } from '../src/utils/mediaAssess.js'

const PX_720P = 1280 * 720
const PX_1080P = 1920 * 1080
const pi4 = {
  board: 'pi4', fail: [],
  ok: {h264: [{pixels: PX_1080P, fps: 60}], hevc: [{pixels: 3840 * 2160, fps: 30}, {pixels: PX_1080P, fps: 60}], vp9: [{pixels: PX_1080P, fps: 60}],
    av1: [{pixels: PX_1080P, fps: 30}]},
  recommended: {codec: 'h264', width: 1920, height: 1080, fps: 30},
}

test('codec names of both readers map to one id', () => {
  assert.equal(normalizeCodec('avc'), 'h264')
  assert.equal(normalizeCodec('AVC'), 'h264')
  assert.equal(normalizeCodec('hevc'), 'hevc')
  assert.equal(normalizeCodec('HEVC'), 'hevc')
  assert.equal(normalizeCodec('vp9'), 'vp9')
  assert.equal(normalizeCodec('AV1'), 'av1')
  assert.equal(normalizeCodec('WMV2'), 'wmv')
  assert.equal(normalizeCodec('MPEG-4 Visual'), 'mpeg4')
  assert.equal(normalizeCodec('xvid'), 'mpeg4')
  assert.equal(normalizeCodec('MPEG Video'), 'mpeg2')
  assert.equal(normalizeCodec(''), undefined)
  assert.equal(normalizeCodec(undefined), undefined)
})

test('a clip within the measured combinations is ok', () => {
  assert.equal(assess({codec: 'h264', width: 1920, height: 1080, fps: 30}, pi4).level, 'ok')
  assert.equal(assess({codec: 'h264', width: 1280, height: 720, fps: 29.97}, pi4).level, 'ok')
  assert.equal(assess({codec: 'vp9', width: 1920, height: 1080, fps: 30}, pi4).level, 'ok')
})

test('a clip beyond them may drop frames and the board recommends a format', () => {
  const r = assess({codec: 'h264', width: 1920, height: 1080, fps: 120}, pi4)
  assert.equal(r.level, 'warn')
  assert.match(r.reasons[0], /1920x1080 120 fps/)
  assert.equal(r.suggestion, 'H.264, 1920x1080, 30 fps')
  assert.equal(assess({codec: 'h264', width: 3840, height: 2160, fps: 30}, pi4).level, 'warn')
})

test('HEVC on a Pi 4 plays in hardware up to 2160p30', () => {
  assert.equal(assess({codec: 'HEVC', width: 3840, height: 2160, fps: 30}, pi4).level, 'ok')
  assert.equal(assess({codec: 'hevc', width: 1920, height: 1080, fps: 60}, pi4).level, 'ok')
})

test('a codec the board does not play fails', () => {
  const r = assess({codec: 'HEVC', width: 1280, height: 720, fps: 25}, {...pi4, fail: ['hevc']})
  assert.equal(r.level, 'fail')
  assert.match(r.reasons[0], /HEVC does not play/)
})

test('no claim without rules, without a header, or for a codec the rules do not name', () => {
  assert.equal(assess({codec: 'h264', width: 3840, height: 2160, fps: 60}, {board: 'pc', fail: [], ok: {}, recommended: null}).level, 'ok')
  assert.equal(assess(null, pi4).level, 'ok')
  assert.equal(assess({codec: 'wmv', width: 1920, height: 1080, fps: 60}, pi4).level, 'ok')
  assert.equal(assess({codec: 'h264', width: 3840, height: 2160, fps: 30}, null).level, 'ok')
})

test('an empty ok list (a big output on a Pi 4) warns for every size', () => {
  const big = {...pi4, ok: {h264: []}}
  assert.equal(assess({codec: 'h264', width: 1280, height: 720, fps: 30}, big).level, 'warn')
})

test('the worst verdict wins and videos are recognised by type or extension', () => {
  assert.equal(worst(['ok', 'warn', 'ok']), 'warn')
  assert.equal(worst(['warn', 'fail']), 'fail')
  assert.equal(worst([]), 'ok')
  assert.equal(looksLikeVideo({name: 'a.AVI', type: ''}), true)
  assert.equal(looksLikeVideo({name: 'a.bin', type: 'video/mp4'}), true)
  assert.equal(looksLikeVideo({name: 'a.png', type: 'image/png'}), false)
})
