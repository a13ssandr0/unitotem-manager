// Reads the header of a video in the browser before it is uploaded: codec, size, rate. Mediabunny first (MP4, MOV, WebM,
// MKV, a few kB of script, reads under 1 MB of an MP4); MediaInfo (WebAssembly, loaded only when needed) for what it does
// not read (AVI, WMV, MPEG-TS, MPEG-4 Part 2 in MOV). Each reader sees the start and the end of the file, never all of it.
import {normalizeCodec} from './mediaAssess.js'

const WINDOW = 2 * 1024 * 1024

// Mediabunny: undefined when it cannot read the file or names no codec
async function withMediabunny(file) {
  const {Input, BlobSource, ALL_FORMATS} = await import('mediabunny')
  const input = new Input({source: new BlobSource(file), formats: ALL_FORMATS})
  try {
    const track = await input.getPrimaryVideoTrack()
    if (!track || !track.codec) return undefined
    const stats = await track.computePacketStats(60)
    const duration = await input.computeDuration()
    return {
      codec: normalizeCodec(track.codec), width: track.displayWidth, height: track.displayHeight,
      fps: stats.averagePacketRate, duration,
    }
  } catch {
    return undefined
  } finally {
    input.dispose?.()
  }
}

let mediaInfo = null

// MediaInfo, reading the first and the last WINDOW bytes (it asks for the middle of H.264/VP9 files to count frames; the
// answer is empty there and the header fields are the same)
async function withMediaInfo(file, wasmUrl) {
  if (!mediaInfo) {
    const {default: factory} = await import('mediainfo.js')
    mediaInfo = await factory({format: 'object', locateFile: () => wasmUrl})
  }
  const result = await mediaInfo.analyzeData(file.size, async (size, offset) => {
    if (offset >= WINDOW && offset < file.size - WINDOW) return new Uint8Array(0)
    return new Uint8Array(await file.slice(offset, offset + size).arrayBuffer())
  })
  const video = result?.media?.track?.find(t => t['@type'] === 'Video')
  if (!video) return undefined
  return {
    codec: normalizeCodec(video.Format) ?? normalizeCodec(video.CodecID), width: Number(video.Width) || 0,
    height: Number(video.Height) || 0, fps: Number(video.FrameRate) || 0,
  }
}

// {codec, width, height, fps, reader} or null when neither reader understands the file
export async function probeVideo(file, {wasmUrl} = {}) {
  let info = await withMediabunny(file)
  let reader = 'mediabunny'
  if (!info && wasmUrl) {
    try {
      info = await withMediaInfo(file, wasmUrl)
    } catch {
      info = undefined
    }
    reader = 'mediainfo'
  }
  return info && info.codec ? {...info, reader} : null
}
