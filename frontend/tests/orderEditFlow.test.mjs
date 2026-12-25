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

async function mountSource(relative, props, transform = code => code) {
  const filename = resolve(root, relative)
  const { descriptor } = parse(readFileSync(filename, 'utf8'), { filename })
  let code = compileScript(descriptor, { id: 'order-edit-test' }).content
    .replace(/import AttentionMemo from '[^']+'/g, 'const AttentionMemo = {}')
    .replace(/import ReservationTimeInput from '[^']+'/g, 'const ReservationTimeInput = {}')
  code = transform(code).replace(/from (['"])(\.[^'"]+)\1/g, (_, quote, specifier) => (
    `from ${quote}${pathToFileURL(resolve(dirname(filename), specifier)).href}${quote}`
  ))
  const temporary = mkdtempSync(join(root, '.order-edit-test-'))
  try {
    const compiled = join(temporary, 'component.mjs')
    writeFileSync(compiled, code)
    const component = (await import(pathToFileURL(compiled).href)).default
    component.render = () => null
    const app = renderer.createApp({ render: () => h(component, props) })
    const vm = app.mount({})
    await new Promise(resolve => setImmediate(resolve))
    await nextTick()
    return { state: vm.$.subTree.component.setupState, unmount: () => app.unmount() }
  } finally {
    rmSync(temporary, { recursive: true, force: true })
  }
}

const initial = {
  id: 1, cast: 1, customer: 1, course: 1, course_price: 20000,
  business_date: '2026-10-16', start_time_extended: '12:00', end_time_extended: '13:00',
  start: '2026-10-16T03:00:00Z', end: '2026-10-16T04:00:00Z',
  option_ids: [3], options: ['既存'], options_price: 5000, total_price: 25000,
  payment_method: 'CASH', card_include_options: false, updated_at: '2026-10-16T08:00:00.123456Z',
}
const latest = { ...initial, option_ids: [3, 4], options: ['既存', '追加'], options_price: 7000, total_price: 27000, updated_at: '2026-10-16T08:01:00.123456Z' }
const conflict = () => Object.assign(new Error('予約が更新されています'), { status: 409 })

test('active reservation edits offer only working casts and preserve the off-shift original', async () => {
  const schedules = []
  const patches = []
  const order = { ...initial, status: 'REQUESTED', cast_name: '元担当' }
  const api = {
    getReceptionStaffs: async () => ({ staffs: [] }), getCustomers: async () => [],
    getCasts: async () => [{ id: 1, name: '元担当' }, { id: 2, name: '出勤' }, { id: 3, name: '欠勤' }],
    getCourses: async () => [{ id: 1, duration: 60, price: 20000 }], getOptions: async () => [],
    getExtensions: async () => [], getNominationFees: async () => [], getMedia: async () => [],
    getDiscounts: async () => [], getPaymentFeeSettings: async () => ({}),
    getCustomerReservationContext: async () => ({}),
    getSchedule: date => new Promise(resolve => schedules.push({ date, resolve })),
    updateOrder: async (id, patch) => { patches.push(patch); return order },
  }
  const flush = async () => { await new Promise(resolve => setImmediate(resolve)); await nextTick() }
  const { state, unmount } = await mountSource('../src/components/OrderForm.vue', {
    mode: 'edit', initialOrder: order, orderId: 1, apiClient: api,
  })
  try {
    assert.equal(schedules[0].date, order.business_date)
    assert.deepEqual(state.filteredCasts, [])
    schedules[0].resolve({ casts: [{ id: 2, shifts: [{}] }, { id: 3, shifts: [{ is_absent: true }] }] })
    await flush()
    assert.deepEqual(state.filteredCasts.map(c => c.id), [2])
    state.form.memo = '担当を維持'
    await state.submitEdit()
    assert.equal(state.form.cast, 1)
    assert.equal(patches[0].memo, '担当を維持')
    assert.equal('cast' in patches[0], false)
    state.form.cast = 2
    state.form.startDate = '2026-10-17'
    await nextTick()
    await state.submitEdit()
    assert.equal(patches.length, 1)
    state.form.startDate = '2026-10-18'
    await nextTick()
    schedules[2].resolve({ casts: [] })
    await flush()
    schedules[1].resolve({ casts: [{ id: 2, shifts: [{}] }] })
    await flush()
    assert.equal(state.form.cast, 1)
    assert.deepEqual(state.filteredCasts, [])
  } finally { unmount() }
})

test('order contact phone follows the contact customer and ignores stale responses', async () => {
  const requests = []
  globalThis.__contactPhoneApi = {
    getOrder: async () => ({ ...initial, service_recipient_customer: 99 }),
    getPaymentFeeSettings: async () => ({}), getOrderSmsLogs: async () => [],
    getCustomer: id => new Promise((resolve, reject) => requests.push({ id, resolve, reject })),
  }
  const { state, unmount } = await mountSource('../src/pages/op/OrderDetail.vue', { id: 1 }, code => code
    .replace(/import \{ useRouter \} from 'vue-router'/, 'const useRouter = () => ({ push() {} })')
    .replace(/import LayoutOperator from .*\n/, 'const LayoutOperator = {}\n')
    .replace(/import OrderForm from .*\n/, 'const OrderForm = {}\n')
    .replace(/import \{ api \} from .*\n/, 'const api = globalThis.__contactPhoneApi\n')
    .replace(/import \{ getAuthRole \} from .*\n/, "const getAuthRole = () => 'staff'\n"))
  const flush = async () => { await new Promise(resolve => setImmediate(resolve)); await nextTick() }
  try {
    assert.equal(requests[0].id, 1)
    assert.equal(state.contactPhoneLoading, true)
    state.order = { ...initial, customer: 2 }
    await flush()
    requests[1].resolve({ phone: '000-0000-0002' })
    await flush()
    requests[0].resolve({ phone: '000-0000-0001' })
    await flush()
    assert.equal(state.contactPhone, '000-0000-0002')
    state.order = { ...initial, customer: 3 }
    await flush()
    assert.equal(state.contactPhone, '')
    requests[2].reject(new Error('network failure'))
    await flush()
    assert.match(state.contactPhoneError, /取得できません/)
    assert.equal(state.error, '')
    state.order = { ...initial, customer: 4 }
    await flush()
    requests[3].resolve({ phone: '' })
    await flush()
    assert.equal(state.contactPhone, '')
    assert.equal(state.contactPhoneError, '')
    assert.equal(state.contactPhoneLoading, false)
    state.order = { ...initial, id: 999, customer: 5 }
    await flush()
    assert.equal(requests.length, 4)
    assert.equal(state.contactPhone, '')
  } finally { unmount(); delete globalThis.__contactPhoneApi }
})

test('reception staff defaults to the operator on creation; editing preserves the receiver and versions only intentional changes', async () => {
  const patches = []
  const api = {
    getReceptionStaffs: async () => ({ current_user: 11, staffs: [{ id: 11, name: '入力担当' }, { id: 22, name: '電話受付' }] }),
    getCustomers: async () => [{ id: 1 }], getCasts: async () => [{ id: 1 }],
    getCourses: async () => [{ id: 1, name: '60分', price: 20000, duration: 60 }],
    getOptions: async () => [], getExtensions: async () => [], getNominationFees: async () => [],
    getMedia: async () => [], getDiscounts: async () => [], getPaymentFeeSettings: async () => ({}),
    getCustomerReservationContext: async () => ({}), getSchedule: async () => ({}),
    updateOrder: async (id, patch) => { patches.push(patch); return { ...initial, ...patch } },
  }
  const create = await mountSource('../src/components/OrderForm.vue', { apiClient: api })
  try { assert.equal(create.state.form.reception_staff, 11) } finally { create.unmount() }
  const edit = await mountSource('../src/components/OrderForm.vue', {
    apiClient: api, mode: 'edit', orderId: 1, initialOrder: { ...initial, reception_staff: 22 },
  })
  try {
    assert.equal(edit.state.form.reception_staff, 22)
    edit.state.form.memo = '備考のみ'
    await edit.state.submitEdit()
    assert.equal('reception_staff' in patches[0], false)
    edit.state.form.reception_staff = 11
    await edit.state.submitEdit()
    assert.equal(patches[1].reception_staff, 11)
    assert.equal(patches[1].expected_updated_at, initial.updated_at)
  } finally { edit.unmount() }
})

test('completed order cancellation requires confirmation, sends revision and respects settlement lock', async () => {
  const baseline = { ...initial, status: 'DONE', can_modify: true, can_correct_accounting: true }
  const calls = []
  globalThis.__cancelOrderTestApi = {
    getOrder: async () => baseline, getPaymentFeeSettings: async () => ({}),
    getCancellationCheckout: async () => ({ checkout: null }),
    getCustomers: async () => [], getOrderSmsLogs: async () => [],
    cancelOrder: async (id, body) => { calls.push({ id, body }); return { ...baseline, status: 'CANCELLED', accounting_corrections: [{ before: { status: 'DONE' }, after: { status: 'CANCELLED' } }] } },
  }
  const { state, unmount } = await mountSource('../src/pages/op/OrderDetail.vue', { id: 1 }, code => code
    .replace(/import \{ useRouter \} from 'vue-router'/, 'const useRouter = () => ({ push() {} })')
    .replace(/import LayoutOperator from .*\n/, 'const LayoutOperator = {}\n')
    .replace(/import OrderForm from .*\n/, 'const OrderForm = {}\n')
    .replace(/import \{ api \} from .*\n/, 'const api = globalThis.__cancelOrderTestApi\n')
    .replace(/import \{ getAuthRole \} from .*\n/, "const getAuthRole = () => 'manager'\n"))
  const previousConfirm = globalThis.confirm
  try {
    assert.equal(state.canCancel, true)
    state.order = { ...baseline, can_correct_accounting: false }
    assert.equal(state.canCancel, false)
    state.order = baseline
    globalThis.confirm = () => false
    await state.doCancel()
    assert.equal(calls.length, 0)
    globalThis.confirm = message => { assert.match(message, /返金/); return true }
    await state.doCancel()
    assert.deepEqual(calls, [{ id: 1, body: { expected_updated_at: baseline.updated_at } }])
    assert.equal(state.order.status, 'CANCELLED')
    assert.equal(state.canCancel, false)
    assert.equal(state.correctionChanges(state.order.accounting_corrections[0]), '')
  } finally {
    globalThis.confirm = previousConfirm
    delete globalThis.__cancelOrderTestApi
    unmount()
  }
})

test('a lost finish response requires a state check and never retries as payment', async () => {
  let offline = false
  const calls = []
  let order = { ...initial, status: 'IN_PROGRESS' }
  globalThis.__advanceApi = {
    getOrder: async () => { if (offline) throw Error('offline'); return order },
    getCustomers: async () => [], getPaymentFeeSettings: async () => ({}), getOrderSmsLogs: async () => [],
    doneOrder: async (...args) => {
      calls.push(args)
      order = { ...latest, status: 'PENDING_FINALIZE' }
      offline = true
      throw Error('lost')
    },
  }
  const { state, unmount } = await mountSource('../src/pages/op/OrderDetail.vue', { id: 1 }, code => code
    .replace(/import \{ useRouter \} from 'vue-router'/, 'const useRouter = () => ({ push() {} })')
    .replace(/import LayoutOperator from .*\n/, 'const LayoutOperator = {}\n')
    .replace(/import OrderForm from .*\n/, 'const OrderForm = {}\n')
    .replace(/import \{ api \} from .*\n/, 'const api = globalThis.__advanceApi\n')
    .replace(/import \{ getAuthRole \} from .*\n/, "const getAuthRole = () => 'manager'\n"))
  const prior = globalThis.confirm
  globalThis.confirm = () => true
  try {
    await state.doDone()
    assert.equal(state.advanceUnknown, true)
    await state.doDone()
    offline = false
    await state.checkAdvance()
    assert.equal(state.advanceUnknown, false)
    assert.equal(state.doneLabel, '会計確定')
    assert.deepEqual(calls, [[1, 'finish', initial.updated_at]])
  } finally { globalThis.confirm = prior; delete globalThis.__advanceApi; unmount() }
})

test('settled cancellation waits for an explicit daily cash choice and keeps input after a conflict', async () => {
  const baseline = { ...initial, status: 'DONE', can_modify: true, can_correct_accounting: true }
  const calls = []
  globalThis.__cancelOrderTestApi = {
    getOrder: async () => baseline, getPaymentFeeSettings: async () => ({}),
    getCustomers: async () => [], getOrderSmsLogs: async () => [],
    getCancellationCheckout: async () => ({ checkout: { id: 9, room_cash_taken_amount: 13500, expected_updated_at: 'checkout-revision', can_correct: true } }),
    cancelOrder: async (id, body) => { calls.push({ id, body }); throw conflict() },
  }
  const { state, unmount } = await mountSource('../src/pages/op/OrderDetail.vue', { id: 1 }, code => code
    .replace(/import \{ useRouter \} from 'vue-router'/, 'const useRouter = () => ({ push() {} })')
    .replace(/import LayoutOperator from .*\n/, 'const LayoutOperator = {}\n')
    .replace(/import OrderForm from .*\n/, 'const OrderForm = {}\n')
    .replace(/import \{ api \} from .*\n/, 'const api = globalThis.__cancelOrderTestApi\n')
    .replace(/import \{ getAuthRole \} from .*\n/, "const getAuthRole = () => 'manager'\n"))
  try {
    await state.doCancel()
    assert.equal(state.showCashReview, true)
    assert.equal(state.cashReviewChoice, '')
    assert.equal(state.cancellationCashAmount, 13500)
    await state.confirmCashReviewCancellation()
    assert.equal(calls.length, 0)
    state.cashReviewChoice = 'correct'
    state.cancellationCashAmount = 0
    state.cancellationCashReason = '操作練習で受渡しなし'
    await state.confirmCashReviewCancellation()
    assert.deepEqual(calls[0].body, { expected_updated_at: baseline.updated_at, checkout_cash_review: { action: 'correct', expected_updated_at: 'checkout-revision', room_cash_taken_amount: 0, reason: '操作練習で受渡しなし' } })
    assert.equal(state.showCashReview, true)
    assert.equal(state.cancellationCashAmount, 0)
    assert.equal(state.cancellationCashReason, '操作練習で受渡しなし')
    assert.match(state.cancellationError, /更新/)
  } finally { delete globalThis.__cancelOrderTestApi; unmount() }
})

test('operator conflict preserves the draft while latest data is inspected; replacing it requires confirmation', async () => {
  const api = {
    getReceptionStaffs: async () => ({ staffs: [], current_user: null }),
    getCustomers: async () => [{ id: 1 }], getCasts: async () => [{ id: 1 }],
    getCourses: async () => [{ id: 1, name: '60分', price: 20000, duration: 60 }],
    getOptions: async () => [{ id: 3, name: '既存', price: 5000 }, { id: 4, name: '追加', price: 2000 }],
    getExtensions: async () => [], getNominationFees: async () => [], getMedia: async () => [],
    getDiscounts: async () => [], getPaymentFeeSettings: async () => ({}),
    getCustomerReservationContext: async () => ({}), getOrder: async () => latest,
    updateOrder: async (id, patch) => {
      assert.equal(id, 1)
      assert.equal(patch.memo, '入力中')
      assert.equal(patch.expected_updated_at, initial.updated_at)
      assert.equal('options' in patch, false)
      throw conflict()
    },
  }
  const { state, unmount } = await mountSource('../src/components/OrderForm.vue', {
    mode: 'edit', orderId: 1, initialOrder: initial, apiClient: api,
  })
  const previousConfirm = globalThis.confirm
  try {
    assert.equal(state.loading, false)
    state.form.memo = '入力中'
    await state.submitEdit()
    assert.equal(state.editConflict, true)
    assert.equal(state.form.memo, '入力中')
    await state.checkLatestOrder()
    assert.equal(state.latestOrder.total_price, 27000)
    assert.equal(state.form.memo, '入力中')
    assert.deepEqual([...state.form.options], [3])
    globalThis.confirm = () => false
    state.restartWithLatestOrder()
    assert.equal(state.form.memo, '入力中')
    globalThis.confirm = () => true
    state.restartWithLatestOrder()
    assert.equal(state.editConflict, false)
    assert.deepEqual([...state.form.options], [3, 4])
    assert.equal(state.editBaseline.updated_at, latest.updated_at)
  } finally {
    globalThis.confirm = previousConfirm
    unmount()
  }
})

test('after conflict recovery, removing a newly added discount and extension saves against the latest baseline', async () => {
  const noExtras = { ...initial, discount: null, extension: null, extension_duration: 0, extension_price: 0 }
  const withExtras = { ...latest, discount: 9, extension: 8, extension_duration: 30, extension_price: 5000, end_time_extended: '13:30' }
  const patches = []
  const api = {
    getReceptionStaffs: async () => ({ staffs: [], current_user: null }),
    getCustomers: async () => [{ id: 1 }], getCasts: async () => [{ id: 1 }],
    getCourses: async () => [{ id: 1, name: '60分', price: 20000, duration: 60 }],
    getOptions: async () => [], getExtensions: async () => [{ id: 8, duration: 30, price: 5000, is_active: true }],
    getNominationFees: async () => [], getMedia: async () => [],
    getDiscounts: async () => [{ id: 9, name: '割引', discount_type: 'fixed', value: 1000, is_active: true }],
    getPaymentFeeSettings: async () => ({}), getCustomerReservationContext: async () => ({}),
    getOrder: async () => withExtras,
    updateOrder: async (id, patch) => { patches.push(patch); if (patches.length === 1) throw conflict(); return { ...withExtras, ...patch } },
  }
  const { state, unmount } = await mountSource('../src/components/OrderForm.vue', {
    mode: 'edit', orderId: 1, initialOrder: noExtras, apiClient: api,
  })
  const previousConfirm = globalThis.confirm
  try {
    state.form.memo = '変更'
    await state.submitEdit()
    assert.equal(state.editConflict, true)
    await state.checkLatestOrder()
    globalThis.confirm = () => true
    state.restartWithLatestOrder()
    assert.equal(state.form.discount, 9)
    assert.equal(state.form.extension, 8)
    state.form.discount = ''
    state.selectExtensionTemplate('')
    await nextTick()
    await state.submitEdit()
    assert.equal(patches.length, 2)
    assert.equal(patches[1].expected_updated_at, withExtras.updated_at)
    assert.equal(patches[1].discount, null)
    assert.equal(patches[1].extension, null)
    assert.equal(patches[1].extension_duration, 0)
    assert.equal(patches[1].extension_price, 0)
    assert.equal('options' in patches[1], false)
  } finally { globalThis.confirm = previousConfirm; unmount() }
})

test('cast conflict uses the version at editor-open and keeps selected options during latest-data inspection', async () => {
  const castInitial = { ...initial, options: [{ id: 3, name: '既存' }] }
  const castLatest = { ...latest, options: [{ id: 3, name: '既存' }, { id: 4, name: '追加' }] }
  let latestRequested = false
  globalThis.__castApiForTests = {
    getCastToday: async () => ({ date: '2026-10-16', orders: [latestRequested ? castLatest : castInitial] }),
    updateCastOrderOptions: async (id, ids, version) => {
      assert.deepEqual([...ids], [4])
      assert.equal(version, initial.updated_at)
      throw conflict()
    },
  }
  const transform = code => code
    .replace(/import LayoutCast from [^\n]+/, 'const LayoutCast = {}')
    .replace(/import \{ api \} from [^\n]+/, 'const api = globalThis.__castApiForTests')
  const { state, unmount } = await mountSource('../src/pages/cast/CastOrders.vue', {}, transform)
  const previousConfirm = globalThis.confirm
  try {
    state.openOptionEditor(castInitial)
    state.optionDraftIds = [4]
    await state.saveOptions(castInitial)
    assert.equal(state.optionConflict, true)
    latestRequested = true
    await state.checkLatestOptions(castInitial)
    assert.deepEqual([...state.optionDraftIds], [4])
    globalThis.confirm = () => true
    state.restartOptions(castInitial)
    assert.deepEqual([...state.optionDraftIds], [3, 4])
    assert.equal(state.optionVersion, latest.updated_at)
    assert.equal(state.optionConflict, false)
  } finally {
    globalThis.confirm = previousConfirm
    delete globalThis.__castApiForTests
    unmount()
  }
})

test('cast home option saves send the editor-open version and recover from conflict without losing the draft', async () => {
  const castInitial = { ...initial, options: [{ id: 3, name: '既存' }] }
  const castLatest = { ...latest, options: [{ id: 3, name: '既存' }, { id: 4, name: '追加' }] }
  const calls = []
  let reject = false
  globalThis.__homeApiForTests = {
    getCastToday: async date => { assert.equal(date, '2026-10-16'); return { orders: [castLatest] } },
    updateCastOrderOptions: async (id, ids, version) => {
      calls.push({ id, ids: [...ids], version })
      if (reject) throw conflict()
      return { ...castLatest, option_ids: [...ids] }
    },
  }
  const transform = code => code
    .replace(/import LayoutCast from [^\n]+/, 'const LayoutCast = {}')
    .replace(/import RoomCashPanel from [^\n]+/, 'const RoomCashPanel = {}')
    .replace(/import EvaluationPanel from [^\n]+/, 'const EvaluationPanel = {}')
    .replace(/import SettlementForecast from [^\n]+/, 'const SettlementForecast = {}')
    .replace(/import CastAttendanceCard from [^\n]+/, 'const CastAttendanceCard = {}')
    .replace(/import \{ api \} from [^\n]+/, 'const api = globalThis.__homeApiForTests')
    .replace(/onMounted\(async \(\) =>/, '(() => {})(async () =>')
  const { state, unmount } = await mountSource('../src/pages/cast/CastMypage.vue', {}, transform)
  const previousConfirm = globalThis.confirm
  try {
    state.todayBusinessDate = '2026-10-16'
    state.orders = [castInitial]
    state.openOptionEditor(castInitial)
    state.optionDraftIds = [4]
    await state.saveOptions(castInitial)
    assert.deepEqual(calls[0], { id: 1, ids: [4], version: initial.updated_at })
    assert.equal(state.optionEditorId, null)
    reject = true
    state.openOptionEditor(castInitial)
    state.optionDraftIds = [4]
    await state.saveOptions(castInitial)
    assert.equal(state.optionConflict, true)
    assert.deepEqual([...state.optionDraftIds], [4])
    await state.saveOptions(castInitial)
    assert.equal(calls.length, 2)
    await state.checkLatestOptions(castInitial)
    assert.deepEqual([...state.optionDraftIds], [4])
    globalThis.confirm = () => false
    state.restartOptions(castInitial)
    assert.equal(state.optionConflict, true)
    globalThis.confirm = () => true
    state.restartOptions(castInitial)
    assert.equal(state.optionConflict, false)
    assert.deepEqual([...state.optionDraftIds], [3, 4])
    state.optionDraftIds = [3]
    reject = false
    await state.saveOptions(state.orders[0])
    assert.deepEqual(calls[2], { id: 1, ids: [3], version: latest.updated_at })
    assert.equal(state.optionEditorId, null)
  } finally { globalThis.confirm = previousConfirm; delete globalThis.__homeApiForTests; unmount() }
})

test('quick payment changes restore the displayed method on conflict and can load the current version', async () => {
  let refreshed = false
  globalThis.__detailApiForTests = {
    getOrder: async () => refreshed ? latest : initial,
    getExtensions: async () => [], getNominationFees: async () => [], getDiscounts: async () => [],
    getPaymentFeeSettings: async () => ({}), getOrderSmsLogs: async () => [],
    updateOrder: async (id, patch) => {
      assert.equal(patch.expected_updated_at, initial.updated_at)
      assert.equal(patch.payment_method, 'CARD')
      assert.equal('options' in patch, false)
      throw conflict()
    },
  }
  const transform = code => code
    .replace(/import \{ useRouter \} from [^\n]+/, 'const useRouter = () => ({})')
    .replace(/import LayoutOperator from [^\n]+/, 'const LayoutOperator = {}')
    .replace(/import OrderForm from [^\n]+/, 'const OrderForm = {}')
    .replace(/import \{ api \} from [^\n]+/, 'const api = globalThis.__detailApiForTests')
    .replace(/import \{ getAuthRole \} from [^\n]+/, 'const getAuthRole = () => "staff"')
  const { state, unmount } = await mountSource('../src/pages/op/OrderDetail.vue', { id: 1 }, transform)
  try {
    assert.equal(state.order.payment_method, 'CASH')
    const event = { target: { value: 'CARD' } }
    await state.updatePaymentMethod(event)
    assert.equal(event.target.value, 'CASH')
    assert.equal(state.paymentMethodSaving, false)
    assert.match(state.paymentMethodError, /予約が更新/)
    refreshed = true
    await state.reloadPaymentOrder()
    assert.equal(state.order.updated_at, latest.updated_at)
    assert.equal(state.paymentMethodError, '')
  } finally {
    delete globalThis.__detailApiForTests
    unmount()
  }
})

test('reservation edit form loads cast usage history and restrictions excluding the edited order', async () => {
  const contextCalls = []
  const order = {
    ...initial,
    id: 42,
    status: 'REQUESTED',
    customer: 10,
    service_recipient_customer: 25,
    cast: 2,
    cast_name: 'しおん',
  }
  const api = {
    getReceptionStaffs: async () => ({ staffs: [] }), getCustomers: async () => [{ id: 10, display_name: 'タカハシ' }],
    getCasts: async () => [{ id: 2, name: 'しおん' }, { id: 3, name: 'ふうか' }],
    getCourses: async () => [{ id: 1, duration: 90, price: 18000 }], getOptions: async () => [],
    getExtensions: async () => [], getNominationFees: async () => [], getMedia: async () => [],
    getDiscounts: async () => [], getPaymentFeeSettings: async () => ({}),
    getSchedule: async () => ({ casts: [{ id: 2, shifts: [{}] }, { id: 3, shifts: [{}] }] }),
    getCustomerReservationContext: async (id, options) => {
      contextCalls.push({ id, options })
      return {
        customer_id: id,
        staff_memo: '玄関前で連絡希望',
        attention_memo: '',
        restrictions: {
          store_ng: false,
          individual_cast_ng: true,
          online_booking_ng: false,
          ng_casts: [{ id: 3, name: 'ふうか' }],
        },
        cast_history: [{ cast_id: 2, visit_count: 1, nomination_labels: ['本指名料'] }],
      }
    },
  }
  const flush = async () => { await new Promise(resolve => setImmediate(resolve)); await nextTick() }
  const { state, unmount } = await mountSource('../src/components/OrderForm.vue', {
    mode: 'edit', initialOrder: order, orderId: 42, apiClient: api,
  })
  try {
    await flush()
    assert.deepEqual(contextCalls.at(-1), { id: 25, options: { excludeOrderId: 42 } })
    assert.deepEqual(state.selectedCastHistory, { cast_id: 2, visit_count: 1, nomination_labels: ['本指名料'] })
    assert.equal(state.selectedCastIsNg, false)
    assert.equal(state.hasCustomerAttention, true)
    assert.equal(state.isCustomerNgForCast({ id: 3 }), true)
    state.form.cast = 3
    await nextTick()
    assert.equal(state.selectedCastHistory, null)
    assert.equal(state.selectedCastIsNg, true)
  } finally {
    unmount()
  }
})

test('order detail confirmation screen loads cast usage context and tracks recipient customer', async () => {
  const contextCalls = []
  globalThis.__detailContextApi = {
    getOrder: async () => ({
      ...initial,
      id: 77,
      status: 'REQUESTED',
      customer: 10,
      cast: 2,
      cast_name: 'しおん',
      is_free_pending: false,
    }),
    getCustomer: async () => ({ phone: '090-0000-0010' }),
    getPaymentFeeSettings: async () => ({}),
    getOrderSmsLogs: async () => [],
    getCustomerReservationContext: async (id, options) => {
      contextCalls.push({ id, options })
      return id === 88
        ? {
          customer_id: 88,
          staff_memo: '',
          attention_memo: '',
          restrictions: { store_ng: false, individual_cast_ng: false, online_booking_ng: false, ng_casts: [] },
          cast_history: [],
        }
        : {
          customer_id: 10,
          staff_memo: 'リピーター様',
          attention_memo: '',
          restrictions: { store_ng: false, individual_cast_ng: false, online_booking_ng: false, ng_casts: [] },
          cast_history: [{ cast_id: 2, visit_count: 1, nomination_labels: ['本指名料'] }],
        }
    },
  }
  const transform = code => code
    .replace(/import \{ useRouter \} from [^\n]+/, 'const useRouter = () => ({})')
    .replace(/import LayoutOperator from [^\n]+/, 'const LayoutOperator = {}')
    .replace(/import OrderForm from [^\n]+/, 'const OrderForm = {}')
    .replace(/import \{ api \} from [^\n]+/, 'const api = globalThis.__detailContextApi')
    .replace(/import \{ getAuthRole \} from [^\n]+/, 'const getAuthRole = () => "staff"')
  const flush = async () => { await new Promise(resolve => setImmediate(resolve)); await nextTick() }
  const { state, unmount } = await mountSource('../src/pages/op/OrderDetail.vue', { id: 77 }, transform)
  try {
    await flush()
    assert.deepEqual(contextCalls[0], { id: 10, options: { excludeOrderId: 77 } })
    assert.deepEqual(state.orderCastHistory, { cast_id: 2, visit_count: 1, nomination_labels: ['本指名料'] })
    assert.equal(state.hasCustomerAttention, true)
    state.order = { ...state.order, service_recipient_customer: 88 }
    await flush()
    assert.deepEqual(contextCalls[1], { id: 88, options: { excludeOrderId: 77 } })
    assert.equal(state.orderCastHistory, null)
    assert.equal(state.hasCustomerAttention, false)
  } finally {
    delete globalThis.__detailContextApi
    unmount()
  }
})
