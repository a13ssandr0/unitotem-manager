// node --test webui/tests
import test from 'node:test'
import assert from 'node:assert/strict'

import {createSliderSync, sliderState} from '../src/brightness-core.js'

test('sliderState: unavailable keeps the reason, clamps, respects permission', () => {
  assert.deepEqual(sliderState({available: false, reason: 'no DDC/CI', percent: null, min: 0, max: 100}),
    {disabled: true, reason: 'no DDC/CI', min: 0, max: 100, value: 0})
  assert.equal(sliderState(null).disabled, true)
  assert.deepEqual(sliderState({available: true, percent: 250, min: 1, max: 100}), {disabled: false, reason: '', min: 1, max: 100, value: 100})
  assert.equal(sliderState({available: true, percent: 0, min: 1, max: 100}).value, 1)
  const denied = sliderState({available: true, percent: 5, min: 0, max: 100}, false)
  assert.equal(denied.disabled, true)
  assert.equal(denied.reason, 'Not allowed')
})

function rig(extra = {}) {
  let t = 0
  const timers = []
  const sent = []
  const sync = createSliderSync({
    send: v => sent.push(v), now: () => t, interval: 200, settle: 3000,
    setTimer: (fn, ms) => { const h = {fn, at: t + ms}; timers.push(h); return h },
    clearTimer: h => { const i = timers.indexOf(h); if (i >= 0) timers.splice(i, 1) },
    ...extra,
  })
  const advance = ms => {
    const end = t + ms
    for (;;) {
      timers.sort((a, b) => a.at - b.at)
      if (!timers.length || timers[0].at > end) break
      const h = timers.shift()
      t = h.at
      h.fn()
    }
    t = end
  }
  return {sync, sent, advance}
}

test('dragging sends at most every interval and ends on the last value', () => {
  const {sync, sent, advance} = rig()
  for (let v = 1; v <= 50; v++) { sync.drag(v); advance(10) }
  advance(1000)
  assert.ok(sent.length <= 4, `sent ${sent.length}`)
  assert.equal(sent.at(-1), 50)
  assert.equal(sync.shown(7), 50)
})

test('release sends the final value at once and holds until the server answers', () => {
  const {sync, sent, advance} = rig()
  sync.drag(10)
  sync.release(80)
  assert.equal(sent.at(-1), 80)
  advance(1000)
  assert.equal(sync.shown(10), 80)        // unanswered: no flick back
  sync.serverUpdate()
  assert.equal(sync.shown(80), 80)
  assert.equal(sync.active, false)
})

test('a server update during the drag does not end it; an unanswered release gives up after the settle time', () => {
  const {sync, advance} = rig()
  sync.drag(30)
  sync.serverUpdate()
  assert.equal(sync.shown(5), 30)
  sync.release(40)
  advance(3001)
  assert.equal(sync.shown(5), 5)           // an error left the server value: show it
})
