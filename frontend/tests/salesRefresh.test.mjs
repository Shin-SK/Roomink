import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import vm from 'node:vm'
import test from 'node:test'

test('sales refresh serializes requests, coalesces filters and ignores stale results', async () => {
  const source = readFileSync(new URL('../src/pages/op/SalesSummary.vue', import.meta.url), 'utf8')
    .split('<script setup>')[1].split('</script>')[0].replace(/^import .*$/gm, '')
  const pending = []
  const calls = []
  let timer
  let onChange
  let dispose
  const context = vm.createContext({
    ref: value => ({ value }),
    computed: get => ({ get value() { return get() } }),
    watch: (_refs, callback) => { onChange = callback },
    onMounted: () => {},
    onBeforeUnmount: callback => { dispose = callback },
    getAuthRole: () => 'manager',
    setTimeout: callback => { timer = callback; return 1 },
    clearTimeout: () => { timer = undefined },
    api: { getSalesDashboard: params => {
      calls.push(params)
      return new Promise(resolve => pending.push(resolve))
    } },
  })
  vm.runInContext(source, context)
  const first = vm.runInContext('fetchDashboard()', context)
  vm.runInContext("range.value = 'week'", context)
  onChange()
  await timer()
  vm.runInContext("range.value = 'month'", context)
  onChange()
  await timer()
  assert.equal(calls.length, 1, 'filter changes must not overlap server work')
  pending.shift()({ total_sales: 1 })
  await first
  assert.equal(vm.runInContext('data.value', context), null, 'old result must not replace the selected period')
  const latest = timer()
  assert.equal(calls.length, 2)
  assert.equal(calls[1], 'range=month')
  pending.shift()({ total_sales: 2 })
  await latest
  assert.equal(vm.runInContext('data.value.total_sales', context), 2)
  assert.equal(vm.runInContext('loading.value', context), false)
  const run = expression => vm.runInContext(expression, context)
  run("currentBusinessDate.value = '2024-03-01'; filterCast.value = '5'")
  assert.equal(run('shiftMonth(-1); buildParams()'), 'date_from=2024-02-01&date_to=2024-02-29&cast=5')
  assert.equal(run('shiftMonth(-2); buildParams()'), 'date_from=2023-12-01&date_to=2023-12-31&cast=5')
  assert.equal(run('shiftMonth(3); buildParams()'), 'range=month&cast=5')
  dispose()
  await vm.runInContext('fetchDashboard()', context)
  assert.equal(calls.length, 2, 'leaving the page must stop queued refreshes')
})

test('monthly comparison uses each person’s total, including free bookings and zero nominations', () => {
  const source = readFileSync(new URL('../src/components/MonthlyBookings.vue', import.meta.url), 'utf8')
    .split('<script setup>')[1].split('</script>')[0].replace(/^import .*$/gm, '')
  const nominations = [{ name: '本指名', count: 2 }, { name: '写真指名', count: 1 }]
  const data = {
    total_orders: 10, nomination_counts: nominations,
    by_cast: [
      { cast_id: 1, orders: 4, nominations },
      { cast_id: 2, orders: 6, nominations: [] },
      { cast_id: 3, orders: 0, nominations: [] },
    ],
  }
  const context = vm.createContext({
    defineProps: () => ({ data }),
    defineModel: () => ({ value: 'orders' }),
    ref: value => ({ value }),
    computed: get => ({ get value() { return get() } }),
  })
  vm.runInContext(source, context)
  const run = expr => vm.runInContext(expr, context)
  assert.equal(run('people.value.length'), 2)
  assert.equal(run("people.value[0].counts.get('フリー')"), 6)
  assert.equal(run("sort.value = 'rate'; percent(people.value[0].rate)"), '75.0%')
  assert.equal(run("people.value[0].counts.get('フリー')"), 1)
  assert.equal(run("people.value[0].counts.get('本指名')"), 2)
  assert.equal(run('percent(nominated.value / total.value)'), '30.0%')
  data.nomination_counts = [{ name: '独自指名', count: 1 }, ...nominations.reverse()]
  assert.equal(run("types.value.map(t => t.name).join(',')"), '本指名,写真指名,独自指名,フリー')
  assert.equal(run('new Set(types.value.map(t => t.color)).size'), 4)
  assert.equal(run('toggle(1); opened.value'), 1)
  assert.equal(run('toggle(1); opened.value'), null)
  data.nomination_counts = []
  assert.equal(run("types.value.map(t => t.name).join(',')"), 'フリー')
})
