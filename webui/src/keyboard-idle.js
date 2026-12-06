/**
 * Inactivity timer of the on-screen keyboard: it runs while the keyboard is shown, every activity restarts it and when it
 * runs out `onExpire` is called once. The clock functions are injected so tests can drive it with a fake clock.
 */

/** The keyboard hides itself after this long without a key press, a touch on it or a change of the focused field. */
export const IDLE_MS = 60000

export function createIdleTimer(onExpire, {ms = IDLE_MS, setTimer = setTimeout, clearTimer = clearTimeout} = {}) {
  let handle = null
  const stop = () => {
    if (handle !== null) clearTimer(handle)
    handle = null
  }
  return {
    /** Starts the timer, or restarts it after an activity. */
    touch() {
      stop()
      handle = setTimer(() => { handle = null; onExpire() }, ms)
    },
    stop,
    get running() { return handle !== null },
  }
}
