/**
 * Where the keyboard's toggle button goes when the RSS bar is on screen (pure functions, no DOM).
 *
 * A button at the position set for the window floats over the page. When that position falls on the bar it would hide the
 * clock or the headlines: the button then becomes a slot at the end of the bar (the lanes and the clock shrink by its
 * width) on the side the position names.
 */

/** Smallest slot of the bar, so the button stays easy to touch on a thin bar. */
export const MIN_SLOT_PX = 40

/** Width of the bar's slot for a bar of this height (square, never below MIN_SLOT_PX). */
export const slotWidth = barPx => Math.max(MIN_SLOT_PX, Math.round(barPx))

const overlaps = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h

/**
 * `position` is the setting of the button (`bottom-right`, `top`, ...), `button` the rectangle it would have floating and
 * `bar` the rectangle of the bar on screen (null when there is none), both `{x, y, w, h}` in the same space.
 * Returns `'start'` or `'end'` (the end of the bar the button docks at) or null when it floats.
 */
export function dockSide(position, button, bar) {
  if (!bar || !(bar.w > 0) || !(bar.h > 0) || !button || !overlaps(button, bar)) return null
  return String(position).includes('left') ? 'start' : 'end'
}
