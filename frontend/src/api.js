import { selectedStoreId, setSelectedStoreId, scopedExportUrl } from './storeSelection.js'
import { withRoomOverlapConfirmation } from './roomOverlapConfirmation.js'

const API_ORIGIN = import.meta.env?.VITE_API_BASE_URL || ''
const BASE = `${API_ORIGIN}/api`
let csrfToken = ''

function getCookie(name) {
  const v = document.cookie.match('(^|;)\\s*' + name + '\\s*=\\s*([^;]+)')
  return v ? v.pop() : ''
}

// 電話番号正規化: 全角→半角、+81/81 → 0、数字以外を除去
export function normalizePhone(raw) {
  if (raw == null) return ''
  let s = String(raw)
    .replace(/[０-９]/g, ch => String.fromCharCode(ch.charCodeAt(0) - 0xFEE0))
    .replace(/[－−ー―‐]/g, '-')
    .trim()
  if (s.startsWith('+81')) s = '0' + s.slice(3)
  s = s.replace(/\D/g, '')
  if (s.startsWith('81') && s.length >= 11) s = '0' + s.slice(2)
  return s
}

function csrfRejected(status, data) {
  return status === 403 && typeof data?.detail === 'string'
    && /^CSRF Failed: CSRF token .* incorrect\.$/.test(data.detail)
}

async function request(method, path, body, callId = null, retried = false) {
  const opts = {
    method,
    headers: { 'Content-Type': 'application/json' },
    credentials: API_ORIGIN ? 'include' : 'same-origin',
  }
  if (method !== 'GET') {
    opts.headers['X-CSRFToken'] = csrfToken || getCookie('csrftoken')
  }
  if (callId) {
    opts.headers['X-Roomink-Call'] = String(callId)
  } else if (selectedStoreId() && !path.startsWith('/op/cti/work-queue/') && !path.match(/^\/op\/cti\/calls\/\d+\/context\//) && !path.startsWith('/auth/store-') && !path.startsWith('/cu/') && !path.startsWith('/cast/') && !path.startsWith('/public/')) {
    opts.headers['X-Roomink-Store'] = selectedStoreId()
  }
  if (body !== undefined) opts.body = JSON.stringify(body)

  const res = await fetch(`${BASE}${path}`, opts)
  const data = await res.json().catch(() => null)

  if (data?.csrf_token) {
    csrfToken = data.csrf_token
  }

  if (!res.ok) {
    if (method !== 'GET' && !retried && csrfRejected(res.status, data)) {
      await request('GET', '/auth/csrf/')
      return request(method, path, body, callId, true)
    }
    const msg =
      (csrfRejected(res.status, data) ? 'ログイン情報が更新されています。画面を再読み込みしてから、もう一度お試しください。' : '') || data?.detail ||
      (typeof data === 'object' && data !== null
        ? Object.values(data).flat().join('\n')
        : '') ||
      `Error ${res.status}`
    const err = new Error(msg)
    // 呼び出し側で detail 以外（週次シフトの日別エラー等）も参照できるようにする
    err.data = data
    err.status = res.status
    throw err
  }
  if (['/auth/login/', '/cu/login/', '/cu/activate/'].includes(path)) setSelectedStoreId(null)
  return data
}

async function upload(path, formData, retried = false) {
  const opts = {
    method: 'POST',
    headers: { 'X-CSRFToken': csrfToken || getCookie('csrftoken') },
    credentials: API_ORIGIN ? 'include' : 'same-origin',
    body: formData,
  }
  if (selectedStoreId()) opts.headers['X-Roomink-Store'] = selectedStoreId()
  const res = await fetch(`${BASE}${path}`, opts)
  const data = await res.json().catch(() => null)
  if (!res.ok) {
    if (!retried && csrfRejected(res.status, data)) {
      await request('GET', '/auth/csrf/')
      return upload(path, formData, true)
    }
    const msg = data?.detail || `Error ${res.status}`
    const err = new Error(msg)
    err.data = data
    err.status = res.status
    throw err
  }
  return data
}

// CSV preview/apply may run in a tab opened before another tab logged in.
// Refresh first; retry only a CSRF rejection, which occurs before processing.
async function shiftCsvRequest(send) {
  await request('GET', '/auth/csrf/')
  return send()
}

async function allShifts(params) {
  let path = `/shifts/${params ? '?' + params : '?limit=500'}`
  const rows = []
  const visited = new Set()
  while (path) {
    if (visited.has(path)) throw new Error('シフト一覧を読み込めませんでした。再読み込みしてください。')
    visited.add(path)
    const data = await request('GET', path)
    if (Array.isArray(data)) return data
    rows.push(...(data?.results || []))
    if (!data?.next) break
    const next = new URL(data.next, 'https://roomink.invalid')
    if (next.pathname !== '/api/shifts/') throw new Error('シフト一覧の続きを読み込めませんでした')
    path = `/shifts/${next.search}`
  }
  return rows
}

// ページネーション対応: results 配列があればそちらを返す
async function listRequest(method, path) {
  const data = await request(method, path)
  if (data && typeof data === 'object' && Array.isArray(data.results)) {
    return data.results
  }
  return data
}

function reservationContextPath(id, { excludeOrderId } = {}) {
  const query = excludeOrderId ? `?exclude_order=${encodeURIComponent(excludeOrderId)}` : ''
  return `/customers/${id}/reservation-context/${query}`
}

// A separate immutable client for each open call. Never mutates the dashboard's
// selection; the server resolves the store from the persisted call on every request.
export function callApi(callId) {
  if (!/^[1-9]\d*$/.test(String(callId))) throw new Error('着信の指定が正しくありません')
  const send = (method, path, body) => request(method, path, body, callId)
  const list = async (path) => { const data = await send('GET', path); return data?.results || data }
  return Object.freeze({
    getReceptionStaffs: () => send('GET', '/orders/reception-staffs/'),
    getCustomers: () => list('/customers/?limit=1000'),
    getCasts: () => list('/casts/?limit=200'),
    getCourses: () => list('/courses/?limit=200'),
    getOptions: () => list('/options/?limit=200'),
    getExtensions: () => list('/extensions/?limit=200'),
    getNominationFees: () => list('/nomination-fees/?limit=200'),
    getMedia: () => list('/media/?limit=200'),
    getDiscounts: () => list('/discounts/?limit=200'),
    getPaymentFeeSettings: () => send('GET', '/op/payment-fee-settings/'),
    getSchedule: (date) => send('GET', `/op/schedule/?date=${encodeURIComponent(date)}`),
    getCustomer: (id) => send('GET', `/customers/${id}/`),
    getCustomerReservationContext: (id, options) => send('GET', reservationContextPath(id, options)),
    searchCustomerByPhone: (phone) => list(`/customers/?phone=${encodeURIComponent(phone)}`),
    searchCustomers: (query) => list(`/customers/?search=${encodeURIComponent(query)}`),
    createCustomer: (body) => send('POST', '/customers/', body),
    createOrder: (body) => send('POST', '/orders/', body),
    confirmOrder: (id) => send('POST', `/orders/${id}/confirm/`),
    markSeen: () => send('POST', '/op/cti/calls/mark-seen/', { call_ids: [callId] }),
    start: () => send('POST', `/op/cti/calls/${callId}/start/`, {}),
    done: () => send('POST', `/op/cti/calls/${callId}/done/`, {}),
    saveInquiry: (body) => send('POST', `/op/cti/calls/${callId}/notes/`, { body, complete_reception: true }),
  })
}

export const api = {
  // Auth
  csrf: () => request('GET', '/auth/csrf/'),
  login: async (username, password) => {
    const data = await request('POST', '/auth/login/', { username, password })
    setSelectedStoreId(null)
    return data
  },
  logout: async () => {
    const data = await request('POST', '/auth/logout/')
    setSelectedStoreId(null)
    return data
  },
  me: async () => {
    const data = await request('GET', '/auth/me/')
    if (['staff', 'manager'].includes(data.role)) setSelectedStoreId(data.store_id)
    return data
  },
  getStoreAccess: () => request('GET', '/auth/store-access/'),
  getStoreInvitations: () => request('GET', '/op/store-invitations/'),
  inviteToStore: (body) => request('POST', '/op/store-invitations/', body),
  revokeStoreInvitation: (id) => request('POST', `/op/store-invitations/${id}/revoke/`, {}),
  respondStoreInvitation: (id, action) => request('POST', `/auth/store-invitations/${id}/respond/`, { action }),
  getOperationGroup: () => request('GET', '/op/operation-group/'),
  createOperationGroupStaff: (body) => request('POST', '/op/operation-group/staff/', body),
  inviteToOperationGroup: (body) => request('POST', '/op/operation-group/invitations/', body),
  setOperationGroupManager: (body) => request('POST', '/op/operation-group/managers/', body),
  getWorkDevices: () => request('GET', '/op/work-devices/'),
  getVoiceRoutes: () => request('GET', '/op/voice-route/'),
  getWorkDiagnostics: (callId) => request('GET', '/op/work-diagnostics/' + (callId ? '?call_id=' + encodeURIComponent(callId) : '')),
  setVoiceRoute: (store_id, receiver) => request('POST', '/op/voice-route/', { store_id, receiver }),
  approveWorkDevice: (body) => request('POST', '/op/work-devices/approve/', body),
  setWorkDeviceAction: (id, action) => request('POST', `/op/work-devices/${id}/action/`, { action }),
  updateProfile: (body) => request('PATCH', '/auth/profile/', body),
  changePassword: (body) => request('POST', '/auth/change-password/', body),
  getSystemAnnouncements: () => request('GET', '/auth/announcements/'),
  markSystemAnnouncementsRead: (announcementIds = [], all = false) => request(
    'POST',
    '/auth/announcements/',
    all ? { all: true } : { announcement_ids: announcementIds },
  ),

  // In-app support assistant
  supportChat: (body) => request('POST', '/support/chat/', body),
  resolveSupportConversation: (id) => request('POST', `/support/conversations/${id}/resolve/`, {}),
  markSupportConversationUnresolved: (id, reason) => request(
    'POST',
    `/support/conversations/${id}/unresolved/`,
    { reason },
  ),
  escalateSupportConversation: (id) => request(
    'POST',
    `/support/conversations/${id}/escalate/`,
    {},
  ),
  submitSupportFeatureRequest: (body) => request('POST', '/support/feature-requests/', body),
  getMySupportConversations: () => request('GET', '/support/conversations/'),
  getMySupportConversation: (id) => request('GET', `/support/conversations/${id}/`),
  getSupportConversations: (status = '') => request(
    'GET',
    `/op/support/conversations/${status ? '?status=' + encodeURIComponent(status) : ''}`,
  ),
  getSupportConversation: (id) => request('GET', `/op/support/conversations/${id}/`),
  replySupportConversation: (id, message) => request(
    'POST',
    `/op/support/conversations/${id}/reply/`,
    { message },
  ),
  cancelSupportAutoReply: (id) => request(
    'POST',
    `/op/support/conversations/${id}/cancel-auto-reply/`,
    {},
  ),

  // Schedule
  getSchedule: (date) => request('GET', `/op/schedule/?date=${date}`),
  getRoomSchedule: (date) => request('GET', `/op/room-schedule/?date=${date}`),

  // Orders
  getOrders: (params = '') => listRequest('GET', `/orders/${params ? '?' + params : '?limit=200'}`),
  getOrdersPage: (params = '') => request('GET', `/orders/?${params}`),
  getOrder: (id) => request('GET', `/orders/${id}/`),
  updateOrder: (id, body) => request('PATCH', `/orders/${id}/`, body),
  correctOrderAccounting: (id, body) => request('POST', `/orders/${id}/correct-accounting/`, body),
  createOrder: (body) => request('POST', '/orders/', body),
  confirmOrder: (id) => request('POST', `/orders/${id}/confirm/`),
  retryBookingSms: (id) => request('POST', `/orders/${id}/retry-booking-sms/`),
  sendCardPaymentRequest: (id) => request('POST', `/orders/${id}/send-card-payment-request/`),
  confirmCardPayment: (id) => request('POST', `/orders/${id}/confirm-card-payment/`),
  cancelOrder: (id, body = {}) => request('POST', `/orders/${id}/cancel/`, body),
  getCancellationCheckout: (id) => request('GET', `/orders/${id}/cancellation-checkout/`),
  doneOrder: (id, action, expected_updated_at) => request('POST', `/orders/${id}/advance/`, { action, expected_updated_at }),
  applyExtension: (id, body) => request('POST', `/orders/${id}/apply_extension/`, body),
  applyNominationFee: (id, nomination_fee_id) => request('POST', `/orders/${id}/apply_nomination_fee/`, { nomination_fee_id }),
  applyDiscount: (id, discount_id) => request('POST', `/orders/${id}/apply_discount/`, { discount_id }),
  applyMedium: (id, medium_id) => request('POST', `/orders/${id}/apply_medium/`, { medium_id }),
  linkOrderServiceRecipient: (id, customer_id) => request(
    'POST',
    `/orders/${id}/link-service-recipient/`,
    { customer_id },
  ),
  opOrderCastAck: (id) => request('POST', `/op/orders/${id}/cast-ack/`),

  getCastInvitation: id => request('POST', `/casts/${id}/login-invitation/`, {}),
  removeCastAccount: (id, account_version) => request('POST', `/casts/${id}/remove-account/`, { account_version }),
  provisionCastAccount: (id, body) => request(
    'POST',
    `/casts/${id}/provision-account/`,
    body,
  ),

  // Customers
  getLegacyHistories: (params = '') => request('GET', `/op/legacy-histories/?${params}`),
  getLegacyHistory: (id) => request('GET', `/op/legacy-histories/${id}/`),
  getCustomers: (params = '') => listRequest('GET', `/customers/${params ? '?' + params : '?limit=1000'}`),
  getCustomersPage: (params = '') => request('GET', `/customers/?${params}`),
  getCustomer: (id) => request('GET', `/customers/${id}/`),
  getCustomerReservationContext: (id, options) => request('GET', reservationContextPath(id, options)),
  createCustomer: (body) => request('POST', '/customers/', body),
  updateCustomer: (id, body) => request('PATCH', `/customers/${id}/`, body),
  getCustomerInvitation: (id) => request('GET', `/op/customers/${id}/invitation/`),
  reissueCustomerInvitation: (id) => request('POST', `/op/customers/${id}/invitation/`, {}),
  getCustomerDuplicates: (id) => request('GET', `/customers/${id}/duplicates/`),
  mergeCustomer: (keepId, mergeId) => request('POST', `/customers/${keepId}/merge/`, { merge_id: mergeId }),
  checkCustomerDuplicate: (phone, name) => {
    const params = new URLSearchParams()
    if (phone) params.set('phone', phone)
    if (name) params.set('name', name)
    return request('GET', `/customers/check-duplicate/?${params}`)
  },
  searchCustomerByPhone: async (phone) => {
    const normalized = normalizePhone(phone)
    if (!normalized || normalized.length < 6) return []
    return listRequest('GET', `/customers/?phone=${encodeURIComponent(normalized)}`)
  },
  searchCustomers: (query) => listRequest('GET', `/customers/?search=${encodeURIComponent(query)}`),

  // Casts
  getCasts: () => listRequest('GET', '/casts/?limit=200'),
  createCast: (body) => request('POST', '/casts/', body),
  updateCast: (id, body) => request('PATCH', `/casts/${id}/`, body),
  deleteCast: (id) => request('DELETE', `/casts/${id}/`),

  // Staffs
  getStaffs: () => listRequest('GET', '/staffs/?limit=200'),
  getReceptionStaffs: () => request('GET', '/orders/reception-staffs/'),
  createStaff: (body) => request('POST', '/staffs/', body),
  updateStaff: (id, body) => request('PATCH', `/staffs/${id}/`, body),
  deleteStaff: (id) => request('DELETE', `/staffs/${id}/`),

  // Courses
  getCourses: () => listRequest('GET', '/courses/?limit=200'),
  createCourse: (body) => request('POST', '/courses/', body),
  updateCourse: (id, body) => request('PATCH', `/courses/${id}/`, body),
  deleteCourse: (id) => request('DELETE', `/courses/${id}/`),

  // Options
  getOptions: () => listRequest('GET', '/options/?limit=200'),
  createOption: (body) => request('POST', '/options/', body),
  updateOption: (id, body) => request('PATCH', `/options/${id}/`, body),
  deleteOption: (id) => request('DELETE', `/options/${id}/`),

  // Rooms
  getRooms: () => listRequest('GET', '/rooms/?limit=200'),
  createRoom: (body) => request('POST', '/rooms/', body),
  updateRoom: (id, body) => request('PATCH', `/rooms/${id}/`, body),
  deleteRoom: (id) => request('DELETE', `/rooms/${id}/`),
  getAreas: () => listRequest('GET', '/areas/?limit=200'),
  createArea: (body) => request('POST', '/areas/', body),
  updateArea: (id, body) => request('PATCH', `/areas/${id}/`, body),
  deleteArea: (id) => request('DELETE', `/areas/${id}/`),

  // Extensions
  getExtensions: () => listRequest('GET', '/extensions/?limit=200'),
  createExtension: (body) => request('POST', '/extensions/', body),
  updateExtension: (id, body) => request('PATCH', `/extensions/${id}/`, body),
  deleteExtension: (id) => request('DELETE', `/extensions/${id}/`),

  // NominationFees
  getNominationFees: () => listRequest('GET', '/nomination-fees/?limit=200'),
  createNominationFee: (body) => request('POST', '/nomination-fees/', body),
  updateNominationFee: (id, body) => request('PATCH', `/nomination-fees/${id}/`, body),
  deleteNominationFee: (id) => request('DELETE', `/nomination-fees/${id}/`),

  // Discounts
  getDiscounts: () => listRequest('GET', '/discounts/?limit=200'),
  createDiscount: (body) => request('POST', '/discounts/', body),
  updateDiscount: (id, body) => request('PATCH', `/discounts/${id}/`, body),
  deleteDiscount: (id) => request('DELETE', `/discounts/${id}/`),

  // Media
  getMedia: () => listRequest('GET', '/media/?limit=200'),
  createMedium: (body) => request('POST', '/media/', body),
  updateMedium: (id, body) => request('PATCH', `/media/${id}/`, body),
  deleteMedium: (id) => request('DELETE', `/media/${id}/`),

  // PointLogs
  evaluations: (mine, month) => request('GET', `/${mine ? 'cast/' : ''}evaluations/?month=${encodeURIComponent(month)}`),
  adjustEvaluation: (body) => request('POST', '/evaluations/', body),
  getPointLogs: (params = '') => listRequest('GET', `/point-logs/${params ? '?' + params : '?limit=500'}`),
  createPointLog: (body) => request('POST', '/point-logs/', body),
  updatePointLog: (id, body) => request('PATCH', `/point-logs/${id}/`, body),
  deletePointLog: (id) => request('DELETE', `/point-logs/${id}/`),

  // CastExpenses
  getCastExpenses: (params = '') => listRequest('GET', `/cast-expenses/${params ? '?' + params : '?limit=500'}`),
  createCastExpense: (body) => request('POST', '/cast-expenses/', body),
  updateCastExpense: (id, body) => request('PATCH', `/cast-expenses/${id}/`, body),
  deleteCastExpense: (id) => request('DELETE', `/cast-expenses/${id}/`),

  // CastExpenseTemplates（固定雑費テンプレ）
  getCastExpenseTemplates: (castId) => listRequest('GET', `/cast-expense-templates/?cast=${castId}&limit=200`),
  createCastExpenseTemplate: (body) => request('POST', '/cast-expense-templates/', body),
  updateCastExpenseTemplate: (id, body) => request('PATCH', `/cast-expense-templates/${id}/`, body),
  setCastExpenseTemplateActive: (id, isActive, expectedUpdatedAt) => request('PATCH', `/cast-expense-templates/${id}/`, { is_active: isActive, expected_updated_at: expectedUpdatedAt }),
  restoreCastExpenseTemplate: (id, body) => request('POST', `/cast-expense-templates/${id}/restore/`, body),
  getCastExpenseTemplateHistories: (castId) => listRequest('GET', `/cast-expense-template-histories/?cast=${castId}&limit=200`),
  getCastExpenseTemplateHistoriesByTemplate: (templateId) => listRequest('GET', `/cast-expense-template-histories/?template=${templateId}&limit=200`),

  // Shifts
  getShifts: (params = '') => allShifts(params),
  createShift: (body) => withRoomOverlapConfirmation(data => request('POST', '/shifts/', data), body),
  updateShift: (id, body) => withRoomOverlapConfirmation(data => request('PATCH', `/shifts/${id}/`, data), body),
  deleteShift: (id) => request('DELETE', `/shifts/${id}/`),
  clockInShift: (id) => request('POST', `/shifts/${id}/clock-in/`),
  clearClockInShift: (id) => request('POST', `/shifts/${id}/clear-clock-in/`),

  // Cast unavailable times（休憩・遅刻・早退・中抜け等）
  getCastUnavailableTimes: (date) => listRequest('GET', `/cast-unavailable-times/?date=${date}&limit=500`),
  createCastUnavailableTime: (body) => request('POST', '/cast-unavailable-times/', body),
  updateCastUnavailableTime: (id, body) => request('PATCH', `/cast-unavailable-times/${id}/`, body),
  deleteCastUnavailableTime: (id) => request('DELETE', `/cast-unavailable-times/${id}/`),

  // 週次シフト入力（1キャスト×1週間まとめて登録）
  getWeeklyShifts: (castId, weekStart) => request('GET', `/op/shifts/weekly/?cast=${castId}&week_start=${weekStart}`),
  createWeeklyShifts: (body) => withRoomOverlapConfirmation(data => request('POST', '/op/shifts/weekly/', data), body),
  deleteWeeklyShifts: (body) => request('DELETE', '/op/shifts/weekly/', body),

  // タイムライン並び替え（キャスト別表示の display_order）
  getScheduleCastOrder: (date) => request('GET', `/op/schedule-cast-order/?date=${date}`),
  saveScheduleCastOrder: (body) => request('POST', '/op/schedule-cast-order/', body),

  // SMS文面設定 / SMS送信履歴
  getSmsTemplates: () => request('GET', '/op/sms-templates/'),
  getSmsUsage: (month = '') => request('GET', `/op/sms-usage/${month ? `?month=${encodeURIComponent(month)}` : ''}`),
  previewSmsTemplate: (body) => request('POST', '/op/sms-templates/', body),
  updateSmsTemplates: (items, cardPaymentUrl) => request('PUT', '/op/sms-templates/', {
    items,
    card_payment_url: cardPaymentUrl,
  }),
  getPublicBookingSettings: () => request('GET', '/op/public-booking-settings/'),
  updatePublicBookingSettings: (body) => request('PATCH', '/op/public-booking-settings/', body),
  getBusinessDaySettings: () => request('GET', '/op/business-day-settings/'),
  updateBusinessDaySettings: (body) => request('PATCH', '/op/business-day-settings/', body),
  testPublicBookingNotificationEmail: (email) => request(
    'POST',
    '/op/public-booking-settings/test-email/',
    { email },
  ),
  getSipProvisioningSettings: () => request('GET', '/op/sip-provisioning/settings/'),
  updateSipProvisioningSettings: (body) => request('PATCH', '/op/sip-provisioning/settings/', body),
  getSipReceptionDevices: () => request('GET', '/op/sip-reception-devices/'),
  createSipReceptionDevice: (body) => request('POST', '/op/sip-reception-devices/', body),
  issueSipReceptionDeviceLink: (id) => request('POST', `/op/sip-reception-devices/${id}/provision/`, {}),
  deactivateSipReceptionDevice: (id) => request('POST', `/op/sip-reception-devices/${id}/deactivate/`, {}),
  getOrderSmsLogs: (id) => request('GET', `/op/orders/${id}/sms-logs/`),
  getOrderGuidance: (id) => request('POST', `/orders/${id}/manual-guidance/`, {}),
  getGuestReservation: (token) => request('GET', `/public/reservations/${encodeURIComponent(token)}/`),

  // Cast
  getCastToday: (date = '', { includeCompleted = false } = {}) => {
    const params = new URLSearchParams()
    if (date) params.set('date', date)
    if (includeCompleted) params.set('include_completed', '1')
    return request('GET', params.size ? `/cast/today/?${params}` : '/cast/today/')
  },
  getCastCustomers: (query = '') => request(
    'GET',
    `/cast/customers/${query ? `?q=${encodeURIComponent(query)}` : ''}`,
  ),
  getCastCustomer: (id) => request('GET', `/cast/customers/${id}/`),
  updateCastCustomerMemo: (id, memo) => request(
    'PATCH',
    `/cast/customers/${id}/`,
    { memo },
  ),
  getCastSchedule: (date = '', weekStart = '') => request(
    'GET',
    date
      ? `/cast/schedule/?date=${encodeURIComponent(date)}${weekStart ? `&week_start=${encodeURIComponent(weekStart)}` : ''}`
      : '/cast/schedule/',
  ),
  getCastTodaySales: () => request('GET', '/cast/today-sales/'),
  ackOrder: (id) => request('POST', `/cast/orders/${id}/ack/`),
  updateCastOrderOptions: (id, optionIds, updatedAt) => request('POST', `/cast/orders/${id}/options/`, { option_ids: optionIds, expected_updated_at: updatedAt }),
  startCastOrder: (id) => request('POST', `/cast/orders/${id}/start/`, {}),
  completeCastOrder: (id) => request('POST', `/cast/orders/${id}/complete/`, {}),
  getCastLineLink: () => request('GET', '/cast/line-link/'),
  castLineLinkAction: (action) => request('POST', '/cast/line-link/', { action }),
  getCastPoints: () => request('GET', '/cast/points/'),
  getCastCheckout: (date = '') => request('GET', `/cast/checkout/${date ? '?date=' + encodeURIComponent(date) : ''}`),
  getCastAttendance: () => request('GET', '/cast/attendance/'),
  punchCastAttendance: (shiftId, action) => request('POST', '/cast/attendance/', { shift_id: shiftId, action }),
  getManagerAttendance: (date) => request('GET', `/op/attendance/?date=${encodeURIComponent(date)}`),
  correctAttendance: (body) => request('POST', '/op/attendance/', body),
  getCastRoomCash: (date, room = '') => request('GET', `/cast/room-cash/?date=${encodeURIComponent(date)}${room ? `&room=${encodeURIComponent(room)}` : ''}`),
  saveCastRoomCashCount: (body) => request('POST', '/cast/room-cash/', body),
  submitCastCheckout: (body) => request('POST', '/cast/checkout/', body),
  getCastShiftConfirm: () => request('GET', '/cast/shift-confirm/'),
  confirmCastShift: (shiftId) => request('POST', '/cast/shift-confirm/', { shift_id: shiftId }),

  // Cast Checkouts（manager側: 退勤提出一覧/確認）
  getCastCheckouts: (params = '') => listRequest('GET', `/cast-checkouts/${params ? '?' + params : '?limit=200'}`),
  // count/next/previous を保持したまま返す版（ページネーションUI用）
  getCastCheckoutsPage: (params = '') => request('GET', `/cast-checkouts/${params ? '?' + params : ''}`),
  getCastCheckoutDetail: (id) => request('GET', `/cast-checkouts/${id}/`),
  registerCheckoutByStore: (body) => request('POST', '/cast-checkouts/register-by-store/', body),
  updateCastCheckoutManagerMemo: (id, managerMemo) => request('PATCH', `/cast-checkouts/${id}/`, { manager_memo: managerMemo }),
  reviewCastCheckout: (id, managerMemo) => request('POST', `/cast-checkouts/${id}/review/`, managerMemo !== undefined ? { manager_memo: managerMemo } : {}),
  returnCastCheckout: (id, managerMemo) => request('POST', `/cast-checkouts/${id}/return_to_cast/`, managerMemo !== undefined ? { manager_memo: managerMemo } : {}),
  resetCastCheckout: (id) => request('POST', `/cast-checkouts/${id}/reset_to_submitted/`),
  updateCastCheckoutCashSettlement: (id, body) => request('PATCH', `/cast-checkouts/${id}/cash-settlement/`, body),
  correctCastCheckoutCashReceipt: (id, body) => request('PATCH', `/cast-checkouts/${id}/cash-receipt-correction/`, body),
  recordCastCheckoutOfficePayment: (id, body) => request('POST', `/cast-checkouts/${id}/office-payment/`, body),
  getRoomCashSummary: (date) => request('GET', `/cast-checkouts/room-cash/?date=${encodeURIComponent(date)}`),
  getEnvelopeReceipts: (date) => request('GET', `/op/envelope-receipts/?date=${encodeURIComponent(date)}`),
  getCastAccounting: (date) => request('GET', `/op/cast-accounting/?date=${encodeURIComponent(date)}`),
  saveCastAccounting: (body) => request('POST', '/op/cast-accounting/', body),
  saveEnvelopeReceipt: (body) => request('POST', '/op/envelope-receipts/', body),
  saveRoomCashCount: (body) => request('POST', '/cast-checkouts/room-cash/', body),
  getCastCheckoutsExportUrl: (params = '') => scopedExportUrl(`${BASE}/cast-checkouts/export_csv/${params ? '?' + params : ''}`),

  // Cast Adjustments（調整金台帳, Phase 3-E / manager側）
  getCastAdjustments: (params = '') => listRequest('GET', `/cast-adjustments/${params ? '?' + params : '?limit=500'}`),
  createCastAdjustment: (body) => request('POST', '/cast-adjustments/', body),
  updateCastAdjustment: (id, body) => request('PATCH', `/cast-adjustments/${id}/`, body),
  resolveCastAdjustment: (id, resolvedMemo) => request('POST', `/cast-adjustments/${id}/resolve/`, resolvedMemo !== undefined ? { resolved_memo: resolvedMemo } : {}),
  voidCastAdjustment: (id, resolvedMemo) => request('POST', `/cast-adjustments/${id}/void/`, resolvedMemo !== undefined ? { resolved_memo: resolvedMemo } : {}),
  getCastAdjustmentsExportUrl: (params = '') => scopedExportUrl(`${BASE}/cast-adjustments/export_csv/${params ? '?' + params : ''}`),

  // Cast Adjustments（cast本人側）
  getCastAdjustmentsMypage: () => request('GET', '/cast/adjustments/'),

  // Cast Notes（ノート/施術マニュアル, manager側）
  getCastNotes: (params = '') => listRequest('GET', `/cast-notes/${params ? '?' + params : '?limit=200'}`),
  createCastNote: (body) => request('POST', '/cast-notes/', body),
  updateCastNote: (id, body) => request('PATCH', `/cast-notes/${id}/`, body),
  deleteCastNote: (id) => request('DELETE', `/cast-notes/${id}/`),
  publishCastNote: (id) => request('POST', `/cast-notes/${id}/publish/`),
  unpublishCastNote: (id) => request('POST', `/cast-notes/${id}/unpublish/`),
  archiveCastNote: (id) => request('POST', `/cast-notes/${id}/archive/`),
  moveCastNote: (id, direction) => request('POST', `/cast-notes/${id}/move/`, { direction }),
  placeCastNote: (id, targetId, position) => request('POST', `/cast-notes/${id}/place/`, { target_id: targetId, position }),
  pinCastNote: (id) => request('POST', `/cast-notes/${id}/pin/`),
  unpinCastNote: (id) => request('POST', `/cast-notes/${id}/unpin/`),

  // Cast Notes（cast本人側）
  getCastNotesMypage: (params = '') => request('GET', `/cast/notes/${params ? '?' + params : ''}`),

  // Shift Confirm Alerts（出勤確認アラート土台, Phase 3-F / Phase 4で通知ログ土台を追加）
  getShiftConfirmAlerts: (date) => request('GET', `/op/shift-confirm-alerts/${date ? '?date=' + encodeURIComponent(date) : ''}`),
  getShiftConfirmNotificationLogs: (params = '') => listRequest('GET', `/shift-confirm-notification-logs/${params ? '?' + params : '?limit=200'}`),
  markShiftConfirmNotificationTest: (shiftId, body) => request('POST', `/op/shift-confirm-alerts/${shiftId}/mark_notification_test/`, body),

  // Payment Fee Settings（決済手数料設定, 参考値）
  getPaymentFeeSettings: () => request('GET', '/op/payment-fee-settings/'),
  updatePaymentFeeSettings: (body) => request('PATCH', '/op/payment-fee-settings/', body),

  getCastShiftRequests: (params = '') => listRequest('GET', `/cast/shift-requests/${params ? '?' + params : '?limit=200'}`),
  getCastShiftRequestTimeSettings: () => request('GET', '/cast/shift-request-time-settings/'),
  createCastShiftRequest: (body) => request('POST', '/cast/shift-requests/', body),
  createCastShiftRequestsBulk: (body) => request('POST', '/cast/shift-requests/bulk-create/', body),
  updateCastShiftRequest: (id, body) => request('PATCH', `/cast/shift-requests/${id}/`, body),
  cancelCastShiftRequest: (id) => request('POST', `/cast/shift-requests/${id}/cancel/`),

  // Op ShiftRequests
  getOpShiftRequests: (params = '') => listRequest('GET', `/op/shift-requests/${params ? '?' + params : '?limit=200'}`),
  approveShiftRequest: (id, body) => withRoomOverlapConfirmation(data => request('POST', `/op/shift-requests/${id}/approve/`, data), body),
  rejectShiftRequest: (id, body) => request('POST', `/op/shift-requests/${id}/reject/`, body),

  // Op ShiftRequests CSV戻し承認の土台（v1: export → preview → apply）
  getOpShiftRequestsExportUrl: (params = '') => scopedExportUrl(`${BASE}/op/shift-requests/export_csv/${params ? '?' + params : ''}`),
  importShiftRequestsPreview: (file) => {
    const fd = new FormData()
    fd.append('file', file)
    return shiftCsvRequest(() => upload('/op/shift-requests/import_preview/', fd))
  },
  applyShiftRequestsImport: (rows) => shiftCsvRequest(() => request('POST', '/op/shift-requests/import_apply/', { rows })),

  // Customer
  customerLogin: (phone, password, storeSlug = '') => request('POST', '/cu/login/', { phone, password, store_slug: storeSlug }),
  getCustomerActivation: (token, storeSlug = '') => request('POST', '/cu/activate/preview/', { token, store_slug: storeSlug }),
  activateCustomer: (token, password, passwordConfirm) => request('POST', '/cu/activate/', { token, password, password_confirm: passwordConfirm }),
  getPublicBookingOptions: (storeId, date, storeSlug = '') => request(
    'GET',
    `/public/booking/options/?${storeSlug ? `store_slug=${encodeURIComponent(storeSlug)}` : `store=${storeId}`}${date ? `&date=${date}` : ''}`,
  ),
  getPublicBookingSlots: (storeId, castId, courseId, date, storeSlug = '') => request(
    'GET',
    `/public/booking/slots/?${storeSlug ? `store_slug=${encodeURIComponent(storeSlug)}` : `store=${storeId}`}&cast=${castId}&course=${courseId}&date=${date}`,
  ),
  requestPublicBookingVerification: (body) => request('POST', '/public/booking/request-verification/', body),
  confirmPublicBooking: (verificationId, code) => request(
    'POST',
    '/public/booking/confirm/',
    { verification_id: verificationId, code },
  ),
  getOperatorNotifications: () => request('GET', '/op/notifications/'),
  markOperatorNotificationsRead: (notificationIds = [], all = false) => request(
    'POST',
    '/op/notifications/',
    all ? { all: true } : { notification_ids: notificationIds },
  ),
  getCustomerStores: () => request('GET', '/cu/stores/'),
  getCustomerMypage: (storeId, storeSlug = '') => request('GET', `/cu/mypage/${storeSlug ? '?store_slug=' + encodeURIComponent(storeSlug) : (storeId ? '?store=' + storeId : '')}`),
  getBookingOptions: (storeId, storeSlug = '') => request('GET', `/cu/booking/options/${storeSlug ? '?store_slug=' + encodeURIComponent(storeSlug) : (storeId ? '?store=' + storeId : '')}`),
  getAvailableSlots: (castId, date, storeId, storeSlug = '') => request('GET', `/cu/available-slots/?cast=${castId}&date=${date}${storeSlug ? '&store_slug=' + encodeURIComponent(storeSlug) : (storeId ? '&store=' + storeId : '')}`),
  createCustomerBooking: (body, storeId, storeSlug = '') => request('POST', `/cu/bookings/${storeSlug ? '?store_slug=' + encodeURIComponent(storeSlug) : (storeId ? '?store=' + storeId : '')}`, body),
  getCustomerReservation: (id, storeId, storeSlug = '') => request('GET', `/cu/reservations/${id}/${storeSlug ? '?store_slug=' + encodeURIComponent(storeSlug) : (storeId ? '?store=' + storeId : '')}`),

  // CTI
  getCtiQueue: () => request('GET', '/op/cti/queue/'),
  getCtiWorkQueue: () => request('GET', '/op/cti/work-queue/'),
  getCtiCallHistory: (date = '', offset = 0) => request('GET', `/op/cti/history/?${new URLSearchParams({ ...(date ? { date } : {}), offset })}`),
  getCtiCallContext: (id) => request('GET', `/op/cti/calls/${id}/context/`),
  markCtiCallsSeen: (callIds) => request('POST', '/op/cti/calls/mark-seen/', { call_ids: callIds }),
  ctiCallStart: (id) => request('POST', `/op/cti/calls/${id}/start/`),
  ctiCallDone: (id) => request('POST', `/op/cti/calls/${id}/done/`),
  ctiCallAddNote: (id, body) => request('POST', `/op/cti/calls/${id}/notes/`, { body }),

  // Roomink運営（スーパーユーザー専用）
  getPlatformDashboard: (month = '') => request('GET', `/platform/dashboard/${month ? `?month=${encodeURIComponent(month)}` : ''}`),
  setPlatformActiveStore: async (storeId) => {
    const data = await request('POST', '/platform/active-store/', { store_id: storeId })
    setSelectedStoreId(storeId)
    return data
  },

  // Op CallLogs (Phase 3: 手動架電履歴)
  getCallLogs: (params = '') => {
    const qs = typeof params === 'string'
      ? params
      : new URLSearchParams(params).toString()
    return listRequest('GET', `/op/call-logs/${qs ? '?' + qs : ''}`)
  },
  createCallLog: (body) => request('POST', '/op/call-logs/', body),
  addCallNote: (callLogId, body) => request('POST', `/op/call-logs/${callLogId}/add-note/`, { body }),

  // Store Phones (CTI電話番号設定)
  getStorePhones: () => listRequest('GET', '/op/store-phones/?limit=200'),
  createStorePhone: (body) => request('POST', '/op/store-phones/', body),
  updateStorePhone: (id, body) => request('PATCH', `/op/store-phones/${id}/`, body),

  // LINE Alerts
  getLineAlerts: () => request('GET', '/op/line-alerts/'),
  getShiftEndAlerts: (only = false) => request('GET', '/op/shift-end-alerts/' + (only ? '?handover_only=1' : '')),
  acknowledgeEnd: ({ shift_id, ends_at }) => request('POST', '/op/shift-end-alerts/', { shift_id, ends_at }),

  // LINE Settings (store)
  getLineSettings: () => request('GET', '/op/line-settings/'),
  updateLineSettings: (body) => request('PATCH', '/op/line-settings/', body),
  getLineActivation: () => request('GET', '/op/line-activation/'),
  setCastLine: enabled => request('PATCH', '/op/line-activation/', { cast_line_enabled: enabled }),
  startLineActivation: () => request('POST', '/op/line-activation/', {}),

  // Daily Settlement
  recordSettlement: body => request('POST', '/op/settlement-ledger/', body),
  getDailySettlement: (date) => request('GET', `/op/daily-settlement/?date=${date}`),
  lockDailySettlement: (body) => request('POST', '/op/daily-settlement/lock/', body),
  unlockDailySettlement: (body) => request('POST', '/op/daily-settlement/unlock/', body),
  getDailySettlementExportUrl: (date) => scopedExportUrl(`${BASE}/op/daily-settlement/export/?date=${date}`),

  // Sales
  getSalesSummary: (params) => request('GET', `/op/sales-summary/?${params}`),
  getSalesExportUrl: (params) => scopedExportUrl(`${BASE}/op/sales-export.csv?${params}`),
  getCustomersExportUrl: () => scopedExportUrl(`${BASE}/op/customers-export.csv`),

  // Sales Dashboard (Phase 3-D)
  getSalesDashboard: (params) => request('GET', `/op/sales-dashboard/?${params}`),
  getSalesDashboardCastDetail: (params) => request('GET', `/op/sales-dashboard/cast-detail/?${params}`),
  getSalesDashboardExportUrl: (params) => scopedExportUrl(`${BASE}/op/sales-dashboard-export.csv?${params}`),

  // CSV Import
  csvPreview: (model, file) => {
    const fd = new FormData()
    fd.append('file', file)
    return upload(`/op/csv-import/?model=${model}&preview=1`, fd)
  },
  csvImport: (model, file) => {
    const fd = new FormData()
    fd.append('file', file)
    return upload(`/op/csv-import/?model=${model}`, fd)
  },
  getCsvTemplateUrl: (model) => scopedExportUrl(`${BASE}/op/csv-import/template/?model=${model}`),
}
