import test from 'node:test'
import assert from 'node:assert/strict'
import { settlementList, selectPeople } from '../src/settlementList.js'

test('返金対象は前月以前の未返金者のみで当月分と通常不足は別表示', () => {
  const rows = settlementList({ ledger: [
    { cast_id: 1, cast_name: 'A', balance: -300, refunds: [{ due: true, amount: 200 }, { due: false, amount: 500 }] },
    { cast_id: 2, cast_name: 'B', balance: 0, refunds: [{ due: true, amount: 0 }, { due: false, amount: 900 }] }
  ] })
  assert.equal(rows[0].adjustment, -300)
  assert.equal(rows[0].refund, 700)
  assert.deepEqual(selectPeople(rows, '', 'due', 'name', 1).map(r => r.name), ['A'])
})

test('100人の未確定・回収差額を抽出し、旧台帳を足さない', () => {
  const ledger = Array.from({ length: 100 }, (_, i) => ({
    cast_id: i + 1, cast_name: '検証' + i, balance: -23000, required: true,
    closed: i !== 0, difference: i === 1 ? -500 : 0, missing: i === 2 ? '2026-11-30' : null
  }))
  const rows = settlementList({ ledger, adjustments: [{ cast_id: 1, amount: 23000 }] })
  assert.equal(rows[0].adjustment, -23000)
  assert.deepEqual(selectPeople(rows, '', 'review', 'name', 1).map(r => r.status),
    ['実受取待ち', '回収差額', '前日未確定'])
})
