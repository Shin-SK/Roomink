import test from 'node:test'
import assert from 'node:assert/strict'
import { settlementList, selectPeople } from '../src/settlementList.js'

test('routine accounting queue does not flood exception filter', () => {
  const cast = { cast_id: 1, cast_name: '確認対象' }
  const [p] = settlementList({ accounting: [cast] })
  assert.equal(p.waiting, true)
  assert.equal(p.review, false)
  assert.equal(p.status, '確認待ち')
})
test('merge by id, preserve unknown amounts and include ledger-only people', () => {
  const cast = { cast_id: 1, cast_name: '同名' }
  const people = settlementList({
    actual: [{ ...cast, total_sales: 300, compensation: 240 }],
    estimate: [{ ...cast, pending: 1, deposit: null }],
    adjustments: [{ ...cast, amount: -80 }, { ...cast, amount: 20 }, { ...cast, cast_id: 2, amount: 10 }]
  })
  assert.equal(people.length, 2)
  assert.equal(people[0].adjustment, -60)
  assert.equal(people[0].share, 60)
  assert.equal(people[0].deposit, null)
  assert.equal(people[1].sales, undefined)
  assert.deepEqual(selectPeople(people, '', 'review', 'name', 1), [people[0]])
})

test('find and sort 100 people, missing amounts always last', () => {
  const people = settlementList({ estimate: Array.from({ length: 100 }, (_, i) => ({
    cast_id: i, cast_name: '担当' + i, shortfall: i ? -i : null
  })) })
  assert.equal(selectPeople(people, '担当９９', 'short', 'name', 1)[0].id, 99)
  assert.equal(selectPeople(people, '', '', 'shortage', 1)[0].id, 99)
  assert.equal(selectPeople(people, '', '', 'shortage', -1).at(-1).id, 0)
})
