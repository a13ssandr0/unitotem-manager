// node --test webui/tests   (pure parts of the keyboard: dock side of the toggle button, inactivity timer)
import test from 'node:test'
import assert from 'node:assert/strict'

import {dockSide, MIN_SLOT_PX, slotWidth} from '../src/keyboard-dock.js'
import {createIdleTimer, IDLE_MS} from '../src/keyboard-idle.js'

const W = 1920
const H = 1080
const BTN = 56
const floating = (pos, margin = 12) => ({
  x: pos.includes('left') ? margin : (pos.includes('right') ? W - BTN - margin : (W - BTN) / 2),
  y: pos.startsWith('top') ? margin : (pos.startsWith('bottom') ? H - BTN - margin : (H - BTN) / 2),
  w: BTN, h: BTN,
})
const bottomBar = {x: 0, y: H - 60, w: W, h: 60}
const topBar = {x: 0, y: 0, w: W, h: 60}

test('bottom bar: a bottom button docks at the end it names', () => {
  assert.equal(dockSide('bottom-right', floating('bottom-right'), bottomBar), 'end')
  assert.equal(dockSide('bottom-left', floating('bottom-left'), bottomBar), 'start')
  assert.equal(dockSide('bottom', floating('bottom'), bottomBar), 'end')
})

test('top bar: a top button docks, a bottom one floats', () => {
  assert.equal(dockSide('top-left', floating('top-left'), topBar), 'start')
  assert.equal(dockSide('top-right', floating('top-right'), topBar), 'end')
  assert.equal(dockSide('top', floating('top'), topBar), 'end')
  assert.equal(dockSide('bottom-right', floating('bottom-right'), topBar), null)
})

test('a button elsewhere floats', () => {
  assert.equal(dockSide('top-right', floating('top-right'), bottomBar), null)
  assert.equal(dockSide('left', floating('left'), bottomBar), null)
  assert.equal(dockSide('right', floating('right'), topBar), null)
})

test('no bar or an empty bar: floats', () => {
  assert.equal(dockSide('bottom-right', floating('bottom-right'), null), null)
  assert.equal(dockSide('bottom-right', floating('bottom-right'), {x: 0, y: H, w: W, h: 0}), null)
})

test('a bar that only touches the button edge does not count; a taller bar does', () => {
  const btn = floating('bottom-right')
  assert.equal(dockSide('bottom-right', btn, {x: 0, y: btn.y + BTN, w: W, h: 40}), null)
  assert.equal(dockSide('bottom-right', btn, {x: 0, y: btn.y + BTN - 1, w: W, h: 40}), 'end')
})

test('a bar inside a smaller area that does not reach the button floats', () => {
  assert.equal(dockSide('bottom-right', floating('bottom-right'), {x: 0, y: 700, w: 1000, h: 60}), null)
})

test('slot width follows the bar height with a floor', () => {
  assert.equal(slotWidth(60), 60)
  assert.equal(slotWidth(20), MIN_SLOT_PX)
  assert.equal(slotWidth(51.6), 52)
})

// ── inactivity timer with a fake clock ──────────────────────────────────

function fakeClock() {
  let now = 0
  let next = 1
  const timers = new Map()
  return {
    setTimer(fn, ms) { const id = next++; timers.set(id, {at: now + ms, fn}); return id },
    clearTimer(id) { timers.delete(id) },
    advance(ms) {
      const end = now + ms
      for (;;) {
        const due = [...timers.entries()].filter(([, t]) => t.at <= end).sort((a, b) => a[1].at - b[1].at)[0]
        if (!due) break
        timers.delete(due[0])
        now = due[1].at
        due[1].fn()
      }
      now = end
    },
    count: () => timers.size,
  }
}

test('the minute is 60 s', () => assert.equal(IDLE_MS, 60000))

test('expires once after the delay', () => {
  const c = fakeClock()
  let hits = 0
  const t = createIdleTimer(() => hits++, {setTimer: c.setTimer, clearTimer: c.clearTimer})
  t.touch()
  assert.equal(t.running, true)
  c.advance(59999)
  assert.equal(hits, 0)
  c.advance(1)
  assert.equal(hits, 1)
  assert.equal(t.running, false)
  c.advance(300000)
  assert.equal(hits, 1)
})

test('every activity restarts the full delay', () => {
  const c = fakeClock()
  let hits = 0
  const t = createIdleTimer(() => hits++, {setTimer: c.setTimer, clearTimer: c.clearTimer})
  t.touch()
  c.advance(50000)
  t.touch()
  c.advance(50000)
  assert.equal(hits, 0)
  t.touch()
  c.advance(59999)
  assert.equal(hits, 0)
  c.advance(1)
  assert.equal(hits, 1)
  assert.equal(c.count(), 0)
})

test('stop cancels it and leaves no timer behind', () => {
  const c = fakeClock()
  let hits = 0
  const t = createIdleTimer(() => hits++, {setTimer: c.setTimer, clearTimer: c.clearTimer})
  t.touch()
  t.stop()
  assert.equal(t.running, false)
  assert.equal(c.count(), 0)
  c.advance(120000)
  assert.equal(hits, 0)
  t.stop()
})

test('it can be started again after it expired', () => {
  const c = fakeClock()
  let hits = 0
  const t = createIdleTimer(() => hits++, {setTimer: c.setTimer, clearTimer: c.clearTimer})
  t.touch(); c.advance(60000)
  t.touch(); c.advance(60000)
  assert.equal(hits, 2)
})
