<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api.js'
import { selectedStoreId } from '../storeSelection.js'

const props = defineProps({ showBookingPopup: { type: Boolean, default: false } })

const router = useRouter()
const open = ref(false)
const notifications = ref([])
const unreadCount = ref(0)
const announcements = ref([])
const announcementUnreadCount = ref(0)
const expandedAnnouncementId = ref(null)
const toastNotification = ref(null)
const root = ref(null)
let pollTimer = null
let announcementTimer = null
const popupQueue = ref([])
const dismissedIds = new Set()
const visibleNotifications = computed(() => notifications.value)
const displayUnreadCount = computed(() => unreadCount.value + announcementUnreadCount.value)

function shownIds() {
  try {
    return new Set([...dismissedIds, ...JSON.parse(sessionStorage.getItem(`roomink-shown-notification-ids:${selectedStoreId() || 'default'}`) || '[]')])
  } catch {
    return new Set(dismissedIds)
  }
}

function rememberShown(id) {
  dismissedIds.add(id)
  const ids = shownIds()
  ids.add(id)
  try {
    sessionStorage.setItem(`roomink-shown-notification-ids:${selectedStoreId() || 'default'}`, JSON.stringify([...ids].slice(-100)))
  } catch { /* Unavailable storage must not block opening a reservation. */ }
}

function showToast(item) {
  if (!props.showBookingPopup || !item || shownIds().has(item.id)) return
  toastNotification.value = item
}

function dismissToast() {
  if (toastNotification.value) rememberShown(toastNotification.value.id)
  toastNotification.value = null
  showToast(popupQueue.value.find(item => !shownIds().has(item.id)))
}

async function loadNotifications() {
  const requestedStore = selectedStoreId()
  try {
    const data = await api.getOperatorNotifications()
    if (selectedStoreId() !== requestedStore) return
    const items = Array.isArray(data.notifications) ? data.notifications : []
    popupQueue.value = items.filter(item => !item.is_read && item.kind === 'PUBLIC_BOOKING' && item.order_status === 'REQUESTED').reverse()
    if (!popupQueue.value.some(item => item.id === toastNotification.value?.id)) toastNotification.value = null
    if (!toastNotification.value) showToast(popupQueue.value.find(item => !shownIds().has(item.id)))
    notifications.value = items
    unreadCount.value = Number(data.unread_count) || 0
  } catch {
    // 一時的な通信失敗では画面操作を止めず、次回pollで再試行する。
  }
}

async function loadAnnouncements() {
  try {
    const data = await api.getSystemAnnouncements()
    announcements.value = Array.isArray(data.announcements) ? data.announcements : []
    announcementUnreadCount.value = Number(data.unread_count) || 0
  } catch {
    // 通知取得の一時的な失敗で、通常の操作は止めない。
  }
}

async function markRead(item) {
  if (!item.is_read) {
    try {
      const data = await api.markOperatorNotificationsRead([item.id])
      item.is_read = true
      unreadCount.value = Number(data.unread_count) || 0
    } catch { /* next poll will retry the visible state */ }
  }
}

async function openNotification(item) {
  await markRead(item)
  open.value = false
  if (toastNotification.value?.id === item.id) dismissToast()
  if (item.target_path) await router.push(item.target_path)
}

async function markAllRead() {
    try {
      const data = await api.markOperatorNotificationsRead([], true)
      notifications.value = notifications.value.map(item => ({ ...item, is_read: true }))
      unreadCount.value = Number(data.unread_count) || 0
      popupQueue.value = []
      toastNotification.value = null
    } catch { /* keep the existing unread state */ }
  try {
    const data = await api.markSystemAnnouncementsRead([], true)
    announcements.value = announcements.value.map(item => ({ ...item, is_read: true }))
    announcementUnreadCount.value = Number(data.unread_count) || 0
  } catch { /* keep the existing unread announcement state */ }
}

async function toggleAnnouncement(item) {
  expandedAnnouncementId.value = expandedAnnouncementId.value === item.id ? null : item.id
  if (item.is_read) return
  try {
    const data = await api.markSystemAnnouncementsRead([item.id])
    item.is_read = true
    announcementUnreadCount.value = Number(data.unread_count) || 0
  } catch { /* 次回開いたときに再試行 */ }
}

async function followAnnouncement(item) {
  await toggleAnnouncement(item)
  open.value = false
  if (item.target_path) await router.push(item.target_path)
}

function announcementIcon(kind) {
  if (kind === 'IMPORTANT') return 'ti-alert-circle'
  if (kind === 'MAINTENANCE') return 'ti-tools'
  return 'ti-sparkles'
}

function formatDate(value) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return new Intl.DateTimeFormat('ja-JP', { month: 'numeric', day: 'numeric' }).format(date)
}

function formatTime(value) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return new Intl.DateTimeFormat('ja-JP', {
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date)
}

function onDocumentClick(event) {
  if (open.value && root.value && !root.value.contains(event.target)) open.value = false
}

function refreshNotificationsWhenVisible() {
  if (document.hidden) return
  loadNotifications()
}

function refreshAnnouncementsWhenVisible() {
  if (document.hidden) return
  loadAnnouncements()
}

onMounted(async () => {
  document.addEventListener('click', onDocumentClick)
  document.addEventListener('visibilitychange', refreshNotificationsWhenVisible)
  await Promise.all([loadNotifications(), loadAnnouncements()])
  pollTimer = setInterval(refreshNotificationsWhenVisible, 30_000)
  announcementTimer = setInterval(refreshAnnouncementsWhenVisible, 300_000)
})

onBeforeUnmount(() => {
  document.removeEventListener('click', onDocumentClick)
  document.removeEventListener('visibilitychange', refreshNotificationsWhenVisible)
  if (pollTimer) clearInterval(pollTimer)
  if (announcementTimer) clearInterval(announcementTimer)
})
</script>

<template>
  <div ref="root" class="operator-notifications">
    <button
      type="button"
      class="operator-notifications__bell"
      aria-label="通知を開く"
      :aria-expanded="open"
      @click.stop="open = !open"
    >
      <img src="/icon.svg" alt="Roominkからのお知らせ">
      <span v-if="displayUnreadCount" class="operator-notifications__count">
        {{ displayUnreadCount > 99 ? '99+' : displayUnreadCount }}
      </span>
    </button>

    <section v-if="open" class="operator-notifications__panel">
      <header>
        <strong>通知</strong>
        <button v-if="displayUnreadCount" type="button" @click="markAllRead">すべて既読</button>
      </header>
      <section v-if="announcements.length" class="operator-announcements">
        <div class="operator-announcements__heading">
          <i class="ti ti-sparkles"></i> Roominkからのお知らせ
        </div>
        <article
          v-for="item in announcements"
          :key="`announcement-${item.id}`"
          class="operator-announcements__item"
          :class="{ unread: !item.is_read }"
        >
          <button type="button" @click="toggleAnnouncement(item)">
            <span><i class="ti" :class="announcementIcon(item.kind)"></i>{{ item.title }}</span>
            <small>{{ formatDate(item.published_at) }}</small>
          </button>
          <div v-if="expandedAnnouncementId === item.id" class="operator-announcements__detail">
            <p>{{ item.body }}</p>
            <button v-if="item.target_path" type="button" @click="followAnnouncement(item)">
              詳細を開く <i class="ti ti-arrow-right"></i>
            </button>
          </div>
        </article>
      </section>
      <div v-if="visibleNotifications.length" class="operator-notifications__list">
        <button
          v-for="item in visibleNotifications"
          :key="item.id"
          type="button"
          class="operator-notifications__item"
          :class="{ unread: !item.is_read }"
          @click="openNotification(item)"
        >
          <span class="operator-notifications__icon"><i class="ti ti-calendar-plus"></i></span>
          <span class="operator-notifications__body">
            <strong>{{ item.title }}</strong>
            <span>{{ item.message }}</span>
            <small>{{ formatTime(item.created_at) }}</small>
          </span>
        </button>
      </div>
      <div v-else class="operator-notifications__empty">新しい通知はありません</div>
    </section>

    <Teleport to="body">
    <section
      v-if="toastNotification"
      class="operator-booking-toast"
      role="alert"
      aria-label="Web予約の受付"
    >
      <span class="operator-booking-toast__icon"><i class="ti ti-calendar-plus"></i></span>
      <span>
        <strong>Web予約の受付がきました</strong>
        <small class="fw-bold">仮予約・店舗確認待ち</small>
        <small>{{ toastNotification.message }}</small>
        <button type="button" class="btn btn-success btn-sm mt-2" @click="openNotification(toastNotification)">予約内容を確認する</button>
      </span>
      <button type="button" class="btn-close align-self-start" aria-label="閉じる（通知一覧に残ります）" @click="dismissToast"></button>
    </section>
    </Teleport>
  </div>
</template>

<style scoped>
.operator-notifications {
  position: relative;
  z-index: 1080;
}

.operator-notifications__bell {
  width: 36px;
  height: 36px;
  padding: 0;
  border: 0;
  background: transparent;
  color: #334155;
  display: grid;
  place-items: center;
  position: relative;
}

.operator-notifications__bell img { width: 32px; height: 32px; object-fit: contain; }

.operator-notifications__count {
  position: absolute;
  top: -5px;
  right: -5px;
  min-width: 20px;
  height: 20px;
  padding: 0 5px;
  border-radius: 999px;
  background: #ef4444;
  color: #fff;
  border: 2px solid #fff;
  font-size: 11px;
  font-weight: 700;
  display: grid;
  place-items: center;
}

.operator-notifications__panel {
  position: absolute;
  top: 42px;
  right: auto;
  left: 0;
  width: min(380px, calc(100vw - 24px));
  max-height: min(560px, calc(100vh - 90px));
  overflow: hidden;
  display: flex;
  flex-direction: column;
  background: #fff;
  border: 1px solid #dbe6e3;
  border-radius: 14px;
  box-shadow: 0 16px 44px rgba(15, 23, 42, .2);
}

.operator-notifications__panel header {
  padding: 14px 16px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid #e2e8f0;
}

.operator-notifications__panel header button {
  border: 0;
  background: transparent;
  color: #2a9d8f;
  font-size: 13px;
}

.operator-notifications__list { overflow-y: auto; }

.operator-notifications__item {
  width: 100%;
  padding: 13px 15px;
  border: 0;
  border-bottom: 1px solid #edf2f1;
  background: #fff;
  color: #0f172a;
  display: flex;
  gap: 11px;
  text-align: left;
}

.operator-notifications__item.unread { background: #effaf7; }

.operator-notifications__icon,
.operator-booking-toast__icon {
  width: 34px;
  height: 34px;
  flex: 0 0 34px;
  border-radius: 50%;
  background: #dff5ef;
  color: #21897e;
  display: grid;
  place-items: center;
}

.operator-notifications__body { display: grid; gap: 3px; min-width: 0; }
.operator-notifications__body strong { font-size: 14px; }
.operator-notifications__body span { color: #475569; font-size: 12px; line-height: 1.5; }
.operator-notifications__body small { color: #94a3b8; font-size: 11px; }
.operator-notifications__empty { padding: 28px 16px; text-align: center; color: #64748b; }

.operator-announcements { border-bottom: 1px solid #e2e8f0; }
.operator-announcements__heading { padding: .7rem .9rem; color: #177f70; background: #f5fbf9; font-size: .78rem; font-weight: 700; }
.operator-announcements__item { border-top: 1px solid #eef2f1; }
.operator-announcements__item.unread { background: #f4fbf9; }
.operator-announcements__item > button { width: 100%; padding: .7rem .9rem; border: 0; background: transparent; display: flex; justify-content: space-between; gap: .75rem; text-align: left; }
.operator-announcements__item > button span { display: flex; align-items: center; gap: .4rem; font-size: .83rem; font-weight: 600; }
.operator-announcements__item > button small { color: #94a3b8; white-space: nowrap; font-size: .7rem; }
.operator-announcements__detail { padding: 0 .9rem .8rem 2rem; }
.operator-announcements__detail p { margin: 0 0 .55rem; color: #475569; white-space: pre-line; font-size: .78rem; line-height: 1.6; }
.operator-announcements__detail button { border: 0; background: transparent; color: #177f70; padding: 0; font-size: .78rem; font-weight: 700; }

.operator-booking-toast {
  z-index: 1080;
  position: fixed;
  right: 22px;
  top: calc(72px + var(--staging-banner-height, 0px));
  width: min(420px, calc(100vw - 24px));
  padding: 14px;
  border: 1px solid #b9e5da;
  border-radius: 14px;
  background: #fff;
  color: #0f172a;
  box-shadow: 0 18px 50px rgba(15, 23, 42, .22);
  display: flex;
  align-items: center;
  gap: 12px;
  text-align: left;
}

.operator-booking-toast > span:nth-child(2) { flex: 1; display: grid; gap: 3px; }
.operator-booking-toast strong { font-size: 15px; }
.operator-booking-toast small { color: #475569; line-height: 1.45; }

@media (max-width: 991.98px) {
  .operator-notifications__panel {
    position: fixed;
    top: calc(var(--rk-header-height) + var(--staging-banner-height, 0px) + 8px);
    right: auto;
    left: 50%;
    width: min(552px, calc(100vw - 28px));
    max-height: calc(100dvh - var(--rk-header-height) - var(--staging-banner-height, 0px) - 104px);
    transform: translateX(-50%);
  }
  .operator-booking-toast { top: calc(64px + var(--staging-banner-height, 0px)); right: 12px; }
}
</style>
