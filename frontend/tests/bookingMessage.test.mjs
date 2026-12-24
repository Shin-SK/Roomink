import { test } from 'node:test'
import assert from 'node:assert/strict'
import { bookingMessage } from '../src/bookingMessage.js'

test('予約連絡は指定の改行・曜日を維持し、日本時間の日付で表示', () => {
  assert.equal(bookingMessage('2026-12-21T08:30:00Z'), `下記の日時でご予約をいただきました。
詳細はアプリからご確認ください。

オプション内容が決まりましたら、アプリから入力をお願いいたします。

日時 : 2026/12/21(月) 17:30`)
  assert.ok(bookingMessage('2026-12-31T15:05:00Z').endsWith('2027/01/01(金) 00:05'))
  assert.throws(() => bookingMessage(null))
})
