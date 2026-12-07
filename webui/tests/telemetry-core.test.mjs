// node --test tests/ (the usage-statistics choice: who is asked, the labels, the payload text; no DOM)
import test from 'node:test'
import assert from 'node:assert/strict'

import {NOTICE, choiceLabel, needsChoice, prettyPayload} from '../src/telemetry-core.js'

const admin = {name: 'boss', perms: ['admin']}
const operator = {name: 'op', perms: ['scheduler']}

test('only an administrator is asked, and only while nobody answered', () => {
  assert.equal(needsChoice({choice: null, configured: false}, admin), true)
  assert.equal(needsChoice({choice: null, configured: true}, operator), false)
  assert.equal(needsChoice({choice: true, configured: true}, admin), false)
  assert.equal(needsChoice({choice: false, configured: true}, admin), false)
})

test('nothing is asked before the state and the user are known', () => {
  assert.equal(needsChoice(null, admin), false)
  assert.equal(needsChoice({choice: null}, {name: 'x', perms: null}), false)
  assert.equal(needsChoice({choice: null}, null), false)
})

test('labels follow the state', () => {
  assert.equal(choiceLabel(null), 'Not chosen')
  assert.equal(choiceLabel({choice: null}), 'Not chosen')
  assert.equal(choiceLabel({choice: true}), 'Sharing')
  assert.equal(choiceLabel({choice: false}), 'Not sharing')
})

test('the payload is shown indented, and a text that is not JSON is not shown', () => {
  assert.equal(prettyPayload('{"a":1}'), '{\n  "a": 1\n}')
  assert.equal(prettyPayload('not json'), null)
  assert.equal(prettyPayload(null), null)
})

test('the notice is one short sentence pair without a technical explanation', () => {
  assert.ok(NOTICE.length < 160)
  assert.match(NOTICE, /anonymous/)
})
