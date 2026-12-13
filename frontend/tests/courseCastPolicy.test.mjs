import test from 'node:test'
import assert from 'node:assert/strict'
import { courseAllowsCast } from '../src/utils/courseCastPolicy.js'

test('exclusions win over the legacy allow-list and no exclusions means everyone', () => {
  assert.equal(courseAllowsCast({ target_cast_ids: [1], excluded_cast_ids: null }, '1'), true)
  assert.equal(courseAllowsCast({ target_cast_ids: [1], excluded_cast_ids: null }, 2), false)
  assert.equal(courseAllowsCast({ target_cast_ids: [1], excluded_cast_ids: [1, 2] }, 1), false)
  assert.equal(courseAllowsCast({ excluded_cast_ids: [1, 2] }, 3), true)
  assert.equal(courseAllowsCast({ target_cast_ids: [1], excluded_cast_ids: [] }, 2), true)
})
