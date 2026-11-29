// Order of two versions like dpkg (and like `vercmp` of unitotem-update, which this follows): the runs of non-digits and digits
// alternate; `~` sorts before the end of the string, letters before other characters, numbers by value.
// 2026.12~dev9 < 2026.12~dev10 < 2026.12 < 2026.12.1

function runs(v) {
  const r = String(v ?? '').match(/[0-9]+|[^0-9]+/g) ?? []
  if (r.length && /^[0-9]/.test(r[0])) r.unshift('')
  return r
}

function charOrder(c) {
  if (c === '~') return -1
  if (/[A-Za-z]/.test(c)) return c.charCodeAt(0)
  return c.charCodeAt(0) + 256
}

/** -1, 0 or 1: a is older than, the same as or newer than b. */
export function compareVersions(a, b) {
  const ra = runs(a), rb = runs(b)
  for (let i = 0; i < Math.max(ra.length, rb.length); i++) {
    const x = ra[i] ?? '', y = rb[i] ?? ''
    if (i % 2 === 0) {
      for (let j = 0; j < Math.max(x.length, y.length); j++) {
        const cx = j < x.length ? charOrder(x[j]) : 0
        const cy = j < y.length ? charOrder(y[j]) : 0
        if (cx !== cy) return cx < cy ? -1 : 1
      }
    } else {
      const nx = Number(x || '0'), ny = Number(y || '0')
      if (nx !== ny) return nx < ny ? -1 : 1
    }
  }
  return 0
}

export const isNewerVersion = (a, b) => compareVersions(a, b) > 0
