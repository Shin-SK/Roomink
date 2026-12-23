import assert from 'node:assert/strict'
import test from 'node:test'
import { densities, densityFor, localGridPoint } from '../src/operatorDisplay.js'

test('unknown or absent desktop setting falls back to standard density', () => {
  for (const value of [null, undefined, 'other']) assert.equal(densityFor(value).scale, 1)
  assert.deepEqual(densities.map(d => densityFor(d.key).scale), [1, 0.9, 0.8])
})

for (const { key, scale } of densities) {
  test(key + ' keeps timeline clicks on the same row and time after scrolling', () => {
    const grid = {
      offsetWidth: 1440, offsetHeight: 11200,
      getBoundingClientRect: () => ({ left: -100, top: -312, width: 1440 * scale, height: 11200 * scale }),
    }
    const point = localGridPoint({ clientX: 481 * scale - 100, clientY: 673 * scale - 312 }, grid)
    assert.equal(Math.floor(point.x / 120 * 12), 48)
    assert.equal(Math.floor(point.y / 112), 6)
  })
}
