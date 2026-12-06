// node --test webui/tests   (floating window geometry: usable area, compact layout, clamping, control codes)
import test from 'node:test'
import assert from 'node:assert/strict'

import {ctrlChar, isCompact, usableArea, windowRect} from '../src/utils/windowGeometry.js'

const vv = (w, h, offsetTop = 0, offsetLeft = 0) => ({width: w, height: h, offsetTop, offsetLeft})

test('area: below the app bar, above the taskbar', () => {
  assert.deepEqual(usableArea(vv(390, 800), 56, 768), {x: 0, y: 56, w: 390, h: 712})
})

test('area: the soft keyboard shrinks it and the taskbar behind it is ignored', () => {
  assert.deepEqual(usableArea(vv(390, 480), 56, 768), {x: 0, y: 56, w: 390, h: 424})
})

test('area: a panned visual viewport hides the app bar, the window follows what is visible', () => {
  const a = usableArea(vv(390, 480, 120), 56, null)
  assert.equal(a.y, 120)
  assert.equal(a.h, 480)
})

test('compact below 600 px', () => {
  assert.equal(isCompact({w: 599}), true)
  assert.equal(isCompact({w: 600}), false)
})

test('compact window: a margin all round whatever its own size', () => {
  const area = {x: 0, y: 56, w: 390, h: 700}
  assert.deepEqual(windowRect({compact: true, x: 8, y: 72, w: 900, h: 560}, area), {x: 8, y: 64, w: 374, h: 684})
})

test('maximised window fills the area', () => {
  const area = {x: 0, y: 56, w: 1280, h: 700}
  assert.deepEqual(windowRect({maximized: true, x: 5, y: 5, w: 9, h: 9}, area), area)
})

test('desktop window that fits is left alone', () => {
  const area = {x: 0, y: 64, w: 1280, h: 700}
  assert.deepEqual(windowRect({x: 200, y: 90, w: 900, h: 560}, area), {x: 200, y: 90, w: 900, h: 560})
})

test('window wider or taller than the area is cut to it and moved inside', () => {
  const area = {x: 0, y: 64, w: 700, h: 400}
  const r = windowRect({x: 300, y: 300, w: 900, h: 560}, area)
  assert.equal(r.w, 684)
  assert.equal(r.h, 384)
  assert.ok(r.x >= 8 && r.x + r.w <= 700)
  assert.ok(r.y >= 64 && r.y + r.h <= 464)
})

test('control codes', () => {
  assert.equal(ctrlChar('c'), '\x03')
  assert.equal(ctrlChar('D'), '\x04')
  assert.equal(ctrlChar('['), '\x1b')
  assert.equal(ctrlChar('1'), '1')
  assert.equal(ctrlChar('ab'), 'ab')
})
