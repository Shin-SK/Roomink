<script setup>
import { currentMinute } from '../reservationTime.js'
import { localGridPoint } from '../operatorDisplay.js'
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'

const props = defineProps({
  businessDate: String,
  creating: Boolean,
  casts: { type: Array, default: () => [] },
  orders: { type: Array, default: () => [] },
  unavailableTimes: { type: Array, default: () => [] },
  startHour: { type: Number, default: 12 },
  endHour: { type: Number, default: 20 },
  showRoom: { type: Boolean, default: true },
  absenceUpdatingCastId: { type: [Number, String], default: null },
})

const emit = defineEmits(['block-click', 'create-order', 'toggle-absence'])

const gridRef = ref(null)
const scrollRef = ref(null)
const horizontalPosition = ref(0)
const horizontalLimit = ref(0)
let scrollObserver = null

function syncHorizontalScroll() {
  const element = scrollRef.value
  if (!element) return
  horizontalLimit.value = Math.max(0, element.scrollWidth - element.clientWidth)
  horizontalPosition.value = Math.min(element.scrollLeft, horizontalLimit.value)
}

function moveHorizontalScroll(value) {
  if (!scrollRef.value) return
  scrollRef.value.scrollLeft = Math.max(0, Math.min(Number(value), horizontalLimit.value))
  syncHorizontalScroll()
}

function stepHorizontalScroll(direction) {
  moveHorizontalScroll(horizontalPosition.value + direction * scrollRef.value.clientWidth * 0.75)
}
const nowMs = ref(Date.now())
let nowTimer = null

const hoveredCastId = ref(null)
const pinnedCastId = ref(null)
const popoverRef = ref(null)
const popoverPos = ref({ top: 0, left: 0, placement: 'right' })
let hoverTimeout = null

const visibleCastId = computed(() => pinnedCastId.value || hoveredCastId.value)
const visibleCast = computed(() => props.casts.find(c => c.id === visibleCastId.value) || null)
const visibleOrders = computed(() => (
  (props.orders || []).filter(order => order.status !== 'CANCELLED')
))

function positionPopover(element) {
  const rect = element.getBoundingClientRect()
  const popW = 280
  const vw = window.innerWidth
  const vh = window.innerHeight
  let left = rect.right + 8
  let placement = 'right'
  if (left + popW > vw - 8 && rect.left >= popW + 16) {
    left = rect.left - popW - 8
    placement = 'left'
  }
  const bannerOffset = typeof document !== 'undefined'
    ? (parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--staging-banner-height')) || 0)
    : 0
  const minTop = bannerOffset + 8
  left = Math.max(8, Math.min(left, vw - popW - 8))
  popoverPos.value = { top: Math.max(minTop, rect.top), left, placement }
  nextTick(() => {
    const panel = popoverRef.value
    if (!panel) return
    panel.scrollTop = 0
    popoverPos.value.top = Math.max(minTop, Math.min(rect.top, vh - panel.offsetHeight - 8))
  })
}

function onCastEnter(castId, event) {
  if (props.casts.find(cast => cast.id === castId)?.is_pending_lane) return
  clearTimeout(hoverTimeout)
  if (pinnedCastId.value) return
  hoveredCastId.value = castId
  positionPopover(event.currentTarget)
}

function onCastLeave() {
  if (pinnedCastId.value) return
  hoverTimeout = setTimeout(() => { hoveredCastId.value = null }, 150)
}

function onCastClick(castId, event) {
  event.stopPropagation()
  if (props.casts.find(cast => cast.id === castId)?.is_pending_lane) return
  if (pinnedCastId.value === castId) {
    pinnedCastId.value = null
    return
  }
  pinnedCastId.value = castId
  hoveredCastId.value = null
  positionPopover(event.currentTarget)
}

function onPopoverEnter() {
  clearTimeout(hoverTimeout)
}

function onPopoverLeave() {
  if (pinnedCastId.value) return
  hoveredCastId.value = null
}

function onDocumentMousedown(e) {
  if (!pinnedCastId.value) return
  if (e.target.closest('.rk-castcell') || e.target.closest('.rk-castpop')) return
  pinnedCastId.value = null
}

function onDocumentKey(e) {
  if (e.key === 'Escape') {
    pinnedCastId.value = null
    hoveredCastId.value = null
  }
}

function onScrollClose() {
  pinnedCastId.value = null
  hoveredCastId.value = null
}

const effectiveStartHour = computed(() => {
  let earliest = props.startHour
  for (const c of props.casts || []) {
    const shifts = Array.isArray(c.shifts) ? c.shifts : []
    for (const s of shifts) {
      const t = (s.start_time_extended || s.start_time || '').slice(0, 5)
      if (!t) continue
      const h = parseInt(t.slice(0, 2), 10)
      if (Number.isFinite(h) && h < earliest) earliest = h
    }
  }
  for (const order of visibleOrders.value) {
    const h = parseInt(orderStartTime(order).slice(0, 2), 10)
    if (Number.isFinite(h) && h < earliest) earliest = h
  }
  for (const item of props.unavailableTimes || []) {
    const h = parseInt(String(item.start_time_extended || '').slice(0, 2), 10)
    if (Number.isFinite(h) && h < earliest) earliest = h
  }
  return Math.max(0, earliest)
})

const effectiveEndHour = computed(() => {
  let latest = props.endHour
  for (const c of props.casts || []) {
    const shifts = Array.isArray(c.shifts) ? c.shifts : []
    for (const s of shifts) {
      const t = (s.end_time_extended || s.end_time || '').slice(0, 5)
      if (!t) continue
      const h = parseInt(t.slice(0, 2), 10)
      const m = parseInt(t.slice(3, 5), 10) || 0
      const eff = m > 0 ? h + 1 : h
      if (Number.isFinite(eff) && eff > latest) latest = eff
    }
  }
  for (const order of visibleOrders.value) {
    const t = orderEndTime(order)
    const h = parseInt(t.slice(0, 2), 10)
    const m = parseInt(t.slice(3, 5), 10) || 0
    const eff = m > 0 ? h + 1 : h
    if (Number.isFinite(eff) && eff > latest) latest = eff
  }
  for (const item of props.unavailableTimes || []) {
    const t = String(item.end_time_extended || '')
    const h = parseInt(t.slice(0, 2), 10)
    const m = parseInt(t.slice(3, 5), 10) || 0
    const eff = m > 0 ? h + 1 : h
    if (Number.isFinite(eff) && eff > latest) latest = eff
  }
  return Math.min(29, latest)
})

const hours = computed(() => {
  const arr = []
  for (let h = effectiveStartHour.value; h <= effectiveEndHour.value; h++) {
    arr.push(`${String(h).padStart(2, '0')}:00`)
  }
  return arr
})

const totalCols = computed(() => effectiveEndHour.value - effectiveStartHour.value + 1)
const clock = computed(() => currentMinute(props.businessDate, nowMs.value, effectiveStartHour.value, effectiveEndHour.value))

const castIndexMap = computed(() => {
  const map = {}
  props.casts.forEach((c, i) => { map[c.id] = i })
  return map
})

function parseTimeToMin(t) {
  const [h, m] = String(t).split(':').map(Number)
  return h * 60 + m
}

function statusClass(order) {
  // 完了は他のフラグ（要注意・未確認 等）より優先して完了感を出す
  if (order.status === 'DONE') return ['is-done']
  const cls = []
  const manualTimelineStatus = order.timeline_status && order.timeline_status !== 'AUTO'
  if (manualTimelineStatus) {
    cls.push(`is-timeline-${order.timeline_status.toLowerCase().replaceAll('_', '-')}`)
  } else {
    if (order.customer_reservation_state === 'PAYMENT_REQUIRED') cls.push('is-attention')
    switch (order.status) {
      case 'CONFIRMED': cls.push('is-approved'); break
      case 'REQUESTED': cls.push('is-requested'); break
      case 'IN_PROGRESS': cls.push('is-approved'); break
      case 'PENDING_FINALIZE': cls.push('is-attention'); break
    }
  }
  if (order.customer_label && order.customer_label.includes('★注意')) {
    cls.push('is-attention')
  }
  if (order.is_unconfirmed) {
    cls.push('is-unconfirmed')
  }
  if (order.is_room_pending) cls.push('is-room-pending')
  return cls
}

function formatTime(dt) {
  if (!dt) return ''
  const d = new Date(dt)
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

function orderStartTime(order) {
  return order.start_time_extended || formatTime(order.start)
}

function orderEndTime(order) {
  return order.end_time_extended || formatTime(order.end)
}

function blockMeta(order) {
  const t = `${orderStartTime(order)}–${orderEndTime(order)}`
  const labels = []
  if (order.is_free_pending) labels.push('担当未定')
  if (order.status === 'REQUESTED') labels.push('申請中')
  if (order.customer_reservation_state === 'PAYMENT_REQUIRED') labels.push('カード決済待ち')
  if (order.is_off_shift) labels.push('シフト外')
  if (order.is_room_pending) labels.push('ルーム未定')
  labels.push(t)
  return labels.join(' / ')
}

function timelineStatusLabel(order) {
  if (!order.timeline_status || order.timeline_status === 'AUTO') return ''
  return order.timeline_status_label || {
    SMS_SENT: 'SMS送信済み',
    SMS_CONFIRMED: 'SMS確認済み',
    CARD_PAID: 'カード決済済み',
  }[order.timeline_status] || ''
}

function orderPartyLabel(order) {
  if (!order.service_recipient_name) return order.customer_label
  return `${order.service_recipient_name}（連絡: ${order.customer_label}）`
}

function castRoomLabel(cast) {
  if (!props.showRoom) return ''
  const shifts = Array.isArray(cast.shifts) ? cast.shifts : []
  if (shifts.length === 0) return ''
  const names = []
  for (const s of shifts) {
    const n = s.room_name || ''
    if (n && !names.includes(n)) names.push(n)
  }
  return names.length ? names.join(' / ') : '未設定'
}

function castShiftRange(cast) {
  const shifts = Array.isArray(cast.shifts) ? cast.shifts : []
  if (shifts.length === 0) return ''
  let minStart = null
  let maxEnd = null
  for (const s of shifts) {
    const st = (s.start_time_extended || s.start_time || '').slice(0, 5)
    const ed = (s.end_time_extended || s.end_time || '').slice(0, 5)
    if (st && (minStart === null || st < minStart)) minStart = st
    if (ed && (maxEnd === null || ed > maxEnd)) maxEnd = ed
  }
  if (!minStart || !maxEnd) return ''
  return `${minStart}〜${maxEnd}`
}

function castStaffMemo(cast) {
  const m = (cast.staff_memo || '').trim()
  return m
}

function castDailyMemo(cast) {
  const shifts = Array.isArray(cast.shifts) ? cast.shifts : []
  for (const s of shifts) {
    const m = (s.daily_memo || '').trim()
    if (m) return m
  }
  return ''
}

const ROOM_COLOR_CLASSES = ['rk-room--c1', 'rk-room--c2', 'rk-room--c3', 'rk-room--c4', 'rk-room--c5', 'rk-room--c6']
const BAND_COLOR_CLASSES = ['rk-shift-band--c1', 'rk-shift-band--c2', 'rk-shift-band--c3', 'rk-shift-band--c4', 'rk-shift-band--c5', 'rk-shift-band--c6']

function roomColorMeta(cast) {
  const shifts = Array.isArray(cast.shifts) ? cast.shifts : []
  for (const s of shifts) {
    if (s.room_color) return { class: '', style: { background: s.room_color } }
    if (s.room_id != null) {
      const idx = Math.abs(Number(s.room_id)) % ROOM_COLOR_CLASSES.length
      return { class: ROOM_COLOR_CLASSES[idx], style: null }
    }
  }
  return { class: 'rk-room--unset', style: null }
}

function bandColorMeta(shift) {
  if (shift && shift.room_color) {
    return { class: '', style: { background: shift.room_color } }
  }
  if (shift && shift.room_id != null) {
    const idx = Math.abs(Number(shift.room_id)) % BAND_COLOR_CLASSES.length
    return { class: BAND_COLOR_CLASSES[idx], style: null }
  }
  return { class: 'rk-shift-band--unset', style: null }
}

function castConfirmFlag(cast) {
  // Phase 3-B-1 残課題: ShiftAssignment.confirmed_at（キャストによる事前出勤確認）の表示。
  // clocked_in_at（実打刻／castStatus()）とは別概念。
  const shifts = Array.isArray(cast.shifts) ? cast.shifts : []
  if (shifts.length === 0) return null
  const anyConfirmed = shifts.some(s => s.confirmed_at)
  return { confirmed: anyConfirmed, label: anyConfirmed ? '出勤確認済み' : '出勤未確認' }
}

function castStatus(cast) {
  const shifts = Array.isArray(cast.shifts) ? cast.shifts : []
  if (shifts.length === 0) {
    return { key: 'offshift', label: 'シフト外', short: '外' }
  }
  const anyAbsent = shifts.some(s => s.is_absent)
  if (anyAbsent) return { key: 'dayoff', label: '当欠', short: '欠' }
  if (cast.is_off_shift) {
    return { key: 'offshift', label: 'シフト外', short: '外' }
  }
  const anyClockedIn = shifts.some(s => s.clocked_in_at)
  if (anyClockedIn) return { key: 'in', label: '出勤済み', short: '済' }
  let minStart = null
  for (const s of shifts) {
    const st = (s.start_time_extended || s.start_time || '').slice(0, 5)
    if (st && (minStart === null || st < minStart)) minStart = st
  }
  if (!minStart) return { key: 'scheduled', label: '出勤予定', short: '予' }
  const d = new Date(nowMs.value)
  const cur = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
  if (cur < minStart) return { key: 'scheduled', label: '出勤予定', short: '予' }
  return { key: 'absent', label: '未出勤', short: '未' }
}

function fmtMin(min) {
  const hh = String(Math.floor(min / 60)).padStart(2, '0')
  const mm = String(min % 60).padStart(2, '0')
  return `${hh}:${mm}`
}

const shiftBands = computed(() => {
  const visibleStart = effectiveStartHour.value * 60
  const visibleEnd = (effectiveEndHour.value + 1) * 60
  const bands = []
  props.casts.forEach((cast, row) => {
    const shifts = Array.isArray(cast.shifts) ? cast.shifts : []
    for (const s of shifts) {
      if (s.is_absent) continue
      const st = (s.start_time_extended || s.start_time || '').slice(0, 5)
      const ed = (s.end_time_extended || s.end_time || '').slice(0, 5)
      if (!st || !ed) continue
      const stMin = parseTimeToMin(st)
      const edMin = parseTimeToMin(ed)
      const clipStart = Math.max(stMin, visibleStart)
      const clipEnd = Math.min(edMin, visibleEnd)
      if (clipEnd <= clipStart) continue
      const meta = bandColorMeta(s)
      bands.push({
        id: `band-${cast.id}-${s.id ?? `${stMin}-${edMin}`}`,
        row,
        start: fmtMin(clipStart),
        end: fmtMin(clipEnd),
        colorClass: meta.class,
        colorStyle: meta.style,
      })
    }
  })
  return bands
})

const intervalBlocks = computed(() => {
  const blocks = []
  for (const cast of props.casts) {
    const interval = cast.interval_minutes || 0
    if (!interval) continue
    const castOrders = visibleOrders.value
      .filter(o => o.cast_id === cast.id)
      .sort((a, b) => new Date(a.end) - new Date(b.end))
    for (const order of castOrders) {
      const endTime = orderEndTime(order)
      const endMin = parseTimeToMin(endTime)
      const intervalEndMin = endMin + interval
      const intervalEnd = `${String(Math.floor(intervalEndMin / 60)).padStart(2, '0')}:${String(intervalEndMin % 60).padStart(2, '0')}`
      blocks.push({
        id: `iv-${order.id}`,
        cast_id: cast.id,
        start: endTime,
        end: intervalEnd,
        label: `${interval}`,
      })
    }
  }
  return blocks
})

const unavailableBlocks = computed(() => (props.unavailableTimes || [])
  .filter(item => castIndexMap.value[item.cast_id] != null).map(item => ({
  ...item,
  start: item.start_time_extended,
  end: item.end_time_extended,
})))

function readVar(name, fallback) {
  const v = parseFloat(getComputedStyle(gridRef.value || document.documentElement).getPropertyValue(name))
  return isFinite(v) && v > 0 ? v : fallback
}

function layoutBlocks() {
  if (!gridRef.value) return
  const grid = gridRef.value
  const hourW = readVar('--rk-col-w', 120)
  const rowH = readVar('--rk-row-hour-h', 80)

  const startMin = effectiveStartHour.value * 60

  grid.style.width = `${hourW * totalCols.value}px`
  grid.style.height = `${rowH * props.casts.length}px`

  grid.querySelectorAll('.rk-block, .rk-interval, .rk-unavailable, .rk-shift-band').forEach(el => {
    const isBand = el.classList.contains('rk-shift-band')
    const row = Number(el.dataset.row || 0)
    const s = parseTimeToMin(el.dataset.start)
    const e = parseTimeToMin(el.dataset.end)

    const padY = isBand ? 0 : rowH < 80 ? 2 : 6
    const left = ((s - startMin) / 60) * hourW
    const width = Math.max(12, ((e - s) / 60) * hourW)
    const top = row * rowH + padY
    const height = isBand ? rowH : Math.max(12, rowH - padY * 2)

    el.style.left = `${left}px`
    el.style.top = `${top}px`
    el.style.width = `${width}px`
    el.style.height = `${height}px`
  })
}

function onResize() { layoutBlocks(); syncHorizontalScroll() }

function onGridClick(ev) {
  const target = ev.target
  if (target.closest && (target.closest('.rk-block') || target.closest('.rk-interval') || target.closest('.rk-unavailable'))) return
  if (!gridRef.value) return

  const hourW = readVar('--rk-col-w', 120)
  const rowH = readVar('--rk-row-hour-h', 80)

  const { x, y } = localGridPoint(ev, gridRef.value)

  const rowIdx = Math.floor(y / rowH)
  if (rowIdx < 0 || rowIdx >= props.casts.length) return
  const cast = props.casts[rowIdx]
  if (!cast) return
  if (cast.is_pending_lane) return

  const minutesFromStart = Math.max(0, Math.floor((x / hourW) * 60))
  const totalMin = effectiveStartHour.value * 60 + minutesFromStart
  const snapped = Math.floor(totalMin / 5) * 5
  const hh = String(Math.floor(snapped / 60)).padStart(2, '0')
  const mm = String(snapped % 60).padStart(2, '0')

  const shifts = Array.isArray(cast.shifts) ? cast.shifts : []
  const first = shifts[0] || null

  emit('create-order', {
    cast,
    start_time: `${hh}:${mm}`,
    room_id: first ? first.room_id : null,
    room_name: first ? first.room_name : '',
  })
}

onMounted(() => {
  nextTick(() => {
    layoutBlocks()
    syncHorizontalScroll()
    scrollObserver = new ResizeObserver(onResize)
    if (scrollRef.value) scrollObserver.observe(scrollRef.value)
    if (scrollRef.value?.firstElementChild) scrollObserver.observe(scrollRef.value.firstElementChild)
  })
  window.addEventListener('resize', onResize)
  window.addEventListener('scroll', onScrollClose, true)
  document.addEventListener('mousedown', onDocumentMousedown)
  document.addEventListener('keydown', onDocumentKey)
  nowTimer = setInterval(() => { nowMs.value = Date.now() }, 60 * 1000)
})
watch(() => [props.casts, props.orders, props.unavailableTimes, props.creating], () => nextTick(onResize))
onBeforeUnmount(() => {
  scrollObserver?.disconnect()
  window.removeEventListener('resize', onResize)
  window.removeEventListener('scroll', onScrollClose, true)
  document.removeEventListener('mousedown', onDocumentMousedown)
  document.removeEventListener('keydown', onDocumentKey)
  if (nowTimer) clearInterval(nowTimer)
  clearTimeout(hoverTimeout)
})
</script>

<template>
  <section class="rk-schedule" :class="{ 'is-creating': creating }">
    <div ref="scrollRef" class="rk-sheet-scroll" @scroll="syncHorizontalScroll">
      <div
        class="rk-sheet"
        :data-rows="casts.length"
        :data-start="`${String(effectiveStartHour).padStart(2,'0')}:00`"
        :data-end="`${String(effectiveEndHour).padStart(2,'0')}:00`"
      >
        <!-- 左上の角（固定） -->
        <div class="rk-corner"></div>

        <!-- 上：時間ヘッダー（横） -->
        <div class="rk-timecol">
          <div v-for="hour in hours" :key="hour" class="rk-time">{{ hour }}</div>
        </div>

        <!-- 左：キャスト/ルーム列（縦） -->
        <div class="rk-casthead">
          <div
            v-for="cast in casts"
            :key="cast.id"
            class="rk-castcell"
            :class="{ 'is-active': visibleCastId === cast.id, 'is-off-shift': cast.is_off_shift, 'is-pending-lane': cast.is_pending_lane }"
            @mouseenter="onCastEnter(cast.id, $event)"
            @mouseleave="onCastLeave"
            @click="onCastClick(cast.id, $event)"
          >
            <img
              v-if="cast.avatar_url"
              :src="cast.avatar_url"
              :alt="cast.name"
              class="rk-avatar-img"
            >
            <div
              v-else
              class="rk-avatar-img rk-avatar-img--placeholder"
            >
              <i class="ti ti-user"></i>
            </div>
            <button
              v-if="!cast.is_pending_lane && castDailyMemo(cast)"
              type="button"
              class="rk-memo-indicator"
              :aria-label="cast.name + 'の当日メモを表示'"
              :aria-expanded="visibleCastId === cast.id"
            ><i class="ti ti-note" aria-hidden="true"></i></button>
            <div class="rk-castcell__text">
              <div class="rk-name-row">
                <span class="rk-name">{{ cast.name }}</span>
                <span
                  v-if="!cast.is_pending_lane && castStatus(cast)"
                  class="rk-status"
                  :class="`rk-status--${castStatus(cast).key}`"
                  :title="castStatus(cast).label"
                >{{ castStatus(cast).short }}</span>
                <i
                  v-if="castConfirmFlag(cast)"
                  class="ti"
                  :class="castConfirmFlag(cast).confirmed ? 'ti-square-check text-success' : 'ti-square text-muted'"
                  :title="castConfirmFlag(cast).label"
                  style="font-size: 12px;"
                ></i>
              </div>
              <div class="rk-meta-row">
                <span v-if="castShiftRange(cast)" class="rk-shift-time">{{ castShiftRange(cast) }}</span>
                <span
                  v-if="castRoomLabel(cast)"
                  class="rk-room"
                  :class="roomColorMeta(cast).class"
                  :style="roomColorMeta(cast).style"
                  :title="castRoomLabel(cast)"
                >{{ castRoomLabel(cast) }}</span>
              </div>
              <div
                v-if="castStaffMemo(cast)"
                class="rk-staff-memo"
                :title="castStaffMemo(cast)"
              >{{ castStaffMemo(cast) }}</div>
            </div>
          </div>
        </div>

        <!-- 本体グリッド -->
        <div ref="gridRef" class="rk-grid" :data-rows="casts.length" @click="onGridClick">
          <div v-if="clock !== null" class="rk-now" aria-hidden="true"
            :style="{ left: ((clock / 60 - effectiveStartHour) / totalCols * 100) + '%' }" />
          <div
            v-for="band in shiftBands"
            :key="band.id"
            class="rk-shift-band"
            :class="band.colorClass"
            :style="band.colorStyle"
            :data-row="band.row"
            :data-start="band.start"
            :data-end="band.end"
          >
            <span class="rk-shift-band__label">出勤中</span>
          </div>
          <a
            v-for="order in visibleOrders"
            :key="order.id"
            class="rk-block"
            :class="statusClass(order)"
            href="#"
            :data-order-id="order.id"
            :data-row="castIndexMap[order.cast_id] ?? 0"
            :data-start="orderStartTime(order)"
            :data-end="orderEndTime(order)"
            @click.prevent.stop="emit('block-click', order)"
            :title="`${orderPartyLabel(order)} / ${order.course_name} / ${order.nomination_fee_name || '指名未設定'}${order.extension_duration ? ` / ＋${order.extension_duration}分延長` : ''} / ${blockMeta(order)}`"
          >
            <div v-if="timelineStatusLabel(order)" class="rk-block__state">
              {{ timelineStatusLabel(order) }}
            </div>
            <div class="rk-block__title">{{ orderPartyLabel(order) }} ({{ order.course_name }})</div>
            <div class="rk-block__details">
              <span>{{ order.nomination_fee_name || '指名未設定' }}</span>
              <span v-if="order.extension_duration">＋{{ order.extension_duration }}分延長</span>
            </div>
            <div class="rk-block__meta">{{ blockMeta(order) }}</div>
          </a>

          <div
            v-for="item in unavailableBlocks"
            :key="`unavailable-${item.id}`"
            class="rk-unavailable"
            :class="{ 'rk-turnover': item.type === 'ROOM_TURNOVER' }"
            :data-row="castIndexMap[item.cast_id] ?? 0"
            :data-start="item.start"
            :data-end="item.end"
            :title="`${item.start}〜${item.end} ${item.type_display}${item.memo ? `: ${item.memo}` : ''}`"
            @click.stop.prevent
          >
            <span class="rk-unavailable__label">{{ item.type_display }}</span>
            <span class="rk-unavailable__time">{{ item.start }}〜<wbr>{{ item.end }}</span>
            <span v-if="item.memo" class="rk-unavailable__memo">{{ item.memo }}</span>
          </div>

          <div
            v-for="iv in intervalBlocks"
            :key="iv.id"
            class="rk-interval"
            :data-row="castIndexMap[iv.cast_id] ?? 0"
            :data-start="iv.start"
            :data-end="iv.end"
            title="インターバル中（予約不可）"
            @click.stop.prevent
          >
            <span class="rk-interval__label">IV{{ iv.label }}</span>
          </div>
        </div>
      </div>
    </div>

    <div v-if="horizontalLimit > 0" class="rk-timeline-scroll" role="group" aria-label="タイムラインの横移動">
      <button type="button" aria-label="タイムラインを左へ" :disabled="horizontalPosition <= 0" @click="stepHorizontalScroll(-1)"><i class="ti ti-chevron-left" aria-hidden="true"></i></button>
      <input type="range" aria-label="タイムラインの横位置" min="0" :max="horizontalLimit" step="1" :value="horizontalPosition" @input="moveHorizontalScroll($event.target.value)">
      <button type="button" aria-label="タイムラインを右へ" :disabled="horizontalPosition >= horizontalLimit - 1" @click="stepHorizontalScroll(1)"><i class="ti ti-chevron-right" aria-hidden="true"></i></button>
    </div>

    <Teleport to="body">
      <div
        v-if="visibleCast"
        ref="popoverRef"
        class="rk-castpop"
        :class="`rk-castpop--${popoverPos.placement}`"
        :style="{ top: popoverPos.top + 'px', left: popoverPos.left + 'px' }"
        @mouseenter="onPopoverEnter"
        @mouseleave="onPopoverLeave"
        @click.stop
      >
        <div class="rk-castpop__header">
          <img
            v-if="visibleCast.avatar_url"
            :src="visibleCast.avatar_url"
            :alt="visibleCast.name"
            class="rk-castpop__avatar"
          >
          <div v-else class="rk-castpop__avatar rk-castpop__avatar--placeholder">
            <i class="ti ti-user"></i>
          </div>
          <div class="rk-castpop__main">
            <div class="rk-castpop__name">{{ visibleCast.name }}</div>
            <span
              v-if="castStatus(visibleCast)"
              class="rk-castpop__status"
              :class="`rk-status--${castStatus(visibleCast).key}`"
            >{{ castStatus(visibleCast).label }}</span>
          </div>
        </div>

        <div class="rk-castpop__rows">
          <div v-if="castShiftRange(visibleCast)" class="rk-castpop__row">
            <i class="ti ti-clock"></i>
            <span>{{ castShiftRange(visibleCast) }}</span>
          </div>
          <div v-if="castRoomLabel(visibleCast)" class="rk-castpop__row">
            <i class="ti ti-door"></i>
            <span>{{ castRoomLabel(visibleCast) }}</span>
          </div>
          <div v-if="castConfirmFlag(visibleCast)" class="rk-castpop__row">
            <i
              class="ti"
              :class="castConfirmFlag(visibleCast).confirmed ? 'ti-square-check text-success' : 'ti-square text-muted'"
            ></i>
            <span>{{ castConfirmFlag(visibleCast).label }}</span>
          </div>
        </div>

        <div v-if="castStaffMemo(visibleCast)" class="rk-castpop__memo">
          <div class="rk-castpop__memo-label">常時メモ</div>
          <div class="rk-castpop__memo-body">{{ castStaffMemo(visibleCast) }}</div>
        </div>
        <div v-if="castDailyMemo(visibleCast)" class="rk-castpop__memo">
          <div class="rk-castpop__memo-label">当日メモ</div>
          <div class="rk-castpop__memo-body">{{ castDailyMemo(visibleCast) }}</div>
        </div>

        <div v-if="visibleCast.shifts && visibleCast.shifts.length" class="rk-castpop__actions">
          <button
            type="button"
            class="btn btn-sm w-100"
            :class="castStatus(visibleCast).key === 'dayoff' ? 'btn-outline-secondary' : 'btn-outline-danger'"
            :disabled="String(absenceUpdatingCastId) === String(visibleCast.id)"
            @click="emit('toggle-absence', visibleCast)"
          >
            <span
              v-if="String(absenceUpdatingCastId) === String(visibleCast.id)"
              class="spinner-border spinner-border-sm me-1"
            ></span>
            <i v-else class="ti ti-calendar-off me-1"></i>
            {{ castStatus(visibleCast).key === 'dayoff' ? '当欠を解除' : '当欠にする' }}
          </button>
        </div>
      </div>
    </Teleport>
  </section>
</template>

<style scoped>
.rk-schedule { --rk-row-hour-h: 112px; }
.rk-grid::before {
  content: ''; position: absolute; inset: 0; pointer-events: none;
  background: repeating-linear-gradient(to right, transparent 0,
    transparent calc(var(--rk-col-w) / 4 - 1px), #85929e30 calc(var(--rk-col-w) / 4 - 1px),
    #85929e30 calc(var(--rk-col-w) / 4));
}
.rk-now {
  position: absolute; inset-block: 0; width: 2px; background: #e52837;
  pointer-events: none; z-index: 6; transform: translateX(-1px);
}
.rk-now::before {
  content: ''; display: block; width: 8px; height: 8px;
  border-radius: 50%; background: inherit; margin-left: -3px;
}
@media (min-width: 768px) {
  .rk-schedule { --rk-row-hour-h: 64px; }
  .rk-schedule.is-creating {
    --rk-col-w: 96px;
    padding-right: calc(min(460px, 42vw) / var(--op-scale, 1));
  }
  .rk-castcell { padding: 3px; gap: 4px; }
  .rk-castcell .rk-avatar-img { width: 28px; height: 28px; }
  .rk-castcell .rk-memo-indicator { top: 32px; left: 3px; }
  .rk-castcell__text { min-width: 0; line-height: 1.1; }
  .rk-castcell .rk-name { font-size: 12px; }
  .rk-castcell .rk-meta-row { gap: 1px; }
  .rk-castcell :is(.rk-room, .rk-shift-time, .rk-staff-memo) { font-size: 10px; line-height: 12px; margin: 0; padding-block: 0; }
  .rk-block { padding: 2px 4px; border-radius: 6px; }
  .rk-block > div { margin: 0; line-height: 13px; font-size: 10px; padding-block: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .rk-block .rk-block__title { font-size: 11px; }
  .rk-block.is-unconfirmed::after { top: 2px; right: 2px; height: 14px; width: 14px; }
  .rk-block.is-unconfirmed .rk-block__title { padding-right: 14px; }
}
.rk-castcell {
  position: relative;
}

@media (max-width: 576px) {
  .rk-castcell .rk-shift-time {
    font-size: 9px;
    padding-inline: 2px;
  }
}

.rk-memo-indicator {
  position: absolute;
  left: 10px;
  top: 49px;
  display: grid;
  place-items: center;
  width: 28px;
  height: 25px;
  padding: 0;
  border: 0;
  border-radius: 6px;
  background: #e6f5f2;
  color: #116d62;
  font-size: 16px;
}

.rk-castpop {
  max-width: calc(100vw - 16px);
  max-height: calc(100dvh - var(--staging-banner-height, 0px) - 16px);
  overflow-y: auto;
}

.is-pending-lane .rk-name {
  white-space: normal;
  overflow: visible;
  text-overflow: clip;
  overflow-wrap: anywhere;
  line-height: 1.5;
}
</style>
