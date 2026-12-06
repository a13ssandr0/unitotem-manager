// node --test webui/tests   (pure functions: what a drop carries and where a dragged file lands)
import test from 'node:test'
import assert from 'node:assert/strict'

import { dragNames, droppedFiles, hasFiles, insertIndex } from '../src/utils/fileDrop.js'

const file = (name, type = 'image/png', size = 10) => ({name, type, size})
const item = (f, dir = false) => ({kind: 'file', getAsFile: () => f, webkitGetAsEntry: () => ({isDirectory: dir})})

test('only a drag with files is a file drag', () => {
  assert.equal(hasFiles({types: ['Files']}), true)
  assert.equal(hasFiles({types: ['text/plain', 'Files']}), true)
  assert.equal(hasFiles({types: ['text/plain']}), false)
  assert.equal(hasFiles({types: []}), false)
  assert.equal(hasFiles(null), false)
  assert.equal(hasFiles({}), false)
})

test('a drop gives its files, folders left out, several kept in order', () => {
  const dt = {items: [item(file('a.png')), item(file('dir', ''), true), item(file('b.mp4', 'video/mp4')),
                      {kind: 'string', getAsFile: () => null}]}
  assert.deepEqual(droppedFiles(dt).map(f => f.name), ['a.png', 'b.mp4'])
})

test('without an item list a folder is told by its missing type and block size', () => {
  const dt = {files: [file('a.png'), file('dir', '', 4096), file('empty-dir', '', 0), file('notes', '', 123)]}
  assert.deepEqual(droppedFiles(dt).map(f => f.name), ['a.png', 'notes'])
})

test('nothing dropped gives an empty list', () => {
  assert.deepEqual(droppedFiles(null), [])
  assert.deepEqual(droppedFiles({}), [])
})

test('a drag of a selected file carries the whole selection in list order', () => {
  const order = ['a', 'b', 'c', 'd']
  assert.deepEqual(dragNames('c', ['d', 'c'], order), ['c', 'd'])
  assert.deepEqual(dragNames('a', ['d', 'c'], order), ['a'])
  assert.deepEqual(dragNames('a', [], order), ['a'])
})

test('the insert index counts the rows whose middle is above the pointer', () => {
  const mids = [20, 60, 100]
  assert.equal(insertIndex(mids, 0), 0)
  assert.equal(insertIndex(mids, 20), 0)
  assert.equal(insertIndex(mids, 21), 1)
  assert.equal(insertIndex(mids, 70), 2)
  assert.equal(insertIndex(mids, 500), 3)
  assert.equal(insertIndex([], 50), 0)
})
