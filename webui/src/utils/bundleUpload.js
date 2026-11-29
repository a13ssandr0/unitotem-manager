// Upload of an update bundle: the name check, the reply texts and the XHR wrapper. Pure apart from uploadBundle.

import {reactive} from 'vue'

// The upload in progress, for the navbar (the server knows nothing of it until the body is complete)
export const uploadState = reactive({active: false, percent: 0})

// The same pattern the server accepts for a bundle name
const BUNDLE_NAME = /^unitotem-[0-9A-Za-z.+~-]{1,64}\.update$/

export function validBundleName(name) {
  return typeof name === 'string' && BUNDLE_NAME.test(name)
}

// One short sentence per error code of the upload (machine codes stay as they are; the text is for people)
export const ERROR_TEXT = {
  'bad-name': 'The file is not a UniTotem update.',
  empty: 'The file is empty.',
  'too-large': 'The file is larger than the device accepts.',
  'length-required': 'The upload did not state its size.',
  incomplete: 'The upload was cut short. Try again.',
  'no-space': 'Not enough free space on the device for this update.',
  busy: 'Another update operation is already running.',
  'bad-bundle': 'The file is not a valid update.',
  'bundle-path': 'The update contains an unexpected path.',
  'not-newer': 'This version is not newer than the installed one.',
  'bad-manifest-signature': 'The update signature is not valid.',
  'layout-mismatch': 'The update does not match the disk layout of this device.',
  network: 'The upload did not reach the device.',
}

// The text for a failed upload: the code's sentence, else the server's own text, else a generic one
export function bundleErrorText(code, fallback) {
  return ERROR_TEXT[code] ?? fallback ?? 'The upload failed.'
}

function parseReply(xhr) {
  try {
    const reply = JSON.parse(xhr.responseText)
    if (reply && typeof reply === 'object') return reply
  } catch { /* not JSON: handled below */ }
  return {error: 'The upload failed.', error_code: 'bad-reply'}
}

/**
 * Sends the file as the raw request body (no multipart). `onProgress({bytes, total})` runs while the body is sent.
 * Returns {promise, abort}: the promise resolves with the parsed reply (also for HTTP errors, which carry
 * {error, error_code}); it rejects with an AbortError when aborted.
 */
export function uploadBundle(file, onProgress) {
  const xhr = new XMLHttpRequest()
  const promise = new Promise((resolve, reject) => {
    xhr.open('POST', '/update/upload?name=' + encodeURIComponent(file.name))
    xhr.setRequestHeader('Content-Type', 'application/octet-stream')
    xhr.upload.onprogress = e => {
      if (e.lengthComputable) onProgress?.({bytes: e.loaded, total: e.total})
    }
    xhr.onload = () => resolve(parseReply(xhr))
    xhr.onerror = () => resolve({error: ERROR_TEXT.network, error_code: 'network'})
    xhr.onabort = () => reject(new DOMException('The upload was aborted.', 'AbortError'))
    xhr.send(file)
  })
  return {promise, abort: () => xhr.abort()}
}
