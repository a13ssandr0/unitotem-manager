// Pure logic of the Reload button of the scheduler: it reloads the web page the viewer shows, so it is
// available only while the selected playlist is on one.

const WEB = 0
const UNDEFINED = -1

/** Whether `asset` (the current asset of a playlist, as the server sends it) is a web page; a type not known yet counts as one. */
export function isWebAsset(asset) {
  if (!asset) return false
  const type = asset.media_type ?? UNDEFINED
  if (type !== WEB && type !== UNDEFINED) return false
  return !(typeof asset.url === 'string' && asset.url.startsWith('file:') && asset.url.toLowerCase().endsWith('.pdf'))
}

/** The text of the notice for the answer of `Scheduler/reload_pages`, or '' when nothing has to be said. */
export function reloadNotice(answer) {
  if (answer?.error) return String(answer.error)
  return answer?.count === 0 ? 'No web page is showing' : ''
}
