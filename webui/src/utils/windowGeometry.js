// Geometry of the floating windows (DOM-free; tested by tests/window-geometry.test.mjs).
export const COMPACT_BELOW = 600   // px of usable width: a phone, the Vuetify "xs" breakpoint
export const MARGIN = 8
export const MIN_W = 280
export const MIN_H = 120

/**
 * The part of the page a window may use: the visual viewport (what is really visible: the soft keyboard and a pinch
 * zoom shrink it), below the app bar and above the taskbar.
 * vv {offsetLeft, offsetTop, width, height}; barBottom: bottom of the app bar; taskbarTop: top of the taskbar or null.
 */
export function usableArea(vv, barBottom = 0, taskbarTop = null) {
  const top = Math.max(barBottom, vv.offsetTop)
  let bottom = vv.offsetTop + vv.height
  if (taskbarTop != null && taskbarTop > top && taskbarTop < bottom) bottom = taskbarTop
  return {x: vv.offsetLeft, y: top, w: vv.width, h: Math.max(0, bottom - top)}
}

export const isCompact = (area) => area.w < COMPACT_BELOW

/** The rectangle of a window: edge to edge when maximised, a margin all round on a compact screen, else its own,
 *  kept inside the area and never smaller than the minimum when the area allows. */
export function windowRect({maximized, compact, x, y, w, h}, area) {
  if (maximized) return {x: area.x, y: area.y, w: area.w, h: area.h}
  if (compact) {
    return {x: area.x + MARGIN, y: area.y + MARGIN, w: Math.max(0, area.w - 2 * MARGIN), h: Math.max(0, area.h - 2 * MARGIN)}
  }
  const rw = Math.min(w, Math.max(MIN_W, area.w - 2 * MARGIN))
  const rh = Math.min(h, Math.max(MIN_H, area.h - 2 * MARGIN))
  const rx = Math.min(Math.max(x, area.x + MARGIN), Math.max(area.x + MARGIN, area.x + area.w - rw - MARGIN))
  const ry = Math.min(Math.max(y, area.y), Math.max(area.y, area.y + area.h - rh - MARGIN))
  return {x: rx, y: ry, w: rw, h: rh}
}

/** Terminal key bytes of the extra-keys row: Ctrl + a letter or one of [ \ ] ^ _ gives its control code. */
export function ctrlChar(ch) {
  if (ch.length !== 1) return ch
  const c = ch.toUpperCase().charCodeAt(0)
  return c >= 64 && c <= 95 ? String.fromCharCode(c - 64) : ch
}
