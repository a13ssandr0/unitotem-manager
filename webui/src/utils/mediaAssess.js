// Upload check of a video: the codec names and the verdict against the rules of the board (`Scheduler/media_limits`).
// Pure; the rules come from manager/utils/system/media_limits.py.

// Names of the readers (Mediabunny codec ids, MediaInfo Format/CodecID) to one id; undefined = not a video codec we name
const CODECS = [
  [/^(avc|h\.?264|avc1)/i, 'h264'],
  [/^(hevc|h\.?265|hvc1|hev1)/i, 'hevc'],
  [/^vp9/i, 'vp9'],
  [/^vp8/i, 'vp8'],
  [/^av1|^av01/i, 'av1'],
  [/^(mpeg video|mpeg2|mpeg-2|mpeg1video)/i, 'mpeg2'],
  [/^(mpeg-4 visual|mpeg4|xvid|divx|mp4v|mp43|mp42|dx50)/i, 'mpeg4'],
  [/^(wmv|vc-1|vc1|windows media)/i, 'wmv'],
  [/^(jpeg|mjpeg|mjpg)/i, 'mjpeg'],
]

export function normalizeCodec(name) {
  if (typeof name !== 'string') return undefined
  const text = name.trim()
  for (const [pattern, id] of CODECS) if (pattern.test(text)) return id
  return text ? text.toLowerCase() : undefined
}

const VIDEO_EXT = /\.(mp4|m4v|mov|webm|mkv|avi|wmv|asf|mpg|mpeg|ts|m2ts|ogv|flv|3gp)$/i

export function looksLikeVideo(file) {
  return Boolean(file && ((file.type || '').startsWith('video/') || VIDEO_EXT.test(file.name || '')))
}

// Is one clip within the combinations the board plays without dropped frames?
function within(steps, pixels, fps) {
  return steps.some(s => pixels <= s.pixels && fps <= s.fps + 0.5)
}

// info: {codec, width, height, fps}; rules: the reply of `Scheduler/media_limits`.
// level: 'ok' (or nothing known), 'warn' (may drop frames), 'fail' (does not play)
export function assess(info, rules) {
  const none = {level: 'ok', reasons: [], suggestion: null}
  if (!info || !info.codec || !rules) return none
  const codec = normalizeCodec(info.codec)
  const size = info.width && info.height ? `${info.width}x${info.height}` : ''
  const rate = info.fps ? `${Math.round(info.fps * 10) / 10} fps` : ''
  const suggestion = rules.recommended
    ? `H.264, ${rules.recommended.width}x${rules.recommended.height}, ${rules.recommended.fps} fps`
    : null
  if ((rules.fail || []).includes(codec)) {
    return {level: 'fail', reasons: [`${codec.toUpperCase()} does not play on this device`], suggestion}
  }
  const steps = rules.ok?.[codec]
  if (!steps) return none // a codec the rules say nothing about: no claim
  const pixels = (info.width || 0) * (info.height || 0)
  if (!pixels || !info.fps || within(steps, pixels, info.fps)) return none
  return {level: 'warn', reasons: [`May drop frames at ${[size, rate].filter(Boolean).join(' ')}`], suggestion}
}

// The strongest of a list of verdicts
export function worst(levels) {
  return levels.includes('fail') ? 'fail' : levels.includes('warn') ? 'warn' : 'ok'
}
