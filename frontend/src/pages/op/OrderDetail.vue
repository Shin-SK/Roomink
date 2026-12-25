<script setup>
import { bookingMessage } from '../../bookingMessage.js'
import { ref, computed, onMounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import LayoutOperator from '../../components/LayoutOperator.vue'
import AttentionMemo from '../../components/AttentionMemo.vue'
import OrderForm from '../../components/OrderForm.vue'
import { api } from '../../api.js'
import { getAuthRole } from '../../router.js'

const props = defineProps({
  id: { type: [String, Number], required: true },
})

const router = useRouter()
const order = ref(null)
const loading = ref(true)
const error = ref('')
const contactPhone = ref('')
const contactPhoneLoading = ref(false)
const contactPhoneError = ref('')
watch([() => props.id, () => order.value?.customer], async ([orderId, customerId], previous, onCleanup) => {
  let active = true
  onCleanup(() => { active = false })
  contactPhone.value = ''
  contactPhoneError.value = ''
  contactPhoneLoading.value = false
  if (!customerId || String(order.value?.id) !== String(orderId)) return
  contactPhoneLoading.value = true
  try {
    const customer = await api.getCustomer(customerId)
    if (active) contactPhone.value = customer.phone || ''
  } catch {
    if (active) contactPhoneError.value = '電話番号を取得できませんでした'
  } finally {
    if (active) contactPhoneLoading.value = false
  }
})
const customerContext = ref(null)
const customerContextLoading = ref(false)
const customerContextError = ref('')
const historyCustomerId = computed(() => order.value?.service_recipient_customer || order.value?.customer || '')
watch([() => props.id, historyCustomerId], async ([orderId, customerId], _previous, onCleanup) => {
  let active = true
  onCleanup(() => { active = false })
  customerContext.value = null
  customerContextError.value = ''
  customerContextLoading.value = false
  if (!customerId || String(order.value?.id) !== String(orderId) || typeof api.getCustomerReservationContext !== 'function') return
  customerContextLoading.value = true
  try {
    const data = await api.getCustomerReservationContext(customerId, { excludeOrderId: orderId })
    if (active) customerContext.value = data
  } catch (e) {
    if (active) customerContextError.value = e?.message || '利用履歴と注意事項を確認できませんでした。'
  } finally {
    if (active) customerContextLoading.value = false
  }
})

const orderCastHistory = computed(() => {
  if (!order.value || order.value.is_free_pending || !order.value.cast) return null
  return (customerContext.value?.cast_history || [])
    .find(row => Number(row.cast_id) === Number(order.value.cast)) || null
})
const isOrderCastNg = computed(() => {
  if (!order.value || order.value.is_free_pending || !order.value.cast) return false
  return (customerContext.value?.restrictions?.ng_casts || [])
    .some(item => Number(item.id) === Number(order.value.cast))
})
const hasCustomerAttention = computed(() => {
  const restrictions = customerContext.value?.restrictions
  return Boolean(
    customerContext.value?.staff_memo
    || customerContext.value?.attention_memo
    || restrictions?.store_ng
    || restrictions?.individual_cast_ng
    || restrictions?.online_booking_ng
  )
})
const acting = ref(false)
const paymentMethodSaving = ref(false)
const paymentMethodError = ref('')
const cancellationCheckout = ref(null)
const cashReviewChoice = ref('')
const cancellationCashAmount = ref(0)
const cancellationCashReason = ref('')
const cancellationError = ref('')
const showCashReview = ref(false)
const mode = ref('confirm') // 'confirm' | 'edit'
const isManager = computed(() => getAuthRole() === 'manager')

// 実利用者アカウントの手動紐付け（managerのみ）
const recipientCustomers = ref([])
const recipientSearch = ref('')
const selectedRecipientCustomer = ref('')
const recipientLinking = ref(false)
const recipientLinkError = ref('')

const recipientCandidates = computed(() => {
  const query = recipientSearch.value.trim().toLowerCase()
  const items = query
    ? recipientCustomers.value.filter((customer) => (
      `${customer.display_name || ''} ${customer.phone || ''}`.toLowerCase().includes(query)
    ))
    : recipientCustomers.value
  return items.slice(0, 100)
})

const paymentFeeRates = ref({ card_fee_rate: 10, paypay_fee_rate: 5 })
function correctionChanges(item) {
  const labels = {
    course_id: 'コース', nomination_fee_id: '指名', option_ids: 'オプション',
    extension_duration: '延長', discount_id: '割引', payment_method: '支払い方法',
    card_include_options: 'オプション代の支払い', cast_id: '担当', start: '日時',
    end: '終了時刻', room_id: 'ルーム', medium_id: '媒体', notes_digest: '備考・実利用者名',
    timeline_status: '対応状況',
  }
  return Object.entries(labels)
    .filter(([key]) => JSON.stringify(item.before[key]) !== JSON.stringify(item.after[key]))
    .map(([, label]) => label).join('・')
}

// SMS送信履歴（表示のみ。再送信は行わない）
const smsLogs = ref([])
const smsLogsLoading = ref(true)
const smsLogsError = ref('')
const expandedSmsIds = ref([])
const guidance = ref(null)
const guidanceLoading = ref(false)
const guidanceError = ref('')
const copyNotice = ref('')
const bookingNotice = ref('')
const manualMessage = ref('')
const copyingBooking = ref(false)
watch(order, () => { manualMessage.value = ''; bookingNotice.value = '' })

async function copyBooking() {
  const id = props.id
  copyingBooking.value = true
  manualMessage.value = ''
  bookingNotice.value = ''
  try {
    const latest = await api.getOrder(id)
    if (id !== props.id) return
    if (latest.status !== 'CONFIRMED' || latest.cast !== order.value.cast) {
      bookingNotice.value = '予約状況または担当が変わりました。画面を再読み込みしてください。'
      return
    }
    const message = bookingMessage(latest.start)
    try {
      await navigator.clipboard.writeText(message)
      bookingNotice.value = message.split('\n').at(-1) + ' の連絡文をコピーしました。LINEで送信してください。'
    } catch {
      manualMessage.value = message
      bookingNotice.value = '下の文章を選択してコピーしてください。'
    }
  } catch (e) {
    bookingNotice.value = e.message
  } finally {
    copyingBooking.value = false
  }
}
watch(order, () => { guidance.value = null; copyNotice.value = '' })

async function loadGuidance() {
  guidanceLoading.value = true
  guidanceError.value = ''
  guidance.value = null
  copyNotice.value = ''
  try { guidance.value = await api.getOrderGuidance(props.id) }
  catch (e) { guidanceError.value = e.message }
  finally { guidanceLoading.value = false }
}

async function copyGuidance(kind) {
  copyNotice.value = ''
  try {
    await navigator.clipboard.writeText(guidance.value[kind])
    copyNotice.value = 'コピーしました。送信先と内容を確認してお送りください。'
  } catch (_) {
    const field = document.getElementById(`guidance-${kind}`)
    field?.focus()
    field?.select()
    copyNotice.value = '自動コピーできませんでした。選択された文章を手動でコピーしてください。'
  }
}

function smsDeliveryLabel(log) {
  if (log.delivered_at || log.provider_status === 'delivered') return '配達済み'
  if (log.status === 'SENT') return '送信受付済み・配達未確認'
  return log.status_label
}
const cardSmsActing = ref(false)
const timelineStatusSaving = ref(false)
const timelineStatusError = ref('')

const timelineStatusOptions = [
  { value: 'AUTO', label: '自動表示', color: '#2a9d8f' },
  { value: 'SMS_SENT', label: 'SMS送信済み', color: '#dc2626' },
  { value: 'SMS_CONFIRMED', label: 'SMS確認済み', color: '#eab308' },
  { value: 'CARD_PAID', label: 'カード決済済み', color: '#16a34a' },
]

const smsStatusCls = {
  SENT: 'bg-success',
  FAILED: 'bg-danger',
  SKIPPED: 'bg-secondary',
  PENDING: 'bg-warning text-dark',
  DUMMY: 'bg-info text-dark',
  CONFIG_MISSING: 'bg-warning text-dark',
}

const canRetryBookingSms = computed(() => {
  if (!order.value || !['REQUESTED', 'CONFIRMED'].includes(order.value.status)) return false
  const type = order.value.status === 'REQUESTED' ? 'OTHER'
    : order.value.payment_method === 'CARD'
      ? (order.value.card_payment_confirmed_at ? 'CARD_PAYMENT_CONFIRMED' : 'CARD_PAYMENT_REQUEST')
      : 'RESERVATION_CONFIRMATION'
  const logs = smsLogs.value.filter(log => log.template_type === type)
  return logs.length > 0 && !logs.some(log => ['SENT', 'DUMMY', 'PENDING'].includes(log.status))
})

async function retryBookingSms() {
  if (!confirm('失敗したSMSを再送しますか？')) return
  acting.value = true
  try {
    order.value = await api.retryBookingSms(props.id)
    await fetchSmsLogs()
  } catch (e) { alert(e.message) } finally { acting.value = false }
}

const statusMap = {
  REQUESTED: { text: '仮予約・店舗確認待ち', cls: 'badge-pending' },
  CONFIRMED: { text: '確定済', cls: 'badge-approved' },
  IN_PROGRESS: { text: '施術中', cls: 'badge-approved' },
  PENDING_FINALIZE: { text: '会計待ち', cls: 'badge-attention' },
  DONE: { text: '完了', cls: 'badge-approved' },
  CANCELLED: { text: 'キャンセル', cls: 'badge-banned' },
}

const displayStatus = computed(() => {
  if (!order.value) return statusMap.REQUESTED
  if (order.value.customer_reservation_state === 'PAYMENT_REQUIRED') {
    return { text: '仮予約・カード決済待ち', cls: 'badge-attention' }
  }
  if (order.value.status === 'CONFIRMED' && order.value.is_unconfirmed) {
    return { text: 'キャスト確認待ち', cls: 'badge-attention' }
  }
  return statusMap[order.value.status] || { text: order.value.status, cls: 'bg-secondary' }
})

const canModify = computed(() => order.value?.can_modify !== false)
const canConfirm = computed(() => canModify.value && order.value?.status === 'REQUESTED' && !order.value?.is_free_pending)
const canCancel = computed(() =>
  canModify.value && order.value && order.value.status !== 'CANCELLED'
  && (order.value.status !== 'DONE' || order.value.can_correct_accounting)
)
const canDone = computed(() =>
  canModify.value
  && order.value
  && order.value.customer_reservation_state !== 'PAYMENT_REQUIRED'
  && ['CONFIRMED', 'IN_PROGRESS', 'PENDING_FINALIZE'].includes(order.value.status)
)
// 「次へ進める」ボタンのラベル：確定/施術中→施術終了、会計待ち→会計確定
const doneLabel = computed(() => {
  const s = order.value?.status
  if (s === 'PENDING_FINALIZE') return '会計確定'
  return '施術終了'
})
// キャンセルボタン文言：会計待ち以降は「取消」、それ以前は「キャンセル」
const cancelLabel = computed(() => {
  const s = order.value?.status
  if (['PENDING_FINALIZE', 'DONE'].includes(s)) return '会計取消'
  return 'キャンセル'
})
const canEdit = computed(() =>
  canModify.value && order.value && !['DONE', 'CANCELLED'].includes(order.value.status)
)

const isCardPayment = computed(() => order.value?.payment_method === 'CARD')
const isPayPayPayment = computed(() => order.value?.payment_method === 'PAYPAY')
const cardFeeRate = computed(() => Number(paymentFeeRates.value.card_fee_rate) || 0)
const payPayFeeRate = computed(() => Number(paymentFeeRates.value.paypay_fee_rate) || 0)
const cardCashDue = computed(() => {
  if (!isCardPayment.value || order.value?.card_include_options) return 0
  return Math.min(order.value?.options_price || 0, order.value?.total_price || 0)
})
const cardChargeBase = computed(() => Math.max(0, (order.value?.total_price || 0) - cardCashDue.value))
const cardFee = computed(() => {
  if (!isCardPayment.value || !order.value) return 0
  return Math.round(cardChargeBase.value * cardFeeRate.value / 100)
})
const cardTotal = computed(() => cardChargeBase.value + cardFee.value)
const payPayFee = computed(() => {
  if (!isPayPayPayment.value || !order.value) return 0
  return Math.round((order.value.total_price || 0) * payPayFeeRate.value / 100)
})
const payPayTotal = computed(() => (order.value?.total_price || 0) + payPayFee.value)
const cardPaymentCompletedSmsSent = computed(() => smsLogs.value.some(log => (
  log.template_type === 'CARD_PAYMENT_CONFIRMED' && ['SENT', 'DUMMY'].includes(log.status)
)))
const canOperateCardPayment = computed(() => (
  canModify.value
  && isCardPayment.value
  && order.value
  && !['REQUESTED', 'CANCELLED', 'DONE'].includes(order.value.status)
))

onMounted(async () => {
  try {
    const [o, feeData] = await Promise.all([
      api.getOrder(props.id),
      api.getPaymentFeeSettings().catch(() => paymentFeeRates.value),
    ])
    order.value = o
    paymentFeeRates.value = {
      card_fee_rate: Number(feeData?.card_fee_rate ?? 10),
      paypay_fee_rate: Number(feeData?.paypay_fee_rate ?? 5),
    }
    selectedRecipientCustomer.value = o.service_recipient_customer || ''
    if (isManager.value) {
      try {
        const customers = await api.getCustomers()
        recipientCustomers.value = Array.isArray(customers) ? customers : []
      } catch (e) {
        recipientLinkError.value = e.message || '顧客一覧を取得できませんでした'
      }
    }
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
  fetchSmsLogs()
})

async function fetchSmsLogs() {
  smsLogsLoading.value = true
  smsLogsError.value = ''
  try {
    const list = await api.getOrderSmsLogs(props.id)
    smsLogs.value = Array.isArray(list) ? list : []
  } catch (e) {
    smsLogsError.value = e.message || 'SMS送信履歴の取得に失敗しました'
    smsLogs.value = []
  } finally {
    smsLogsLoading.value = false
  }
}

function toggleSmsBody(id) {
  const i = expandedSmsIds.value.indexOf(id)
  if (i === -1) expandedSmsIds.value.push(id)
  else expandedSmsIds.value.splice(i, 1)
}

function isSmsExpanded(id) {
  return expandedSmsIds.value.includes(id)
}

function smsBodyPreview(body) {
  const s = (body || '').replace(/\n/g, ' ')
  return s.length > 40 ? `${s.slice(0, 40)}…` : s
}

function openEdit() {
  mode.value = 'edit'
}

function closeEdit() {
  mode.value = 'confirm'
}

function onOrderUpdated({ order: updated }) {
  order.value = updated
  mode.value = 'confirm'
}

async function doConfirm() {
  if (!confirm(order.value.payment_method === 'CARD' ? '予約内容を確認しましたか？\nお客様へカード決済案内のSMSを送信します。入金確認後に本予約となります。' : '割引・金額・日時を確認しましたか？\n予約を確定し、お客様へ案内SMSを送信します。')) return
  acting.value = true
  try {
    order.value = await api.confirmOrder(props.id)
    // 「確定済」表示を一瞬見せてからダッシュボードへ戻す
    setTimeout(() => router.push('/op/dashboard'), 1200)
  } catch (e) {
    alert(e.message)
    acting.value = false
  }
}

async function doCancel() {
  if (order.value?.status === 'DONE') {
    acting.value = true
    try {
      const data = await api.getCancellationCheckout(props.id)
      if (data.checkout) {
        cancellationCheckout.value = data.checkout
        cashReviewChoice.value = ''
        cancellationCashAmount.value = data.checkout.room_cash_taken_amount
        cancellationCashReason.value = ''
        cancellationError.value = ''
        showCashReview.value = true
        return
      }
    } catch (e) { alert(e.message); return }
    finally { acting.value = false }
  }
  const label = cancelLabel.value
  const message = order.value?.status === 'DONE'
    ? '終了済みの予約を取り消しますか？売上・報酬の集計から除外されます。実際の返金や現金の受け渡しは別途確認してください。'
    : `この予約を「${label}」にしますか？`
  if (!confirm(message)) return
  acting.value = true
  try {
    order.value = await api.cancelOrder(props.id, { expected_updated_at: order.value.updated_at })
  } catch (e) {
    alert(e.message)
  } finally {
    acting.value = false
  }
}

async function confirmCashReviewCancellation() {
  if (acting.value || !cashReviewChoice.value) return
  acting.value = true
  cancellationError.value = ''
  const review = { action: cashReviewChoice.value, expected_updated_at: cancellationCheckout.value.expected_updated_at }
  if (review.action === 'correct') {
    review.room_cash_taken_amount = cancellationCashAmount.value
    review.reason = cancellationCashReason.value
  }
  try {
    order.value = await api.cancelOrder(props.id, { expected_updated_at: order.value.updated_at, checkout_cash_review: review })
    showCashReview.value = false
  } catch (e) { cancellationError.value = e.message }
  finally { acting.value = false }
}

const advanceUnknown = ref(false)
async function checkAdvance() {
  acting.value = true
  try {
    order.value = await api.getOrder(props.id)
    advanceUnknown.value = false
  } catch {
    advanceUnknown.value = true
  } finally {
    acting.value = false
  }
}

async function doDone() {
  if (acting.value || advanceUnknown.value || !canDone.value) return
  const prevStatus = order.value?.status
  // 会計確定（PENDING_FINALIZE → DONE）の事前チェック：支払い方法必須
  if (prevStatus === 'PENDING_FINALIZE') {
    const pm = order.value?.payment_method
    if (pm !== 'CARD' && pm !== 'CASH' && pm !== 'PAYPAY') {
      alert('支払い方法（カード/現金/PayPay）を選択してから会計確定してください')
      return
    }
  }
  const label = doneLabel.value
  if (!confirm(`この予約を「${label}」にしますか？`)) return
  acting.value = true
  try {
    const action = prevStatus === 'PENDING_FINALIZE' ? 'finalize' : 'finish'
    order.value = await api.doneOrder(props.id, action, order.value.updated_at)
    // 会計確定（DONE化）まで進めたらダッシュボードへ戻す
    if (prevStatus === 'PENDING_FINALIZE' && order.value?.status === 'DONE') {
      setTimeout(() => router.push('/op/dashboard'), 1200)
      return
    }
  } catch (e) {
    await checkAdvance()
    if (!advanceUnknown.value) {
      alert(e.status && e.status !== 409 && e.status !== 404 ? e.message :
        '予約の最新状態を取得しました。内容を確認してから次の操作に進んでください。')
    }
  } finally {
    acting.value = false
  }
}

async function sendCardPaymentRequest() {
  if (!confirm('仮予約とお客様用予約ページのSMSを送信しますか？')) return
  cardSmsActing.value = true
  try {
    order.value = await api.sendCardPaymentRequest(props.id)
    await fetchSmsLogs()
  } catch (e) {
    alert(e.message)
  } finally {
    cardSmsActing.value = false
  }
}

async function confirmCardPayment() {
  if (!confirm('決済会社の管理画面で入金を確認しましたか？\n本予約を確定し、お客様へ予約確定SMSを送信します。')) return
  cardSmsActing.value = true
  try {
    order.value = await api.confirmCardPayment(props.id)
    await fetchSmsLogs()
  } catch (e) {
    alert(e.message)
  } finally {
    cardSmsActing.value = false
  }
}

function formatDt(dt) {
  if (!dt) return ''
  const d = new Date(dt)
  return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')} ${String(d.getHours()).padStart(2,'0')}:${String(d.getMinutes()).padStart(2,'0')}`
}

function formatTime(dt) {
  if (!dt) return ''
  const d = new Date(dt)
  return `${String(d.getHours()).padStart(2,'0')}:${String(d.getMinutes()).padStart(2,'0')}`
}


async function updatePaymentMethod(event) {
  const value = event.target.value
  paymentMethodSaving.value = true
  paymentMethodError.value = ''
  try {
    order.value = await api.updateOrder(props.id, { payment_method: value, expected_updated_at: order.value.updated_at })
  } catch (e) {
    event.target.value = order.value.payment_method || 'UNSET'
    paymentMethodError.value = e.status === 409
      ? '予約が更新されています。最新の予約を確認してから、支払い方法を変更してください。'
      : e.message
  } finally {
    paymentMethodSaving.value = false
  }
}

async function reloadPaymentOrder() {
  paymentMethodSaving.value = true
  try {
    order.value = await api.getOrder(props.id)
    paymentMethodError.value = ''
  } catch (e) {
    paymentMethodError.value = e.message
  } finally {
    paymentMethodSaving.value = false
  }
}

async function updateTimelineStatus(event) {
  const value = event.target.value
  const previous = order.value.timeline_status || 'AUTO'
  timelineStatusError.value = ''
  timelineStatusSaving.value = true
  try {
    order.value = await api.updateOrder(props.id, { timeline_status: value })
  } catch (e) {
    event.target.value = previous
    timelineStatusError.value = e.message || 'タイムライン表示を更新できませんでした'
  } finally {
    timelineStatusSaving.value = false
  }
}

async function saveRecipientCustomerLink() {
  const customerId = selectedRecipientCustomer.value
    ? Number(selectedRecipientCustomer.value)
    : null
  const message = customerId
    ? 'この予約を選択した実利用者アカウントへ紐付けますか？'
    : '実利用者アカウントとの紐付けを解除しますか？'
  if (!confirm(message)) return

  recipientLinkError.value = ''
  recipientLinking.value = true
  try {
    order.value = await api.linkOrderServiceRecipient(props.id, customerId)
    selectedRecipientCustomer.value = order.value.service_recipient_customer || ''
  } catch (e) {
    recipientLinkError.value = e.message || '実利用者アカウントを更新できませんでした'
  } finally {
    recipientLinking.value = false
  }
}
</script>

<template>
  <LayoutOperator>
    <template #title>予約詳細</template>

    <div v-if="loading" class="text-center py-5">
      <div class="spinner-border text-primary"></div>
    </div>

    <div v-else-if="error" class="alert alert-danger">{{ error }}</div>

    <template v-else-if="order">
      <main class="order">

        <!-- ========== 確認モード ========== -->
        <template v-if="mode === 'confirm'">

          <div v-if="order.is_past_business_day && !canModify" class="alert alert-warning">
            <i class="ti ti-lock"></i>
            過去営業日の予約です。変更できるのはマネージャーのみです。
          </div>

          <div v-if="order.is_free_pending" class="alert alert-info">
            <strong>フリー予約の受付・担当選択待ち</strong>
            <div>担当セラピストはまだ決まっていません。予約内容の編集から担当を選び、内容を確認して確定してください。指名料は0円です。</div>
          </div>
          <div v-else-if="order.is_off_shift || order.is_room_pending" class="alert alert-warning">
            <div v-if="order.is_off_shift"><strong>シフト外予約</strong>です。</div>
            <div v-if="order.is_room_pending"><strong>ルーム未定</strong>です。シフトとルームを登録してください。</div>
          </div>

          <!-- ステータスバッジ -->
          <div class="text-center mb-3">
            <span
              class="badge fs-6 px-3 py-2"
              :class="displayStatus.cls"
            >{{ displayStatus.text }}</span>
          </div>

          <div class="card mb-3 timeline-display-card">
            <div class="card-body">
              <div class="d-flex flex-column flex-sm-row align-items-sm-center justify-content-between gap-2">
                <div>
                  <div class="fw-bold"><i class="ti ti-palette me-1"></i>タイムライン表示</div>
                  <div class="small text-muted">店舗内の対応状況を色で見分けるための表示です。予約の確定状態には影響しません。</div>
                </div>
                <select
                  :value="order.timeline_status || 'AUTO'"
                  class="form-select form-select-sm timeline-display-card__select"
                  :disabled="timelineStatusSaving || order.status === 'DONE'"
                  @change="updateTimelineStatus"
                >
                  <option v-for="item in timelineStatusOptions" :key="item.value" :value="item.value">
                    {{ item.label }}
                  </option>
                </select>
              </div>
              <div class="timeline-display-card__legend">
                <span v-for="item in timelineStatusOptions.slice(1)" :key="item.value">
                  <i :style="{ backgroundColor: item.color }"></i>{{ item.label }}
                </span>
              </div>
              <button v-if="order.can_correct_accounting" type="button" class="btn btn-link btn-sm px-0" @click="openEdit">対応状況を訂正する</button>
              <div v-if="timelineStatusError" class="text-danger small mt-2">{{ timelineStatusError }}</div>
            </div>
          </div>

          <!-- サマリー -->
          <div v-if="customerContextError" class="alert alert-warning py-2 px-3 small mb-3" role="alert">
            <i class="ti ti-alert-triangle me-1"></i>{{ customerContextError }} 予約前に顧客詳細を確認してください。
          </div>
          <div v-else-if="hasCustomerAttention" class="customer-attention-panel mb-3" role="alert">
            <div class="customer-attention-panel__title"><i class="ti ti-alert-triangle"></i> 予約前に確認</div>
            <div class="d-flex flex-wrap gap-1 mb-2">
              <span v-if="customerContext.restrictions.store_ng" class="badge bg-danger">店NG</span>
              <span v-if="customerContext.restrictions.individual_cast_ng" class="badge bg-danger">個別セラピストNG</span>
              <span v-if="customerContext.restrictions.online_booking_ng" class="badge bg-dark">ネット予約NG</span>
            </div>
            <div v-if="customerContext.restrictions.ng_casts?.length" class="small mb-1">
              対象：{{ customerContext.restrictions.ng_casts.map(item => item.name).join('、') }}
            </div>
            <div v-else-if="customerContext.restrictions.individual_cast_ng_target_missing" class="small mb-1">
              個別NGの対象セラピストが未設定です。顧客詳細を確認してください。
            </div>
            <AttentionMemo :text="customerContext.attention_memo" />
            <div v-if="customerContext.staff_memo" class="customer-attention-panel__memo">{{ customerContext.staff_memo }}</div>
          </div>

          <div class="card mb-3">
            <div class="card-body p-0">
              <table class="table mb-0">
                <tbody>
                  <tr>
                    <th>予約日時</th>
                    <td>{{ formatDt(order.start) }} – {{ formatTime(order.end) }}</td>
                  </tr>
                  <tr>
                    <th>受付者</th>
                    <td class="text-break">
                      <div>{{ order.reception_staff_name || '未指定' }}</div>
                      <details v-if="order.reception_staff_history?.length" class="small mt-2">
                        <summary>受付者の変更履歴</summary>
                        <div v-for="(log, index) in order.reception_staff_history" :key="index" class="mt-2">
                          {{ log.before_name || '未指定' }} → {{ log.after_name || '未指定' }}
                          <div class="text-muted">{{ formatDt(log.created_at) }} ／ 操作：{{ log.acted_by_name || '記録なし' }}</div>
                        </div>
                      </details>
                    </td>
                  </tr>
                  <tr>
                    <th>登録操作</th>
                    <td class="text-break">
                      <div>{{ order.created_by_name || 'Web予約・記録なし' }}</div>
                      <div class="small text-muted">{{ formatDt(order.created_at) }}</div>
                    </td>
                  </tr>
                  <tr>
                    <th>最終更新者</th>
                    <td class="text-break">
                      <div>{{ order.updated_by_name || '記録なし' }}</div>
                      <div class="small text-muted">{{ formatDt(order.updated_at) }}</div>
                    </td>
                  </tr>
                  <tr>
                    <th>連絡者</th>
                    <td class="text-break">
                      <div>{{ order.customer_label }}</div>
                      <div v-if="contactPhoneLoading" class="small text-muted">電話番号を読み込み中…</div>
                      <div v-else-if="contactPhoneError" class="small text-danger">{{ contactPhoneError }}</div>
                      <div v-else class="mt-1">{{ contactPhone || '未登録' }}</div>
                      <div v-if="order.customer" class="mt-1">
                        <router-link :to="`/op/customers/${order.customer}`" class="small text-decoration-none d-inline-flex align-items-center gap-1">
                          顧客詳細・利用履歴を見る <i class="ti ti-chevron-right" aria-hidden="true"></i>
                        </router-link>
                      </div>
                    </td>
                  </tr>
                  <tr>
                    <th>ご利用者</th>
                    <td>
                      <div>{{ order.service_recipient_name || '本人' }}</div>
                      <div v-if="order.service_recipient_customer && Number(order.service_recipient_customer) !== Number(order.customer)" class="mt-1">
                        <router-link :to="`/op/customers/${order.service_recipient_customer}`" class="small text-decoration-none d-inline-flex align-items-center gap-1">
                          実利用者の詳細・利用履歴を見る <i class="ti ti-chevron-right" aria-hidden="true"></i>
                        </router-link>
                      </div>
                    </td>
                  </tr>
                  <tr>
                    <th>キャスト</th>
                    <td>
                      <div class="d-flex flex-wrap align-items-center gap-2">
                        <span>{{ order.cast_name }}</span>
                        <template v-if="!order.is_free_pending && order.cast">
                          <span v-if="customerContextLoading" class="small text-muted">利用履歴を確認中…</span>
                          <template v-else-if="customerContext">
                            <span v-if="isOrderCastNg" class="cast-usage-pill cast-usage-pill--ng">個別NG</span>
                            <template v-if="orderCastHistory">
                              <span class="cast-usage-pill cast-usage-pill--used">{{ order.status === 'DONE' ? `過去の利用 ${orderCastHistory.visit_count}回` : `利用 ${orderCastHistory.visit_count}回` }}</span>
                              <span
                                v-for="label in orderCastHistory.nomination_labels || []"
                                :key="label"
                                class="cast-usage-pill cast-usage-pill--nomination"
                              >{{ label }}</span>
                            </template>
                            <span v-if="customerContext.legacy_record_counts?.[order.cast]" class="cast-usage-pill bg-light text-secondary">旧システム記録 {{ customerContext.legacy_record_counts[order.cast] }}件</span>
                            <span v-else-if="!orderCastHistory" class="cast-usage-pill cast-usage-pill--none">{{ order.status === 'DONE' ? '過去の利用なし' : '利用なし' }}</span>
                          </template>
                        </template>
                      </div>
                    </td>
                  </tr>
                  <tr>
                    <th>ルーム</th>
                    <td>{{ order.room_name || '未定' }}</td>
                  </tr>
                  <tr>
                    <th>コース</th>
                    <td>{{ order.course_name }}</td>
                  </tr>
                  <tr v-if="order.options && order.options.length">
                    <th>オプション</th>
                    <td>{{ order.options.join(', ') }}</td>
                  </tr>
                  <tr v-if="order.extension_name">
                    <th>延長</th>
                    <td>
                      {{ order.extension_name }}
                      <span v-if="order.extension_duration">（{{ order.extension_duration }}分）</span>
                    </td>
                  </tr>
                  <tr v-if="order.nomination_fee_name">
                    <th>指名料</th>
                    <td>{{ order.nomination_fee_name }}</td>
                  </tr>
                  <tr v-if="order.discount_name">
                    <th>割引</th>
                    <td>{{ order.discount_name }}</td>
                  </tr>
                  <tr v-if="order.medium_name">
                    <th>媒体</th>
                    <td>{{ order.medium_name }}</td>
                  </tr>
                  <tr>
                    <th>支払方法</th>
                    <td>
                      <select
                        :value="order.payment_method || 'UNSET'"
                        class="form-select form-select-sm d-inline-block"
                        style="width: auto;"
                        :disabled="!canModify || paymentMethodSaving || order.status === 'DONE'"
                        @change="updatePaymentMethod"
                      >
                        <option value="UNSET">未設定</option>
                        <option value="CARD">カード</option>
                        <option value="CASH">現金</option>
                        <option value="PAYPAY">PayPay</option>
                      </select>
                      <button v-if="order.can_correct_accounting" type="button" class="btn btn-link btn-sm" @click="openEdit">支払い方法を訂正する</button>
                      <div v-if="paymentMethodError" class="alert alert-warning mt-2 mb-0 small" role="alert">
                        {{ paymentMethodError }}
                        <button type="button" class="btn btn-outline-secondary btn-sm d-block mt-2" :disabled="paymentMethodSaving" @click="reloadPaymentOrder">最新の予約を確認</button>
                      </div>
                    </td>
                  </tr>
                  <tr v-if="isCardPayment && order.options_price > 0">
                    <th>オプション代</th>
                    <td>{{ order.card_include_options ? 'カードに含める' : '来店時に現金' }}</td>
                  </tr>
                  <tr v-if="order.memo">
                    <th>メモ</th>
                    <td style="white-space: pre-wrap;">{{ order.memo }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <div v-if="isManager" class="card mb-4 border-primary-subtle">
            <div class="card-header">
              <i class="ti ti-user-check"></i> 実利用者アカウントの紐付け
            </div>
            <div class="card-body">
              <div class="small text-muted mb-3">
                過去の予約を実際に利用したお客様の履歴へ追加できます。
                元の連絡者・電話番号・SMS送信先・売上情報は変更されません。
              </div>
              <div v-if="order.service_recipient_customer_label" class="alert alert-success py-2 px-3 small">
                現在の紐付け先: {{ order.service_recipient_customer_label }}
              </div>
              <div v-if="recipientLinkError" class="alert alert-danger py-2 px-3 small">
                {{ recipientLinkError }}
              </div>
              <label class="form-label small fw-bold">名前・電話番号で候補を絞り込み</label>
              <input
                v-model="recipientSearch"
                type="search"
                class="form-control form-control-sm mb-2"
                placeholder="例: 山田 / 0901234"
              >
              <div class="d-flex flex-column flex-sm-row gap-2">
                <select v-model="selectedRecipientCustomer" class="form-select form-select-sm">
                  <option value="">紐付けなし</option>
                  <option v-for="customer in recipientCandidates" :key="customer.id" :value="customer.id">
                    {{ customer.display_name || '名称未設定' }}（{{ customer.phone }}）
                  </option>
                </select>
                <button
                  type="button"
                  class="btn btn-primary btn-sm text-nowrap"
                  :disabled="recipientLinking"
                  @click="saveRecipientCustomerLink"
                >
                  {{ recipientLinking ? '保存中...' : '紐付けを保存' }}
                </button>
              </div>
            </div>
          </div>

          <!-- 料金 -->
          <div class="card mb-4">
            <div class="card-body p-0">
              <table class="table table-sm mb-0">
                <tbody>
                  <tr>
                    <td>コース（{{ order.course_name }}）</td>
                    <td class="text-end">{{ order.course_price.toLocaleString() }}円</td>
                  </tr>
                  <tr v-if="order.options_price > 0">
                    <td>オプション</td>
                    <td class="text-end">{{ order.options_price.toLocaleString() }}円</td>
                  </tr>
                  <tr v-if="order.extension_name">
                    <td>延長（{{ order.extension_name }}）</td>
                    <td class="text-end">{{ order.extension_price.toLocaleString() }}円</td>
                  </tr>
                  <tr v-if="order.nomination_fee_name">
                    <td>指名料（{{ order.nomination_fee_name }}）</td>
                    <td class="text-end">{{ order.nomination_fee_price.toLocaleString() }}円</td>
                  </tr>
                  <tr v-if="order.discount_name">
                    <td>割引（{{ order.discount_name }}）</td>
                    <td class="text-end text-danger">−{{ order.discount_amount.toLocaleString() }}円</td>
                  </tr>
                  <tr class="fw-bold">
                    <td>合計</td>
                    <td class="text-end">{{ order.total_price.toLocaleString() }}円</td>
                  </tr>
                  <tr v-if="isCardPayment" class="card-fee-row">
                    <td colspan="2" class="text-end">
                      <div class="order-card-fee">
                        <div class="order-card-fee__total">
                          カード請求額（目安）:
                          <strong>{{ cardTotal.toLocaleString() }}円</strong>
                        </div>
                        <div class="order-card-fee__breakdown">
                          （{{ cardChargeBase.toLocaleString() }}円 ＋ 手数料{{ cardFeeRate }}% {{ cardFee.toLocaleString() }}円）
                        </div>
                        <div v-if="cardCashDue > 0" class="order-card-fee__cash">
                          来店時に現金で受領するオプション代: <strong>{{ cardCashDue.toLocaleString() }}円</strong>
                        </div>
                        <div class="order-card-fee__hint">※ 売上計上額は手数料を含みません</div>
                      </div>
                    </td>
                  </tr>
                  <tr v-if="isPayPayPayment" class="card-fee-row">
                    <td colspan="2" class="text-end">
                      <div class="order-card-fee">
                        <div class="order-card-fee__total">
                          PayPay請求額（目安）:
                          <strong>{{ payPayTotal.toLocaleString() }}円</strong>
                        </div>
                        <div class="order-card-fee__breakdown">
                          （{{ order.total_price.toLocaleString() }}円 ＋ 手数料{{ payPayFeeRate }}% {{ payPayFee.toLocaleString() }}円）
                        </div>
                        <div class="order-card-fee__hint">※ 売上計上額は手数料を含みません</div>
                      </div>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <div v-if="canOperateCardPayment" class="card mb-4 border-primary">
            <div class="card-header fw-bold">
              <i class="ti ti-credit-card me-1"></i>カード決済・本予約
            </div>
            <div class="card-body">
              <div v-if="order.card_payment_confirmed_at" class="alert alert-success py-2 small">
                決済確認済み：{{ formatDt(order.card_payment_confirmed_at) }}
              </div>
              <div v-if="!order.room" class="alert alert-warning py-2 small">
                本予約を確定する前にルームを確定してください。
              </div>
              <div class="alert alert-light border py-2 small">
                <strong>Roominkは決済を判定しません。</strong><br>
                決済会社の管理画面を店舗で確認してから、本予約を確定してください。
              </div>
              <div v-if="order.guest_first_opened_at" class="small text-success mb-3">
                <i class="ti ti-eye me-1"></i>
                お客様ページ開封済み（{{ formatDt(order.guest_first_opened_at) }}／{{ order.guest_open_count }}回）
              </div>
              <div v-else class="small text-muted mb-3">
                <i class="ti ti-eye-off me-1"></i>お客様ページ未開封
              </div>
              <div class="d-grid gap-2">
                <button
                  class="btn btn-outline-primary"
                  :disabled="cardSmsActing || !!order.card_payment_confirmed_at"
                  @click="sendCardPaymentRequest"
                >
                  <i class="ti ti-link me-1"></i>
                  {{ order.card_payment_confirmed_at ? '仮予約SMSは決済確認済みです' : '仮予約SMSを送信・再送' }}
                </button>
                <button
                  class="btn btn-primary"
                  :disabled="cardSmsActing || !order.room || cardPaymentCompletedSmsSent"
                  @click="confirmCardPayment"
                >
                  <i class="ti ti-check me-1"></i>
                  {{ cardPaymentCompletedSmsSent ? '本予約確定SMS送信済み' : '決済確認済みとして本予約を確定' }}
                </button>
              </div>
            </div>
          </div>

          <div class="mb-3" v-if="canEdit && order.status === 'CONFIRMED'">
            <button class="btn btn-primary w-100" :disabled="copyingBooking" @click="copyBooking">
              <i class="ti ti-copy"></i> セラピストへの予約連絡をコピー
            </button>
            <div role="status" class="small mt-1">{{ bookingNotice }}</div>
            <textarea v-if="manualMessage" class="form-control" rows="7" readonly :value="manualMessage" @focus="$event.target.select()"></textarea>
          </div>
          <div class="card mb-4" v-if="canEdit && order.status !== 'REQUESTED'">
            <div class="card-header">手動送信用の案内文</div>
            <div class="card-body">
              <p class="small text-muted">現在の予約内容から文章を作成します。SMSは送信されません。予約変更後は作り直してください。</p>
              <button class="btn btn-outline-primary mb-2" :disabled="guidanceLoading" @click="loadGuidance">{{ guidanceLoading ? '作成中…' : '最新の案内文を作成' }}</button>
              <div v-if="guidanceError" class="alert alert-danger">{{ guidanceError }}</div>
              <template v-if="guidance">
                <div v-for="(label, kind) in { customer: 'お客様向け', therapist: 'セラピスト向け' }" :key="kind" class="mb-3">
                  <label :for="`guidance-${kind}`" class="form-label">{{ label }}</label>
                  <textarea :id="`guidance-${kind}`" :value="guidance[kind]" readonly rows="7" class="form-control mb-2"></textarea>
                  <button class="btn btn-outline-secondary" @click="copyGuidance(kind)">{{ label }}をコピー</button>
                </div>
                <p role="status" class="small">{{ copyNotice }}</p>
              </template>
            </div>
          </div>

          <!-- SMS送信履歴（表示のみ） -->
          <button v-if="canRetryBookingSms" class="btn btn-outline-warning mb-3" :disabled="acting" @click="retryBookingSms">送信に失敗したSMSを再送する</button>
          <div class="card mb-4">
            <div class="card-header d-flex align-items-center justify-content-between">
              <span><i class="ti ti-message-2"></i> SMS送信履歴</span>
              <button
                class="btn btn-outline-secondary btn-sm py-0"
                :disabled="smsLogsLoading"
                @click="fetchSmsLogs"
              >
                <i class="ti ti-refresh"></i> 更新
              </button>
            </div>
            <div class="card-body p-0">
              <div v-if="smsLogsLoading" class="text-muted text-center py-3 small">読み込み中...</div>
              <div v-else-if="smsLogsError" class="alert alert-danger m-3 py-2 px-3 small mb-0">
                {{ smsLogsError }}
              </div>
              <div v-else-if="!smsLogs.length" class="text-muted text-center py-3 small">
                SMS送信履歴はありません
              </div>
              <div v-else>
                <div v-for="log in smsLogs" :key="log.id" class="sms-row">
                  <div class="d-flex align-items-center justify-content-between">
                    <div class="sms-row__meta">
                      <span class="badge me-1" :class="smsStatusCls[log.status] || 'bg-secondary'">
                        {{ smsDeliveryLabel(log) }}
                      </span>
                      <span class="fw-bold">{{ formatDt(log.sent_at) }}</span>
                    </div>
                    <button class="btn btn-link btn-sm p-0" @click="toggleSmsBody(log.id)">
                      {{ isSmsExpanded(log.id) ? '閉じる' : '本文' }}
                    </button>
                  </div>
                  <div class="sms-row__sub text-muted">
                    {{ log.template_type_label }}
                    ／ 送信先: {{ log.to_phone || '—' }}
                    ／ 支払方法: {{ log.payment_method_label || '—' }}
                    <template v-if="log.segment_count"> ／ {{ log.segment_count }}通分（{{ log.encoding }}）</template>
                    <template v-if="log.created_by_name"> ／ 操作: {{ log.created_by_name }}</template>
                  </div>
                  <div v-if="!isSmsExpanded(log.id)" class="sms-row__preview text-muted">
                    {{ smsBodyPreview(log.body) }}
                  </div>
                  <pre v-else class="sms-row__body">{{ log.body }}</pre>
                  <div v-if="log.error_message" class="sms-row__error">
                    <i class="ti ti-alert-triangle"></i> {{ log.error_message }}
                  </div>
                </div>
              </div>
            </div>
          </div>

          <!-- アクション -->
          <div class="d-flex flex-column gap-2 mb-3">
            <button
              v-if="canConfirm"
              class="btn btn-success btn-lg w-100"
              :disabled="acting"
              @click="doConfirm"
            >
              <i class="ti ti-check"></i> {{ order.payment_method === 'CARD' ? '内容を確認して決済案内を送信' : '予約を確定してSMSを送信' }}
            </button>
            <div v-if="advanceUnknown" class="alert alert-warning" role="alert">
              通信が切れたため、処理結果を確認できません。予約の状態を確認してください。
              <button class="btn btn-outline-dark w-100 mt-2" :disabled="acting" @click="checkAdvance">最新の状態を確認</button>
            </div>
            <button
              v-else-if="canDone"
              class="btn btn-primary btn-lg w-100"
              :disabled="acting"
              @click="doDone"
            >
              <i class="ti ti-circle-check"></i> {{ doneLabel }}
            </button>
          </div>

          <section v-if="order.status === 'DONE' && canModify" class="card mb-4">
            <div class="card-body">
              <h6>終了後の予約内容の訂正</h6>
              <p class="small text-muted">日締め前はコース・指名・オプション・支払い方法・日時・担当などを訂正できます。売上と報酬を再計算し、退勤提出済みの場合は再確認待ちに戻します。現金の受渡記録は保持します。</p>
              <p v-if="isCardPayment" class="small text-muted">カードの追加請求・返金が必要な場合は、店舗で別途ご対応ください。</p>
              <div v-if="!order.can_correct_accounting" class="alert alert-secondary mb-0">日締め済みのため訂正できません。</div>
              <button v-else class="btn btn-outline-primary" @click="openEdit">予約内容を訂正する</button>
            </div>
          </section>
          <section v-if="order.accounting_corrections?.length" class="card mb-4">
            <div class="card-body">
              <h6>会計の訂正履歴</h6>
              <div v-for="item in order.accounting_corrections" :key="item.id" class="border-top pt-2 mt-2">
                <div v-if="item.after.status === 'CANCELLED'">終了済み → 取消（売上・報酬の集計から除外）</div>
                <div v-else>{{ item.before.total_price.toLocaleString() }}円 → {{ item.after.total_price.toLocaleString() }}円</div>
                <div v-if="correctionChanges(item)" class="small text-muted">変更項目：{{ correctionChanges(item) }}</div>
                <div class="small">{{ item.reason }}</div>
                <div class="small text-muted">{{ formatDt(item.created_at) }} / {{ item.corrected_by_name }}</div>
              </div>
            </div>
          </section>

          <div class="d-flex gap-2 mb-4">
            <button
              v-if="canEdit"
              class="btn btn-outline-secondary flex-fill"
              @click="openEdit"
            >
              <i class="ti ti-edit"></i> 修正する
            </button>
            <button
              v-if="canCancel"
              class="btn btn-outline-danger flex-fill"
              :disabled="acting"
              @click="doCancel"
            >
              <i class="ti ti-x"></i> {{ cancelLabel }}
            </button>
          </div>

          <router-link to="/op/schedule" class="btn btn-outline-secondary w-100 mb-2">
            <i class="ti ti-calendar"></i> スケジュールに戻る
          </router-link>

          <div class="text-muted small text-center mt-3">
            Order #{{ order.id }}
          </div>
          <div v-if="order.cancelled_by_name" class="text-muted small text-center mt-1">
            キャンセル: {{ order.cancelled_by_name }}
          </div>
        </template>

        <!-- ========== 修正モード ========== -->
        <template v-if="mode === 'edit'">

          <div class="d-flex align-items-center justify-content-between mb-3">
            <h5 class="mb-0"><i class="ti ti-edit"></i> 予約修正</h5>
            <button class="btn btn-outline-secondary btn-sm" @click="closeEdit">
              <i class="ti ti-arrow-left"></i> 戻る
            </button>
          </div>

          <!-- 基本情報編集（共通 OrderForm 雛形を利用） -->
          <div v-if="order.status === 'PENDING_FINALIZE'" class="alert alert-info">
            施術終了後も、会計確定前なら延長・指名・割引を訂正できます。保存後に金額を確認して会計確定してください。
          </div>
          <div class="card mb-4">
            <div class="card-body">
              <OrderForm
                mode="edit"
                :completed-correction="order.status === 'DONE'"
                :submit-label="order.status === 'DONE' ? '訂正を保存する' : ''"
                :order-id="order.id"
                :initial-order="order"
                :embedded="true"
                @updated="onOrderUpdated"
                @cancel="closeEdit"
              />
            </div>
          </div>

        </template>

        <div v-if="showCashReview" class="modal d-block" style="background: rgba(0,0,0,.4)" role="dialog" aria-modal="true" aria-labelledby="cancel-cash-title">
          <div class="modal-dialog modal-dialog-centered modal-dialog-scrollable"><div class="modal-content">
            <div class="modal-header"><h2 id="cancel-cash-title" class="modal-title fs-5">会計取消前に、実際の受渡額を確認</h2><button type="button" class="btn-close" :disabled="acting" aria-label="閉じる" @click="showCashReview = false"></button></div>
            <div class="modal-body">
              <div v-if="cancellationError" class="alert alert-danger" role="alert">{{ cancellationError }}</div>
              <p><strong>{{ cancellationCheckout.cast_name }}さん・{{ cancellationCheckout.date }}</strong>の精算です。予約を取り消すと、売上・報酬は再計算されます。</p>
              <div class="border rounded p-3 mb-3 bg-light">ルームから渡した記録：<strong>{{ Number(cancellationCheckout.room_cash_taken_amount).toLocaleString() }}円</strong><br>事務所払い：{{ Number(cancellationCheckout.office_cash_paid_amount).toLocaleString() }}円 ／ ルームへの返金：{{ Number(cancellationCheckout.cash_returned_to_room_amount).toLocaleString() }}円</div>
              <p class="small">受渡額は<strong>この予約だけでなく、その日全体の合計</strong>です。同日の別の予約で渡したお金も含めて確認してください。実際に渡したお金は、会計取消だけでは消えません。</p>
              <label class="d-block border rounded p-3 mb-2"><input v-model="cashReviewChoice" type="radio" value="keep" name="cancel-cash-choice" class="form-check-input me-2">記録どおりに渡したので、そのまま残す</label>
              <label v-if="cancellationCheckout.can_correct" class="d-block border rounded p-3"><input v-model="cashReviewChoice" type="radio" value="correct" name="cancel-cash-choice" class="form-check-input me-2">実際に渡した金額へ訂正する</label>
              <div v-if="cashReviewChoice === 'correct'" class="mt-3">
                <label for="cancel-actual-cash" class="form-label">その日にルームから実際に渡した合計額</label>
                <div class="input-group mb-2"><input id="cancel-actual-cash" v-model.number="cancellationCashAmount" type="number" min="0" step="1" class="form-control"><span class="input-group-text">円</span></div>
                <p class="small text-muted">操作練習で現金を渡していなければ0円にします。事務所払いや返金の記録は変更しません。</p>
                <label for="cancel-cash-reason" class="form-label">訂正理由</label><textarea id="cancel-cash-reason" v-model="cancellationCashReason" maxlength="500" class="form-control" rows="2" placeholder="例：操作練習の入力で、実際の現金受渡しなし"></textarea>
              </div>
              <p v-if="!cancellationCheckout.can_correct" class="small text-muted mt-3">受渡額の訂正が必要な場合は、店舗管理者へ依頼してください。</p>
              <p class="small text-muted mt-3 mb-0">受渡記録を残したまま報酬が減ると、翌日以降にマイナスの繰越が出る場合があります。訂正した金額と理由は履歴に残ります。</p>
            </div>
            <div class="modal-footer"><button type="button" class="btn btn-secondary" :disabled="acting" @click="showCashReview = false">戻る</button><button type="button" class="btn btn-danger" :disabled="acting || !cashReviewChoice || (cashReviewChoice === 'correct' && (!cancellationCashReason.trim() || !Number.isInteger(cancellationCashAmount) || cancellationCashAmount < 0))" @click="confirmCashReviewCancellation">{{ acting ? '処理中…' : '確認して会計を取り消す' }}</button></div>
          </div></div>
        </div>
      </main>
    </template>
  </LayoutOperator>
</template>

<style scoped>
.timeline-display-card {
  border-color: #cbd5e1;
  background: #f8fafc;
}
.customer-attention-panel {
  padding: 0.9rem 1rem;
  border: 2px solid #dc3545;
  border-radius: 12px;
  background: #fff5f5;
  color: #5e1f27;
}
.customer-attention-panel__title {
  margin-bottom: 0.5rem;
  font-weight: 800;
}
.customer-attention-panel__memo {
  white-space: pre-wrap;
  font-size: 0.82rem;
  line-height: 1.6;
}
.cast-usage-pill {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 0.74rem;
  font-weight: 700;
  line-height: 1.3;
}
.cast-usage-pill--used { background: #f7a928; color: #3f2a00; }
.cast-usage-pill--nomination { background: #ffead0; color: #8a4b00; }
.cast-usage-pill--ng { background: #dc3545; color: #fff; }
.cast-usage-pill--none { background: #e2e8f0; color: #475569; font-weight: 600; }
.timeline-display-card__select {
  width: min(100%, 210px);
  flex: 0 0 auto;
}
.timeline-display-card__legend {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  margin-top: 10px;
  color: #475569;
  font-size: 0.75rem;
}
.timeline-display-card__legend span {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.timeline-display-card__legend i {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  box-shadow: 0 0 0 1px rgba(15, 23, 42, 0.12);
}
.sms-row {
  padding: 0.625rem 1rem;
  border-bottom: 1px solid #f0f0f0;
  font-size: 0.85rem;
}
.sms-row:last-child {
  border-bottom: none;
}
.sms-row__sub {
  font-size: 0.75rem;
  margin-top: 2px;
}
.sms-row__preview {
  font-size: 0.78rem;
  margin-top: 4px;
}
.sms-row__body {
  background: #f7f7f7;
  padding: 0.5rem;
  border-radius: 4px;
  white-space: pre-wrap;
  font-size: 0.78rem;
  margin: 4px 0 0;
}
.sms-row__error {
  color: #b91c1c;
  font-size: 0.75rem;
  margin-top: 4px;
}
.card-fee-row td {
  background: #fff7ed;
  border-top: 1px dashed #fb923c;
}
.order-card-fee {
  font-size: 0.85rem;
  color: #7c2d12;
  text-align: right;
  line-height: 1.5;
}
.order-card-fee__total strong {
  color: #c2410c;
  font-size: 1rem;
  margin-left: 4px;
}
.order-card-fee__breakdown {
  font-size: 0.8rem;
  color: #9a3412;
}
.order-card-fee__hint {
  font-size: 0.72rem;
  color: #78350f;
  opacity: 0.85;
}
</style>
