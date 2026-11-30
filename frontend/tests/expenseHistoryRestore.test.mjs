import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, writeFileSync, mkdtempSync, rmSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { parse, compileScript } from '@vue/compiler-sfc'
import { createRenderer, h, nextTick } from 'vue'

const root = dirname(fileURLToPath(import.meta.url))
const renderer = createRenderer({
  createElement: () => ({}), createText: () => ({}), createComment: () => ({}),
  setText() {}, setElementText() {}, parentNode: () => null, nextSibling: () => null,
  insert() {}, remove() {}, patchProp() {},
})

async function mount(api) {
  const filename = resolve(root, '../src/pages/op/SettingsCasts.vue')
  const { descriptor } = parse(readFileSync(filename, 'utf8'), { filename })
  let code = compileScript(descriptor, { id: 'expense-history-test' }).content
    .replace(/import LayoutOperator from .*\n/, 'const LayoutOperator = {}\n')
    .replace(/import \{ api \} from .*\n/, 'const api = globalThis.__expenseApi\n')
    .replace(/import \{ uploadToCloudinary \} from .*\n/, 'const uploadToCloudinary = () => {}\n')
    .replace(/import \{ generateTemporaryPassword \} from .*\n/, 'const generateTemporaryPassword = () => ""\n')
  globalThis.__expenseApi = { getCasts: async () => [], getAreas: async () => [], ...api }
  const temporary = mkdtempSync(join(root, '.expense-history-test-'))
  try {
    const compiled = join(temporary, 'component.mjs')
    writeFileSync(compiled, code)
    const component = (await import(pathToFileURL(compiled).href)).default
    component.render = () => null
    const app = renderer.createApp({ render: () => h(component) })
    const vm = app.mount({})
    await new Promise(resolve => setImmediate(resolve)); await nextTick()
    return { state: vm.$.subTree.component.setupState, unmount: () => app.unmount() }
  } finally { rmSync(temporary, { recursive: true, force: true }) }
}

const current = { id: 9, name: '雑費', amount: 7000, memo: '', is_active: true, updated_at: '2026-11-30T15:00:00Z' }
const history = { id: 3, cast: 1, template: 9, name: '雑費', amount: 5000, memo: '', is_active: true }

test('restore requires confirmation, submits current revision and reloads templates and history', async () => {
  const calls = []
  const { state, unmount } = await mount({
    restoreCastExpenseTemplate: async (...args) => calls.push(args),
    getCastExpenseTemplates: async () => [{ ...current, amount: 5000 }],
    getCastExpenseTemplateHistories: async () => [{ ...history, id: 4, action: 'RESTORE' }, history],
  })
  const oldConfirm = globalThis.confirm
  try {
    state.editingId = 1; state.expenseTemplates = [current]
    globalThis.confirm = () => false
    await state.restoreExpense(history); assert.equal(calls.length, 0)
    globalThis.confirm = () => true
    await state.restoreExpense(history)
    assert.deepEqual(calls, [[9, { history_id: 3, expected_updated_at: current.updated_at }]])
    assert.equal(state.expenseTemplates[0].amount, 5000)
    assert.equal(state.expenseHistory[0].action, 'RESTORE')
    assert.equal(Boolean(state.canRestoreExpense(history)), false)
    assert.equal(state.expenseRestoring, false)
  } finally { globalThis.confirm = oldConfirm; unmount() }
})

test('conflict refreshes current state without silently retrying restoration', async () => {
  let calls = 0
  const { state, unmount } = await mount({
    restoreCastExpenseTemplate: async () => { calls++; throw Object.assign(new Error('更新されています'), { status: 409 }) },
    getCastExpenseTemplates: async () => [{ ...current, amount: 8000 }],
  })
  const oldConfirm = globalThis.confirm
  try {
    globalThis.confirm = () => true
    state.editingId = 1; state.expenseTemplates = [current]
    await state.restoreExpense(history)
    assert.equal(calls, 1); assert.equal(state.expenseTemplates[0].amount, 8000)
    assert.equal(state.expenseHistoryError, '更新されています')
    assert.equal(state.expenseRestoring, false)
  } finally { globalThis.confirm = oldConfirm; unmount() }
})

test('history for a previously selected cast cannot restore a setting', async () => {
  let calls = 0
  const { state, unmount } = await mount({ restoreCastExpenseTemplate: async () => { calls++ } })
  try {
    state.editingId = 2; state.expenseTemplates = [current]
    assert.equal(Boolean(state.canRestoreExpense(history)), false)
    await state.restoreExpense(history)
    assert.equal(calls, 0)
  } finally { unmount() }
})
