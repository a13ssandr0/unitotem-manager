import test from 'node:test'
import assert from 'node:assert/strict'
import {compareVersions, isNewerVersion} from '../src/utils/version.js'

test('a development number is compared as a number', () => {
  assert.equal(compareVersions('2026.12~dev9', '2026.12~dev10'), -1)
  assert.equal(compareVersions('2026.12~dev10', '2026.12~dev9'), 1)
  assert.equal(compareVersions('2026.12~dev10', '2026.12~dev10'), 0)
})

test('the tilde sorts before the release, a point release after it', () => {
  assert.equal(compareVersions('2026.12~dev10', '2026.12'), -1)
  assert.equal(compareVersions('2026.12', '2026.12.1'), -1)
  assert.equal(compareVersions('2026.12.1', '2026.12~dev3'), 1)
  assert.equal(compareVersions('2026.11.69', '2026.12~dev1'), -1)
})

test('months and counters are numbers', () => {
  assert.equal(compareVersions('2026.9', '2026.10'), -1)
  assert.equal(compareVersions('2026.11.9', '2026.11.10'), -1)
})

test('missing versions are the oldest', () => {
  assert.equal(compareVersions('', '2026.12'), -1)
  assert.equal(compareVersions(null, undefined), 0)
  assert.equal(isNewerVersion('2026.12', null), true)
})

// The same table as tools/release/test_version_compare.py (the updater): both sides must give the same order
test('the order of the updater', () => {
  const ascending = ['1~rc1', '1', '1.0.1', '1.2', '1.10', '2026.11.69', '2026.12~dev1', '2026.12~dev9', '2026.12~dev10', '2026.12', '2026.12.1']
  for (let i = 0; i < ascending.length; i++) {
    for (let j = 0; j < ascending.length; j++) {
      assert.equal(compareVersions(ascending[i], ascending[j]), Math.sign(i - j), `${ascending[i]} against ${ascending[j]}`)
    }
  }
})
