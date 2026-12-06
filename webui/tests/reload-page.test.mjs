// node --test webui/tests   (pure logic of the scheduler's Reload button)
import test from 'node:test'
import assert from 'node:assert/strict'

import { isWebAsset, reloadNotice } from '../src/utils/reloadPage.js'

test('only a web page, or a type not known yet, can be reloaded', () => {
  assert.equal(isWebAsset({media_type: 0, url: 'https://example.com'}), true)
  assert.equal(isWebAsset({media_type: -1, url: 'https://example.com/x'}), true)
  assert.equal(isWebAsset({url: 'https://example.com/x'}), true)
  for (const type of [1, 2, 3]) assert.equal(isWebAsset({media_type: type, url: 'file:a'}), false)
})

test('a PDF and no asset at all are not pages', () => {
  assert.equal(isWebAsset({media_type: 0, url: 'file:Doc.PDF'}), false)
  assert.equal(isWebAsset(null), false)
})

test('the notice says something only when no page was asked or the call failed', () => {
  assert.equal(reloadNotice({count: 2}), '')
  assert.equal(reloadNotice({count: 0}), 'No web page is showing')
  assert.equal(reloadNotice({error: 'x', count: 0}), 'x')
})
