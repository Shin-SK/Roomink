<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api.js'
import { resetAuthCache, getAuthIsSuperuser, getAuthRole } from '../router.js'
import UserAvatar from './UserAvatar.vue'
import CtiIncomingPanel from './CtiIncomingPanel.vue'
import OperatorNotifications from './OperatorNotifications.vue'
import { densities, densityFor } from '../operatorDisplay.js'
import OperatorSidebarIcon from './OperatorSidebarIcon.vue'

const route = useRoute()
const router = useRouter()
const sidebarOpen = ref(false)
const sidebarCollapsed = ref(false)
const currentUser = ref(null)
const pendingShiftRequests = ref(0)
let shiftReqTimer = null
const SIDEBAR_COLLAPSED_KEY = 'roomink-operator-sidebar-collapsed'

const densityKey = 'roomink-operator-density'
const density = ref(densities[0])
const wide = ref(false)
const desktop = ref(false)
let desktopQuery

function syncDesktop() {
  desktop.value = desktopQuery.matches
  if (!desktop.value) wide.value = false
  else sidebarOpen.value = false
}

function setDensity(item) {
  density.value = item
  try { window.localStorage.setItem(densityKey, item.key) } catch { /* session only */ }
}

function exitWide(event) {
  if (event.key !== 'Escape' || event.defaultPrevented || !wide.value) return
  if (document.querySelector('dialog[open], .modal.show, .modal.d-block, [aria-modal="true"]')) return
  wide.value = false
}

async function loadPendingShiftRequests() {
  try {
    const data = await api.getOpShiftRequests('status=REQUESTED')
    pendingShiftRequests.value = Array.isArray(data) ? data.length : 0
  } catch { /* ignore */ }
}

onMounted(async () => {
  desktopQuery = window.matchMedia('(min-width: 992px) and (hover: hover) and (pointer: fine)')
  syncDesktop()
  desktopQuery.addEventListener('change', syncDesktop)
  window.addEventListener('keydown', exitWide)
  try {
    density.value = densityFor(window.localStorage.getItem(densityKey))
    sidebarCollapsed.value = window.localStorage.getItem(SIDEBAR_COLLAPSED_KEY) === 'true'
  } catch { /* ignore unavailable storage */ }
  try { currentUser.value = await api.me() } catch { /* ignore */ }
  await loadPendingShiftRequests()
  shiftReqTimer = setInterval(() => {
    if (!document.hidden) loadPendingShiftRequests()
  }, 60000)
})

const isManager = computed(() => {
  // currentUser(api.me 結果) を優先、未取得時は router の authCache(getAuthRole) を fallback
  return currentUser.value?.role === 'manager' || currentUser.value?.is_superuser || getAuthRole() === 'manager'
})

const isSuperuser = computed(() => currentUser.value?.is_superuser || getAuthIsSuperuser())

const navItems = computed(() => {
  const items = [
    { to: '/op/dashboard', icon: 'home', label: 'ホーム', page: 'dashboard' },
    { to: '/op/schedule', icon: 'calendar', label: '予約タイムライン', page: 'schedule' },
    { to: '/op/rooms', icon: 'door', label: 'ルーム', page: 'room-schedule' },
    { to: '/op/phone', icon: 'clipboard-plus', label: '予約作成', page: 'phone' },
    { to: '/op/customers', icon: 'users', label: '顧客管理', page: 'customer-list' },
    { to: '/op/shifts', icon: 'clock', label: 'シフト管理', page: 'shift-list' },
    { to: '/op/shift-requests', icon: 'calendar-check', label: 'シフト申請', page: 'op-shift-requests' },
    { to: '/op/cast-expenses', icon: 'receipt', label: '雑費管理', page: 'cast-expenses' },
    { to: '/op/cast-notes', icon: 'notebook', label: 'ノート', page: 'cast-notes' },
  ]
  if (isSuperuser.value) {
    items.unshift({ to: '/platform', icon: 'building-community', label: 'Roomink運営', page: 'platform' })
  }
  const grants = currentUser.value?.settlement_permissions || []
  if (!isManager.value && grants.includes('view')) {
    items.push(
      { to: '/op/daily-settlement', icon: 'calculator', label: '日給一覧', page: 'daily-settlement' },
      { to: '/op/cast-checkouts', icon: 'door-exit', label: '精算確認', page: 'cast-checkouts' },
    )
    if (grants.includes('adjust')) items.push({ to: '/op/cast-adjustments', icon: 'cash-banknote', label: '調整金', page: 'cast-adjustments' })
  }
  if (isManager.value) {
    items.push(
      { to: '/op/sales', icon: 'chart-bar', label: '売上確認', page: 'sales' },
      { to: '/op/sales-summary', icon: 'report-money', label: '売上集計', page: 'sales-summary' },
      { to: '/op/daily-settlement', icon: 'calculator', label: '日給一覧', page: 'daily-settlement' },
      { to: '/op/cast-checkouts', icon: 'door-exit', label: '勤怠・精算', page: 'cast-checkouts' },
      { to: '/op/room-cash', icon: 'cash-banknote', label: 'ルーム現金', page: 'room-cash' },
      { to: '/op/cast-adjustments', icon: 'cash-banknote', label: '調整金', page: 'cast-adjustments' },
      { to: '/op/support', icon: 'lifebuoy', label: '問い合わせ', page: 'support-inbox' },
    )
  }
  items.push(
    { to: '/op/evaluations', icon: 'award', label: '評価ポイント', page: 'evaluations' },
    { to: '/op/point-logs', icon: 'star', label: 'ポイント', page: 'point-logs' },
    { to: '/account/security', icon: 'shield-lock', label: 'ログインと安全', page: 'account-security' },
    { to: '/op/settings', icon: 'settings', label: '設定', page: 'settings' },
  )
  return items
})

const footerItems = [
  { to: '/op/dashboard', icon: 'home', label: 'ホーム', page: 'dashboard' },
  { to: '/op/schedule', icon: 'calendar', label: '予約', page: 'schedule' },
  { to: '/op/phone', icon: 'plus', label: '新規', page: 'phone' },
  { to: '/op/rooms', icon: 'door', label: 'ルーム', page: 'rooms' },
  { to: '/op/customers', icon: 'users', label: '顧客', page: 'customer-list' },
]

function toggleSidebar() {
  sidebarOpen.value = !sidebarOpen.value
}

function closeSidebar() {
  sidebarOpen.value = false
}

function toggleDesktopSidebar() {
  sidebarCollapsed.value = !sidebarCollapsed.value
  try {
    window.localStorage.setItem(SIDEBAR_COLLAPSED_KEY, String(sidebarCollapsed.value))
  } catch { /* ignore unavailable storage */ }
}

function openSupport() {
  closeSidebar()
  window.dispatchEvent(new CustomEvent('roomink-support-open'))
}

async function onLogout() {
  try { await api.logout() } catch { /* ignore */ }
  resetAuthCache()
  router.push('/login')
}

function onDocClick(e) {
  const sidebar = document.querySelector('.sidebar')
  const btn = document.querySelector('.mobile-menu-btn')
  if (
    sidebarOpen.value &&
    sidebar && !sidebar.contains(e.target) &&
    btn && !btn.contains(e.target)
  ) {
    sidebarOpen.value = false
  }
}

onMounted(() => {
  document.addEventListener('click', onDocClick)
  window.addEventListener('shift-requests-changed', loadPendingShiftRequests)
})
onBeforeUnmount(() => {
  desktopQuery?.removeEventListener('change', syncDesktop)
  window.removeEventListener('keydown', exitWide)
  document.removeEventListener('click', onDocClick)
  window.removeEventListener('shift-requests-changed', loadPendingShiftRequests)
  if (shiftReqTimer) clearInterval(shiftReqTimer)
})
</script>

<template>
  <div class="app-wrapper operator-layout" :class="{ 'is-sidebar-collapsed': desktop && sidebarCollapsed, 'is-wide': wide }">
    <!-- Sidebar (matches sidebar-operator.html) -->
    <aside class="sidebar operator-sidebar" :class="{ show: sidebarOpen }">
      <div class="sidebar-header">
        <div class="sidebar-notifications--desktop">
          <OperatorNotifications v-if="currentUser" show-booking-popup />
        </div>
        <router-link to="/op/profile" class="sidebar-profile-avatar sidebar-profile-avatar--mobile" aria-label="プロフィール" @click="closeSidebar">
          <UserAvatar :name="currentUser?.display_name" :avatar-url="currentUser?.avatar_url" :size="40" />
        </router-link>
        <button
          type="button"
          v-if="desktop"
          class="sidebar-collapse-toggle"
          :title="sidebarCollapsed ? 'サイドバーを広げる' : 'サイドバーを小さくする'"
          :aria-label="sidebarCollapsed ? 'サイドバーを広げる' : 'サイドバーを小さくする'"
          :aria-expanded="!sidebarCollapsed"
          @click="toggleDesktopSidebar"
        >
          <svg viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
            <rect x="2.5" y="4" width="19" height="16" rx="3" />
            <path d="M9 4v16" />
            <path :d="sidebarCollapsed ? 'M13 9l3 3-3 3' : 'M17 9l-3 3 3 3'" />
          </svg>
        </button>
      </div>
      <nav class="sidebar-nav">
        <ul class="nav-item">
          <li v-for="item in navItems" :key="item.to">
            <router-link
              :to="item.to"
              class="nav-link"
              :class="{ active: item.to === '/op/settings' ? route.path.startsWith('/op/settings') : route.path === item.to }"
              :title="sidebarCollapsed ? item.label : undefined"
              @click="closeSidebar"
            >
              <OperatorSidebarIcon :name="item.icon" />
              <span class="nav-label">{{ item.label }}</span>
              <span
                v-if="item.page === 'op-shift-requests' && pendingShiftRequests > 0"
                class="sidebar-nav-badge badge bg-danger rounded-pill ms-2"
              >{{ pendingShiftRequests }}</span>
            </router-link>
          </li>
          <li>
            <button
              type="button"
              class="nav-link sidebar-help-button"
              :title="sidebarCollapsed ? 'ヘルプ・使い方' : undefined"
              @click="openSupport"
            >
              <OperatorSidebarIcon name="help-circle" />
              <span class="nav-label">ヘルプ・使い方</span>
            </button>
          </li>
        </ul>
      </nav>
      <div class="sidebar-footer">
        <router-link
          v-if="currentUser?.store_name"
          to="/account/stores"
          class="sidebar-store-switch"
          :title="sidebarCollapsed ? `操作中：${currentUser.store_name}` : undefined"
          @click="closeSidebar"
        >
          <OperatorSidebarIcon name="building-community" />
          <span class="sidebar-store-copy"><small>操作中</small><strong>{{ currentUser.store_name }}</strong></span>
        </router-link>
        <button
          class="btn btn-outline-primary btn-block"
          :title="sidebarCollapsed ? 'ログアウト' : undefined"
          aria-label="ログアウト"
          @click="onLogout"
        >
          <OperatorSidebarIcon name="logout" /><span class="logout-label">ログアウト</span>
        </button>
      </div>
    </aside>
    <button
      type="button"
      class="sidebar-backdrop"
      :class="{ show: sidebarOpen }"
      aria-label="メニューを閉じる"
      @click="closeSidebar"
    ></button>

    <!-- Main content -->
    <div class="main-content">
      <!-- Header (matches header.html) -->
      <header class="app-header position-relative">
        <button class="mobile-menu-btn" aria-label="メニューを開く" :aria-expanded="sidebarOpen" @click.stop="toggleSidebar">
          <i class="ti" :class="sidebarOpen ? 'ti-x' : 'ti-menu-2'"></i>
        </button>
        <div class="header-actions">
          <slot name="actions"></slot>
          <OperatorNotifications v-if="currentUser" />
        </div>
      </header>

      <div v-if="desktop" class="display-tools">
        <div class="density" role="group" aria-label="表示密度">
          <button v-for="item in densities" :key="item.key" type="button"
            :aria-pressed="density.key === item.key" @click="setDensity(item)">{{ item.label }}</button>
        </div>
        <button type="button" class="wide-toggle" :aria-pressed="wide" @click="wide = !wide">
          <svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">
            <path :d="wide ? 'M2 7h5V2m6 0v5h5M2 13h5v5m6 0v-5h5' : 'M2 7V2h5m6 0h5v5M2 13v5h5m6 0h5v-5'" />
          </svg>
          {{ wide ? '全画面を終了（Esc）' : '全画面' }}
        </button>
      </div>
      <main class="container" :style="desktop ? { '--op-scale': density.scale } : undefined">
        <slot></slot>
      </main>

      <!-- Footer (matches footer.html) -->
      <footer class="footer position-fixed bottom-0 w-100 p-3 bg-white border-top">
        <div class="container d-flex align-items-center justify-content-between">
          <button
            v-for="item in footerItems"
            :key="item.to"
            class="btn border-0 p-0"
          >
            <router-link
              :to="item.to"
              class="nav-link"
              :class="{ active: route.path === item.to }"
            >
              <OperatorSidebarIcon :name="item.icon" />
              <small>{{ item.label }}</small>
            </router-link>
          </button>
        </div>
      </footer>
    </div>

    <CtiIncomingPanel v-if="currentUser" />
  </div>
</template>

<style scoped>
.operator-layout > .main-content {
  transition: width 0.24s ease, margin-left 0.24s ease;
}

.sidebar-backdrop {
  display: none;
}

.operator-sidebar :deep(.operator-sidebar-icon) {
  margin-right: 0.75rem;
}

.sidebar-header {
  position: relative;
  display: flex;
  align-items: center;
  min-height: 72px;
  overflow: visible;
}

/* The compact-sidebar control is desktop-only. On mobile, the hamburger is
   the single clear menu affordance. */
.sidebar-collapse-toggle {
  display: none;
}

.sidebar-help-button {
  width: calc(100% - 1rem);
  border: 0;
  background: transparent;
  text-align: left;
}

.sidebar-footer .btn {
  width: 100%;
}

.sidebar-profile-avatar {
  display: inline-flex;
  border-radius: 50%;
  text-decoration: none;
}

.sidebar-profile-avatar--mobile { display: none; }

.footer .operator-sidebar-icon {
  width: 24px;
  height: 24px;
}

.sidebar-store-switch {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  width: 100%;
  margin-bottom: 0.55rem;
  padding: 0.55rem 0.65rem;
  border: 1px solid rgba(var(--bs-primary-rgb), 0.2);
  border-radius: 8px;
  color: inherit;
  text-decoration: none;
}

.sidebar-store-switch:hover {
  color: inherit;
  background: rgba(var(--bs-primary-rgb), 0.06);
}

.sidebar-store-switch :deep(.operator-sidebar-icon) {
  flex: 0 0 auto;
  margin-right: 0;
}

.sidebar-store-copy {
  min-width: 0;
  display: grid;
  line-height: 1.2;
}

.sidebar-store-copy small {
  color: var(--bs-secondary-color);
  font-size: 0.68rem;
}

.sidebar-store-copy strong {
  overflow: hidden;
  font-size: 0.78rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.logout-label {
  margin-left: 0.35rem;
}

@media (min-width: 992px) {
  .operator-sidebar {
    transition: width 0.24s ease;
  }

  .operator-layout > .main-content {
    margin-left: var(--rk-sidebar-width);
  }

  .sidebar-collapse-toggle {
    display:inline-grid;
    place-items:center;
    width:36px;
    height:36px;
    margin-left:12px;
    color:#476268;
    background:transparent;
    border:0;
    border-radius:8px;
  }
  .sidebar-collapse-toggle:hover, .sidebar-collapse-toggle:focus-visible {
    color:#11695e;
    background:#e7f5f2;
  }
  .display-tools {
    display:flex;
    justify-content:flex-end;
    align-items:center;
    gap:10px;
    padding:6px 12px;
  }
  .density, .wide-toggle {
    display:inline-flex;
    align-items:center;
    background:white;
    border:1px solid #d5e1e1;
    border-radius:8px;
    padding:2px;
  }
  .display-tools button {
    font-size:13px;
    color:#425761;
    font-weight:500;
    min-height:28px;
  }
  .density button {
    padding:3px 12px;
    border:0;
    border-radius:6px;
    background:transparent;
  }
  .wide-toggle { padding:6px 12px; gap:7px; }
  .display-tools button:hover { background:#edf7f6; }
  .display-tools button[aria-pressed=true] { background:#dcf3ee; color:#096354; font-weight:700; }
  .display-tools + main.container {
    max-width:none;
    padding-top:0;
    zoom:var(--op-scale);
  }
  /* Keep the scroll viewport and floating editors at their original physical size. */
  .display-tools + main :deep(.rk-sheet-scroll) {
    height:calc(80vh / var(--op-scale));
  }
  .display-tools + main :deep(.list-scroll) {
    max-height:max(45vh, calc((100dvh - 80px) / var(--op-scale) - 195px));
  }
  .display-tools + main :deep(:is(dialog, .modal, .schedule-create-drawer, .allocation-backdrop)) {
    zoom:calc(1 / var(--op-scale));
  }
  .operator-layout.is-wide > .operator-sidebar { display:none; }
  .operator-layout.is-wide > .main-content { margin-left:0; }
  .operator-layout.is-sidebar-collapsed .sidebar-collapse-toggle { margin-left:0; }
  .operator-layout.is-sidebar-collapsed .sidebar-header { flex-direction:column; gap:5px; }
  .operator-layout.is-wide.is-sidebar-collapsed > .main-content { margin-left:0; }

  .operator-layout.is-sidebar-collapsed .operator-sidebar {
    width: 76px;
  }

  .operator-layout.is-sidebar-collapsed > .main-content {
    margin-left: 76px;
  }

  .operator-layout.is-sidebar-collapsed .sidebar-header {
    justify-content: center;
    padding-inline: 0;
  }

  .operator-layout.is-sidebar-collapsed :deep(.nav-link) {
    position: relative;
    justify-content: center;
    min-height: 44px;
    padding: 0.7rem;
  }

  .operator-layout.is-sidebar-collapsed :deep(.nav-link .operator-sidebar-icon) {
    margin-right: 0;
    width: 22px;
    height: 22px;
  }

  .operator-layout.is-sidebar-collapsed .nav-label,
  .operator-layout.is-sidebar-collapsed .logout-label,
  .operator-layout.is-sidebar-collapsed .sidebar-store-copy {
    display: none;
  }

  .operator-layout.is-sidebar-collapsed .sidebar-nav-badge {
    position: absolute;
    top: 3px;
    right: 3px;
    min-width: 18px;
    margin-left: 0 !important;
    padding: 0.2rem 0.35rem;
    font-size: 0.62rem;
  }

  .operator-layout.is-sidebar-collapsed .sidebar-footer {
    padding-inline: 0.7rem;
  }

  .operator-layout.is-sidebar-collapsed .sidebar-footer .btn {
    display: flex;
    align-items: center;
    justify-content: center;
    padding-inline: 0;
  }

  .operator-layout.is-sidebar-collapsed .sidebar-store-switch {
    justify-content: center;
    padding-inline: 0;
  }

}

@media (max-width: 991.98px) {
  .operator-sidebar {
    will-change: transform;
    transition: transform 0.28s cubic-bezier(0.22, 1, 0.36, 1);
  }

  .sidebar-backdrop {
    position: fixed;
    inset: var(--staging-banner-height, 0px) 0 0 0;
    z-index: 999;
    display: block;
    padding: 0;
    border: 0;
    background: rgb(15 23 42 / 28%);
    opacity: 0;
    visibility: hidden;
    pointer-events: none;
    transition: opacity 0.22s ease, visibility 0s linear 0.22s;
  }

  .sidebar-backdrop.show {
    opacity: 1;
    visibility: visible;
    pointer-events: auto;
    transition-delay: 0s;
  }

  .sidebar-notifications--desktop { display: none; }
  .sidebar-profile-avatar--mobile { display: inline-flex; }
}
</style>
