// node --test webui/tests   (no dependencies: the bundle name and the reply texts are plain ES modules)
import test from 'node:test'
import assert from 'node:assert/strict'

import { ERROR_TEXT, bundleErrorText, validBundleName } from '../src/utils/bundleUpload.js'

test('a bundle name is unitotem-<version>.update', () => {
  assert.equal(validBundleName('unitotem-2026.12~dev9-arm64.update'), true)
  assert.equal(validBundleName('unitotem-2026.12+rc1.update'), true)
  assert.equal(validBundleName('unitotem-' + 'a'.repeat(64) + '.update'), true)
})

test('a bundle name outside the pattern is refused', () => {
  assert.equal(validBundleName('unitotem-.update'), false)
  assert.equal(validBundleName('unitotem-' + 'a'.repeat(65) + '.update'), false)
  assert.equal(validBundleName('unitotem-1.0.img.xz'), false)
  assert.equal(validBundleName('other-1.0.update'), false)
  assert.equal(validBundleName('unitotem-1.0.update\n'), false)
  assert.equal(validBundleName('unitotem-1/0.update'), false)
  assert.equal(validBundleName('../unitotem-1.0.update'), false)
  assert.equal(validBundleName(undefined), false)
})

test('every upload error code has a sentence', () => {
  for (const code of ['bad-name', 'empty', 'too-large', 'length-required', 'incomplete', 'no-space', 'busy',
    'bad-bundle', 'bundle-path', 'not-newer', 'bad-manifest-signature', 'layout-mismatch']) {
    assert.ok(ERROR_TEXT[code], code)
  }
})

test('the text of a failed upload: the code, else the server text, else generic', () => {
  assert.equal(bundleErrorText('busy', 'x'), ERROR_TEXT.busy)
  assert.equal(bundleErrorText('unknown-code', 'Server says no'), 'Server says no')
  assert.equal(bundleErrorText(undefined, undefined), 'The upload failed.')
})
