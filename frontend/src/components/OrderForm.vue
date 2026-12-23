<script setup>
async function saveWithWarning(save, payload) {
  try {
    return await save(payload)
  } catch (error) {
    const first = value => Array.isArray(value) ? value[0] : value
    const message = first(error.data?.overtime_warning)
    const token = first(error.data?.confirm_overtime)
    if (!message || !token) throw error
    if (!window.confirm(message)) return null
    return save({ ...payload, confirm_overtime: token })
  }
}

import AttentionMemo from './AttentionMemo.vue'
import { ref, onMounted, computed, watch, useId } from 'vue'
import { api as defaultApi, normalizePhone } from '../api.js'
import ReservationTimeInput from './ReservationTimeInput.vue'
import { reservationDateTime, courseEndTime } from '../reservationTime.js'
import { changedOrderFields } from '../orderEdit.js'

const props = defineProps({
  apiClient: { type: Object, default: null },
  callBound: { type: Boolean, default: false },
  mode: { type: String, default: 'create' }, // 'create' | 'edit'
  orderId: { type: [Number, String], default: '' },
  initialOrder: { type: Object, default: null },
  initialDate: { type: String, default: '' },
  initialStartTime: { type: String, default: '15:00' },
  initialCast: { type: [Number, String], default: '' },
  initialCustomerId: { type: [Number, String], default: '' },
  initialPhone: { type: String, default: '' },
  embedded: { type: Boolean, default: false },
  autoConfirm: { type: Boolean, default: true },
  cancelLabel: { type: String, default: '' },
  submitLabel: { type: String, default: '' },
  showFlowHint: { type: Boolean, default: true },
  completedCorrection: { type: Boolean, default: false },
})

const emit = defineEmits(['created', 'updated', 'cancel', 'submitting-change'])
const api = props.apiClient || defaultApi
const formId = useId()
const loadError = ref('')
const newCustomerName = ref('')
const creatingCustomer = ref(false)

async function registerCaller() {
  if (creatingCustomer.value || !newCustomerName.value.trim()) return
  creatingCustomer.value = true
  errorMsg.value = ''
  try {
    const customer = await api.createCustomer({ display_name: newCustomerName.value.trim(), phone: props.initialPhone })
    customers.value.push(customer)
    selectCustomer(customer)
  } catch (e) { errorMsg.value = e.message }
  finally { creatingCustomer.value = false }
}

const isEdit = computed(() => props.mode === 'edit')
const restrictCastChoices = computed(() => !props.completedCorrection
  && (!isEdit.value || ['REQUESTED', 'CONFIRMED', 'IN_PROGRESS', 'PENDING_FINALIZE'].includes(props.initialOrder?.status)))
const correctionReason = ref('')

const customers = ref([])
const receptionStaffs = ref([])
const casts = ref([])
const courses = ref([])
const options = ref([])
const extensions = ref([])
const nominationFees = ref([])
const nominationTouched = ref(false)
const media = ref([])
const discounts = ref([])
const paymentFeeRates = ref({ card_fee_rate: 10, paypay_fee_rate: 5 })
const loading = ref(true)
const submitting = ref(false)
watch(submitting, value => emit('submitting-change', value), { flush: 'sync' })
const errorMsg = ref('')
const editBaseline = ref(null)
const editConflict = ref(false)
const latestOrder = ref(null)
const refreshingOrder = ref(false)
const phoneHint = ref(props.initialPhone || '')
const shiftCastIds = ref(null)
const shiftLoadError = ref(false)
let shiftRequest = 0
let shiftLookupReady = false

const form = ref({
  customer: props.initialCustomerId || '',
  cast: props.initialCast || '',
  course: '',
  startDate: props.initialDate || new Date().toISOString().slice(0, 10),
  startTime: props.initialStartTime || '15:00',
  endTime: '',
  options: [],
  extension: '',
  extension_duration: 0,
  extension_price: 0,
  nomination_fee: '',
  medium: '',
  discount: '',
  service_recipient_name: '',
  memo: '',
  reception_staff: '',
  payment_method: 'UNSET',
  card_include_options: false,
  timeline_status: 'AUTO',
})

const paymentMethods = [
  { value: 'UNSET', label: '未設定', icon: 'ti-help' },
  { value: 'CASH', label: '現金', icon: 'ti-cash' },
  { value: 'PAYPAY', label: 'PayPay', icon: 'ti-qrcode' },
  { value: 'CARD', label: 'カード', icon: 'ti-credit-card' },
]

const castSearch = ref('')
const customerSearch = ref('')
const searchedCustomers = ref([])
const searchingCustomers = ref(false)
const customerSearchLoaded = ref(false)
const customerContext = ref(null)
const customerContextLoading = ref(false)
const customerContextError = ref('')
let customerSearchRequest = 0
let customerContextRequest = 0

const normalizedQuery = computed(() => normalizePhone(customerSearch.value))

const filteredCustomers = computed(() => {
  if (!customerSearch.value.trim()) return []
  return searchedCustomers.value
})

const selectedCustomer = computed(() =>
  customers.value.find(c => c.id === form.value.customer)
)

const startDateTime = computed(() => reservationDateTime(form.value.startDate, form.value.startTime))
const endDateTime = computed(() => reservationDateTime(form.value.startDate, form.value.endTime))
const selectedNominationLabel = computed(() => {
  if (!form.value.nomination_fee) {
    return isEdit.value && !nominationTouched.value
      ? props.initialOrder?.nomination_fee_name || '未設定'
      : 'フリー'
  }
  return nominationFees.value.find(n => n.id === Number(form.value.nomination_fee))?.name
    || props.initialOrder?.nomination_fee_name || '未設定'
})

const editCustomerLabel = computed(() => {
  if (!isEdit.value || !props.initialOrder) return ''
  return props.initialOrder.customer_label
    || props.initialOrder.customer_name
    || (selectedCustomer.value ? (selectedCustomer.value.display_name || selectedCustomer.value.phone) : '')
})

const hasExactPhoneMatch = computed(() => {
  const q = normalizedQuery.value
  if (!q) return true
  return searchedCustomers.value.some(c => (c.phone || '').replace(/[-\s()]/g, '') === q)
})

watch(customerSearch, async (value) => {
  const rawQuery = value.trim()
  const phoneQuery = normalizePhone(rawQuery)
  const query = phoneQuery || rawQuery
  const requestId = ++customerSearchRequest
  if (!query) {
    searchedCustomers.value = []
    searchingCustomers.value = false
    customerSearchLoaded.value = false
    return
  }

  searchingCustomers.value = true
  customerSearchLoaded.value = false
  try {
    const data = phoneQuery.length >= 10 && api.searchCustomerByPhone
      ? await api.searchCustomerByPhone(phoneQuery)
      : api.searchCustomers
        ? await api.searchCustomers(query)
      : customers.value.filter(c => {
        const phone = (c.phone || '').replace(/[-\s()]/g, '')
        return phone.includes(phoneQuery) || (c.display_name || '').includes(rawQuery)
      })
    if (requestId === customerSearchRequest) {
      searchedCustomers.value = Array.isArray(data) ? data : []
      customerSearchLoaded.value = true
    }
  } catch (e) {
    if (requestId === customerSearchRequest) {
      searchedCustomers.value = []
      errorMsg.value = e.message || '顧客を検索できませんでした。'
    }
  } finally {
    if (requestId === customerSearchRequest) searchingCustomers.value = false
  }
})

function selectCustomer(c) {
  form.value.customer = c.id
  customerSearch.value = ''
}

function clearCustomer() {
  form.value.customer = ''
  customerContext.value = null
  customerContextError.value = ''
}

const contextCustomerId = computed(() => (
  isEdit.value && props.initialOrder?.service_recipient_customer
    ? props.initialOrder.service_recipient_customer
    : form.value.customer
))
const excludeContextOrderId = computed(() => (
  isEdit.value ? (props.orderId || props.initialOrder?.id || '') : ''
))

async function loadCustomerContext(customerId, excludeOrderId = '') {
  const requestId = ++customerContextRequest
  if (!customerId) {
    customerContext.value = null
    customerContextError.value = ''
    customerContextLoading.value = false
    return
  }
  customerContextLoading.value = true
  customerContextError.value = ''
  try {
    const data = excludeOrderId
      ? await api.getCustomerReservationContext(customerId, { excludeOrderId })
      : await api.getCustomerReservationContext(customerId)
    if (requestId === customerContextRequest) customerContext.value = data
  } catch (e) {
    if (requestId === customerContextRequest) {
      customerContext.value = null
      customerContextError.value = e.message || '利用履歴と注意事項を確認できませんでした。'
    }
  } finally {
    if (requestId === customerContextRequest) customerContextLoading.value = false
  }
}

const castHistoryById = computed(() => Object.fromEntries(
  (customerContext.value?.cast_history || []).map(row => [Number(row.cast_id), row]),
))

const legacyCounts = computed(() => customerContext.value?.legacy_record_counts || {})

function castHistory(cast) {
  return castHistoryById.value[Number(cast.id)] || null
}

function isCustomerNgForCast(cast) {
  return (customerContext.value?.restrictions?.ng_casts || [])
    .some(item => Number(item.id) === Number(cast.id))
}

const selectedCastHistory = computed(() => (
  form.value.cast ? castHistory({ id: Number(form.value.cast) }) : null
))
const selectedCastIsNg = computed(() => (
  form.value.cast ? isCustomerNgForCast({ id: Number(form.value.cast) }) : false
))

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

const filteredCasts = computed(() => {
  const q = castSearch.value.trim()
  let list = [...casts.value]
  if (q) list = list.filter(c => c.name.includes(q))
  if (restrictCastChoices.value) {
    list = list.filter(c => shiftCastIds.value?.has(Number(c.id)))
    list.sort((a, b) => a.name.localeCompare(b.name, 'ja'))
  }
  return list
})

const selectedCastName = computed(() => {
  const c = casts.value.find(c => c.id === form.value.cast)
  return c?.name || (isEdit.value && form.value.cast ? editBaseline.value?.cast_name || '' : '')
})

const selectedCourse = computed(() =>
  courses.value.find(c => c.id === Number(form.value.course))
)

const selectedOptions = computed(() =>
  options.value.filter(o => form.value.options.includes(o.id))
)

const selectedExtension = computed(() =>
  extensions.value.find(e => e.id === Number(form.value.extension))
)

const selectedNominationFee = computed(() =>
  nominationFees.value.find(n => n.id === Number(form.value.nomination_fee))
)

const selectedDiscount = computed(() =>
  discounts.value.find(d => d.id === Number(form.value.discount))
)

const subtotalPrice = computed(() => {
  let total = selectedCourse.value ? selectedCourse.value.price : 0
  total += selectedOptions.value.reduce((sum, o) => sum + o.price, 0)
  total += Number(form.value.extension_price) || 0
  total += selectedNominationFee.value ? selectedNominationFee.value.price : 0
  return total
})

const discountAmount = computed(() => {
  const d = selectedDiscount.value
  if (!d) return 0
  if (d.discount_type === 'percent') return Math.floor(subtotalPrice.value * d.value / 100)
  return d.value
})

const totalPrice = computed(() => Math.max(0, subtotalPrice.value - discountAmount.value))

const isCardPayment = computed(() => form.value.payment_method === 'CARD')
const isPayPayPayment = computed(() => form.value.payment_method === 'PAYPAY')
const selectedOptionsPrice = computed(() => selectedOptions.value.reduce((sum, o) => sum + o.price, 0))
const cardCashDue = computed(() => (
  isCardPayment.value && !form.value.card_include_options
    ? Math.min(selectedOptionsPrice.value, totalPrice.value)
    : 0
))
const cardChargeBase = computed(() => Math.max(0, totalPrice.value - cardCashDue.value))
const cardFeeRate = computed(() => Number(paymentFeeRates.value.card_fee_rate) || 0)
const payPayFeeRate = computed(() => Number(paymentFeeRates.value.paypay_fee_rate) || 0)
const cardFee = computed(() => (
  isCardPayment.value ? Math.round(cardChargeBase.value * cardFeeRate.value / 100) : 0
))
const cardTotal = computed(() => cardChargeBase.value + cardFee.value)
const payPayFee = computed(() => (
  isPayPayPayment.value ? Math.round(totalPrice.value * payPayFeeRate.value / 100) : 0
))
const payPayTotal = computed(() => totalPrice.value + payPayFee.value)

const resolvedSubmitLabel = computed(() => {
  if (props.submitLabel) return props.submitLabel
  return isEdit.value ? '保存' : '予約を確定'
})
const resolvedCancelLabel = computed(() => {
  if (props.cancelLabel) return props.cancelLabel
  return isEdit.value ? '戻る' : 'キャンセル'
})

function toLocalInput(dt) {
  if (!dt) return ''
  const d = new Date(dt)
  const pad = n => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function applyInitialOrder(o = props.initialOrder) {
  if (!o) return
  editBaseline.value = { ...o, option_ids: [...(o.option_ids || [])] }
  editConflict.value = false
  latestOrder.value = null
  nominationTouched.value = false
  form.value.customer = o.customer ?? ''
  form.value.cast = o.is_free_pending ? '' : (o.cast ?? '')
  form.value.course = o.course ?? ''
  form.value.extension = o.extension ?? ''
  form.value.extension_duration = o.extension_duration || 0
  form.value.extension_price = o.extension_price || 0
  form.value.options = Array.isArray(o.option_ids) ? [...o.option_ids] : []
  form.value.nomination_fee = o.nomination_fee ?? ''
  form.value.medium = o.medium ?? ''
  form.value.discount = o.discount ?? ''
  form.value.service_recipient_name = o.service_recipient_name || ''
  form.value.memo = o.memo || ''
  form.value.reception_staff = o.reception_staff ?? ''
  form.value.payment_method = o.payment_method || 'UNSET'
  form.value.card_include_options = Boolean(o.card_include_options)
  form.value.timeline_status = o.timeline_status || 'AUTO'
  form.value.startDate = o.business_date || toLocalInput(o.start).slice(0, 10)
  form.value.startTime = o.start_time_extended || toLocalInput(o.start).slice(11, 16)
  form.value.endTime = o.end_time_extended || toLocalInput(o.end).slice(11, 16)
}

async function loadMasters() {
  loading.value = true
  loadError.value = ''
  try {
    const [custData, castData, courseData, optData, extData, nfData, mdData, dcData, feeData, receptionData] = await Promise.all([
      api.getCustomers(),
      api.getCasts(),
      api.getCourses(),
      api.getOptions(),
      api.getExtensions(),
      api.getNominationFees(),
      api.getMedia(),
      api.getDiscounts(),
      api.getPaymentFeeSettings(),
      api.getReceptionStaffs(),
    ])
    receptionStaffs.value = receptionData.staffs || []
    if (!isEdit.value) form.value.reception_staff = receptionStaffs.value.some(s => s.id === receptionData.current_user)
      ? receptionData.current_user : ''
    customers.value = Array.isArray(custData) ? custData : []
    if (props.initialCustomerId && !customers.value.some(c => c.id === Number(props.initialCustomerId))) {
      customers.value.push(await api.getCustomer(props.initialCustomerId))
    }
    casts.value = (Array.isArray(castData) ? castData : []).filter(cast => !props.initialOrder?.is_free_pending || !cast.is_booking_queue)
    courses.value = Array.isArray(courseData) ? courseData : []
    options.value = Array.isArray(optData) ? optData : []
    extensions.value = (Array.isArray(extData) ? extData : []).filter(e => e.is_active)
    nominationFees.value = (Array.isArray(nfData) ? nfData : []).filter(n => n.is_active)
    const allMedia = Array.isArray(mdData) ? mdData : []
    media.value = allMedia.filter(m => m.is_active)
    const allDiscounts = Array.isArray(dcData) ? dcData : []
    discounts.value = allDiscounts
      .filter(d => d.is_active || (isEdit.value && d.id === props.initialOrder?.discount))
      .map(d => isEdit.value && d.id === props.initialOrder?.discount ? {
        ...d,
        name: props.initialOrder.discount_name,
        discount_type: props.initialOrder.discount_type_snapshot,
        value: props.initialOrder.discount_value_snapshot,
      } : d)
    paymentFeeRates.value = {
      card_fee_rate: Number(feeData?.card_fee_rate ?? 10),
      paypay_fee_rate: Number(feeData?.paypay_fee_rate ?? 5),
    }

    if (isEdit.value) {
      applyInitialOrder()
    } else if (props.initialCustomerId) {
      const match = customers.value.find(c => c.id === Number(props.initialCustomerId))
      if (match) form.value.customer = match.id
    } else if (props.initialPhone) {
      const match = customers.value.find(c => c.phone === props.initialPhone)
      if (match) {
        form.value.customer = match.id
      } else {
        customerSearch.value = props.initialPhone
      }
    }
  } catch (e) {
    loadError.value = e.message || '予約情報を読み込めませんでした。'
  } finally {
    loading.value = false
  }
}

async function loadShiftCasts(date) {
  if (!restrictCastChoices.value) return
  const request = ++shiftRequest
  shiftCastIds.value = null
  shiftLoadError.value = false
  if (!date) return
  try {
    const data = await api.getSchedule(date)
    if (request !== shiftRequest) return
    const list = Array.isArray(data?.casts) ? data.casts : []
    const availableIds = list
      .filter(c => Array.isArray(c.shifts) && c.shifts.some(s => !s.is_absent))
      .map(c => Number(c.id))
    shiftCastIds.value = new Set(availableIds)
    const keepOriginal = isEdit.value && !editBaseline.value?.is_free_pending
      && Number(form.value.cast) === Number(editBaseline.value?.cast)
    if (!keepOriginal && !shiftCastIds.value.has(Number(form.value.cast))) {
      form.value.cast = isEdit.value && !editBaseline.value?.is_free_pending
        ? editBaseline.value?.cast || '' : ''
    }
  } catch {
    if (request === shiftRequest) shiftLoadError.value = true
  }
}

onMounted(async () => {
  await loadMasters()
  shiftLookupReady = true
  await loadShiftCasts(form.value.startDate)
})

watch(() => form.value.startDate, (val) => {
  if (shiftLookupReady && restrictCastChoices.value) loadShiftCasts(val)
}, { flush: 'sync' })

watch([contextCustomerId, excludeContextOrderId], ([customerId, excludeOrderId]) => {
  loadCustomerContext(customerId, excludeOrderId)
}, { immediate: true })

watch(() => props.initialPhone, (val) => {
  phoneHint.value = val || ''
  if (!val || form.value.customer) return
  const match = customers.value.find(c => c.phone === val)
  if (match) form.value.customer = match.id
  else customerSearch.value = val
})

watch(() => props.initialOrder, () => {
  if (isEdit.value) applyInitialOrder()
})

watch(() => [form.value.course, form.value.startTime, form.value.extension_duration], () => {
  if (!isEdit.value || loading.value || !selectedCourse.value) return
  const end = courseEndTime(form.value.startTime, selectedCourse.value.duration, form.value.extension_duration || 0)
  if (end) form.value.endTime = end
}, { flush: 'sync' })

function toggleOption(optId) {
  const idx = form.value.options.indexOf(optId)
  if (idx >= 0) {
    form.value.options.splice(idx, 1)
  } else {
    form.value.options.push(optId)
  }
}

function selectPaymentMethod(value) {
  form.value.payment_method = value
  if (value !== 'CARD') form.value.card_include_options = false
}

function selectExtensionTemplate(extensionId) {
  form.value.extension = extensionId
  if (!extensionId) {
    form.value.extension_duration = 0
    form.value.extension_price = 0
    return
  }
  const template = extensions.value.find(e => e.id === Number(extensionId))
  if (template) {
    form.value.extension_duration = template.duration
    form.value.extension_price = template.price
  }
}

function setExtensionDuration(minutes) {
  form.value.extension_duration = minutes
  if (minutes === 0) {
    form.value.extension = ''
    form.value.extension_price = 0
  }
}

function selectQuickExtension(minutes) {
  form.value.extension = ''
  form.value.extension_duration = minutes
  form.value.extension_price = 0
}

async function submit() {
  if (submitting.value || loading.value || loadError.value) return
  errorMsg.value = ''
  if (isEdit.value) {
    return submitEdit()
  }
  return submitCreate()
}

async function submitCreate() {
  if (!startDateTime.value) {
    errorMsg.value = '予約日と開始時刻を確認してください。時刻は00:00〜29:00で入力できます。'
    return
  }
  if (!form.value.customer || !form.value.cast || !form.value.course) {
    errorMsg.value = '顧客・キャスト・コースは必須です'
    return
  }
  if (!shiftCastIds.value?.has(Number(form.value.cast))) {
    errorMsg.value = '予約日の出勤キャストを選択してください。'
    return
  }
  if (form.value.payment_method === 'UNSET' && !confirm('支払い方法が未設定です。このまま予約を作成しますか？')) {
    return
  }
  const body = {
    customer: Number(form.value.customer),
    cast: Number(form.value.cast),
    course: Number(form.value.course),
    business_date: form.value.startDate,
    start_time_extended: startDateTime.value.normalizedTime,
    service_recipient_name: form.value.service_recipient_name,
    memo: form.value.memo,
    reception_staff: form.value.reception_staff ? Number(form.value.reception_staff) : null,
  }
  if (form.value.options.length) body.options = form.value.options
  if (form.value.extension) body.extension = Number(form.value.extension)
  body.extension_duration = Number(form.value.extension_duration) || 0
  body.extension_price = Number(form.value.extension_price) || 0
  body.nomination_fee = form.value.nomination_fee ? Number(form.value.nomination_fee) : null
  if (form.value.medium) body.medium = Number(form.value.medium)
  if (form.value.discount) body.discount = Number(form.value.discount)
  if (form.value.payment_method) body.payment_method = form.value.payment_method
  body.card_include_options = Boolean(form.value.card_include_options)

  submitting.value = true
  try {
    const order = await saveWithWarning(api.createOrder, body)
    if (!order) return
    let confirmationError = ''
    if (props.autoConfirm) {
      try {
        await api.confirmOrder(order.id)
      } catch (e) { confirmationError = e.message || 'タイムラインから予約の確定状況をご確認ください。' }
    }
    emit('created', { order, startDate: order.business_date || form.value.startDate, confirmationError })
  } catch (e) {
    errorMsg.value = e.message
  } finally {
    submitting.value = false
  }
}

async function submitEdit() {
  if (props.completedCorrection && !correctionReason.value.trim()) {
    errorMsg.value = '訂正理由を入力してください'
    return
  }
  if (!form.value.cast || !form.value.course) {
    errorMsg.value = 'キャスト・コースは必須です'
    return
  }
  if (restrictCastChoices.value
    && (editBaseline.value?.is_free_pending || Number(form.value.cast) !== Number(editBaseline.value?.cast))
    && !shiftCastIds.value?.has(Number(form.value.cast))) {
    errorMsg.value = '予約日の出勤キャストを選択してください'
    return
  }
  if (!startDateTime.value || !endDateTime.value) {
    errorMsg.value = '予約日と開始・終了時刻を確認してください。時刻は00:00〜29:00で入力できます。'
    return
  }
  if (endDateTime.value.actual <= startDateTime.value.actual) {
    errorMsg.value = '終了時刻は開始時刻より後にしてください。翌日は24:00以降で入力できます。'
    return
  }
  const body = {
    cast: Number(form.value.cast),
    course: Number(form.value.course),
    business_date: form.value.startDate,
    start_time_extended: startDateTime.value.normalizedTime,
    end_time_extended: endDateTime.value.normalizedTime,
    service_recipient_name: form.value.service_recipient_name,
    options: form.value.options,
    memo: form.value.memo,
    medium: form.value.medium ? Number(form.value.medium) : null,
    payment_method: form.value.payment_method || 'UNSET',
    card_include_options: Boolean(form.value.card_include_options),
  }
  const discount = form.value.discount ? Number(form.value.discount) : null
  if (!props.completedCorrection) body.reception_staff = form.value.reception_staff ? Number(form.value.reception_staff) : null
  if (props.completedCorrection) body.timeline_status = form.value.timeline_status
  if (discount !== (editBaseline.value?.discount ?? null)) body.discount = discount
  const extension = form.value.extension ? Number(form.value.extension) : null
  if (extension !== (editBaseline.value?.extension ?? null)
    || Number(form.value.extension_duration) !== (editBaseline.value?.extension_duration || 0)
    || Number(form.value.extension_price) !== (editBaseline.value?.extension_price || 0)) {
    body.extension = extension
    body.extension_duration = Number(form.value.extension_duration) || 0
    body.extension_price = Number(form.value.extension_price) || 0
  }
  if (nominationTouched.value) {
    body.nomination_fee = form.value.nomination_fee ? Number(form.value.nomination_fee) : null
  }
  const patch = changedOrderFields(editBaseline.value, body)
  if (!Object.keys(patch).length) {
    emit('cancel')
    return
  }
  submitting.value = true
  try {
    const order = props.completedCorrection
      ? await api.correctOrderAccounting(props.orderId, { ...patch, reason: correctionReason.value.trim() })
      : await saveWithWarning(body => api.updateOrder(props.orderId, body), patch)
    if (!order) return
    emit('updated', { order })
  } catch (e) {
    errorMsg.value = e.message
    editConflict.value = e.status === 409
  } finally {
    submitting.value = false
  }
}

async function checkLatestOrder() {
  refreshingOrder.value = true
  try {
    latestOrder.value = await api.getOrder(props.orderId)
  } catch (e) {
    errorMsg.value = e.message
  } finally {
    refreshingOrder.value = false
  }
}

function restartWithLatestOrder() {
  if (!confirm('入力中の変更を取り消して、最新の予約内容に切り替えますか？')) return
  applyInitialOrder(latestOrder.value)
  errorMsg.value = ''
}

function onCancel() {
  emit('cancel')
}

function formatYen(n) {
  return `¥${Number(n).toLocaleString()}`
}
</script>

<template>
  <div class="order-form" :class="{ 'order-form--embedded': embedded, 'order-form--edit': isEdit }">
    <div v-if="loading" class="text-center py-5">
      <div class="spinner-border text-primary"></div>
    </div>

    <div v-else-if="loadError" class="alert alert-danger" role="alert">
      {{ loadError }}
      <button type="button" class="btn btn-outline-danger mt-2" @click="loadMasters">再読み込み</button>
    </div>
    <div v-else>
      <div v-if="callBound && errorMsg" class="alert alert-danger" role="alert">{{ errorMsg }}</div>
      <div v-if="isEdit" class="d-flex align-items-center mb-3">
        <span class="badge order-form__edit-badge">
          <i class="ti ti-edit me-1"></i>編集中
        </span>
        <span v-if="editCustomerLabel" class="ms-2 text-muted small">
          {{ editCustomerLabel }}
        </span>
      </div>

      <div v-if="!isEdit && showFlowHint" class="alert alert-info">
        <strong>予約フロー</strong><br>
        1. 連絡者を選択 → 2. 日時・利用者・キャスト・コースを選択 → 3. 予約を作成
      </div>

      <div v-if="!callBound && !isEdit && phoneHint && !form.customer" class="alert alert-warning d-flex justify-content-between align-items-center">
        <div>
          <i class="ti ti-phone-incoming"></i>
          着信番号 <strong>{{ phoneHint }}</strong> に一致する顧客が見つかりませんでした。
        </div>
        <router-link
          :to="`/op/customers/new?phone=${encodeURIComponent(phoneHint)}&return=${encodeURIComponent('/op/phone?phone=' + phoneHint)}`"
          class="btn btn-sm btn-primary ms-3"
        >
          <i class="ti ti-user-plus"></i> この番号で顧客作成
        </router-link>
      </div>

      <!-- STEP 1: 連絡者検索（create時のみ） -->
      <div v-if="!isEdit && !(callBound && selectedCustomer)" class="card">
        <div class="card-header">STEP 1: 連絡者検索</div>
        <div class="card-body">
          <div v-if="selectedCustomer" class="selected-customer">
            <div>
              <div class="fw-bold">
                {{ selectedCustomer.display_name || selectedCustomer.phone }}
                <span v-if="selectedCustomer.flag === 'ATTENTION'" class="badge bg-warning text-dark ms-1">要注意</span>
                <span v-if="selectedCustomer.flag === 'BAN' && selectedCustomer.ban_type === 'STORE_BAN'" class="badge bg-danger ms-1">店NG</span>
                <span v-if="selectedCustomer.flag === 'BAN' && selectedCustomer.ban_type === 'CAST_NG'" class="badge bg-danger ms-1">個別セラピストNG</span>
                <span v-if="selectedCustomer.online_booking_ng" class="badge bg-dark ms-1">ネット予約NG</span>
              </div>
              <div class="text-muted small">{{ selectedCustomer.phone }}</div>
            </div>
            <button v-if="!callBound || (!initialCustomerId && !initialPhone)" type="button" class="btn btn-sm btn-outline-secondary" @click="clearCustomer">
              <i class="ti ti-x"></i> 変更
            </button>
          </div>

          <form v-else-if="callBound && /^\d{10,15}$/.test(initialPhone)" @submit.prevent="registerCaller">
            <p class="text-muted small">初めてのお電話です。お名前を登録すると、そのまま予約を入力できます。</p>
            <p class="fw-bold">{{ initialPhone }}</p>
            <label class="form-label">お名前<input v-model="newCustomerName" class="form-control mt-1" maxlength="100" required autocomplete="off"></label>
            <button class="btn btn-primary d-block mt-2" :disabled="creatingCustomer || !newCustomerName.trim()">{{ creatingCustomer ? '登録中…' : '顧客を登録' }}</button>
          </form>
          <div v-else>
            <label class="form-label">電話番号 / 名前で検索</label>
            <input
              type="search"
              class="form-control"
              placeholder="例: 09012345678 / 山田"
              v-model="customerSearch"
              autofocus
            >

            <div v-if="customerSearch.trim()" class="customer-results mt-2">
              <div v-if="searchingCustomers" class="text-muted small py-2">
                顧客を検索中です…
              </div>
              <button
                v-for="c in searchingCustomers ? [] : filteredCustomers"
                :key="c.id"
                type="button"
                class="customer-result-item"
                @click="selectCustomer(c)"
              >
                <div>
                  <span class="fw-bold">{{ c.display_name || c.phone }}</span>
                  <span v-if="c.flag === 'ATTENTION'" class="badge bg-warning text-dark ms-1">要注意</span>
                  <span v-if="c.flag === 'BAN' && c.ban_type === 'STORE_BAN'" class="badge bg-danger ms-1">店NG</span>
                  <span v-if="c.flag === 'BAN' && c.ban_type === 'CAST_NG'" class="badge bg-danger ms-1">個別セラピストNG</span>
                  <span v-if="c.online_booking_ng" class="badge bg-dark ms-1">ネット予約NG</span>
                </div>
                <div class="text-muted small">{{ c.phone }}</div>
              </button>
              <div v-if="!searchingCustomers && customerSearchLoaded && filteredCustomers.length === 0" class="text-muted small py-2">
                該当する顧客はいません
              </div>
            </div>

            <div v-if="!callBound && customerSearchLoaded && normalizedQuery.length >= 10 && !hasExactPhoneMatch" class="mt-3">
              <router-link
                :to="`/op/customers/new?phone=${encodeURIComponent(normalizedQuery)}&return=${encodeURIComponent('/op/phone?phone=' + normalizedQuery)}`"
                class="btn btn-primary w-100"
              >
                <i class="ti ti-user-plus"></i>
                「{{ normalizedQuery || customerSearch }}」で新規顧客を作成
              </router-link>
            </div>

            <div v-if="!callBound && !customerSearch.trim()" class="mt-3 text-end">
              <router-link to="/op/customers/new?return=/op/phone" class="btn btn-outline-primary btn-sm">
                <i class="ti ti-user-plus"></i> 新規顧客を作成
              </router-link>
            </div>
          </div>
        </div>
      </div>

      <!-- 連絡者（edit時の読み取り専用カード） -->
      <div v-else-if="isEdit" class="card">
        <div class="card-header">連絡者</div>
        <div class="card-body">
          <div class="selected-customer">
            <div>
              <div class="fw-bold">{{ editCustomerLabel || '-' }}</div>
              <div v-if="selectedCustomer && selectedCustomer.phone" class="text-muted small">
                {{ selectedCustomer.phone }}
              </div>
            </div>
            <span class="badge bg-secondary">変更不可</span>
          </div>
        </div>
      </div>

      <!-- 予約内容入力 -->
      <div class="card" v-show="isEdit || form.customer">
        <div class="card-header">{{ isEdit || callBound ? '予約内容' : 'STEP 2: 予約内容入力' }}</div>
        <div class="card-body">
          <form @submit.prevent="submit">
            <div v-if="customerContextLoading" class="alert alert-light border py-2 px-3 small">
              利用履歴と注意事項を確認しています…
            </div>
            <div v-else-if="customerContextError" class="alert alert-warning py-2 px-3 small" role="alert">
              <i class="ti ti-alert-triangle me-1"></i>{{ customerContextError }} 予約前に顧客詳細を確認してください。
            </div>
            <div v-else-if="hasCustomerAttention" class="customer-attention-panel" role="alert">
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
            <div class="row">
              <div class="col-md-6">
                <div class="mb-3">
                  <label class="form-label" :for="`${formId}-date`">予約日</label>
                  <input :id="`${formId}-date`" type="date" class="form-control" v-model="form.startDate" required>
                </div>
              </div>
              <div class="col-md-3" style="min-width: 134px">
                <div class="mb-3">
                  <label class="form-label" :for="`${formId}-start`">開始時刻</label>
                  <ReservationTimeInput :id="`${formId}-start`" label="開始時刻" placeholder="25:00" v-model="form.startTime" :aria-describedby="`${formId}-time-help`" />
                </div>
              </div>
              <div v-if="isEdit" class="col-md-3" style="min-width: 134px">
                <div class="mb-3">
                  <label class="form-label" :for="`${formId}-end`">終了時刻</label>
                  <ReservationTimeInput :id="`${formId}-end`" label="終了時刻" placeholder="26:00" v-model="form.endTime" :aria-describedby="`${formId}-time-help`" />
                </div>
              </div>
            </div>
            <div :id="`${formId}-time-help`" class="small text-muted mb-3">
              24時以降は24:00〜29:00で入力できます（25:00＝翌日1:00）。
              <div v-if="startDateTime">実際の開始日時：{{ startDateTime.actual }}</div>
              <div v-if="isEdit && endDateTime">実際の終了日時：{{ endDateTime.actual }}</div>
            </div>
            <div class="order-form__nomination-summary mb-3" role="status">
              <i class="ti ti-star me-1" aria-hidden="true"></i>指名種別：<strong>{{ selectedNominationLabel }}</strong>
              <span v-if="isEdit && props.initialOrder?.extension_duration" class="ms-2">＋{{ props.initialOrder.extension_duration }}分延長</span>
            </div>

            <div class="mb-3">
              <label class="form-label">キャスト</label>
              <input
                type="text"
                class="form-control form-control-sm mb-2"
                placeholder="名前で検索..."
                v-model="castSearch"
              />
              <div class="cast-scroll">
                <div
                  v-for="c in filteredCasts"
                  :key="c.id"
                  class="cast-chip"
                  role="button"
                  tabindex="0"
                  :aria-pressed="form.cast === c.id"
                  :class="{
                    active: form.cast === c.id,
                    'has-customer-history': castHistory(c) || legacyCounts[c.id],
                    'is-customer-ng': isCustomerNgForCast(c),
                  }"
                  @click="form.cast = c.id"
                  @keydown.enter.prevent="form.cast = c.id"
                  @keydown.space.prevent="form.cast = c.id"
                >
                  <img
                    v-if="c.avatar_url"
                    :src="c.avatar_url"
                    :alt="c.name"
                    class="cast-chip__avatar"
                  >
                  <div v-else class="cast-chip__avatar cast-chip__avatar--placeholder">
                    <i class="ti ti-user"></i>
                  </div>
                  <span class="cast-chip__name">{{ c.name }}</span>
                  <span v-if="isCustomerNgForCast(c)" class="cast-chip__customer-ng">個別NG</span>
                  <span v-if="castHistory(c)" class="cast-chip__history">利用 {{ castHistory(c).visit_count }}回</span>
                  <span v-if="legacyCounts[c.id]" class="cast-chip__history bg-light text-secondary">旧記録 {{ legacyCounts[c.id] }}件</span>
                  <span
                    v-for="label in castHistory(c)?.nomination_labels || []"
                    :key="`${c.id}-${label}`"
                    class="cast-chip__nomination"
                  >{{ label }}</span>
                </div>
                <div v-if="filteredCasts.length === 0" class="text-muted small py-2 px-1">
                  <template v-if="shiftLoadError">
                    出勤キャストを読み込めませんでした。
                    <button type="button" class="btn btn-link btn-sm p-0" @click="loadShiftCasts(form.startDate)">再試行</button>
                  </template>
                  <template v-else-if="restrictCastChoices && form.startDate && !shiftCastIds">出勤キャストを読み込み中…</template>
                  <template v-else>該当なし</template>
                </div>
              </div>
              <div v-if="selectedCastName && (isEdit || shiftCastIds?.has(Number(form.cast)))" class="small text-muted mt-1 d-flex flex-wrap align-items-center gap-1">
                <span>選択中: <strong class="text-dark">{{ selectedCastName }}</strong></span>
                <template v-if="customerContext && !customerContextLoading">
                  <span v-if="selectedCastIsNg" class="cast-usage-pill cast-usage-pill--ng">個別NG</span>
                  <template v-if="selectedCastHistory">
                    <span class="cast-usage-pill cast-usage-pill--used">{{ props.completedCorrection ? `過去の利用 ${selectedCastHistory.visit_count}回` : `利用 ${selectedCastHistory.visit_count}回` }}</span>
                    <span
                      v-for="label in selectedCastHistory.nomination_labels || []"
                      :key="`selected-${form.cast}-${label}`"
                      class="cast-usage-pill cast-usage-pill--nomination"
                    >{{ label }}</span>
                  </template>
                  <span v-if="legacyCounts[form.cast]" class="cast-usage-pill bg-light text-secondary">旧システム記録 {{ legacyCounts[form.cast] }}件</span>
                  <span v-else-if="!selectedCastHistory" class="cast-usage-pill cast-usage-pill--none">{{ props.completedCorrection ? '過去の利用なし' : '利用なし' }}</span>
                </template>
                <span v-if="isEdit && restrictCastChoices && shiftCastIds && !shiftCastIds.has(Number(form.cast))">（既存担当・出勤候補外）</span>
                <button v-if="isEdit && restrictCastChoices && !editBaseline?.is_free_pending && editBaseline?.cast && Number(form.cast) !== Number(editBaseline.cast)"
                  type="button" class="btn btn-link btn-sm p-0 ms-1" @click="form.cast = editBaseline.cast">既存担当に戻す</button>
              </div>
            </div>

            <div class="mb-3">
              <label class="form-label">コース</label>
              <div class="select-grid">
                <button
                  v-for="c in courses"
                  :key="c.id"
                  type="button"
                  class="btn btn-sm select-btn"
                  :class="form.course == c.id ? 'active' : ''"
                  @click="form.course = c.id"
                >
                  {{ c.name }}<br><small>{{ formatYen(c.price) }}</small>
                </button>
              </div>
            </div>

            <div class="mb-3">
              <label class="form-label">支払い方法</label>
              <div class="select-grid select-grid--3">
                <button
                  v-for="pm in paymentMethods"
                  :key="pm.value"
                  type="button"
                  class="btn btn-sm select-btn"
                  :class="form.payment_method === pm.value ? 'active' : ''"
                  @click="selectPaymentMethod(pm.value)"
                >
                  <i :class="['ti', pm.icon, 'me-1']"></i>{{ pm.label }}
                </button>
              </div>
            </div>

            <div v-if="callBound && nominationFees.length" class="mb-3">
              <label class="form-label">指名</label>
              <div class="select-grid">
                <button
                  type="button"
                  class="btn btn-sm select-btn"
                  :class="form.nomination_fee === '' ? 'active' : ''"
                  @click="form.nomination_fee = ''; nominationTouched = true"
                >
                  指名なし
                </button>
                <button
                  v-for="nomination in nominationFees"
                  :key="nomination.id"
                  type="button"
                  class="btn btn-sm select-btn"
                  :class="form.nomination_fee == nomination.id ? 'active' : ''"
                  @click="form.nomination_fee = nomination.id; nominationTouched = true"
                >
                  {{ nomination.name }}<br><small>+{{ formatYen(nomination.price) }}</small>
                </button>
              </div>
            </div>

            <component :is="callBound ? 'details' : 'div'" class="reservation-extras">
              <summary v-if="callBound">その他の項目</summary>
            <div class="mb-3">
              <label class="form-label">実際に利用する方のお名前（任意）</label>
              <input
                v-model="form.service_recipient_name"
                type="text"
                maxlength="50"
                autocomplete="name"
                class="form-control"
                placeholder="例: 山田 花子"
              >
              <div class="form-text">予約者ご本人の場合は空欄で構いません</div>
            </div>

            <div class="mb-3" v-if="!callBound && nominationFees.length">
              <label class="form-label">指名</label>
              <div class="select-grid">
                <button
                  type="button"
                  class="btn btn-sm select-btn"
                  :class="form.nomination_fee === '' ? 'active' : ''"
                  @click="form.nomination_fee = ''; nominationTouched = true"
                >
                  指名なし
                </button>
                <button
                  v-for="nomination in nominationFees"
                  :key="nomination.id"
                  type="button"
                  class="btn btn-sm select-btn"
                  :class="form.nomination_fee == nomination.id ? 'active' : ''"
                  @click="form.nomination_fee = nomination.id; nominationTouched = true"
                >
                  {{ nomination.name }}<br><small>+{{ formatYen(nomination.price) }}</small>
                </button>
              </div>
            </div>

            <div class="mb-3" v-if="options.length">
              <label class="form-label">オプション</label>
              <div class="select-grid">
                <button
                  v-for="opt in options"
                  :key="opt.id"
                  type="button"
                  class="btn btn-sm select-btn"
                  :class="form.options.includes(opt.id) ? 'active' : ''"
                  @click="toggleOption(opt.id)"
                >
                  {{ opt.name }}<br><small>+{{ formatYen(opt.price) }}</small>
                </button>
              </div>
            </div>

            <div v-if="callBound && !isEdit" class="mb-3">
              <label class="form-label">延長（任意）</label>
              <div class="extension-quick-grid">
                <button
                  v-for="minutes in [0, 15, 30, 60]"
                  :key="minutes"
                  type="button"
                  class="btn btn-sm select-btn"
                  :class="Number(form.extension_duration) === minutes ? 'active' : ''"
                  @click="selectQuickExtension(minutes)"
                >
                  {{ minutes === 0 ? 'なし' : `${minutes}分` }}
                </button>
              </div>
            </div>

            <div class="mb-3" v-else>
              <label class="form-label">延長（任意）</label>
              <div class="form-text mt-0 mb-2">候補を選ぶか、時間と料金を直接入力できます。</div>
              <div class="select-grid">
                <button
                  type="button"
                  class="btn btn-sm select-btn"
                  :class="Number(form.extension_duration) === 0 ? 'active' : ''"
                  @click="selectExtensionTemplate('')"
                >
                  なし
                </button>
                <button
                  v-for="ext in extensions"
                  :key="ext.id"
                  type="button"
                  class="btn btn-sm select-btn"
                  :class="form.extension == ext.id ? 'active' : ''"
                  @click="selectExtensionTemplate(ext.id)"
                >
                  {{ ext.name }}<br>
                  <small>+{{ ext.duration }}分 / +{{ formatYen(ext.price) }}</small>
                </button>
              </div>
              <div class="d-flex flex-wrap gap-2 mt-2 mb-2">
                <button
                  v-for="minutes in [15, 30, 60]"
                  :key="minutes"
                  type="button"
                  class="btn btn-sm btn-outline-secondary"
                  @click="setExtensionDuration(minutes)"
                >
                  {{ minutes }}分
                </button>
              </div>
              <div class="row g-2">
                <div class="col-sm-6">
                  <label class="form-label small">延長時間（分）</label>
                  <input
                    v-model.number="form.extension_duration"
                    type="number"
                    min="0"
                    max="180"
                    step="5"
                    class="form-control"
                  >
                </div>
                <div class="col-sm-6">
                  <label class="form-label small">延長料金（円）</label>
                  <input
                    v-model.number="form.extension_price"
                    type="number"
                    min="0"
                    step="100"
                    class="form-control"
                  >
                </div>
              </div>
            </div>

            <div v-if="isCardPayment" class="mb-3">
              <label class="form-label">オプション代の支払い</label>
              <div class="select-grid select-grid--2">
                <button
                  type="button"
                  class="btn btn-sm select-btn"
                  :class="!form.card_include_options ? 'active' : ''"
                  @click="form.card_include_options = false"
                >
                  オプション代は現金
                </button>
                <button
                  type="button"
                  class="btn btn-sm select-btn"
                  :class="form.card_include_options ? 'active' : ''"
                  @click="form.card_include_options = true"
                >
                  オプション代もカードに含める
                </button>
              </div>
              <div class="form-text">通常は「オプション代は現金」です。</div>
            </div>

            <div class="row">
              <div class="col-md-6">
                <div class="mb-3">
                  <label class="form-label">媒体</label>
                  <select class="form-select" v-model="form.medium">
                    <option value="">-- 未設定 --</option>
                    <option v-for="m in media" :key="m.id" :value="m.id">{{ m.name }}</option>
                  </select>
                </div>
              </div>
              <div class="col-md-6">
                <div class="mb-3">
                  <label class="form-label">割引</label>
                  <select class="form-select" v-model="form.discount">
                    <option value="">-- 割引なし --</option>
                    <option v-for="d in discounts" :key="d.id" :value="d.id">
                      {{ d.name }}（{{ d.discount_type === 'percent' ? d.value + '%' : d.value.toLocaleString() + '円' }}引き）
                    </option>
                  </select>
                  <div v-if="isEdit" class="form-text">延長・指名・割引は、下の「保存」でまとめて反映されます。</div>
                </div>
              </div>
            </div>

            <div v-if="!completedCorrection" class="mb-3">
              <label :for="`${formId}-reception-staff`" class="form-label">受付スタッフ</label>
              <select :id="`${formId}-reception-staff`" class="form-select" v-model="form.reception_staff">
                <option value="">未指定</option>
                <option v-if="isEdit && form.reception_staff && !receptionStaffs.some(s => s.id === Number(form.reception_staff))" :value="form.reception_staff">{{ initialOrder?.reception_staff_name || '以前の受付スタッフ' }}（現在選択不可）</option>
                <option v-for="staff in receptionStaffs" :key="staff.id" :value="staff.id">{{ staff.name }}</option>
              </select>
              <div class="form-text">実際に予約を受け付けたスタッフを選択してください。入力した人の記録は別に残ります。</div>
            </div>

            <div class="mb-3">
              <label class="form-label">備考</label>
              <textarea class="form-control" rows="3" placeholder="備考やメモ..." v-model="form.memo"></textarea>
            </div>

            </component>

            <div v-if="completedCorrection" class="mb-3">
              <label :for="`${formId}-timeline-status`" class="form-label">タイムラインの対応状況</label>
              <select :id="`${formId}-timeline-status`" v-model="form.timeline_status" class="form-select mb-3">
                <option value="AUTO">自動表示</option>
                <option value="SMS_SENT">SMS送信済み</option>
                <option value="SMS_CONFIRMED">SMS確認済み</option>
                <option value="CARD_PAID">カード決済済み</option>
              </select>
              <label :for="`${formId}-correction-reason`" class="form-label">訂正理由（必須）</label>
              <textarea :id="`${formId}-correction-reason`" v-model.trim="correctionReason" class="form-control" maxlength="500" rows="2" required placeholder="入力漏れの訂正など"></textarea>
            </div>

            <hr>

            <div class="text-center mb-3">
              <h5 v-if="selectedCourse" class="mb-0">合計料金: <strong>{{ formatYen(totalPrice) }}</strong></h5>
              <div v-if="selectedCourse && discountAmount > 0" class="small text-muted mt-1">
                小計 {{ formatYen(subtotalPrice) }} − 割引 {{ formatYen(discountAmount) }}
              </div>
              <div v-if="selectedCourse && isCardPayment" class="card-fee-note mt-2">
                <div class="card-fee-note__total">
                  カード請求額（目安）:
                  <strong>{{ formatYen(cardTotal) }}</strong>
                </div>
                <div class="card-fee-note__breakdown">
                  （{{ formatYen(cardChargeBase) }} ＋ 手数料{{ cardFeeRate }}% {{ formatYen(cardFee) }}）
                </div>
                <div v-if="cardCashDue > 0" class="card-fee-note__cash">
                  来店時に現金で受領するオプション代: <strong>{{ formatYen(cardCashDue) }}</strong>
                </div>
                <div class="card-fee-note__hint">※ 売上計上額は手数料を含みません</div>
              </div>
              <div v-if="selectedCourse && isPayPayPayment" class="card-fee-note mt-2">
                <div class="card-fee-note__total">
                  PayPay請求額（目安）:
                  <strong>{{ formatYen(payPayTotal) }}</strong>
                </div>
                <div class="card-fee-note__breakdown">
                  （{{ formatYen(totalPrice) }} ＋ 手数料{{ payPayFeeRate }}% {{ formatYen(payPayFee) }}）
                </div>
                <div class="card-fee-note__hint">※ 売上計上額は手数料を含みません</div>
              </div>
            </div>
            <div v-if="errorMsg" class="alert alert-danger py-2 mb-2">
              <i class="ti ti-alert-circle me-1"></i>{{ errorMsg }}
            </div>
            <div v-if="editConflict" class="alert alert-warning" role="alert">
              <p class="mb-2">入力中の変更は残っています。最新の内容と比べてから変更し直してください。</p>
              <button type="button" class="btn btn-outline-secondary btn-sm" :disabled="refreshingOrder" @click="checkLatestOrder">最新の予約を確認</button>
              <div v-if="latestOrder" class="mt-2">
                <div>現在のオプション：{{ latestOrder.options?.join('、') || 'なし' }}（{{ formatYen(latestOrder.options_price) }}）</div>
                <div>現在の合計：{{ formatYen(latestOrder.total_price) }}</div>
                <div>支払い方法：{{ paymentMethods.find(p => p.value === latestOrder.payment_method)?.label }}</div>
                <button type="button" class="btn btn-outline-primary btn-sm mt-2" @click="restartWithLatestOrder">最新の内容で入力し直す</button>
              </div>
            </div>
            <div class="d-flex gap-2">
              <button type="button" class="btn btn-outline-secondary flex-fill" @click="onCancel">{{ resolvedCancelLabel }}</button>
              <button type="submit" class="btn btn-success flex-fill" :disabled="submitting || editConflict">
                <span v-if="submitting" class="spinner-border spinner-border-sm me-1"></span>
                <i v-else class="ti" :class="isEdit ? 'ti-device-floppy' : 'ti-check'"></i> {{ resolvedSubmitLabel }}
              </button>
            </div>
          </form>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped lang="scss">
.reservation-extras:is(details) { margin: 16px 0; border-top: 1px solid #e4ece7; }
.reservation-extras summary { padding: 12px 0; cursor: pointer; color: #497668; font-size: 13px; font-weight: 600; }

.form-label {
  font-weight: bold;
}

.order-form--embedded .card {
  border: none;
  box-shadow: none;
}
.order-form--embedded .card-header {
  background: transparent;
  padding-left: 0;
  padding-right: 0;
  border-bottom: 1px solid #eee;
}
.order-form--embedded .card-body {
  padding-left: 0;
  padding-right: 0;
}

.order-form__edit-badge {
  background: #fff3cd;
  color: #7c5e00;
  border: 1px solid #ffd76a;
  font-size: 0.85rem;
  font-weight: bold;
  padding: 0.4rem 0.7rem;
}

.cast-scroll {
  display: flex;
  flex-wrap: nowrap;
  gap: 0.5rem;
  overflow-x: auto;
  padding-bottom: 0.5rem;
  -webkit-overflow-scrolling: touch;
  align-items: center;
  justify-content: flex-start;

  &::-webkit-scrollbar {
    height: 4px;
  }
  &::-webkit-scrollbar-thumb {
    background: #ccc;
    border-radius: 2px;
  }
}

.cast-chip {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.25rem;
  border: 2px solid transparent;
  border-radius: 10px;
  cursor: pointer;
  flex-shrink: 0;
  width: 72px;
  transition: all 0.15s;

  &:hover {
    border-color: var(--bs-primary);
  }

  &.active {
    border-color: var(--bs-primary);
    background: rgba(var(--bs-primary-rgb), 0.08);
  }

  &.has-customer-history:not(.active) {
    border-color: #f2a23a;
    background: #fff8eb;
  }

  &.is-customer-ng {
    border-color: #dc3545;
    background: #fff1f2;
  }

  &__avatar {
    width: 60px;
    height: 60px;
    border-radius: 50%;
    object-fit: cover;

    &--placeholder {
      display: flex;
      align-items: center;
      justify-content: center;
      background: #f0f0f0;
      color: #aaa;
      font-size: 20px;
    }
  }

  &__name {
    font-size: 0.7rem;
    text-align: center;
    line-height: 1.2;
    word-break: keep-all;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    max-width: 100%;
  }

  &__history,
  &__nomination,
  &__customer-ng {
    max-width: 68px;
    padding: 2px 5px;
    border-radius: 999px;
    font-size: 0.58rem;
    font-weight: 700;
    line-height: 1.1;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  &__history { background: #f7a928; color: #3f2a00; }
  &__nomination { background: #ffead0; color: #8a4b00; }
  &__customer-ng { background: #dc3545; color: #fff; }
}

.cast-usage-pill {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 0.72rem;
  font-weight: 700;
  line-height: 1.3;

  &--used { background: #f7a928; color: #3f2a00; }
  &--nomination { background: #ffead0; color: #8a4b00; }
  &--ng { background: #dc3545; color: #fff; }
  &--none { background: #e2e8f0; color: #475569; font-weight: 600; }
}

.customer-attention-panel {
  margin-bottom: 1rem;
  padding: 0.9rem 1rem;
  border: 2px solid #dc3545;
  border-radius: 12px;
  background: #fff5f5;
  color: #5e1f27;

  &__title { margin-bottom: 0.5rem; font-weight: 800; }
  &__memo { white-space: pre-wrap; font-size: 0.82rem; line-height: 1.6; }
}

.select-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(120px, 1fr));
  gap: 0.5rem;

  @media (max-width: 575.98px) {
    grid-template-columns: repeat(3, 1fr);
  }

  &--3 {
    grid-template-columns: repeat(3, 1fr);
  }

  &--2 {
    grid-template-columns: repeat(2, 1fr);
  }
}

.extension-quick-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0.5rem;
}

.selected-customer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0.75rem 1rem;
  border: 1px solid var(--bs-primary);
  border-radius: 8px;
  background: rgba(var(--bs-primary-rgb), 0.06);
}

.customer-results {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  max-height: 320px;
  overflow-y: auto;
  border: 1px solid #dee2e6;
  border-radius: 8px;
  padding: 0.25rem;
  background: #fff;
}

.customer-result-item {
  display: block;
  width: 100%;
  text-align: left;
  padding: 0.5rem 0.75rem;
  border: 1px solid transparent;
  border-radius: 6px;
  background: #fff;
  cursor: pointer;
  transition: all 0.1s;

  &:hover {
    border-color: var(--bs-primary);
    background: rgba(var(--bs-primary-rgb), 0.05);
  }
}

.select-btn {
  border: 1px solid #dee2e6;
  background: #fff;
  border-radius: 8px;
  padding: 0.5rem 0.25rem;
  text-align: center;
  line-height: 1.3;
  transition: all 0.15s;
  width: 100%;

  &:hover {
    border-color: var(--bs-primary);
  }

  &.active {
    background: var(--bs-primary);
    border-color: var(--bs-primary);
    color: #fff;
  }
}

.card-fee-note {
  font-size: 0.85rem;
  color: #7c2d12;
  background: #fff7ed;
  border: 1px dashed #fb923c;
  border-radius: 6px;
  padding: 0.5rem 0.75rem;
  display: inline-block;

  &__total strong { color: #c2410c; font-size: 1rem; }
  &__breakdown { font-size: 0.8rem; color: #9a3412; margin-top: 2px; }
  &__hint { font-size: 0.7rem; color: #78350f; margin-top: 2px; opacity: 0.8; }
}
</style>
