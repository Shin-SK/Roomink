<script setup>
import EvaluationPanel from '../../components/EvaluationPanel.vue'
import SettlementForecast from '../../components/SettlementForecast.vue'
import { ref, computed, nextTick, onMounted, onUnmounted } from 'vue'
import LayoutCast from '../../components/LayoutCast.vue'
import RoomCashPanel from '../../components/RoomCashPanel.vue'
import CastAttendanceCard from '../../components/CastAttendanceCard.vue'
import { api } from '../../api.js'
import { sanitizeNoteHtml } from '../../noteContent.js'
import { roomMapHref } from '../../roomMap.js'
import { checkoutBalanceDisplay } from '../../checkoutBalance.js'

const loading = ref(true)
const error = ref('')
const castName = ref('')
const avatarUrl = ref('')
const shift = ref(null)
const todayBusinessDate = ref('')
const orders = ref([])
const totalOrders = ref(0)
const unconfirmedCount = ref(0)
const upcomingOrders = ref([])
const upcomingOrdersDate = ref('')
const upcomingOrdersLoading = ref(false)
const lineLinked = ref(false)
const lineEnabled = ref(false)
const lineLinkCode = ref('')
const lineAddFriendUrl = ref('')
const showLineModal = ref(false)
const codeCopied = ref(false)
const totalPoints = ref(0)
const pointHistory = ref([])
const todaySales = ref(null)
const availableOptions = ref([])
const processingOrderId = ref(null)
const optionEditorId = ref(null)
const optionDraftIds = ref([])
const optionVersion = ref(null)
const optionConflict = ref(false)
const latestOptionOrder = ref(null)
const actionErrors = ref({})
const expandedOrderDetails = ref({})
const activeInfoTab = ref('earnings')

// 調整金（Phase 3-E）
const adjustments = ref({ open_total: 0, open: [], resolved_recent: [] })
const adjustmentsLoading = ref(true)
const showResolvedAdjustments = ref(false)

// ノート/施術マニュアル（Phase 4）
const notes = ref({ categories: [], pinned: [], recent: [] })
const notesLoading = ref(true)
const showAllNotes = ref(false)
const selectedNote = ref(null)
const selectedNoteImage = ref('')

function noteHtml(note) {
  return sanitizeNoteHtml(note?.body || '', note?.image_urls || [])
}

function openNoteImage(event) {
  const image = event.target instanceof Element ? event.target.closest('img') : null
  if (image?.src) selectedNoteImage.value = image.src
}

// 出勤確認（Phase 3-B-1）
const shiftConfirm = ref(null)
const shiftConfirmLoading = ref(true)
const confirmingShift = ref(false)
const confirmShiftError = ref('')
const headerShift = computed(() => shiftConfirm.value?.shift || shift.value)
const headerShiftDate = computed(() => headerShift.value?.date || todayBusinessDate.value)
const headerShiftIsToday = computed(() => headerShiftDate.value === todayBusinessDate.value)

// 退勤（Phase 3-A）
const CHECKLIST_ITEMS = [
  { key: 'room_cleaned', label: '部屋の片付け・清掃をした' },
  { key: 'items_returned', label: '備品を返却した' },
  { key: 'cash_confirmed', label: '現金・売上を確認した' },
  { key: 'report_done', label: '特記事項があれば運営へ報告した' },
]

const checkoutData = ref(null)
const checkoutRoomCashPanel = ref(null)
const showCheckoutModal = ref(false)
const showCheckoutSales = ref(false)
const showCheckoutCalculation = ref(false)
const showReceiptHistory = ref(false)
const checkoutForm = ref(emptyCheckoutForm())
const checkoutSaving = ref(false)
const checkoutError = ref('')
const checkoutDate = ref('')
const checkoutLoading = ref(false)
const checkoutLoadError = ref('')
const checkoutModalDate = ref('')
let checkoutRequestNumber = 0
let checkoutRefreshTimer = null

function emptyCheckoutForm() {
  return {
    room_cash_taken_amount: '',
    cast_memo: '',
    checklist_json: Object.fromEntries(CHECKLIST_ITEMS.map(i => [i.key, false])),
  }
}

const checkoutIsReadOnly = computed(() => {
  const co = checkoutData.value?.checkout
  return !!co && co.status !== 'RETURNED'
})
const checkoutDeferred = computed(() => checkoutData.value?.settlement_mode === 'DEFERRED')

const checkoutCarryover = computed(() => {
  const saved = checkoutIsReadOnly.value && !checkoutDeferred.value ? checkoutData.value?.checkout : null
  const opening = Number(saved?.carryover_opening_amount ?? checkoutData.value?.carryover_opening_amount ?? 0)
  const compensation = Number(saved?.compensation_amount ?? checkoutData.value?.compensation ?? 0)
  const roomCash = Number((checkoutIsReadOnly.value ? checkoutData.value?.checkout?.room_cash_taken_amount : checkoutForm.value.room_cash_taken_amount) ?? 0)
  const officeCash = Number(checkoutData.value?.checkout?.office_cash_paid_amount ?? 0)
  const available = opening + compensation
  return { opening, compensation, available, roomCash, officeCash, closing: available - roomCash - officeCash }
})

const checkoutBalance = computed(() => checkoutBalanceDisplay(
  checkoutCarryover.value.available, checkoutCarryover.value.roomCash, checkoutCarryover.value.officeCash,
))

const checkoutHasValidAmount = computed(() => checkoutDeferred.value || checkoutIsReadOnly.value || (
  Number.isSafeInteger(checkoutForm.value.room_cash_taken_amount)
  && checkoutForm.value.room_cash_taken_amount >= 0
  && checkoutForm.value.room_cash_taken_amount <= Math.max(0, checkoutCarryover.value.available)
))

const checkoutDeposit = computed(() => {
  const snapshot = checkoutIsReadOnly.value ? checkoutData.value?.checkout?.envelope_submission : null
  if (snapshot) return snapshot
  const cash = Number(checkoutData.value?.cash_sales_total ?? 0)
  const net = cash - checkoutCarryover.value.roomCash
  return { cash, deposit: Math.max(0, net), withdrawal: Math.max(0, -net) }
})

const checkoutEstimate = computed(() => {
  const taken = Math.max(0, checkoutCarryover.value.available - checkoutCarryover.value.officeCash)
  const cash = Number(checkoutData.value?.cash_sales_total ?? 0)
  return { taken, deposit: Math.max(0, cash - taken), withdrawal: Math.max(0, taken - cash) }
})

const checkoutReadyToSubmit = computed(() => (
  checkoutHasValidAmount.value && CHECKLIST_ITEMS.every(item => checkoutForm.value.checklist_json?.[item.key])
))

function checkoutStatusLabel(s) {
  return { SUBMITTED: '店舗確認待ち', REVIEWED: '確認済み', RETURNED: '要修正' }[s] || s
}

onMounted(async () => {
  try {
    const data = await api.getCastToday()
    castName.value = data.cast_name
    avatarUrl.value = data.avatar_url
    shift.value = data.shift
    todayBusinessDate.value = data.date
    orders.value = data.orders
    totalOrders.value = data.total_orders
    unconfirmedCount.value = data.unconfirmed_count
    availableOptions.value = data.available_options || []
    lineEnabled.value = data.line_enabled || false
    lineLinked.value = data.line_linked || false
    lineLinkCode.value = data.line_link_code || ''
    lineAddFriendUrl.value = data.line_add_friend_url || ''
    if (lineEnabled.value && !lineLinked.value) showLineModal.value = true
    // ポイント取得
    try {
      const pts = await api.getCastPoints()
      totalPoints.value = pts.total_points || 0
      pointHistory.value = pts.history || []
    } catch (_) { /* ポイント取得失敗は致命的でない */ }
    // 本日の売上/給与見込み取得
    try {
      todaySales.value = await api.getCastTodaySales()
    } catch (_) { /* 取得失敗は致命的でない */ }
    // 退勤状況取得
    await loadCheckout()
    checkoutRefreshTimer = window.setInterval(() => {
      if (!document.hidden) loadCheckout()
    }, 30000)
    // 出勤確認状況取得
    await loadShiftConfirm()
    // 前日から予約内容を確認できるよう、次回出勤日の予約も表示する。
    await loadUpcomingOrders()
    // 調整金取得
    await loadAdjustments()
    // ノート取得
    await loadNotes()
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
})

onUnmounted(() => {
  if (checkoutRefreshTimer !== null) window.clearInterval(checkoutRefreshTimer)
})

async function loadCheckout() {
  if (showCheckoutModal.value || checkoutSaving.value) return
  const requestNumber = ++checkoutRequestNumber
  checkoutLoading.value = true
  checkoutLoadError.value = ''
  try {
    const data = await api.getCastCheckout(checkoutDate.value)
    if (requestNumber !== checkoutRequestNumber) return
    checkoutData.value = data
    checkoutDate.value = data.date
    await checkoutRoomCashPanel.value?.refreshWhenIdle()
  } catch (e) {
    if (requestNumber === checkoutRequestNumber) checkoutLoadError.value = e.message
  } finally {
    if (requestNumber === checkoutRequestNumber) checkoutLoading.value = false
  }
}

async function loadShiftConfirm() {
  shiftConfirmLoading.value = true
  try {
    shiftConfirm.value = await api.getCastShiftConfirm()
  } catch (_) { /* 取得失敗は致命的でない */ } finally {
    shiftConfirmLoading.value = false
  }
}

async function loadUpcomingOrders() {
  const nextShiftDate = shiftConfirm.value?.shift?.date
  upcomingOrders.value = []
  upcomingOrdersDate.value = ''
  if (!nextShiftDate || nextShiftDate === todayBusinessDate.value) return

  upcomingOrdersLoading.value = true
  try {
    const data = await api.getCastToday(nextShiftDate)
    upcomingOrders.value = data.orders || []
    upcomingOrdersDate.value = data.date || nextShiftDate
  } catch (_) {
    // 次回予約の取得に失敗しても、当日のマイページ操作は妨げない。
  } finally {
    upcomingOrdersLoading.value = false
  }
}

async function loadAdjustments() {
  adjustmentsLoading.value = true
  try {
    adjustments.value = await api.getCastAdjustmentsMypage()
  } catch (_) { /* 取得失敗は致命的でない */ } finally {
    adjustmentsLoading.value = false
  }
}

async function loadNotes() {
  notesLoading.value = true
  try {
    const data = await api.getCastNotesMypage()
    notes.value = {
      categories: data?.categories || [],
      pinned: Array.isArray(data?.pinned) ? data.pinned : [],
      recent: Array.isArray(data?.recent) ? data.recent : [],
    }
  } catch (_) { /* 取得失敗は致命的でない */ } finally {
    notesLoading.value = false
  }
}

function openNote(n) {
  selectedNote.value = n
  selectedNoteImage.value = ''
}

async function onConfirmShift() {
  if (!shiftConfirm.value?.shift?.id || confirmingShift.value) return
  confirmingShift.value = true
  confirmShiftError.value = ''
  try {
    shiftConfirm.value = await api.confirmCastShift(shiftConfirm.value.shift.id)
  } catch (e) {
    confirmShiftError.value = e.message
  } finally {
    confirmingShift.value = false
  }
}

const WEEK_LABELS = ['日', '月', '火', '水', '木', '金', '土']
function formatShiftDateLabel(dateStr) {
  if (!dateStr) return ''
  const [y, m, d] = dateStr.split('-').map(Number)
  const dt = new Date(y, m - 1, d)
  return `${m}月${d}日(${WEEK_LABELS[dt.getDay()]})`
}

function selectInfoTab(tab, focus = false) {
  activeInfoTab.value = tab
  if (focus) nextTick(() => document.getElementById(`ca-info-tab-${tab}`)?.focus())
}

function openCheckoutModal() {
  if (checkoutLoading.value || checkoutLoadError.value || !checkoutData.value) return
  checkoutModalDate.value = checkoutData.value.date
  const co = checkoutData.value?.checkout
  if (co && co.status === 'RETURNED') {
    checkoutForm.value = {
      room_cash_taken_amount: co.room_cash_taken_amount,
      cast_memo: co.cast_memo,
      checklist_json: { ...emptyCheckoutForm().checklist_json, ...(co.checklist_json || {}) },
    }
  } else if (!co) {
    checkoutForm.value = emptyCheckoutForm()
  }
  checkoutError.value = ''
  showCheckoutSales.value = false
  showCheckoutCalculation.value = false
  showReceiptHistory.value = false
  showCheckoutModal.value = true
}

async function submitCheckout() {
  if (checkoutSaving.value || !checkoutData.value?.can_submit) return
  if (!checkoutHasValidAmount.value) {
    checkoutError.value = '今回ルームで受け取る金額を、受取可能額の範囲内で入力してください。受け取らない場合は0円を選んでください。'
    return
  }
  if (!checkoutReadyToSubmit.value) {
    checkoutError.value = '退勤チェックをすべて完了してください。'
    return
  }
  checkoutSaving.value = true
  checkoutError.value = ''
  try {
    const body = {
      date: checkoutModalDate.value,
      room_cash_taken_amount: checkoutForm.value.room_cash_taken_amount,
      cast_memo: checkoutForm.value.cast_memo,
      checklist_json: checkoutForm.value.checklist_json,
    }
    if (checkoutDeferred.value) delete body.room_cash_taken_amount
    await api.submitCastCheckout(body)
    showCheckoutModal.value = false
    checkoutSaving.value = false
    await Promise.all([loadCheckout(), loadAdjustments()])
  } catch (e) {
    checkoutError.value = e.message
  } finally {
    checkoutSaving.value = false
  }
}

async function doAck(order, orderList = orders) {
  try {
    const updated = await api.ackOrder(order.id)
    const idx = orderList.value.findIndex(o => o.id === order.id)
    if (idx !== -1) orderList.value[idx] = updated
    if (orderList === orders) {
      unconfirmedCount.value = orders.value.filter(o => o.is_unconfirmed).length
    }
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

function toggleOrderDetails(orderId) {
  expandedOrderDetails.value[orderId] = !expandedOrderDetails.value[orderId]
}

async function saveOptions(order) {
  if (optionConflict.value || processingOrderId.value === order.id) return
  processingOrderId.value = order.id
  actionErrors.value[order.id] = ''
  try {
    const updated = await api.updateCastOrderOptions(order.id, optionDraftIds.value, optionVersion.value)
    replaceOrder(updated)
    if (optionEditorId.value === order.id) optionEditorId.value = null
  } catch (e) {
    actionErrors.value[order.id] = e.message
    if (optionEditorId.value === order.id) optionConflict.value = e.status === 409
  } finally {
    processingOrderId.value = null
  }
}

async function checkLatestOptions(order) {
  processingOrderId.value = order.id
  try {
    const data = await api.getCastToday(todayBusinessDate.value)
    if (optionEditorId.value !== order.id) return
    latestOptionOrder.value = data.orders.find(item => item.id === order.id) || null
    if (!latestOptionOrder.value) actionErrors.value[order.id] = '予約は終了または変更されています。一覧を再読み込みしてください。'
  } catch (e) {
    actionErrors.value[order.id] = e.message
  } finally {
    processingOrderId.value = null
  }
}

function restartOptions(order) {
  if (latestOptionOrder.value?.id !== order.id || !confirm('選択中の変更を取り消して、最新の予約内容に切り替えますか？')) return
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
    await api.completeCastOrder(order.id)
    orders.value = orders.value.filter(item => item.id !== order.id)
    totalOrders.value = orders.value.length
    unconfirmedCount.value = orders.value.filter(item => item.is_unconfirmed).length
    await loadCheckout()
    todaySales.value = await api.getCastTodaySales()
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

function copyCode() {
  navigator.clipboard.writeText(lineLinkCode.value)
  codeCopied.value = true
  setTimeout(() => { codeCopied.value = false }, 2000)
}

function openLineFriend() {
  window.open(lineAddFriendUrl.value, '_blank')
}

function formatYen(n) {
  return `¥${Number(n).toLocaleString()}`
}

function formatMonthDay(dateStr) {
  if (!dateStr) return ''
  const [, month, day] = dateStr.split('-').map(Number)
  return `${month}月${day}日`
}

</script>

<template>
  <LayoutCast>
      <div v-if="loading" class="text-center py-5">
        <div class="spinner-border text-primary"></div>
      </div>

      <div v-else-if="error" class="alert alert-danger">{{ error }}</div>

      <template v-else>
        <!-- ページヘッダー -->
        <div class="ca-page-header d-flex align-items-center gap-3 mb-4">
          <div
            v-if="!avatarUrl"
            class="rounded-circle flex-shrink-0 d-flex align-items-center justify-content-center bg-light"
            style="width: 72px; aspect-ratio: 1/1;"
          >
            <i class="ti ti-user" style="font-size: 28px; color: var(--rk-primary)"></i>
          </div>
          <img
            v-else
            :src="avatarUrl"
            class="rounded-circle flex-shrink-0"
            style="width: 72px; aspect-ratio: 1/1; object-fit: cover;"
            alt=""
          >
          <div class="flex-grow-1">
            <div class="ca-page-header__title">{{ castName }}様</div>
            <div v-if="headerShift" class="ca-home-next">
              <div class="ca-home-next__date">{{ headerShiftIsToday ? '今日の出勤' : '次回の出勤' }} · {{ formatShiftDateLabel(headerShiftDate) }}</div>
              <div class="ca-home-next__time"><i class="ti ti-clock"></i> {{ headerShift.start_time_extended || headerShift.start_time }}–{{ headerShift.end_time_extended || headerShift.end_time }}</div>
              <div v-if="headerShift.room_name" class="ca-home-next__room">
                <span><i class="ti ti-door"></i> {{ headerShift.room_name }}</span>
                <a v-if="roomMapHref(headerShift)" :href="roomMapHref(headerShift)" target="_blank" rel="noopener noreferrer" class="ca-home-map" :aria-label="`${headerShift.room_name}の地図を開く`"><i class="ti ti-map-pin"></i> 地図</a>
              </div>
              <div v-if="headerShift.room_address" class="ca-home-next__address">{{ headerShift.room_address }}</div>
              <div v-if="shiftConfirm?.shift?.confirmed_at" class="ca-home-next__confirmed"><i class="ti ti-circle-check" aria-hidden="true"></i> {{ headerShiftIsToday ? '本日の出勤確認済み' : '次回の出勤確認済み' }}</div>
            </div>
          </div>
        </div>

        <!-- 未確認のシフトだけ先頭で案内する。確認後はヘッダーの状態表示に切り替える。 -->
        <CastAttendanceCard />
        <div v-if="!shiftConfirmLoading && shiftConfirm?.shift && !shiftConfirm.shift.confirmed_at" class="ca-shift-prompt mb-3">
          <div class="ca-shift-prompt__title"><i class="ti ti-calendar-check" aria-hidden="true"></i> {{ shiftConfirm.is_today ? '本日の出勤確認が必要です' : '次回の出勤確認が必要です' }}</div>
          <div v-if="confirmShiftError" class="alert alert-danger py-2 small mb-2">{{ confirmShiftError }}</div>
          <button
            type="button"
            class="btn btn-primary w-100"
            :disabled="confirmingShift"
            @click="onConfirmShift"
          >{{ confirmingShift ? '送信中...' : '出勤予定を確認' }}</button>
          <div class="ca-shift-prompt__hint">出勤2時間前までに確認してください。</div>
        </div>

        <div v-if="!checkoutLoadError && checkoutData?.ledger?.active" class="alert alert-light border">
          調整金残高　<strong>{{ checkoutData.ledger.balance == null ? '確認中' : formatYen(checkoutData.ledger.balance) }}</strong>（不足はマイナス）
          <div v-for="m in checkoutData.ledger.refunds" :key="m.month" class="small mt-2">
            {{ m.month }}分　{{ m.due ? '未返金' : '翌月返金予定' }} {{ formatYen(m.amount) }} ／ 返金済み {{ formatYen(m.accrued - m.amount) }}
          </div>
          <div v-if="checkoutData.ledger.missing" class="text-danger">{{ checkoutData.ledger.missing }} の精算を店舗にご確認ください。</div>
        </div>
        <SettlementForecast v-if="!checkoutLoadError && checkoutData?.forecasts?.length"
          :row="checkoutData.forecasts[0]" :date="checkoutData.current_business_date" />
        <div class="rk-section-header ca-bookings-heading">
          <span><i class="ti ti-calendar-event"></i> 本日の予約</span>
          <span class="ca-bookings-count">{{ totalOrders }}件<span v-if="unconfirmedCount > 0" class="ca-bookings-unconfirmed">未確認 {{ unconfirmedCount }}件</span></span>
        </div>

        <div
          v-for="order in orders"
          :key="order.id"
          class="card ca-booking-card mb-3"
        >
          <div class="card-body ca-booking-card__body">
            <div class="ca-booking-card__header">
              <div class="ca-booking-card__time">{{ displayStartTime(order) }}–{{ displayEndTime(order) }}</div>
              <button
                v-if="order.is_unconfirmed"
                type="button"
                class="btn btn-sm btn-warning ca-booking-card__confirm"
                :aria-label="`${displayStartTime(order)}から${displayEndTime(order)}の予約を確認する`"
                @click="doAck(order)"
              ><i class="ti ti-check" aria-hidden="true"></i> 確認する</button>
              <span
                v-else
                class="badge ca-booking-card__status"
                :class="order.customer_reservation_state === 'PAYMENT_REQUIRED' ? 'text-bg-warning' : 'badge-approved'"
              >{{ statusLabel(order) }}</span>
            </div>

            <div class="ca-booking-card__primary">
              <div><i class="ti ti-user" aria-hidden="true"></i><strong>{{ order.reservation_name }}</strong></div>
              <div><i class="ti ti-door" aria-hidden="true"></i><span>{{ order.room_name }}</span></div>
            </div>

            <button
              type="button"
              class="ca-booking-card__disclosure"
              :class="{ 'is-open': expandedOrderDetails[order.id] }"
              :aria-expanded="!!expandedOrderDetails[order.id]"
              :aria-controls="`ca-booking-details-${order.id}`"
              @click="toggleOrderDetails(order.id)"
            >
              <span class="ca-booking-card__disclosure-label">
                {{ expandedOrderDetails[order.id] ? '予約内容を閉じる' : '予約内容を見る' }}
                <i class="ti" :class="expandedOrderDetails[order.id] ? 'ti-chevron-up' : 'ti-chevron-down'" aria-hidden="true"></i>
              </span>
              <span v-if="order.memo && !expandedOrderDetails[order.id]" class="ca-booking-card__memo-flag">備考あり</span>
              <span v-else-if="order.options?.length && !expandedOrderDetails[order.id]" class="ca-booking-card__memo-flag">オプションあり</span>
            </button>

            <div v-show="expandedOrderDetails[order.id]" :id="`ca-booking-details-${order.id}`" class="ca-booking-card__details">
              <div><i class="ti ti-receipt" aria-hidden="true"></i> コース：{{ order.course_name }} / {{ formatYen(order.course_price) }}</div>
              <div><i class="ti ti-credit-card" aria-hidden="true"></i> お支払い：{{ order.payment_method_label }}</div>
              <div><i class="ti ti-currency-yen" aria-hidden="true"></i> 合計：{{ formatYen(order.total_price) }}</div>
              <div><i class="ti ti-sparkles" aria-hidden="true"></i> オプション：{{ order.options?.length ? order.options.map(option => option.name).join('、') : 'なし' }}</div>
              <div v-if="order.nomination_fee_name"><i class="ti ti-heart" aria-hidden="true"></i> {{ order.nomination_fee_name }} / {{ formatYen(order.nomination_fee_price) }}</div>
              <div><i class="ti ti-note" aria-hidden="true"></i> 備考：{{ order.memo || 'なし' }}</div>
              <button
                v-if="availableOptions.length"
                type="button"
                class="btn btn-sm btn-outline-secondary w-100 mt-2"
                :disabled="processingOrderId === order.id"
                @click="openOptionEditor(order)"
              ><i class="ti ti-adjustments"></i> オプションを選択・変更</button>
              <div v-if="optionEditorId === order.id" class="border rounded p-2 mt-2 bg-light">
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
                  <div class="mb-2">予約が更新されています。選択中の内容は残しています。</div>
                  <button type="button" class="btn btn-outline-secondary btn-sm" :disabled="processingOrderId === order.id" @click="checkLatestOptions(order)">最新の予約を確認</button>
                  <div v-if="latestOptionOrder" class="mt-2">
                    <div>最新のオプション：{{ latestOptionOrder.options?.length ? latestOptionOrder.options.map(option => option.name).join('、') : 'なし' }}</div>
                    <div>最新の合計：{{ formatYen(latestOptionOrder.total_price) }}</div>
                    <button type="button" class="btn btn-outline-primary btn-sm mt-2" @click="restartOptions(order)">最新の内容で選び直す</button>
                  </div>
                </div>
              </div>
            </div>

            <div v-if="actionErrors[order.id]" class="alert alert-danger py-2 small mb-2">
              {{ actionErrors[order.id] }}
            </div>

            <div v-if="!order.is_unconfirmed && (order.status === 'CONFIRMED' || order.status === 'IN_PROGRESS' || order.status === 'PENDING_FINALIZE')" class="ca-booking-card__actions">
              <button
                v-if="order.status === 'CONFIRMED'"
                type="button"
                class="btn btn-sm btn-outline-primary ca-booking-card__step"
                :disabled="processingOrderId === order.id"
                @click="startService(order)"
              ><i class="ti ti-player-play"></i> 接客開始</button>
              <button
                v-else
                type="button"
                class="btn btn-sm btn-outline-success ca-booking-card__step"
                :disabled="processingOrderId === order.id"
                @click="completeService(order)"
              ><i class="ti ti-check"></i> 接客終了・売上へ反映</button>
            </div>
          </div>
        </div>

        <div v-if="orders.length === 0" class="text-muted text-center py-4">本日の予約はありません</div>

        <!-- 次回出勤日の予約。前日でも内容確認だけは先に済ませられる。 -->
        <template v-if="upcomingOrdersLoading || upcomingOrders.length">
          <div class="rk-section-header ca-bookings-heading mt-4">
            <span><i class="ti ti-calendar-event"></i> 次回の予約</span>
            <span v-if="upcomingOrdersDate" class="ca-bookings-count">{{ formatShiftDateLabel(upcomingOrdersDate) }}</span>
          </div>
          <div v-if="upcomingOrdersLoading" class="text-muted text-center py-3 small">予約を読み込み中...</div>
          <div
            v-for="order in upcomingOrders"
            :key="`upcoming-${order.id}`"
            class="card ca-booking-card mb-3 ca-booking-card--upcoming"
          >
            <div class="card-body ca-booking-card__body">
              <div class="d-flex justify-content-between align-items-start gap-2 mb-2">
                <div>
                  <div class="fw-bold">{{ displayStartTime(order) }}〜{{ displayEndTime(order) }}</div>
                  <div class="small text-muted">{{ order.room_name }} / {{ order.course_name }}</div>
                </div>
                <span class="badge" :class="order.is_unconfirmed ? 'badge-unconfirmed' : 'badge-approved'">
                  {{ order.is_unconfirmed ? '未確認' : '確認済み' }}
                </span>
              </div>
              <div class="small mb-2">
                <span class="me-3"><i class="ti ti-user"></i> {{ order.reservation_name }}</span>
                <span><i class="ti ti-credit-card"></i> {{ order.payment_method_label }}</span>
              </div>
              <button
                v-if="order.is_unconfirmed"
                type="button"
                class="btn btn-warning btn-sm w-100 fw-bold"
                @click="doAck(order, upcomingOrders)"
              ><i class="ti ti-check"></i> 予約内容を確認する</button>
              <div v-else class="small text-success text-center"><i class="ti ti-circle-check"></i> 予約内容を確認済みです</div>
            </div>
          </div>
        </template>

        <div class="ca-info-tabs" role="tablist" aria-label="売上・報酬、調整金、ノート">
          <button id="ca-info-tab-earnings" type="button" role="tab" aria-controls="ca-info-earnings" :aria-selected="activeInfoTab === 'earnings'" :tabindex="activeInfoTab === 'earnings' ? 0 : -1" :class="{ 'is-active': activeInfoTab === 'earnings' }" @click="selectInfoTab('earnings')" @keydown.right.prevent="selectInfoTab('adjustments', true)">売上・報酬</button>
          <button id="ca-info-tab-adjustments" type="button" role="tab" aria-controls="ca-info-adjustments" :aria-selected="activeInfoTab === 'adjustments'" :tabindex="activeInfoTab === 'adjustments' ? 0 : -1" :class="{ 'is-active': activeInfoTab === 'adjustments' }" @click="selectInfoTab('adjustments')" @keydown.left.prevent="selectInfoTab('earnings', true)" @keydown.right.prevent="selectInfoTab('notes', true)">調整金</button>
          <button id="ca-info-tab-notes" type="button" role="tab" aria-controls="ca-info-notes" :aria-selected="activeInfoTab === 'notes'" :tabindex="activeInfoTab === 'notes' ? 0 : -1" :class="{ 'is-active': activeInfoTab === 'notes' }" @click="selectInfoTab('notes')" @keydown.left.prevent="selectInfoTab('adjustments', true)">ノート</button>
        </div>

        <section id="ca-info-earnings" v-show="activeInfoTab === 'earnings'" role="tabpanel" aria-labelledby="ca-info-tab-earnings" tabindex="0" class="ca-info-panel">
        <!-- 本日の売上/報酬カード -->
        <div v-if="todaySales" class="card mb-3">
          <div class="card-body">
            <div class="fw-bold mb-2"><i class="ti ti-currency-yen text-primary"></i> 本日の売上/報酬</div>
            <div class="row g-2 text-center mb-2">
              <div class="col-4">
                <div class="small text-muted mb-1">完了済み</div>
                <div class="fw-bold">{{ todaySales.done_count }}本</div>
              </div>
              <div class="col-4">
                <div class="small text-muted mb-1">売上</div>
                <div class="fw-bold">{{ formatYen(todaySales.total_sales) }}</div>
              </div>
              <div class="col-4">
                <div class="small text-muted mb-1">報酬</div>
                <div class="fw-bold text-primary">{{ formatYen(todaySales.estimated_pay) }}</div>
              </div>
            </div>
            <div class="small text-muted">セラピスト側で「接客終了・売上へ反映」まで完了した予約を元にした見込みです。予約時間を過ぎただけでは反映されません。</div>
          </div>
        </div>

        <div class="rk-section-header"><i class="ti ti-cash-banknote"></i> 精算</div>
        <RoomCashPanel v-if="todayBusinessDate" ref="checkoutRoomCashPanel" :date="todayBusinessDate" cast-mode />

        <EvaluationPanel mine />
        <!-- ポイントカード -->
        <div v-if="totalPoints !== 0 || pointHistory.length" class="card mb-3">
          <div class="card-body">
            <div class="d-flex align-items-center justify-content-between mb-2">
              <div class="fw-bold"><i class="ti ti-star text-warning"></i> 店舗のポイント記録</div>
              <div class="fs-4 fw-bold">{{ totalPoints }} pt</div>
            </div>
            <div v-if="pointHistory.length" class="small">
              <div v-for="p in pointHistory.slice(0, 5)" :key="p.id" class="d-flex justify-content-between text-muted border-bottom py-1">
                <span>{{ p.date }} {{ p.reason || '' }}</span>
                <span :class="p.points >= 0 ? 'text-success' : 'text-danger'" class="fw-bold">{{ p.points >= 0 ? '+' : '' }}{{ p.points }}</span>
              </div>
            </div>
            <div class="small text-muted mt-2">店舗が加点・減点した記録です。売上・給与見込みとは別に表示しています。</div>
          </div>
        </div>
        </section>

        <section id="ca-info-adjustments" v-show="activeInfoTab === 'adjustments'" role="tabpanel" aria-labelledby="ca-info-tab-adjustments" tabindex="0" class="ca-info-panel">
        <!-- 調整金（Phase 3-E） -->
        <div class="rk-section-header"><i class="ti ti-cash-banknote"></i> 調整金</div>
        <div class="card mb-3">
          <div class="card-body">
            <div v-if="checkoutData?.ledger?.active">
              本人残高（不足はマイナス） {{ checkoutData.ledger.balance == null ? '確認中' : formatYen(checkoutData.ledger.balance) }}
            </div>
            <div v-else-if="adjustmentsLoading" class="text-muted text-center py-2 small">読み込み中...</div>
            <template v-else>
              <div class="d-flex justify-content-between align-items-center mb-2">
                <span class="fw-bold">未解消合計</span>
                <span class="fs-5 fw-bold" :class="adjustments.open_total >= 0 ? 'text-success' : 'text-danger'">
                  {{ adjustments.open_total >= 0 ? '+' : '' }}{{ formatYen(adjustments.open_total) }}
                </span>
              </div>

              <div v-if="adjustments.open?.length">
                <div v-for="a in adjustments.open" :key="a.id" class="d-flex justify-content-between border-bottom py-2 small">
                  <div>
                    <div class="fw-bold">{{ a.title }}</div>
                    <div class="text-muted">{{ a.date }}<span v-if="a.memo"> ・ {{ a.memo }}</span></div>
                  </div>
                  <div class="fw-bold flex-shrink-0 ms-2" :class="a.amount >= 0 ? 'text-success' : 'text-danger'">
                    {{ a.amount >= 0 ? '+' : '' }}{{ formatYen(a.amount) }}
                  </div>
                </div>
              </div>
              <div v-else class="text-muted small text-center py-2">未解消の調整金はありません</div>

              <div v-if="adjustments.resolved_recent?.length" class="mt-2">
                <button
                  class="btn btn-link btn-sm p-0 text-muted"
                  @click="showResolvedAdjustments = !showResolvedAdjustments"
                >
                  解消済み履歴（{{ adjustments.resolved_recent.length }}件）{{ showResolvedAdjustments ? 'を閉じる' : 'を見る' }}
                </button>
                <div v-if="showResolvedAdjustments" class="mt-2">
                  <div
                    v-for="a in adjustments.resolved_recent"
                    :key="a.id"
                    class="d-flex justify-content-between border-bottom py-2 small text-muted"
                  >
                    <div>
                      <div>{{ a.title }}</div>
                      <div>{{ a.date }} 解消済</div>
                    </div>
                    <div class="flex-shrink-0 ms-2">{{ a.amount >= 0 ? '+' : '' }}{{ formatYen(a.amount) }}</div>
                  </div>
                </div>
              </div>

              <div class="small text-muted mt-2">この金額は最終精算ではなく、店舗確認用の調整メモです。</div>
            </template>
          </div>
        </div>
        </section>

        <section id="ca-info-notes" v-show="activeInfoTab === 'notes'" role="tabpanel" aria-labelledby="ca-info-tab-notes" tabindex="0" class="ca-info-panel">
        <!-- ノート/施術マニュアル（Phase 4） -->
        <div class="rk-section-header"><i class="ti ti-notebook"></i> ノート/マニュアル</div>
        <div class="card mb-3">
          <div class="card-body">
            <div v-if="notesLoading" class="text-muted text-center py-2 small">読み込み中...</div>
            <template v-else-if="!notes.pinned.length && !notes.recent.length">
              <div class="text-muted text-center py-2 small">まだノートはありません</div>
            </template>
            <template v-else>
              <template v-if="notes.pinned.length">
                <div class="small fw-bold text-muted mb-1"><i class="ti ti-pin text-warning"></i> ピン留め</div>
                <div
                  v-for="n in notes.pinned"
                  :key="'pinned-' + n.id"
                  class="d-flex justify-content-between align-items-center border-bottom py-2 small"
                  style="cursor: pointer;"
                  @click="openNote(n)"
                >
                  <div>
                    <span v-if="n.category" class="badge bg-light text-dark border me-1">{{ n.category }}</span>
                    <span class="fw-bold">{{ n.title }}</span>
                  </div>
                  <i class="ti ti-chevron-right text-muted"></i>
                </div>
              </template>
              <template v-if="notes.recent.length">
                <div class="small fw-bold text-muted mb-1 mt-2"><i class="ti ti-news"></i> 新着</div>
                <div
                  v-for="n in (showAllNotes ? notes.recent : notes.recent.slice(0, 5))"
                  :key="'recent-' + n.id"
                  class="d-flex justify-content-between align-items-center border-bottom py-2 small"
                  style="cursor: pointer;"
                  @click="openNote(n)"
                >
                  <div>
                    <span v-if="n.category" class="badge bg-light text-dark border me-1">{{ n.category }}</span>
                    <span>{{ n.title }}</span>
                  </div>
                  <i class="ti ti-chevron-right text-muted"></i>
                </div>
                <button
                  v-if="notes.recent.length > 5"
                  class="btn btn-link btn-sm p-0 mt-2"
                  @click="showAllNotes = !showAllNotes"
                >{{ showAllNotes ? '閉じる' : `もっと見る（${notes.recent.length}件）` }}</button>
              </template>
            </template>
          </div>
        </div>
        </section>

        <!-- ノート詳細モーダル -->
        <Teleport to="body">
          <div v-if="selectedNote" class="line-modal-overlay" @click.self="selectedNote = null">
            <div class="line-modal" style="max-width: 520px;">
              <div class="line-modal-header">
                <span class="fw-bold fs-5">{{ selectedNote.title }}</span>
                <button class="btn btn-sm btn-light rounded-circle" @click="selectedNote = null" style="width: 32px; height: 32px; padding: 0;">
                  <i class="ti ti-x"></i>
                </button>
              </div>
              <div class="line-modal-body">
                <div v-if="selectedNote.category" class="mb-2">
                  <span class="badge bg-light text-dark border">{{ selectedNote.category }}</span>
                </div>
                <div class="small text-muted mb-3" v-if="selectedNote.published_at">
                  公開日: {{ formatTime(selectedNote.published_at) === '' ? '' : selectedNote.published_at.slice(0, 10) }}
                </div>
                <div class="note-content" v-html="noteHtml(selectedNote)" @click="openNoteImage"></div>
                <div v-if="selectedNote.video_url" class="mt-3 small">
                  <a :href="selectedNote.video_url" target="_blank" rel="noopener"><i class="ti ti-video"></i> 関連動画リンク</a>
                </div>
              </div>
              <div class="line-modal-footer">
                <button class="btn btn-outline-secondary w-100" @click="selectedNote = null">閉じる</button>
              </div>
            </div>
          </div>
        </Teleport>

        <Teleport to="body">
          <div v-if="selectedNoteImage" class="line-modal-overlay note-image-overlay" @click="selectedNoteImage = ''">
            <button class="note-image-close" type="button" aria-label="閉じる" @click="selectedNoteImage = ''">
              <i class="ti ti-x"></i>
            </button>
            <img :src="selectedNoteImage" alt="ノート添付画像の拡大表示" @click.stop />
          </div>
        </Teleport>

        <!-- LINE連携カード -->
        <div v-if="lineEnabled && lineLinked" class="card mb-3 border-success">
          <div class="card-body">
            <div class="d-flex align-items-center gap-3">
              <div class="flex-shrink-0">
                <div class="rounded-circle d-flex align-items-center justify-content-center bg-success" style="width: 40px; height: 40px;">
                  <i class="ti ti-brand-line" style="font-size: 20px; color: #fff;"></i>
                </div>
              </div>
              <div class="flex-grow-1">
                <div class="fw-bold mb-1">LINE連携</div>
                <div class="small text-success"><i class="ti ti-check"></i> 連携済み — リマインド通知が届きます</div>
              </div>
            </div>
          </div>
        </div>
        <div v-else-if="lineEnabled" class="card mb-3 border-warning border-2" style="cursor: pointer;" @click="showLineModal = true">
          <div class="card-body">
            <div class="d-flex align-items-center gap-3">
              <div class="flex-shrink-0">
                <div class="rounded-circle d-flex align-items-center justify-content-center bg-warning" style="width: 40px; height: 40px;">
                  <i class="ti ti-brand-line" style="font-size: 20px; color: #fff;"></i>
                </div>
              </div>
              <div class="flex-grow-1">
                <div class="fw-bold mb-1">LINE連携が必要です</div>
                <div class="small text-muted">タップして連携手順を確認 <i class="ti ti-chevron-right"></i></div>
              </div>
            </div>
          </div>
        </div>

        <!-- LINE連携モーダル -->
        <Teleport to="body">
          <div v-if="lineEnabled && showLineModal && !lineLinked" class="line-modal-overlay" @click.self="showLineModal = false">
            <div class="line-modal">
              <div class="line-modal-header">
                <div class="d-flex align-items-center gap-2">
                  <div class="rounded-circle d-flex align-items-center justify-content-center" style="width: 36px; height: 36px; background: #06C755;">
                    <i class="ti ti-brand-line" style="font-size: 18px; color: #fff;"></i>
                  </div>
                  <span class="fw-bold fs-5">LINE連携</span>
                </div>
                <button class="btn btn-sm btn-light rounded-circle" @click="showLineModal = false" style="width: 32px; height: 32px; padding: 0;">
                  <i class="ti ti-x"></i>
                </button>
              </div>

              <div class="line-modal-body">
                <p class="text-muted small mb-3">出勤リマインドを受け取るためにLINE連携が必要です。</p>

                <!-- ステップ -->
                <div class="line-step">
                  <div class="line-step-num">1</div>
                  <div class="line-step-content">
                    <div class="fw-bold mb-2">お店の公式LINEを友だち追加</div>
                    <button class="btn w-100 text-white fw-bold" style="background: #06C755;" @click="openLineFriend">
                      <i class="ti ti-brand-line me-1"></i> 友だち追加する
                    </button>
                  </div>
                </div>

                <div class="line-step">
                  <div class="line-step-num">2</div>
                  <div class="line-step-content">
                    <div class="fw-bold mb-2">トークで「登録」と送信</div>
                    <div class="border rounded bg-light p-2 text-center fw-bold fs-5 mb-2">登録</div>
                    <div class="small text-muted">まず「登録」の2文字だけを送ってください。連携コードの入力案内が届きます。</div>
                  </div>
                </div>

                <div class="line-step">
                  <div class="line-step-num">3</div>
                  <div class="line-step-content">
                    <div class="fw-bold mb-2">案内が届いたら、連携コードを送信</div>
                    <div class="line-code-box" @click="copyCode">
                      <span class="line-code">{{ lineLinkCode }}</span>
                      <span class="line-code-copy" :class="{ copied: codeCopied }">
                        <i :class="codeCopied ? 'ti ti-check' : 'ti ti-copy'"></i>
                        {{ codeCopied ? 'コピー済' : 'コピー' }}
                      </span>
                    </div>
                    <div class="small text-muted mt-2">コピーした6文字のコードを10分以内に送ってください。時間が過ぎたら、もう一度「登録」と送信してください。</div>
                  </div>
                </div>

                <div class="line-step">
                  <div class="line-step-num">4</div>
                  <div class="line-step-content">
                    <div class="fw-bold">連携完了！</div>
                    <div class="small text-muted mb-2">コード送信後、自動で連携されます。</div>
                    <button class="btn btn-sm btn-outline-success w-100" @click="location.reload()">
                      <i class="ti ti-refresh me-1"></i> ページを再読み込み
                    </button>
                  </div>
                </div>
              </div>

              <div class="line-modal-footer">
                <button class="btn btn-outline-secondary w-100" @click="showLineModal = false">あとで設定する</button>
              </div>
            </div>
          </div>
        </Teleport>

        <!-- 退勤 -->
        <div class="rk-section-header"><i class="ti ti-door-exit"></i> {{ checkoutDeferred ? '当日分の確認・退勤チェック' : '精算の提出' }}</div>
        <p v-if="checkoutDeferred" class="small text-muted">精算の提出は不要です。退勤チェックは任意で、送信の有無で金額は変わりません。金額の確認・記録は経理が後から行います。</p>
        <label for="checkout-business-date" class="form-label small">{{ checkoutDeferred ? '確認する営業日' : '精算する営業日' }}</label>
        <input id="checkout-business-date" v-model="checkoutDate" type="date" class="form-control mb-2" :max="checkoutData?.current_business_date" :disabled="checkoutSaving || showCheckoutModal" @change="loadCheckout">
        <details v-if="checkoutData?.pending_dates?.length" class="small mb-2"><summary class="text-muted">{{ checkoutDeferred ? '未送信' : '未提出' }} {{ checkoutData.pending_dates.length }}日分</summary><button v-for="day in checkoutData.pending_dates" :key="day" class="btn btn-link btn-sm" :disabled="checkoutSaving || showCheckoutModal" @click="checkoutDate = day; loadCheckout()">{{ formatMonthDay(day) }}分</button></details>
        <div v-if="checkoutLoading" class="small text-muted mb-2" role="status">精算内容を読み込み中…</div>
        <div v-if="checkoutLoadError" class="alert alert-danger" role="alert">{{ checkoutLoadError }}</div>
        <div v-if="checkoutData?.is_locked" class="alert alert-warning">{{ checkoutDeferred ? 'この営業日は日給確定済みです。金額の訂正は店舗へ確認してください。' : 'この営業日は日締め済みです。訂正・提出は店舗へ確認してください。' }}</div>

        <div v-if="!checkoutLoading && !checkoutLoadError && checkoutData?.checkout" class="card mb-3">
          <div class="card-body">
            <div class="d-flex justify-content-between align-items-center mb-2">
              <span class="fw-bold"><i class="ti ti-circle-check text-primary"></i> {{ checkoutData.date }}分の{{ checkoutDeferred ? '退勤チェック送信済み' : '精算提出済み' }}</span>
              <span
                class="badge"
                :class="{
                  SUBMITTED: 'badge-unconfirmed',
                  REVIEWED: 'badge-approved',
                  RETURNED: 'bg-danger',
                }[checkoutData.checkout.status]"
              >{{ checkoutStatusLabel(checkoutData.checkout.status) }}</span>
            </div>
            <div class="small text-muted mb-2">送信日時: {{ formatTime(checkoutData.checkout.submitted_at) }}</div>
            <div v-if="checkoutData.checkout.status === 'RETURNED'" class="alert alert-warning py-2 px-3 small mb-2">
              運営から差戻しされました。内容を確認して再提出してください。
              <div v-if="checkoutData.checkout.manager_memo" class="mt-1">「{{ checkoutData.checkout.manager_memo }}」</div>
            </div>
            <button class="btn btn-sm w-100" :class="checkoutIsReadOnly ? 'btn-outline-primary' : 'btn-warning'" :disabled="checkoutData.is_locked && !checkoutIsReadOnly" @click="openCheckoutModal">
              <i :class="checkoutIsReadOnly ? 'ti ti-eye' : 'ti ti-edit'"></i> {{ checkoutIsReadOnly ? (checkoutDeferred ? '退勤チェックを確認' : '精算内容を確認') : '内容を修正して再送する' }}
            </button>
          </div>
        </div>

        <button v-else class="btn btn-primary w-100 mb-3" :disabled="checkoutLoading || !!checkoutLoadError || !checkoutData?.can_submit" @click="openCheckoutModal">
          <i class="ti ti-door-exit"></i> {{ formatMonthDay(checkoutData?.date) }}分の{{ checkoutDeferred ? '当日分と退勤チェックを確認' : '精算を提出' }}
        </button>

        <div v-if="checkoutData?.unrecorded_prior_dates?.length" class="alert alert-warning small">
          過去の精算が未登録です（{{ checkoutData.unrecorded_prior_dates.join('・') }}）。その日の分は、今表示している繰越に入っていません。対象日を選んで提出するか、店舗へ確認してください。
        </div>
        <div v-if="checkoutData?.checkout?.registration_source === 'STORE'" class="alert alert-info small">この日の精算は店舗側で登録済みです。金額の確認・訂正は店舗へご連絡ください。</div>

        <!-- 退勤モーダル -->
        <Teleport to="body">
          <div v-if="showCheckoutModal" class="line-modal-overlay checkout-modal-overlay" @click.self="showCheckoutModal = false">
            <div class="line-modal checkout-modal" style="max-width: 520px;">
              <div class="line-modal-header">
                <span class="fw-bold fs-5"><i class="ti ti-door-exit"></i> {{ checkoutModalDate }}分の{{ checkoutDeferred ? '退勤チェック' : checkoutIsReadOnly ? '精算内容' : '精算提出' }}</span>
                <button class="btn btn-sm btn-light rounded-circle" @click="showCheckoutModal = false" style="width: 32px; height: 32px; padding: 0;">
                  <i class="ti ti-x"></i>
                </button>
              </div>

              <div class="line-modal-body">
                <div v-if="checkoutError" class="alert alert-danger py-2 small">{{ checkoutError }}</div>
                <div v-if="checkoutData?.unrecorded_prior_dates?.length" class="alert alert-warning small">過去の未登録日（{{ checkoutData.unrecorded_prior_dates.join('・') }}）の分は、下の繰越に入っていません。店舗へ確認してください。</div>

                <div v-if="checkoutDeferred" class="bg-light rounded p-3 mb-3">
                  <div class="fw-bold mb-3">当日分だけの精算目安</div>
                  <div class="d-flex justify-content-between gap-2"><span>対象日の報酬</span><strong>{{ formatYen(checkoutCarryover.compensation) }}</strong></div>
                  <div class="d-flex justify-content-between gap-2 mt-2"><span>お客様から受け取った現金</span><strong>{{ formatYen(checkoutData?.cash_sales_total ?? 0) }}</strong></div>
                  <div class="d-flex justify-content-between gap-2 mt-2 border-top pt-2">
                    <span>店へ残す目安</span>
                    <div class="text-end">
                      <strong>{{ formatYen(Math.max(0, Number(checkoutData?.cash_sales_total ?? 0) - checkoutCarryover.compensation)) }}</strong>
                      <div v-if="checkoutCarryover.compensation > Number(checkoutData?.cash_sales_total ?? 0)" class="text-danger fw-bold">
                        現金不足 {{ formatYen(checkoutCarryover.compensation - Number(checkoutData?.cash_sales_total ?? 0)) }}
                      </div>
                    </div>
                  </div>
                  <div v-if="checkoutCarryover.compensation > Number(checkoutData?.cash_sales_total ?? 0)" class="small mt-2">当日分の報酬は、現金預りより {{ formatYen(checkoutCarryover.compensation - Number(checkoutData?.cash_sales_total ?? 0)) }} 多い計算です。受け取り方は店舗へ確認してください。</div>
                  <p class="small text-muted mt-3 mb-0">前回の過不足は含みません。実際に受け取る額・店へ残す額は、これまでどおりLINEで確認してください。退勤チェックは任意で、送信しても金額は確定しません。日給確定前は最新の設定・売上から計算します。</p>
                  <div class="border-top pt-2 mt-3 small">経理が確認した未受取額：<strong>{{ checkoutData?.confirmed_unpaid ? formatYen(checkoutData.confirmed_unpaid.amount) : '未確認' }}</strong><span v-if="checkoutData?.confirmed_unpaid">（{{ checkoutData.confirmed_unpaid.date }}時点）</span><div class="text-muted">この額は当日分へ自動で加算しません。</div></div>
                </div>
                <template v-if="!checkoutDeferred">
                <div v-if="!checkoutIsReadOnly" class="bg-light rounded p-3 mb-3">
                  <div class="fw-bold mb-2">システム上の精算見込み</div>
                  <div class="d-flex justify-content-between gap-2"><span>受け取り額の目安</span><strong>{{ formatYen(checkoutEstimate.taken) }}</strong></div>
                  <div class="d-flex justify-content-between gap-2 mt-2"><span>金庫への投函額の目安</span><strong>{{ formatYen(checkoutEstimate.deposit) }}</strong></div>
                  <div v-if="checkoutEstimate.withdrawal" class="small mt-2">ルーム内の現金から、さらに {{ formatYen(checkoutEstimate.withdrawal) }} を受け取る見込みです。</div>
                  <div class="small text-muted mt-2">受取可能額から、店舗で受け取り済みの金額を除いた全額を受け取る場合の目安です。登録済みの現金オプション代を含みます。未登録の個人オプションやチップは含みません。</div>
                </div>

                <div v-if="!checkoutIsReadOnly" class="mb-3">
                  <label for="checkout-room-cash" class="form-label fw-bold">今回ルームで受け取る金額</label>
                  <div class="small text-muted mb-2">対象日の受取可能額 {{ formatYen(checkoutCarryover.available) }}</div>
                  <div class="input-group">
                    <input id="checkout-room-cash" v-model.number="checkoutForm.room_cash_taken_amount" type="number" min="0" step="1" :max="Math.max(0, checkoutCarryover.available)" class="form-control" placeholder="受け取る金額を入力" aria-describedby="checkout-room-cash-help" :aria-invalid="checkoutForm.room_cash_taken_amount !== '' && !checkoutHasValidAmount" />
                    <span class="input-group-text">円</span>
                  </div>
                  <button type="button" class="btn btn-outline-secondary btn-sm mt-2" @click="checkoutForm.room_cash_taken_amount = 0">今回は受け取らない（0円）</button>
                  <div id="checkout-room-cash-help" class="form-text">ルーム内の現金から、実際に受け取る金額を入力してください。受け取らなかった分は、次回以降に受け取れます。</div>
                </div>

                <div v-if="checkoutHasValidAmount" class="border border-primary rounded p-3 mb-3" role="status" aria-live="polite">
                  <div class="small text-muted">金庫へ投函する金額</div>
                  <div class="fs-2 fw-bold text-primary">{{ formatYen(checkoutDeposit.deposit) }}</div>
                  <div class="small mt-2">お客様から受け取った現金 {{ formatYen(checkoutDeposit.cash) }} − 今回ルームで受け取る報酬 {{ formatYen(checkoutDeposit.taken ?? checkoutCarryover.roomCash) }}</div>
                  <div v-if="checkoutDeposit.withdrawal" class="small mt-2">投函は不要です。報酬の不足分 {{ formatYen(checkoutDeposit.withdrawal) }} をルーム内の現金から受け取る計算です。実際の残金を確認してください。</div>
                  <div class="small text-muted mt-2">現金払いのオプション代を含みます。個人のチップなど、Roominkに登録していないお金は含みません。</div>
                  <div class="small text-muted">{{ checkoutIsReadOnly && checkoutData?.checkout?.envelope_submission ? '精算提出時点の記録です。提出後に訂正された内容とは異なる場合があります。' : checkoutIsReadOnly ? '提出時の投函額は記録されていません。現在の予約記録から計算した参考値です。' : '現在の予約記録と、入力した受取額から計算しています。' }}</div>
                </div>
                <div v-else class="bg-light rounded p-3 mb-3 small" role="status" aria-live="polite">{{ checkoutForm.room_cash_taken_amount === '' ? '受け取る金額を入力すると、金庫へ投函する金額が表示されます。' : '受取可能額の範囲内で、0円以上の整数を入力してください。' }}</div>

                <div v-if="checkoutHasValidAmount" class="bg-light rounded p-3 mb-3">
                  <div class="small text-muted mb-1">対象日の受取可能額</div>
                  <div class="fs-2 fw-bold text-primary">{{ formatYen(checkoutCarryover.available) }}</div>
                  <div class="d-flex justify-content-between align-items-end border-top mt-3 pt-3">
                    <span class="small text-muted">受け取り状況</span>
                    <strong class="fs-5 text-end" :class="checkoutBalance.tone" role="status" aria-live="polite">{{ checkoutBalance.label }}{{ checkoutBalance.amount.toLocaleString('ja-JP') }}円</strong>
                  </div>
                  <div v-if="checkoutBalance.isShortage" class="text-muted mt-2" style="font-size: .75rem;">不足分は次回以降に受け取れます。今日の受け取りを希望する場合は、運営に相談してください。</div>
                  <div v-else-if="checkoutCarryover.closing < 0" class="text-muted mt-2" style="font-size: .75rem;">金額を確認し、運営に相談してください。</div>
                </div>

                </template>
                <div v-if="checkoutData?.sales_items?.length" class="mb-3">
                  <button type="button" class="btn btn-outline-secondary btn-sm w-100 d-flex align-items-center justify-content-between" @click="showCheckoutSales = !showCheckoutSales">
                    <span><i class="ti ti-list-details"></i> 対象日の売上一覧（{{ checkoutData.sales_items.length }}件）</span>
                    <i :class="showCheckoutSales ? 'ti ti-chevron-up' : 'ti ti-chevron-down'"></i>
                  </button>
                  <div v-if="showCheckoutSales" class="d-flex gap-2 overflow-auto pt-2 pb-1" aria-label="本日の売上一覧">
                    <div v-for="sale in checkoutData.sales_items" :key="sale.id" class="border rounded p-2 flex-shrink-0" style="width: 210px;">
                      <div class="d-flex justify-content-between small mb-1">
                        <strong>{{ sale.start_time }}</strong>
                        <span class="text-muted">{{ sale.room_name }}</span>
                      </div>
                      <div class="small text-truncate">{{ sale.course_name }}</div>
                      <div v-if="sale.option_names?.length" class="small text-muted text-truncate">{{ sale.option_names.join(' / ') }}</div>
                      <div class="d-flex justify-content-between align-items-end mt-2">
                        <span class="small text-muted">{{ sale.payment_method_label }}</span>
                        <strong>{{ formatYen(sale.total_price) }}</strong>
                      </div>
                    </div>
                  </div>
                </div>

                <div v-if="!checkoutDeferred && checkoutHasValidAmount" class="mb-3">
                  <button type="button" class="btn btn-outline-secondary btn-sm w-100 d-flex align-items-center justify-content-between" @click="showCheckoutCalculation = !showCheckoutCalculation">
                    <span><i class="ti ti-calculator"></i> 売上・精算の計算を見る</span>
                    <i :class="showCheckoutCalculation ? 'ti ti-chevron-up' : 'ti ti-chevron-down'"></i>
                  </button>
                  <div v-if="showCheckoutCalculation" class="border rounded p-3 mt-2 small">
                    <div class="d-flex justify-content-between"><span>対象日の売上</span><strong>{{ formatYen(checkoutData?.total_sales ?? 0) }}</strong></div>
                    <div class="text-muted py-1"><i class="ti ti-arrow-down"></i></div>
                    <div class="d-flex justify-content-between"><span>対象日の報酬</span><strong>{{ formatYen(checkoutCarryover.compensation) }}</strong></div>
                    <div class="d-flex justify-content-between"><span>前回からの繰越</span><strong>+{{ formatYen(checkoutCarryover.opening) }}</strong></div>
                    <div class="d-flex justify-content-between border-top mt-2 pt-2"><span class="fw-bold">対象日の受取可能額</span><strong class="text-primary">{{ formatYen(checkoutCarryover.available) }}</strong></div>
                    <div class="d-flex justify-content-between mt-2"><span>今回ルームで受け取る額</span><strong>-{{ formatYen(checkoutCarryover.roomCash) }}</strong></div>
                    <div v-if="checkoutCarryover.officeCash" class="d-flex justify-content-between"><span>事務所で受け取った額</span><strong>-{{ formatYen(checkoutCarryover.officeCash) }}</strong></div>
                    <div class="d-flex justify-content-between border-top mt-2 pt-2"><span class="fw-bold">受け取り状況</span><strong :class="checkoutBalance.tone">{{ checkoutBalance.label }}{{ checkoutBalance.amount.toLocaleString('ja-JP') }}円</strong></div>
                  </div>
                </div>

                <div v-if="!checkoutDeferred" class="mb-3">
                  <button type="button" class="btn btn-outline-secondary btn-sm w-100 d-flex align-items-center justify-content-between" @click="showReceiptHistory = !showReceiptHistory">
                    <span><i class="ti ti-receipt"></i> 事務所で受け取った履歴を見る</span>
                    <i :class="showReceiptHistory ? 'ti ti-chevron-up' : 'ti ti-chevron-down'"></i>
                  </button>
                  <div v-if="showReceiptHistory" class="border rounded p-3 mt-2 small">
                    <template v-if="checkoutData?.receipt_history?.length">
                      <div v-for="receipt in checkoutData.receipt_history" :key="receipt.id" class="d-flex justify-content-between align-items-center py-2 border-bottom">
                        <span>{{ formatMonthDay(receipt.received_on) }}　事務所で受け取りました</span>
                        <strong>{{ formatYen(receipt.amount) }}</strong>
                      </div>
                    </template>
                    <div v-else class="text-muted">事務所で受け取った履歴はまだありません。</div>
                  </div>
                </div>

                <!-- 読み取り専用表示（提出済み・確認済み） -->
                <template v-if="checkoutIsReadOnly">
                  <div class="mb-2">
                    <div class="small text-muted mb-1">チェックリスト</div>
                    <div v-for="item in CHECKLIST_ITEMS" :key="item.key" class="small">
                      <i class="ti" :class="checkoutData.checkout.checklist_json?.[item.key] ? 'ti-square-check text-success' : 'ti-square text-muted'"></i>
                      {{ item.label }}
                    </div>
                  </div>
                  <div class="mb-2">
                    <div class="small text-muted mb-1">メモ</div>
                    <div class="bg-light p-2 rounded small">{{ checkoutData.checkout.cast_memo || 'なし' }}</div>
                  </div>
                  <div v-if="checkoutData.checkout.manager_memo" class="mb-2">
                    <div class="small text-muted mb-1">運営からのメモ</div>
                    <div class="bg-light p-2 rounded small">{{ checkoutData.checkout.manager_memo }}</div>
                  </div>
                </template>

                <!-- 入力フォーム（未提出 or 差戻し後） -->
                <template v-else>
                  <div class="mb-3">
                    <label class="form-label small fw-bold">退勤チェック <span class="text-danger">（すべて確認してください）</span></label>
                    <div v-for="item in CHECKLIST_ITEMS" :key="item.key" class="form-check">
                      <input
                        v-model="checkoutForm.checklist_json[item.key]"
                        type="checkbox"
                        class="form-check-input"
                        :id="'chk-' + item.key"
                      />
                      <label class="form-check-label small" :for="'chk-' + item.key">{{ item.label }}</label>
                    </div>
                  </div>
                  <div class="mb-2">
                    <label class="form-label small fw-bold">メモ（任意）</label>
                    <textarea v-model="checkoutForm.cast_memo" class="form-control" rows="3" placeholder="運営への連絡事項があれば入力してください"></textarea>
                  </div>
                </template>
              </div>

              <div class="line-modal-footer">
                <button
                  v-if="!checkoutIsReadOnly"
                  class="btn w-100"
                  :class="checkoutReadyToSubmit ? 'btn-primary' : 'btn-outline-secondary'"
                  :disabled="checkoutSaving || !checkoutReadyToSubmit"
                  @click="submitCheckout"
                >{{ checkoutSaving ? '送信中...' : checkoutDeferred ? '退勤チェックを送信する（任意）' : '精算を提出する' }}</button>
                <div v-if="!checkoutIsReadOnly && !checkoutReadyToSubmit" class="small text-muted text-center mt-2">{{ checkoutDeferred ? '退勤チェックをすべて完了すると送信できます。金額入力は不要です。' : '受取額の入力と退勤チェックをすべて完了すると送信できます。' }}</div>
                <button v-if="checkoutIsReadOnly" class="btn btn-outline-secondary w-100" @click="showCheckoutModal = false">閉じる</button>
              </div>
            </div>
          </div>
        </Teleport>

        <!-- 注意事項 -->
        <div class="card mb-3">
          <button class="card-header btn btn-link w-100 text-start d-flex justify-content-between align-items-center" data-bs-toggle="collapse" data-bs-target="#castNotes" aria-expanded="false">
            <span><i class="ti ti-info-circle"></i> 注意事項</span>
            <i class="ti ti-chevron-down"></i>
          </button>
          <div class="collapse" id="castNotes">
            <div class="card-body">
              <ul class="mb-0 ps-3">
                <li>予約内容を確認したら「確認する」ボタンを押してください</li>
                <li>予約開始15分前までに準備を完了してください</li>
                <li>遅刻やキャンセルの連絡があった場合は、すぐに運営に報告してください</li>
                <li>顧客情報は絶対に外部に漏らさないでください</li>
              </ul>
            </div>
          </div>
        </div>

        <a href="tel:03-1234-5678" class="card text-decoration-none text-reset mb-4 mt-4">
          <div class="card-body d-flex align-items-center gap-3">
            <div class="flex-shrink-0">
              <div class="rounded-circle d-flex align-items-center justify-content-center bg-light" style="width: 44px; height: 44px;">
                <i class="ti ti-phone" style="color: var(--rk-primary); font-size: 22px;"></i>
              </div>
            </div>
            <div class="flex-grow-1">
              <div class="fw-bold mb-1">困ったときは運営へ</div>
              <div class="small text-muted">タップして電話する<i class="ti ti-chevron-right text-muted"></i>
              </div>
            </div>
          </div>
        </a>

        <!-- フッターメッセージ -->
        <div class="text-center mb-5">
          <p class="text-muted" style="font-size: 0.8125rem;">本日もよろしくお願いします！</p>
        </div>

      </template>
  </LayoutCast>
</template>

<style scoped>
.ca-home-next { display: grid; gap: 3px; margin-top: 7px; }
.ca-home-next__date { color: #517268; font-size: .76rem; font-weight: 800; }
.ca-home-next__time { color: #20302d; font-size: 1.12rem; font-weight: 800; line-height: 1.35; }
.ca-home-next__time i, .ca-home-next__room i { color: #16836f; }
.ca-home-next__room { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; color: #31453d; font-size: .86rem; font-weight: 700; }
.ca-home-next__address { color: #65736e; font-size: .71rem; line-height: 1.4; }
.ca-home-next__confirmed { display: inline-flex; align-items: center; gap: 3px; width: fit-content; margin-top: 3px; padding: 3px 7px; border-radius: 5px; background: #edf6f1; color: #36735d; font-size: .7rem; font-weight: 700; }
.ca-home-map { display: inline-flex; align-items: center; gap: 3px; padding: 3px 9px; border: 1px solid #cce3d9; border-radius: 999px; color: #147866; font-size: .73rem; font-weight: 800; text-decoration: none; }
.ca-home-map:hover { background: #e9f5f0; }
.ca-home-map:focus-visible { outline: 2px solid #147866; outline-offset: 2px; }
.ca-shift-prompt { padding: 13px 14px; border: 1px solid #cfe4d8; border-radius: 11px; background: #f5faf7; }
.ca-shift-prompt__title { margin-bottom: 10px; color: #265746; font-size: .88rem; font-weight: 800; }
.ca-shift-prompt__hint { margin-top: 8px; color: #5e7065; font-size: .72rem; line-height: 1.45; }
.ca-bookings-heading { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.ca-bookings-count { display: inline-flex; align-items: center; gap: 8px; color: #3e5950; font-size: .78rem; font-weight: 800; white-space: nowrap; }
.ca-bookings-unconfirmed { color: #b72d32; }
.ca-booking-card { border-color: #e0eae5; border-radius: 14px; overflow: hidden; }
.ca-booking-card__body { padding: 15px; }
.ca-booking-card__header { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.ca-booking-card__time { color: #183a31; font-size: clamp(1.55rem, 5vw, 1.95rem); font-weight: 800; letter-spacing: -.035em; line-height: 1.15; white-space: nowrap; }
.ca-booking-card__confirm { flex: 0 0 auto; min-height: 40px; padding: 6px 10px; font-size: .76rem; font-weight: 700; white-space: nowrap; }
.ca-booking-card__status { flex: 0 0 auto; }
.ca-booking-card__primary { display: flex; flex-wrap: wrap; gap: 4px 15px; margin-top: 12px; }
.ca-booking-card__primary > div { display: flex; align-items: center; gap: 6px; min-width: 0; color: #4d6258; font-size: .82rem; overflow-wrap: anywhere; }
.ca-booking-card__primary strong { font-weight: 700; }
.ca-booking-card__primary i, .ca-booking-card__details i { flex: 0 0 auto; color: #238674; }
.ca-booking-card__disclosure { display: flex; align-items: center; gap: 6px; width: 100%; min-height: 40px; margin: 9px 0 0; padding: 7px 10px; border: 0; border-radius: 8px; background: #f4f8f6; color: #356e5e; font-size: .78rem; font-weight: 700; text-align: left; }
.ca-booking-card__disclosure.is-open { border-radius: 8px 8px 0 0; background: #eef6f1; }
.ca-booking-card__disclosure-label { display: inline-flex; align-items: center; gap: 4px; white-space: nowrap; }
.ca-booking-card__disclosure:focus-visible { outline: 2px solid #147866; outline-offset: 2px; }
.ca-booking-card__memo-flag { margin-left: auto; padding: 2px 6px; border-radius: 4px; background: #fff1c8; color: #8c5c00; font-size: .7rem; white-space: nowrap; }
.ca-booking-card__details { display: grid; gap: 8px; margin-bottom: 4px; padding: 11px; border-radius: 0 0 8px 8px; background: #eef6f1; color: #44584e; font-size: .81rem; line-height: 1.5; overflow-wrap: anywhere; }
.ca-booking-card__actions { display: flex; justify-content: flex-end; margin-top: 8px; }
.ca-booking-card__step { min-height: 40px; font-weight: 700; }
.ca-info-tabs { display: grid; grid-template-columns: 1.5fr 1fr .8fr; gap: 3px; margin: 18px 0 12px; padding: 4px; border: 1px solid #dbe9e2; border-radius: 12px; background: #f0f6f3; }
.ca-info-tabs button { min-width: 0; padding: 9px 4px; border: 0; border-radius: 9px; background: transparent; color: #62766d; font-size: .8rem; font-weight: 800; white-space: nowrap; }
.ca-info-tabs button.is-active { background: #fff; color: #146f61; box-shadow: 0 1px 4px rgba(25, 73, 58, .1); }
.ca-info-tabs button:focus-visible { outline: 2px solid #147866; outline-offset: -2px; }
.ca-info-panel { min-height: 140px; }
.line-modal-overlay {
  position: fixed;
  inset: var(--staging-banner-height, 0px) 0 0 0;
  z-index: 9999;
  background: rgba(0, 0, 0, 0.5);
  display: flex;
  align-items: flex-end;
  justify-content: center;
  padding: 0;
}
.line-modal {
  background: #fff;
  border-radius: 20px 20px 0 0;
  width: 100%;
  max-width: 480px;
  max-height: 90vh;
  overflow-y: auto;
  animation: slideUp 0.25s ease-out;
}
.checkout-modal-overlay {
  align-items: center;
  padding: 16px;
}
.checkout-modal {
  display: flex;
  flex-direction: column;
  border-radius: 20px;
  max-height: calc(100vh - 32px - var(--staging-banner-height, 0px));
  max-height: calc(100dvh - 32px - var(--staging-banner-height, 0px));
  overflow: hidden;
  animation: checkoutModalIn 0.2s ease-out;
}
.checkout-modal .line-modal-header,
.checkout-modal .line-modal-footer { flex-shrink: 0; }
.checkout-modal .line-modal-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
}
@keyframes slideUp {
  from { transform: translateY(100%); }
  to { transform: translateY(0); }
}
@keyframes checkoutModalIn {
  from { opacity: 0; transform: translateY(12px); }
  to { opacity: 1; transform: translateY(0); }
}
.line-modal-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 20px 20px 12px;
  border-bottom: 1px solid #eee;
}
.line-modal-body {
  padding: 20px;
}
.line-modal-footer {
  padding: 12px 20px 24px;
}
.line-step {
  display: flex;
  gap: 12px;
  margin-bottom: 20px;
}
.line-step-num {
  flex-shrink: 0;
  width: 28px;
  height: 28px;
  border-radius: 50%;
  background: #06C755;
  color: #fff;
  display: flex;
  align-items: center;
  justify-content: center;
  font-weight: bold;
  font-size: 14px;
}
.line-step-content {
  flex: 1;
  min-width: 0;
}
.line-code-box {
  display: flex;
  align-items: center;
  justify-content: space-between;
  background: #f5f5f5;
  border: 2px dashed #ccc;
  border-radius: 10px;
  padding: 12px 16px;
  cursor: pointer;
  transition: border-color 0.2s;
}
.line-code-box:active {
  border-color: #06C755;
}
.line-code {
  font-family: monospace;
  font-size: 1.5rem;
  font-weight: bold;
  letter-spacing: 4px;
}
.line-code-copy {
  font-size: 0.75rem;
  color: #888;
  display: flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
}
.line-code-copy.copied {
  color: #06C755;
}
.note-content {
  line-height: 1.75;
  overflow-wrap: anywhere;
}
.note-content :deep(> *:first-child) { margin-top: 0; }
.note-content :deep(> *:last-child) { margin-bottom: 0; }
.note-content :deep(h2) { margin: 1.2em 0 .55em; font-size: 1.42rem; }
.note-content :deep(h3) { margin: 1.1em 0 .5em; font-size: 1.16rem; }
.note-content :deep(blockquote) {
  margin: 1em 0;
  padding: .2em 1em;
  border-left: 4px solid #2d9c8f;
  color: #56606d;
}
.note-content :deep(a) { color: #0d6efd; text-decoration: underline; }
.note-content :deep(img) {
  display: block;
  width: auto;
  max-width: 100%;
  max-height: 70vh;
  margin: 14px auto;
  border-radius: 10px;
  object-fit: contain;
  cursor: zoom-in;
}
.note-image-overlay {
  align-items: center;
  padding: 18px;
  background: rgba(0, 0, 0, .9);
}
.note-image-overlay > img {
  max-width: 100%;
  max-height: 88vh;
  object-fit: contain;
}
.note-image-close {
  position: fixed;
  top: calc(18px + var(--staging-banner-height, 0px));
  right: 18px;
  width: 42px;
  height: 42px;
  border: 0;
  border-radius: 50%;
  background: rgba(255, 255, 255, .92);
  font-size: 1.3rem;
}
</style>
