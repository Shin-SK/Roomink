<script setup>
import { ref, computed, onMounted, nextTick } from 'vue'
import LayoutCast from '../../components/LayoutCast.vue'
import { api } from '../../api.js'

const loading = ref(true)
const error = ref('')
const shift = ref(null)
const orders = ref([])
const totalOrders = ref(0)
const unconfirmedCount = ref(0)
const availableOptions = ref([])
const processingOrderId = ref(null)
const optionEditorId = ref(null)
const optionDraftIds = ref([])
const optionVersion = ref(null)
const optionConflict = ref(false)
const latestOptionOrder = ref(null)
const actionErrors = ref({})
const selectedDate = ref('')
const currentBusinessDate = ref('')
const isLocked = ref(false)

const isCurrentBusinessDate = computed(() => selectedDate.value === currentBusinessDate.value)
const isPastBusinessDate = computed(() => selectedDate.value < currentBusinessDate.value)

function canCompletePastOrder(order) {
  return isPastBusinessDate.value && !isLocked.value
    && ['IN_PROGRESS', 'PENDING_FINALIZE'].includes(order.status)
}

async function loadOrders(date = '') {
  optionEditorId.value = null
  loading.value = true
  error.value = ''
  try {
    const data = await api.getCastToday(date, { includeCompleted: true })
    currentBusinessDate.value = data.current_business_date
    isLocked.value = data.is_locked
    selectedDate.value = data.date
    shift.value = data.shift
    orders.value = data.orders
    totalOrders.value = data.total_orders
    unconfirmedCount.value = data.unconfirmed_count
    availableOptions.value = data.available_options || []
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
    await nextTick()
    layoutBlocks()
  }
}

function moveDate(days) {
  const [year, month, day] = selectedDate.value.split('-').map(Number)
  const next = new Date(year, month - 1, day + days)
  const date = [
    next.getFullYear(),
    String(next.getMonth() + 1).padStart(2, '0'),
    String(next.getDate()).padStart(2, '0'),
  ].join('-')
  loadOrders(date)
}

function selectedDateLabel() {
  if (!selectedDate.value) return ''
  const [year, month, day] = selectedDate.value.split('-').map(Number)
  return new Intl.DateTimeFormat('ja-JP', {
    month: 'long', day: 'numeric', weekday: 'short',
  }).format(new Date(year, month - 1, day))
}

onMounted(() => loadOrders())

async function doAck(order) {
  try {
    const updated = await api.ackOrder(order.id)
    const idx = orders.value.findIndex(o => o.id === order.id)
    if (idx !== -1) orders.value[idx] = updated
    unconfirmedCount.value = orders.value.filter(o => o.is_unconfirmed).length
  } catch (e) {
    alert(e.message)
  }
}

function replaceOrder(updated) {
  const idx = orders.value.findIndex(order => order.id === updated.id)
  if (idx !== -1) orders.value[idx] = updated
  unconfirmedCount.value = orders.value.filter(order => order.is_unconfirmed).length
}

function openOptionEditor(order) {
  actionErrors.value[order.id] = ''
  if (optionEditorId.value === order.id) {
    optionEditorId.value = null
    return
  }
  optionEditorId.value = order.id
  optionDraftIds.value = [...(order.option_ids || [])]
  optionVersion.value = order.updated_at
  optionConflict.value = false
  latestOptionOrder.value = null
}

async function saveOptions(order) {
  processingOrderId.value = order.id
  actionErrors.value[order.id] = ''
  try {
    const updated = await api.updateCastOrderOptions(order.id, optionDraftIds.value, optionVersion.value)
    replaceOrder(updated)
    optionEditorId.value = null
  } catch (e) {
    actionErrors.value[order.id] = e.message
    optionConflict.value = e.status === 409
  } finally {
    processingOrderId.value = null
  }
}

async function checkLatestOptions(order) {
  processingOrderId.value = order.id
  try {
    const data = await api.getCastToday(selectedDate.value, { includeCompleted: true })
    latestOptionOrder.value = data.orders.find(item => item.id === order.id) || null
    if (!latestOptionOrder.value) actionErrors.value[order.id] = '予約は終了または変更されています。一覧を再読み込みしてください。'
  } catch (e) {
    actionErrors.value[order.id] = e.message
  } finally {
    processingOrderId.value = null
  }
}

function restartOptions(order) {
  if (!confirm('選択中の変更を取り消して、最新の予約内容に切り替えますか？')) return
  const latest = latestOptionOrder.value
  replaceOrder(latest)
  optionDraftIds.value = [...(latest.option_ids || [])]
  optionVersion.value = latest.updated_at
  optionConflict.value = false
  latestOptionOrder.value = null
  actionErrors.value[order.id] = ''
}

async function startService(order) {
  processingOrderId.value = order.id
  actionErrors.value[order.id] = ''
  try {
    replaceOrder(await api.startCastOrder(order.id))
  } catch (e) {
    actionErrors.value[order.id] = e.message
  } finally {
    processingOrderId.value = null
  }
}

async function completeService(order) {
  if (!window.confirm('接客を終了し、売上・給与へ反映します。よろしいですか？')) return
  processingOrderId.value = order.id
  actionErrors.value[order.id] = ''
  try {
    replaceOrder(await api.completeCastOrder(order.id))
  } catch (e) {
    actionErrors.value[order.id] = e.message
  } finally {
    processingOrderId.value = null
  }
}

function statusLabel(order) {
  if (order.customer_reservation_state === 'PAYMENT_REQUIRED') return 'カード決済待ち'
  return {
    REQUESTED: '店舗確認待ち',
    CONFIRMED: '接客前',
    IN_PROGRESS: '接客中',
    PENDING_FINALIZE: '終了待ち',
    DONE: '接客完了',
  }[order.status] || order.status
}

function formatTime(dt) {
  if (!dt) return ''
  const d = new Date(dt)
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

function displayStartTime(order) {
  return order.start_time_extended || formatTime(order.start)
}

function displayEndTime(order) {
  return order.end_time_extended || formatTime(order.end)
}

function durationMin(order) {
  const s = new Date(order.start)
  const e = new Date(order.end)
  return Math.round((e - s) / 60000)
}

function formatYen(n) {
  return `¥${Number(n).toLocaleString()}`
}

const startHour = computed(() => shift.value ? parseInt(shift.value.start_time_extended || shift.value.start_time) : 12)
const endHour = computed(() => shift.value ? parseInt(shift.value.end_time_extended || shift.value.end_time) : 20)

const hours = computed(() => {
  const arr = []
  for (let h = startHour.value; h <= endHour.value; h++) {
    arr.push(`${String(h).padStart(2, '0')}:00`)
  }
  return arr
})

function parseTimeToMin(t) {
  const [h, m] = String(t).split(':').map(Number)
  return h * 60 + m
}

const gridRef = ref(null)

function layoutBlocks() {
  if (!gridRef.value) return
  const grid = gridRef.value
  const cssVar = parseInt(getComputedStyle(grid).getPropertyValue('--rk-row-hour-h'))
  const hourH = Number.isFinite(cssVar) && cssVar > 0 ? cssVar : 80
  const startMin = startHour.value * 60
  const totalH = (endHour.value - startHour.value + 1)
  grid.style.height = `${hourH * totalH}px`

  grid.querySelectorAll('.rk-block').forEach(el => {
    const s = parseTimeToMin(el.dataset.start)
    const e = parseTimeToMin(el.dataset.end)
    const top = ((s - startMin) / 60) * hourH
    const height = Math.max(24, ((e - s) / 60) * hourH)
    el.style.top = `${top + 6}px`
    el.style.height = `${height - 12}px`
  })
}

onMounted(() => {
  setTimeout(layoutBlocks, 100)
})
</script>

<template>
  <LayoutCast>
    <div v-if="loading" class="text-center py-5">
      <div class="spinner-border text-primary"></div>
    </div>

    <div v-else-if="error" class="alert alert-danger">{{ error }}</div>

    <template v-else>
      <div class="card mb-3">
        <div class="card-body p-3">
          <div class="d-flex align-items-center justify-content-between gap-2 mb-2">
            <button class="btn btn-outline-secondary" type="button" aria-label="前日" :disabled="processingOrderId !== null" @click="moveDate(-1)"><i class="ti ti-chevron-left"></i></button>
            <strong>{{ selectedDateLabel() }}</strong>
            <button class="btn btn-outline-secondary" type="button" aria-label="翌日" :disabled="processingOrderId !== null" @click="moveDate(1)"><i class="ti ti-chevron-right"></i></button>
          </div>
          <input :value="selectedDate" type="date" class="form-control" aria-label="表示する予約日" :disabled="processingOrderId !== null" @change="loadOrders($event.target.value)">
          <button v-if="!isCurrentBusinessDate" class="btn btn-sm btn-link w-100 mt-1" type="button" :disabled="processingOrderId !== null" @click="loadOrders(currentBusinessDate)">本日に戻る</button>
        </div>
      </div>

      <!-- サマリー -->
      <div class="row g-2 mb-3">
        <div class="col-6">
          <div class="card text-center mb-0">
            <div class="card-body p-3">
              <div class="small text-muted mb-1">{{ isCurrentBusinessDate ? '本日' : '選択日' }}の予約</div>
              <div class="fs-4 fw-bold">{{ totalOrders }}本</div>
            </div>
          </div>
        </div>
        <div class="col-6">
          <div class="card text-center mb-0">
            <div class="card-body p-3">
              <div class="small text-muted mb-1">未確認</div>
              <div class="fs-4 fw-bold" :class="unconfirmedCount > 0 ? 'text-danger' : ''">{{ unconfirmedCount }}本</div>
            </div>
          </div>
        </div>
      </div>

      <!-- 未確認警告 -->
      <div v-if="unconfirmedCount > 0 && isCurrentBusinessDate" class="alert alert-warning d-flex align-items-center gap-3 mb-4">
        <i class="ti ti-alert-triangle fs-4 flex-shrink-0"></i>
        <div class="flex-grow-1">
          <div class="fw-bold mb-1">未確認の予約があります</div>
          <div class="small">予約一覧から「確認する」ボタンを押してください</div>
        </div>
      </div>

      <!-- 予約カード一覧 -->
      <div class="rk-section-header"><i class="ti ti-calendar-event"></i> 予約一覧</div>

      <div
        v-for="order in orders"
        :key="order.id"
        class="card ca-order mb-3"
        :class="order.is_unconfirmed ? 'ca-order--unconfirmed' : ''"
      >
        <div class="card-body">
          <div class="ca-order__head">
            <div class="ca-order__time">
              <span class="ca-order__hours">{{ displayStartTime(order) }} – {{ displayEndTime(order) }}</span>
              <span class="ca-order__dur">{{ durationMin(order) }}分</span>
            </div>
            <span
              class="badge"
              :class="order.is_unconfirmed ? 'badge-unconfirmed' : order.customer_reservation_state === 'PAYMENT_REQUIRED' ? 'text-bg-warning' : 'badge-approved'"
            >{{ order.is_unconfirmed ? '未確認' : statusLabel(order) }}</span>
          </div>

          <div class="ca-order__info flex-column align-items-stretch gap-2">
            <div class="ca-order__row">
              <i class="ti ti-user"></i><span><span class="text-muted">予約名：</span><strong>{{ order.reservation_name }}</strong></span>
            </div>
            <div class="ca-order__row">
              <i class="ti ti-door"></i><span>{{ order.room_name }}</span>
            </div>
            <div class="ca-order__row">
              <i class="ti ti-receipt"></i><span>{{ order.course_name }} / {{ formatYen(order.course_price) }}</span>
            </div>
            <div class="ca-order__row">
              <i class="ti ti-sparkles"></i>
              <span>オプション：{{ order.options?.length ? order.options.map(option => option.name).join('、') : 'なし' }}</span>
            </div>
            <div class="ca-order__row" v-if="order.nomination_fee_name">
              <i class="ti ti-heart"></i><span>{{ order.nomination_fee_name }} / {{ formatYen(order.nomination_fee_price) }}</span>
            </div>
            <div class="ca-order__row">
              <i class="ti ti-credit-card"></i><span>支払い：<strong>{{ order.payment_method_label }}</strong></span>
            </div>
            <div class="ca-order__row">
              <i class="ti ti-currency-yen"></i><span>合計：<strong>{{ formatYen(order.total_price) }}</strong></span>
            </div>
          </div>

          <button
            v-if="availableOptions.length && !isLocked && !order.options_payment_locked && (isCurrentBusinessDate || order.status === 'DONE')"
            class="btn btn-sm btn-outline-secondary w-100 mb-2"
            :disabled="processingOrderId === order.id"
            @click="openOptionEditor(order)"
          >
            <i class="ti ti-adjustments"></i> オプションを選択・変更
          </button>
          <div v-if="optionEditorId === order.id" class="border rounded p-2 mb-3 bg-light">
            <label v-for="option in availableOptions" :key="option.id" class="form-check py-1">
              <input v-model="optionDraftIds" class="form-check-input" type="checkbox" :value="option.id">
              <span class="form-check-label">{{ option.name }}（{{ formatYen(option.price) }}）</span>
            </label>
            <button
              class="btn btn-sm btn-primary w-100 mt-2"
              :disabled="processingOrderId === order.id || optionConflict"
              @click="saveOptions(order)"
            >選択内容を保存</button>
            <div v-if="optionConflict" class="alert alert-warning mt-2 mb-0 small" role="alert">
              <p class="mb-2">選択内容は残っています。最新の予約を確認してください。</p>
              <button type="button" class="btn btn-outline-secondary btn-sm" :disabled="processingOrderId === order.id" @click="checkLatestOptions(order)">最新の予約を確認</button>
              <div v-if="latestOptionOrder" class="mt-2">
                <div>現在のオプション：{{ latestOptionOrder.options?.map(o => o.name).join('、') || 'なし' }}</div>
                <div>現在の合計：{{ formatYen(latestOptionOrder.total_price) }}</div>
                <button type="button" class="btn btn-outline-primary btn-sm mt-2" @click="restartOptions(order)">最新の内容で選び直す</button>
              </div>
            </div>
          </div>

          <div class="ca-order__memo" :class="order.memo ? '' : 'ca-order__memo--empty'">
            <i class="ti ti-note"></i><span>{{ order.memo || '備考なし' }}</span>
          </div>

          <div v-if="actionErrors[order.id]" class="alert alert-danger py-2 small mb-2">
            {{ actionErrors[order.id] }}
          </div>

          <div v-if="order.status === 'DONE' && (isLocked || order.options_payment_locked)" class="small text-muted">
            変更が必要な場合は店舗へ確認してください。
          </div>
          <button
            v-else-if="canCompletePastOrder(order)"
            class="btn btn-success w-100 fw-bold"
            :disabled="processingOrderId === order.id"
            @click="completeService(order)"
          ><i class="ti ti-check"></i> 接客終了・売上へ反映</button>
          <button
            v-else-if="order.status !== 'DONE' && (!isCurrentBusinessDate || isLocked)"
            class="btn btn-light w-100 ca-order__done"
            disabled
          >
            <i class="ti ti-eye"></i> {{ isLocked ? '日締め済みのため変更できません' : '予約詳細を表示中' }}
          </button>
          <button
            v-else-if="order.is_unconfirmed"
            class="btn btn-warning w-100 fw-bold"
            @click="doAck(order)"
          >
            <i class="ti ti-check"></i> 確認する
          </button>
          <button v-else-if="order.status === 'REQUESTED'" class="btn btn-light w-100 ca-order__done" disabled>
            <i class="ti ti-clock"></i> 店舗確認待ち
          </button>
          <button
            v-else-if="order.status === 'CONFIRMED'"
            class="btn btn-primary w-100 fw-bold"
            :disabled="processingOrderId === order.id"
            @click="startService(order)"
          ><i class="ti ti-player-play"></i> 接客開始</button>
          <button
            v-else-if="order.status === 'IN_PROGRESS' || order.status === 'PENDING_FINALIZE'"
            class="btn btn-success w-100 fw-bold"
            :disabled="processingOrderId === order.id"
            @click="completeService(order)"
          ><i class="ti ti-check"></i> 接客終了・売上へ反映</button>
        </div>
      </div>

      <div v-if="orders.length === 0" class="text-muted text-center py-4">
        {{ isCurrentBusinessDate ? '本日' : '選択日' }}の予約はありません
      </div>

      <!-- タイムライン -->
      <div class="rk-section-header mt-4"><i class="ti ti-timeline-event"></i> タイムライン</div>

      <section class="ca-schedule ca-schedule--single mb-4">
        <div class="rk-sheet" data-cols="1" :data-start="`${String(startHour).padStart(2,'0')}:00`" :data-end="`${String(endHour).padStart(2,'0')}:00`">
          <div class="rk-timecol">
            <div v-for="hour in hours" :key="hour" class="rk-time">{{ hour }}</div>
          </div>
          <div ref="gridRef" class="rk-grid" data-cols="1">
            <a
              v-for="order in orders"
              :key="'tl-' + order.id"
              class="rk-block is-approved"
              :class="order.is_unconfirmed ? 'is-unconfirmed' : ''"
              href="#"
              @click.prevent
              data-col="0"
              :data-start="displayStartTime(order)"
              :data-end="displayEndTime(order)"
            >
              <div class="rk-block__title">{{ displayStartTime(order) }} – {{ displayEndTime(order) }} / {{ durationMin(order) }}分</div>
              <div class="rk-block__meta">{{ order.room_name }} / {{ order.is_unconfirmed ? '未確認' : '確認済' }}</div>
            </a>
          </div>
        </div>
      </section>
    </template>
  </LayoutCast>
</template>
