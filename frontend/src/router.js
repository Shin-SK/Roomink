import { createRouter, createWebHistory } from 'vue-router'
import { api } from './api.js'

// Eager: 初回表示に必要なページのみ
import Dashboard from './pages/op/Dashboard.vue'
import Login from './pages/op/Login.vue'

// Lazy: それ以外は遅延ロード
const Schedule = () => import('./pages/op/Schedule.vue')
const RoomCash = () => import('./pages/op/RoomCash.vue')
const Phone = () => import('./pages/op/Phone.vue')
const OrderDetail = () => import('./pages/op/OrderDetail.vue')
const CustomerList = () => import('./pages/op/CustomerList.vue')
const CustomerDetail = () => import('./pages/op/CustomerDetail.vue')
const LegacyHistories = () => import('./pages/op/LegacyHistories.vue')
const ShiftList = () => import('./pages/op/ShiftList.vue')
const ShiftWeekly = () => import('./pages/op/ShiftWeekly.vue')
const SettingsSmsTemplates = () => import('./pages/op/SettingsSmsTemplates.vue')
const SettingsPublicBooking = () => import('./pages/op/SettingsPublicBooking.vue')
const OpShiftRequests = () => import('./pages/op/OpShiftRequests.vue')
const Settings = () => import('./pages/op/Settings.vue')
const SettingsCasts = () => import('./pages/op/SettingsCasts.vue')
const SettingsRooms = () => import('./pages/op/SettingsRooms.vue')
const SettingsCourses = () => import('./pages/op/SettingsCourses.vue')
const SettingsOptions = () => import('./pages/op/SettingsOptions.vue')
const SettingsExtensions = () => import('./pages/op/SettingsExtensions.vue')
const SettingsNominationFees = () => import('./pages/op/SettingsNominationFees.vue')
const SettingsDiscounts = () => import('./pages/op/SettingsDiscounts.vue')
const SettingsMedia = () => import('./pages/op/SettingsMedia.vue')
const SettingsStaffs = () => import('./pages/op/SettingsStaffs.vue')
const SettingsOperationGroup = () => import('./pages/op/SettingsOperationGroup.vue')
const SettingsWorkDevices = () => import('./pages/op/SettingsWorkDevices.vue')
const SettingsCsvImport = () => import('./pages/op/SettingsCsvImport.vue')
const SettingsLine = () => import('./pages/op/SettingsLine.vue')
const SettingsLineActivation = () => import('./pages/op/SettingsLineActivation.vue')
const SettingsPhones = () => import('./pages/op/SettingsPhones.vue')
const SettingsSetup = () => import('./pages/op/SettingsSetup.vue')
const SettingsManual = () => import('./pages/op/SettingsManual.vue')
const ManualArticle = () => import('./pages/op/ManualArticle.vue')
const CastExpenses = () => import('./pages/op/CastExpenses.vue')
const CastCheckouts = () => import('./pages/op/CastCheckouts.vue')
const CastAdjustments = () => import('./pages/op/CastAdjustments.vue')
const CastNotes = () => import('./pages/op/CastNotes.vue')
const SupportInbox = () => import('./pages/op/SupportInbox.vue')
const SettingsPaymentFees = () => import('./pages/op/SettingsPaymentFees.vue')
const SettingsBusinessDay = () => import('./pages/op/SettingsBusinessDay.vue')
const DailySettlement = () => import('./pages/op/DailySettlement.vue')
const Sales = () => import('./pages/op/Sales.vue')
const SalesSummary = () => import('./pages/op/SalesSummary.vue')
const PointLogs = () => import('./pages/op/PointLogs.vue')
const RoomSchedule = () => import('./pages/op/RoomSchedule.vue')
const Profile = () => import('./pages/op/Profile.vue')
const PlatformDashboard = () => import('./pages/platform/PlatformDashboard.vue')
const CastMypage = () => import('./pages/cast/CastMypage.vue')
const CastOrders = () => import('./pages/cast/CastOrders.vue')
const CastCustomers = () => import('./pages/cast/CastCustomers.vue')
const CastSchedule = () => import('./pages/cast/CastSchedule.vue')
const CastShiftRequests = () => import('./pages/cast/CastShiftRequests.vue')
const CastProfile = () => import('./pages/cast/CastProfile.vue')
const CastManual = () => import('./pages/cast/CastManual.vue')
const CastManualArticle = () => import('./pages/cast/CastManualArticle.vue')
const CuLogin = () => import('./pages/cu/CuLogin.vue')
const CuSignup = () => import('./pages/cu/CuSignup.vue')
const CuActivate = () => import('./pages/cu/CuActivate.vue')
const CuMypage = () => import('./pages/cu/CuMypage.vue')
const CuBooking = () => import('./pages/cu/CuBooking.vue')
const CuSubmitted = () => import('./pages/cu/CuSubmitted.vue')
const CuReservation = () => import('./pages/cu/CuReservation.vue')
const CuProfile = () => import('./pages/cu/CuProfile.vue')
const CuContact = () => import('./pages/cu/CuContact.vue')
const CuHelp = () => import('./pages/cu/CuHelp.vue')
const CuHelpArticle = () => import('./pages/cu/CuHelpArticle.vue')
const PublicBooking = () => import('./pages/public/PublicBooking.vue')
const PublicBookingComplete = () => import('./pages/public/PublicBookingComplete.vue')
const GuestReservation = () => import('./pages/public/GuestReservation.vue')
const PasswordReset = () => import('./pages/PasswordReset.vue')
const AccountSecurity = () => import('./pages/AccountSecurity.vue')
const StoreAccess = () => import('./pages/StoreAccess.vue')

const routes = [
  { path: '/', redirect: '/op/dashboard' },
  { path: '/login', name: 'login', component: Login, meta: { public: true } },
  { path: '/password-reset', name: 'password-reset', component: PasswordReset, meta: { public: true } },
  { path: '/account/security', name: 'account-security', component: AccountSecurity, meta: { requiresAuth: true } },
  { path: '/account/stores', name: 'account-stores', component: StoreAccess, meta: { requiresAuth: true } },
  { path: '/booking', name: 'public-booking', component: PublicBooking, meta: { public: true } },
  { path: '/r/:token', name: 'guest-reservation', component: GuestReservation, meta: { public: true } },
  {
    path: '/public/booking',
    redirect: to => ({ name: 'public-booking', query: to.query }),
    meta: { public: true },
  },
  {
    path: '/booking/complete',
    name: 'public-booking-complete',
    component: PublicBookingComplete,
    meta: { public: true },
  },
  { path: '/op/login', redirect: '/login' },
  { path: '/op', redirect: '/op/dashboard' },
  { path: '/op/dashboard', name: 'dashboard', component: Dashboard },
  { path: '/op/schedule', name: 'schedule', component: Schedule },
  { path: '/op/phone', name: 'phone', component: Phone },
  { path: '/op/orders/:id', name: 'order-detail', component: OrderDetail, props: true },
  { path: '/op/customers', name: 'customer-list', component: CustomerList },
  { path: '/op/legacy-histories', name: 'legacy-histories', component: LegacyHistories },
  { path: '/op/customers/:id', name: 'customer-detail', component: CustomerDetail, props: true },
  { path: '/op/shifts', name: 'shift-list', component: ShiftList },
  { path: '/op/shifts/weekly', name: 'shift-weekly', component: ShiftWeekly },
  { path: '/op/shift-requests', name: 'op-shift-requests', component: OpShiftRequests },
  { path: '/op/rooms', name: 'room-schedule', component: RoomSchedule },
  { path: '/op/cast-expenses', name: 'cast-expenses', component: CastExpenses },
  { path: '/op/cast-checkouts', name: 'cast-checkouts', component: CastCheckouts, meta: { managerOnly: true, settlement: 'view' } },
  { path: '/op/room-cash', name: 'room-cash', component: RoomCash, meta: { managerOnly: true } },
  { path: '/op/cast-adjustments', name: 'cast-adjustments', component: CastAdjustments, meta: { managerOnly: true, settlement: 'adjust' } },
  { path: '/op/cast-notes', name: 'cast-notes', component: CastNotes },
  { path: '/op/support', name: 'support-inbox', component: SupportInbox, meta: { managerOnly: true } },
  { path: '/op/settings/payment-fees', name: 'settings-payment-fees', component: SettingsPaymentFees, meta: { managerOnly: true } },
  { path: '/op/settings/business-day', name: 'settings-business-day', component: SettingsBusinessDay, meta: { managerOnly: true } },
  { path: '/op/daily-settlement', name: 'daily-settlement', component: DailySettlement, meta: { managerOnly: true, settlement: 'view' } },
  { path: '/op/sales', name: 'sales', component: Sales, meta: { managerOnly: true } },
  { path: '/op/sales-summary', name: 'sales-summary', component: SalesSummary, meta: { managerOnly: true } },
  { path: '/op/evaluations', name: 'evaluations', component: () => import('./pages/op/Evaluations.vue') },
  { path: '/op/point-logs', name: 'point-logs', component: PointLogs },
  { path: '/op/settings', name: 'settings', component: Settings },
  { path: '/op/settings/setup', name: 'settings-setup', component: SettingsSetup, meta: { superuserOnly: true } },
  { path: '/op/settings/casts', name: 'settings-casts', component: SettingsCasts, meta: { managerOnly: true } },
  { path: '/op/settings/staffs', name: 'settings-staffs', component: SettingsStaffs, meta: { managerOnly: true } },
  { path: '/op/settings/operation-group', name: 'settings-operation-group', component: SettingsOperationGroup, meta: { operationGroupManagerOnly: true } },
  { path: '/op/settings/work-devices', name: 'settings-work-devices', component: SettingsWorkDevices, meta: { operationGroupManagerOnly: true } },
  { path: '/op/settings/work-diagnostics', name: 'work-diagnostics', component: () => import('./pages/op/WorkDiagnostics.vue'), meta: { operationGroupManagerOnly: true } },
  { path: '/op/settings/rooms', name: 'settings-rooms', component: SettingsRooms, meta: { managerOnly: true } },
  { path: '/op/settings/courses', name: 'settings-courses', component: SettingsCourses, meta: { managerOnly: true } },
  { path: '/op/settings/options', name: 'settings-options', component: SettingsOptions, meta: { managerOnly: true } },
  { path: '/op/settings/extensions', name: 'settings-extensions', component: SettingsExtensions, meta: { managerOnly: true } },
  { path: '/op/settings/nomination-fees', name: 'settings-nomination-fees', component: SettingsNominationFees, meta: { managerOnly: true } },
  { path: '/op/settings/discounts', name: 'settings-discounts', component: SettingsDiscounts, meta: { managerOnly: true } },
  { path: '/op/settings/media', name: 'settings-media', component: SettingsMedia, meta: { managerOnly: true } },
  { path: '/op/settings/csv-import', name: 'settings-csv-import', component: SettingsCsvImport, meta: { managerOnly: true } },
  { path: '/op/settings/line', name: 'settings-line', component: SettingsLine, meta: { superuserOnly: true } },
  { path: '/op/settings/line-activation', name: 'settings-line-activation', component: SettingsLineActivation, meta: { managerOnly: true } },
  { path: '/op/settings/sms-templates', name: 'settings-sms-templates', component: SettingsSmsTemplates },
  { path: '/op/settings/public-booking', name: 'settings-public-booking', component: SettingsPublicBooking, meta: { managerOnly: true } },
  { path: '/op/settings/phones', name: 'settings-phones', component: SettingsPhones, meta: { superuserOnly: true } },
  { path: '/op/settings/manual', name: 'settings-manual', component: SettingsManual },
  { path: '/op/settings/manual/:slug', name: 'manual-article', component: ManualArticle, props: true },
  { path: '/op/profile', name: 'op-profile', component: Profile },
  { path: '/platform', name: 'platform-dashboard', component: PlatformDashboard, meta: { superuserOnly: true } },

  // Cast
  { path: '/cast/login', redirect: '/login' },
  { path: '/cast/mypage', name: 'cast-mypage', component: CastMypage },
  { path: '/cast/orders', name: 'cast-orders', component: CastOrders },
  { path: '/cast/customers', name: 'cast-customers', component: CastCustomers },
  { path: '/cast/schedule', name: 'cast-schedule', component: CastSchedule },
  { path: '/cast/shift-requests', name: 'cast-shift-requests', component: CastShiftRequests },
  { path: '/cast/profile', name: 'cast-profile', component: CastProfile },
  { path: '/cast/manual', name: 'cast-manual', component: CastManual },
  { path: '/cast/manual/:slug', name: 'cast-manual-article', component: CastManualArticle, props: true },

  // Customer
  { path: '/cu/login', name: 'cu-login', component: CuLogin, meta: { public: true } },
  { path: '/cu/signup', name: 'cu-signup', component: CuSignup, meta: { public: true } },
  { path: '/cu/activate', name: 'cu-activate', component: CuActivate, meta: { public: true } },
  { path: '/cu/mypage', name: 'cu-mypage', component: CuMypage },
  { path: '/cu/booking', name: 'cu-booking', component: CuBooking },
  { path: '/cu/submitted', name: 'cu-submitted', component: CuSubmitted },
  { path: '/cu/reservations/:id', name: 'cu-reservation', component: CuReservation, props: true },
  { path: '/cu/profile', name: 'cu-profile', component: CuProfile },
  { path: '/cu/contact', name: 'cu-contact', component: CuContact },
  { path: '/cu/help', name: 'cu-help', component: CuHelp },
  { path: '/cu/help/:slug', name: 'cu-help-article', component: CuHelpArticle, props: true },

  // Store-scoped customer/public routes. Existing /booking and /cu/* remain for old links.
  { path: '/s/:storeSlug', redirect: to => ({ name: 'store-public-booking', params: to.params }) },
  { path: '/s/:storeSlug/booking', name: 'store-public-booking', component: PublicBooking, meta: { public: true } },
  { path: '/s/:storeSlug/booking/complete', name: 'store-public-booking-complete', component: PublicBookingComplete, meta: { public: true } },
  { path: '/s/:storeSlug/login', name: 'store-cu-login', component: CuLogin, meta: { public: true } },
  { path: '/s/:storeSlug/signup', name: 'store-cu-signup', component: CuSignup, meta: { public: true } },
  { path: '/s/:storeSlug/activate', name: 'store-cu-activate', component: CuActivate, meta: { public: true } },
  { path: '/s/:storeSlug/mypage', name: 'store-cu-mypage', component: CuMypage, meta: { customer: true } },
  { path: '/s/:storeSlug/mypage/booking', name: 'store-cu-booking', component: CuBooking, meta: { customer: true } },
  { path: '/s/:storeSlug/mypage/submitted', name: 'store-cu-submitted', component: CuSubmitted, meta: { customer: true } },
  { path: '/s/:storeSlug/mypage/reservations/:id', name: 'store-cu-reservation', component: CuReservation, props: true, meta: { customer: true } },
  { path: '/s/:storeSlug/mypage/profile', name: 'store-cu-profile', component: CuProfile, meta: { customer: true } },
  { path: '/s/:storeSlug/mypage/contact', name: 'store-cu-contact', component: CuContact, meta: { customer: true } },
  { path: '/s/:storeSlug/mypage/help', name: 'store-cu-help', component: CuHelp, meta: { customer: true } },
  { path: '/s/:storeSlug/mypage/help/:slug', name: 'store-cu-help-article', component: CuHelpArticle, props: true, meta: { customer: true } },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior() {
    return { top: 0 }
  },
})

// 認証キャッシュ（role を含む）
let authCache = null // null=未確認, { authed: true, role: '...' } or { authed: false }

async function ensureAuth() {
  if (authCache) return authCache
  try {
    const me = await api.me()
    authCache = {
      authed: true,
      role: me.role,
      roles: me.roles || [me.role],
      grants: me.settlement_permissions || [],
      businessDate: me.business_date,
      isSuperuser: Boolean(me.is_superuser),
      isOperationGroupManager: Boolean(me.is_operation_group_manager),
    }
  } catch {
    try {
      await api.getStoreAccess()
      authCache = { authed: true, role: 'unassigned', roles: [], isSuperuser: false, isOperationGroupManager: false }
    } catch {
      authCache = { authed: false, role: null }
    }
  }
  return authCache
}

function homeForRole(role) {
  if (role === 'unassigned') return '/account/stores'
  if (role === 'superuser') return '/platform'
  if (role === 'cast') return '/cast/mypage'
  if (role === 'customer') return '/cu/mypage'
  return '/op/dashboard'
}

router.beforeEach(async (to) => {
  if (to.meta.settlement) authCache = null
  const isOp = to.path.startsWith('/op/')
  const isCast = to.path.startsWith('/cast/')
  const isCu = to.path.startsWith('/cu/') || to.meta.customer
  const isPlatform = to.path.startsWith('/platform')
  const requiresAuth = Boolean(to.meta.requiresAuth)

  // public ページはガード不要
  if (to.meta.public) return

  // /cu/* のガード（op/cast とは別系統）
  if (isCu) {
    const auth = await ensureAuth()
    if (!auth.authed) {
      if (to.params.storeSlug) {
        return { name: 'store-cu-login', params: { storeSlug: to.params.storeSlug }, query: { next: to.fullPath } }
      }
      return { name: 'cu-login', query: { next: to.fullPath } }
    }
    if (!auth.roles.includes('customer')) return { path: homeForRole(auth.role) }
    return
  }

  // /op/* と /cast/* 以外はガード不要
  if (!isOp && !isCast && !isPlatform && !requiresAuth) return

  const auth = await ensureAuth()

  // 未ログイン → 統一ログインページへ
  if (!auth.authed) {
    return { name: 'login', query: { next: to.fullPath } }
  }

  // role 別アクセス制御
  if (to.meta.superuserOnly && !auth.isSuperuser) return { path: homeForRole(auth.role) }
  if (to.meta.operationGroupManagerOnly && !auth.isSuperuser && !auth.isOperationGroupManager) {
    return { path: '/op/settings' }
  }

  if (requiresAuth) return

  if (auth.isSuperuser) {
    if (isCast) return { path: '/platform' }
    return
  } else if (auth.role === 'cast') {
    // cast が /op/* に来た場合、/op/profile (castAllowed) 以外は拒否
    if (isOp && !to.meta.castAllowed) return { path: '/cast/mypage' }
  } else if (auth.role === 'staff' || auth.role === 'manager') {
    // staff / manager が /cast/* に来た場合は拒否
    if (isCast) return { path: '/op/dashboard' }
    if (auth.role === 'staff' && to.meta.managerOnly && !(to.meta.settlement && auth.grants?.includes(to.meta.settlement))) return { path: '/op/dashboard' }
  } else {
    return { path: homeForRole(auth.role) }
  }
})

// ログイン/ログアウト時にキャッシュをリセットするヘルパー
export function resetAuthCache() {
  authCache = null
}

export function settlementDate() {
  return authCache?.businessDate || new Date().toISOString().slice(0, 10)
}

export function canSettle(key, date) {
  if (authCache?.isSuperuser || authCache?.role === 'manager') return true
  return authCache?.role === 'staff' && authCache.grants?.includes(key) &&
    (!date || date === authCache.businessDate || authCache.grants.includes('correct'))
}

export function getAuthRole() {
  return authCache?.role || null
}

export function getAuthIsSuperuser() {
  return Boolean(authCache?.isSuperuser)
}

export function getAuthIsOperationGroupManager() {
  return Boolean(authCache?.isOperationGroupManager)
}

export default router
