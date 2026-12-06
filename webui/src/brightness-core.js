// Brightness slider logic (plain ES module, no dependencies; tests in tests/brightness-core.test.mjs).

/** What the slider shows for the `brightness` info of one screen: bounds, value, and why it is disabled. */
export function sliderState(info, allowed = true) {
  if (!info) return {disabled: true, reason: 'No brightness control', min: 0, max: 100, value: 0}
  const min = Number.isFinite(info.min) ? info.min : 0
  const max = Number.isFinite(info.max) ? info.max : 100
  const value = Math.max(min, Math.min(max, Number.isFinite(info.percent) ? info.percent : min))
  if (!info.available) return {disabled: true, reason: info.reason || 'No brightness control', min, max, value}
  if (!allowed) return {disabled: true, reason: 'Not allowed', min, max, value}
  return {disabled: false, reason: '', min, max, value}
}

/**
 * Keeps one slider honest: while dragging the thumb follows the finger and values go to the server at most every `interval` ms
 * (trailing value included); on release the final value is sent at once and the thumb stays there until the server answers
 * (`serverUpdate`) or `settle` ms pass, then it shows the server value again; `onChange` fires when the hold ends.
 */
export function createSliderSync({send, now = Date.now, setTimer = setTimeout, clearTimer = clearTimeout, interval = 200, settle = 3000, onChange = () => {}}) {
  let local = null, active = false, last = -Infinity, timer = null, settleTimer = null
  const flush = () => {
    timer = null
    last = now()
    send(local)
  }
  return {
    get active() { return active },
    /** the value to draw: the finger's while active, else the server's */
    shown(server) { return active ? local : server },
    drag(value) {
      local = value
      active = true
      if (settleTimer) { clearTimer(settleTimer); settleTimer = null }
      if (timer) return
      const wait = last + interval - now()
      if (wait <= 0) flush()
      else timer = setTimer(flush, wait)
    },
    release(value) {
      local = value
      active = true
      if (timer) { clearTimer(timer); timer = null }
      last = now()
      send(value)
      if (settleTimer) clearTimer(settleTimer)
      settleTimer = setTimer(() => { active = false; settleTimer = null; onChange() }, settle)
    },
    serverUpdate() {
      // updates that arrive during a drag are not the finger's: only after release do they end the hold
      if (settleTimer) { clearTimer(settleTimer); settleTimer = null; active = false; onChange() }
    },
  }
}
