<script setup>
import { canSettle, settlementDate } from '../../router.js'
import { ref, onMounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import LayoutOperator from '../../components/LayoutOperator.vue'
import RoomCashPanel from '../../components/RoomCashPanel.vue'
import ManagerAttendancePanel from '../../components/ManagerAttendancePanel.vue'
import { api } from '../../api.js'

const router = useRouter()

const PAGE_LIMIT = 50

const loading = ref(true)
const loadingMore = ref(false)
const error = ref('')
const checkouts = ref([])
const totalCount = ref(0)
const casts = ref([])
const roomCashPanel = ref(null)
const activeTab = ref(canSettle('manage') ? 'attendance' : 'checkout')

// Filters
const filterDate = ref(settlementDate())
const filterCast = ref('')
const filterStatus = ref('')

// Detail modal
const showDetail = ref(false)
const detail = ref(null)
const detailLoading = ref(false)
const detailError = ref('')
const managerMemoDraft = ref('')
const actionSaving = ref(false)
const settlementForm = ref({ room_cash_taken_amount: 0 })
const cashCorrectionReason = ref('')
const officePaymentForm = ref({ amount: 0, received_on: '', memo: '' })

const CHECKLIST_ITEMS = [
  { key: 'room_cleaned', label: '部屋の片付け・清掃をした' },
  { key: 'items_returned', label: '備品を返却した' },
  { key: 'cash_confirmed', label: '現金・売上を確認した' },
  { key: 'report_done', label: '特記事項があれば運営へ報告した' },
]

function statusLabel(s) {
  return { SUBMITTED: '提出済み（未確認）', REVIEWED: '確認済み', RETURNED: '差戻し' }[s] || s
}

function statusBadgeClass(s) {
  return { SUBMITTED: 'bg-warning text-dark', REVIEWED: 'bg-success', RETURNED: 'bg-danger' }[s] || 'bg-secondary'
}

function formatYen(n) {
  if (n == null) return '未記録'
  return `¥${Number(n || 0).toLocaleString()}`
}

function formatDateTime(dt) {
  if (!dt) return '—'
  const d = new Date(dt)
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

async function loadMasters() {
  const data = await api.getCasts()
  casts.value = Array.isArray(data) ? data : []
}

function buildListParams(offset) {
  let params = `date=${filterDate.value}&limit=${PAGE_LIMIT}&offset=${offset}`
  if (filterCast.value) params += `&cast=${filterCast.value}`
  if (filterStatus.value) params += `&status=${filterStatus.value}`
  return params
}

function buildExportParams() {
  let params = `date=${filterDate.value}`
  if (filterCast.value) params += `&cast=${filterCast.value}`
  if (filterStatus.value) params += `&status=${filterStatus.value}`
  return params
}

async function loadCheckouts() {
  loading.value = true
  error.value = ''
  try {
    const data = await api.getCastCheckoutsPage(buildListParams(0))
    checkouts.value = Array.isArray(data?.results) ? data.results : []
    totalCount.value = data?.count ?? checkouts.value.length
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

async function loadRoomCash() {
  await roomCashPanel.value?.refreshWhenIdle()
}

async function loadMoreCheckouts() {
  loadingMore.value = true
  error.value = ''
  try {
    const data = await api.getCastCheckoutsPage(buildListParams(checkouts.value.length))
    checkouts.value = checkouts.value.concat(Array.isArray(data?.results) ? data.results : [])
    totalCount.value = data?.count ?? checkouts.value.length
  } catch (e) {
    error.value = e.message
  } finally {
    loadingMore.value = false
  }
}

function exportCsv() {
  window.open(api.getCastCheckoutsExportUrl(buildExportParams()), '_blank')
}

onMounted(async () => {
  try {
    await loadMasters()
  } catch (e) {
    error.value = e.message
  }
  await loadCheckouts()
  await loadRoomCash()
})

watch([filterDate, filterCast, filterStatus], () => loadCheckouts())

async function openDetail(row) {
  cashCorrectionReason.value = ''
  showDetail.value = true
  detail.value = null
  detailError.value = ''
  detailLoading.value = true
  try {
    detail.value = await api.getCastCheckoutDetail(row.id)
    managerMemoDraft.value = detail.value.manager_memo || ''
    settlementForm.value = {
      room_cash_taken_amount: detail.value.room_cash_taken_amount || 0,
    }
    officePaymentForm.value = {
      amount: 0,
      received_on: settlementDate(),
      memo: '',
    }
  } catch (e) {
    detailError.value = e.message
  } finally {
    detailLoading.value = false
  }
}

async function saveDetail() {
  if (!detail.value) return
  actionSaving.value = true
  detailError.value = ''
  try {
    if (detail.value.cash_handover_recorded === false) {
      detail.value = await api.updateCastCheckoutManagerMemo(detail.value.id, managerMemoDraft.value)
    } else if (Number(settlementForm.value.room_cash_taken_amount) !== detail.value.room_cash_taken_amount) {
      detail.value = await api.correctCastCheckoutCashReceipt(detail.value.id, {
        room_cash_taken_amount: settlementForm.value.room_cash_taken_amount,
        expected_updated_at: detail.value.updated_at, reason: cashCorrectionReason.value,
        manager_memo: managerMemoDraft.value,
      })
      cashCorrectionReason.value = ''
    } else {
      detail.value = await api.updateCastCheckoutCashSettlement(detail.value.id, { manager_memo: managerMemoDraft.value })
    }
    await Promise.all([loadCheckouts(), loadRoomCash()])
  } catch (e) {
    detailError.value = e.message
  } finally {
    actionSaving.value = false
  }
}

async function recordOfficePayment() {
  if (!detail.value || !officePaymentForm.value.amount) return
  actionSaving.value = true
  detailError.value = ''
  try {
    detail.value = await api.recordCastCheckoutOfficePayment(detail.value.id, {
      amount: Number(officePaymentForm.value.amount),
      received_on: officePaymentForm.value.received_on,
      memo: officePaymentForm.value.memo,
    })
    officePaymentForm.value = {
      amount: 0,
      received_on: settlementDate(),
      memo: '',
    }
    await loadCheckouts()
  } catch (e) {
    detailError.value = e.message
  } finally {
    actionSaving.value = false
  }
}

async function markReviewed() {
  if (!detail.value) return
  actionSaving.value = true
  detailError.value = ''
  try {
    detail.value = await api.reviewCastCheckout(detail.value.id, managerMemoDraft.value)
    await loadCheckouts()
  } catch (e) {
    detailError.value = e.message
  } finally {
    actionSaving.value = false
  }
}

async function markReturned() {
  if (!detail.value) return
  if (!confirm('差戻しにしますか？キャストが再提出できるようになります。')) return
  actionSaving.value = true
  detailError.value = ''
  try {
    detail.value = await api.returnCastCheckout(detail.value.id, managerMemoDraft.value)
    await loadCheckouts()
  } catch (e) {
    detailError.value = e.message
  } finally {
    actionSaving.value = false
  }
}

async function resetToSubmitted() {
  if (!detail.value) return
  if (!confirm('未確認の状態に戻しますか？')) return
  actionSaving.value = true
  detailError.value = ''
  try {
    detail.value = await api.resetCastCheckout(detail.value.id)
    await loadCheckouts()
  } catch (e) {
    detailError.value = e.message
  } finally {
    actionSaving.value = false
  }
}

function closeDetail() {
  showDetail.value = false
  detail.value = null
}

function createAdjustmentFromCheckout() {
  if (!detail.value) return
  router.push({
    path: '/op/cast-adjustments',
    query: { cast: detail.value.cast, date: detail.value.date, checkout: detail.value.id },
  })
}
</script>

<template>
  <LayoutOperator>
    <template #title>勤怠・精算</template>

    <div v-if="error" class="alert alert-danger">{{ error }}</div>

    <div class="card mb-4">
      <div class="card-header d-flex align-items-center justify-content-between">
        <div><i class="ti ti-clock"></i> 勤怠・精算</div>
        <button v-if="canSettle('manage') && activeTab === 'checkout'" class="btn btn-sm btn-outline-dark" @click="exportCsv">
          <i class="ti ti-download"></i> CSV
        </button>
      </div>
      <div class="card-body">
        <div v-if="canSettle('manage')" class="attendance-page-tabs" role="tablist" aria-label="勤怠と精算の切り替え"><button id="attendance-tab" role="tab" :aria-selected="activeTab === 'attendance'" aria-controls="attendance-panel" :class="{ active: activeTab === 'attendance' }" @click="activeTab = 'attendance'">勤怠</button><button id="checkout-tab" role="tab" :aria-selected="activeTab === 'checkout'" aria-controls="checkout-panel" :class="{ active: activeTab === 'checkout' }" @click="activeTab = 'checkout'">精算</button></div>
        <!-- Filters -->
        <div class="row mb-3 g-2">
          <div class="col-md-3">
            <input v-model="filterDate" type="date" class="form-control" />
          </div>
          <div class="col-md-3">
            <select v-model="filterCast" class="form-select">
              <option value="">全キャスト</option>
              <option v-for="c in casts" :key="c.id" :value="c.id">{{ c.name }}</option>
            </select>
          </div>
          <div v-if="activeTab === 'checkout'" class="col-md-3">
            <select v-model="filterStatus" class="form-select">
              <option value="">全ステータス</option>
              <option value="SUBMITTED">提出済み（未確認）</option>
              <option value="REVIEWED">確認済み</option>
              <option value="RETURNED">差戻し</option>
            </select>
          </div>
        </div>

        <div v-if="activeTab === 'attendance'" id="attendance-panel" role="tabpanel" aria-labelledby="attendance-tab"><ManagerAttendancePanel :date="filterDate" :cast-id="String(filterCast)" /></div>
        <div v-show="activeTab === 'checkout'" id="checkout-panel" role="tabpanel" aria-labelledby="checkout-tab">
        <div v-if="canSettle('manage')" class="border rounded p-3 mb-4 bg-light"><RoomCashPanel ref="roomCashPanel" :date="filterDate" /></div>

        <div v-if="loading" class="text-center py-3">
          <div class="spinner-border text-primary"></div>
        </div>

        <div v-else-if="!checkouts.length" class="text-muted text-center py-3">
          この条件の退勤提出はありません
        </div>

        <div v-else class="table-responsive">
        <table class="table table-hover mb-0">
          <thead>
            <tr>
              <th>日付</th>
              <th>キャスト</th>
              <th>ステータス</th>
              <th style="width: 100px;">売上</th>
              <th style="width: 100px;">給与見込み</th>
              <th style="width: 110px;">未受取残</th>
              <th>提出日時</th>
              <th>確認者</th>
              <th>確認日時</th>
              <th style="width: 90px;">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in checkouts" :key="row.id">
              <td>{{ row.date }}</td>
              <td>{{ row.cast_name }}</td>
              <td><span class="badge" :class="statusBadgeClass(row.status)">{{ statusLabel(row.status) }}</span></td>
              <td>{{ formatYen(row.total_sales) }}</td>
              <td>{{ formatYen(row.estimated_pay) }}</td>
              <td :class="row.carryover_closing_amount ? 'text-warning fw-bold' : 'text-success fw-bold'">{{ formatYen(row.carryover_closing_amount) }}</td>
              <td>{{ formatDateTime(row.submitted_at) }}</td>
              <td>{{ row.reviewed_by_name || '—' }}</td>
              <td>{{ formatDateTime(row.reviewed_at) }}</td>
              <td>
                <button class="btn btn-outline-primary btn-sm" @click="openDetail(row)">
                  <i class="ti ti-eye"></i> 詳細
                </button>
              </td>
            </tr>
          </tbody>
        </table>
        </div>

        <div v-if="!loading && checkouts.length < totalCount" class="text-center mt-3">
          <button class="btn btn-outline-secondary btn-sm" :disabled="loadingMore" @click="loadMoreCheckouts">
            <span v-if="loadingMore" class="spinner-border spinner-border-sm me-1"></span>
            もっと見る（{{ checkouts.length }} / {{ totalCount }}件）
          </button>
        </div>
        </div>
      </div>
    </div>

    <!-- Detail modal -->
    <div v-if="showDetail" class="modal d-block" style="background: rgba(0,0,0,0.3);" @click.self="closeDetail">
      <div class="modal-dialog modal-lg">
        <div class="modal-content">
          <div class="modal-header">
            <h5 class="modal-title">
              退勤提出詳細
              <span v-if="detail" class="badge ms-2" :class="statusBadgeClass(detail.status)">{{ statusLabel(detail.status) }}</span>
            </h5>
            <button type="button" class="btn-close" @click="closeDetail"></button>
          </div>
          <div class="modal-body">
            <div v-if="detailError" class="alert alert-danger">{{ detailError }}</div>

            <div v-if="detailLoading" class="text-center py-3">
              <div class="spinner-border text-primary"></div>
            </div>

            <template v-else-if="detail">
              <div class="row g-2 mb-3">
                <div class="col-6 col-md-3">
                  <div class="small text-muted">キャスト</div>
                  <div class="fw-bold">{{ detail.cast_name }}</div>
                </div>
                <div class="col-6 col-md-3">
                  <div class="small text-muted">日付</div>
                  <div class="fw-bold">{{ detail.date }}</div>
                </div>
                <div class="col-6 col-md-3">
                  <div class="small text-muted">完了済み件数</div>
                  <div class="fw-bold">{{ detail.done_count }}本</div>
                </div>
                <div class="col-6 col-md-3">
                  <div class="small text-muted">売上</div>
                  <div class="fw-bold">{{ formatYen(detail.total_sales) }}</div>
                </div>
                <div class="col-6 col-md-3">
                  <div class="small text-muted">給与見込み</div>
                  <div class="fw-bold text-primary">{{ formatYen(detail.estimated_pay) }}</div>
                </div>
                <div class="col-6 col-md-3">
                  <div class="small text-muted">未受取残</div>
                  <div class="fw-bold" :class="detail.carryover_closing_amount ? 'text-warning' : 'text-success'">{{ formatYen(detail.carryover_closing_amount) }}</div>
                </div>
                <div class="col-6 col-md-3">
                  <div class="small text-muted">{{ detail.registration_source === 'STORE' ? '店舗登録日時' : '提出日時' }}</div>
                  <div>{{ formatDateTime(detail.submitted_at) }}</div>
                </div>
                <div class="col-6 col-md-3">
                  <div class="small text-muted">確認者 / 確認日時</div>
                  <div>{{ detail.reviewed_by_name || '—' }} / {{ formatDateTime(detail.reviewed_at) }}</div>
                </div>
              </div>
              <div v-if="detail.registration_source === 'STORE'" class="alert alert-info small mt-3">店舗側で登録した精算です。登録者：{{ detail.registered_by_name || '記録なし' }}。本人のチェックリスト回答ではありません。</div>
              <details v-if="detail.registration_history?.length" class="small mb-3">
                <summary>店舗登録の履歴</summary>
                <div v-for="(entry, index) in detail.registration_history" :key="index" class="border-top py-2">
                  {{ formatDateTime(entry.created_at) }} / {{ entry.recorded_by }}<br>
                  ルーム受取 {{ formatYen(entry.snapshot.room_cash_taken_amount) }} / {{ entry.reason }}
                </div>
              </details>

              <div v-if="detail.cash_handover_recorded === false" class="alert alert-info small">任意の退勤チェックです。送信の有無で金額は変わりません。表示額は現在の計算（日給確定後は確定時の金額）で、送信時の金額ではありません。金額の確認・記録は「日給一覧」の該当営業日から行ってください。</div>
              <div v-else class="border rounded p-3 mb-3 bg-light">
                <div class="fw-bold small mb-2"><i class="ti ti-wallet"></i> 現金精算</div>
                <div class="row g-2 small mb-3">
                  <div class="col-4">
                    <div class="bg-white border rounded-3 p-3 h-100">
                      <span class="text-muted d-block mb-1">ルーム</span>
                      <strong>{{ detail.room_name || '未設定' }}</strong>
                    </div>
                  </div>
                  <div class="col-4">
                    <div class="bg-white border rounded-3 p-3 h-100">
                      <span class="text-muted d-block mb-1">本日の報酬</span>
                      <strong>{{ formatYen(detail.compensation_amount) }}</strong>
                    </div>
                  </div>
                  <div class="col-4">
                    <div class="bg-white border rounded-3 p-3 h-100">
                      <span class="text-muted d-block mb-1">前回までの残</span>
                      <strong>{{ formatYen(detail.carryover_opening_amount) }}</strong>
                    </div>
                  </div>
                </div>
                <div class="row g-2">
                  <div class="col-md-4">
                    <label for="cast-settlement-amount" class="form-label small mb-1">ルームから実際に渡した金額（1日分）</label>
                    <div class="input-group input-group-sm">
                      <input :disabled="!canSettle('correct')" id="cast-settlement-amount" v-model.number="settlementForm.room_cash_taken_amount" type="number" min="0" step="1" class="form-control" />
                      <span class="input-group-text">円</span>
                    </div>
                    <div class="form-text">同日の別予約の受渡額も含めた合計です。練習入力で現金を渡していなければ0円へ訂正できます。</div>
                  </div>
                  <div v-if="Number(settlementForm.room_cash_taken_amount) !== detail.room_cash_taken_amount" class="col-md-8">
                    <label for="checkout-correction-reason" class="form-label small mb-1">訂正理由（必須）</label><textarea id="checkout-correction-reason" v-model="cashCorrectionReason" maxlength="500" class="form-control form-control-sm" rows="2" placeholder="実際の受渡額と異なる理由を入力"></textarea>
                    <div class="form-text">訂正前後の金額・理由・操作者を保存します。事務所払いや返金は変更しません。</div>
                  </div>
                </div>

                <details v-if="detail.cash_corrections?.length" class="mt-3"><summary class="small fw-bold">実受渡額の訂正履歴（{{ detail.cash_corrections.length }}件）</summary><div v-for="item in detail.cash_corrections" :key="item.id" class="small border-top py-2 mt-2"><strong>{{ formatYen(item.before.room_cash_taken_amount) }} → {{ formatYen(item.after.room_cash_taken_amount) }}</strong><div>{{ item.reason }}</div><div class="text-muted">{{ item.corrected_by_name }}・{{ formatDateTime(item.created_at) }}</div></div></details>

                <div v-if="canSettle('pay')" class="border-top mt-3 pt-3">
                  <div class="fw-bold small mb-2">事務所で渡した現金を記録</div>
                  <div class="row g-2">
                    <div class="col-md-4"><label class="form-label small mb-1">金額</label><input v-model.number="officePaymentForm.amount" type="number" min="1" :max="detail.carryover_closing_amount" class="form-control form-control-sm" /></div>
                    <div class="col-md-4"><label class="form-label small mb-1">受取日</label><input :disabled="!canSettle('correct')" v-model="officePaymentForm.received_on" type="date" class="form-control form-control-sm" /></div>
                    <div class="col-md-4"><label class="form-label small mb-1">メモ（任意）</label><input v-model="officePaymentForm.memo" type="text" class="form-control form-control-sm" /></div>
                  </div>
                  <div class="small text-muted mt-2">記録後は削除せず、キャスト側の受取履歴にも表示されます。ルームの現金残高には影響しません。</div>
                  <button class="btn btn-outline-primary btn-sm mt-2" :disabled="actionSaving || !officePaymentForm.amount" @click="recordOfficePayment">事務所で渡した現金を記録</button>
                </div>
              </div>

              <div v-if="detail.expense_snapshots?.length" class="mb-3">
                <div class="fw-bold small mb-1"><i class="ti ti-receipt"></i> 固定雑費スナップショット</div>
                <table class="table table-sm mb-0">
                  <tbody>
                    <tr v-for="s in detail.expense_snapshots" :key="s.id">
                      <td>{{ s.name }}</td>
                      <td style="width: 100px;">{{ formatYen(s.amount) }}</td>
                      <td class="text-muted">{{ s.memo || '—' }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>

              <div class="mb-3">
                <div class="fw-bold small mb-1">退勤チェックリスト</div>
                <div v-for="item in CHECKLIST_ITEMS" :key="item.key" class="small">
                  <i class="ti" :class="detail.checklist_json?.[item.key] ? 'ti-square-check text-success' : 'ti-square text-muted'"></i>
                  {{ item.label }}
                </div>
              </div>

              <div class="mb-3">
                <div class="fw-bold small mb-1">キャストメモ</div>
                <div class="bg-light p-2 rounded small">{{ detail.cast_memo || 'なし' }}</div>
              </div>

              <div class="mb-3">
                <label class="form-label fw-bold small">メモ</label>
                <textarea :disabled="!canSettle('manage') && !canSettle('confirm', detail.date) && !canSettle('correct')" v-model="managerMemoDraft" class="form-control" rows="3"></textarea>
              </div>
            </template>
          </div>
          <div class="modal-footer" v-if="detail">
            <button class="btn btn-secondary" @click="closeDetail">閉じる</button>
            <button v-if="canSettle('correct', detail.date) && detail.status !== 'SUBMITTED'" class="btn btn-outline-warning" :disabled="actionSaving" @click="resetToSubmitted">
              未確認に戻す
            </button>
            <button v-if="canSettle('correct', detail.date) && detail.status !== 'RETURNED'" class="btn btn-outline-danger" :disabled="actionSaving" @click="markReturned">
              差戻し
            </button>
            <button v-if="canSettle('confirm', detail.date) && (detail.status === 'SUBMITTED' || canSettle('correct')) && detail.status !== 'REVIEWED'" class="btn btn-success" :disabled="actionSaving" @click="markReviewed">
              確認済みにする
            </button>
            <button v-if="canSettle('manage') || (canSettle('correct') && detail.cash_handover_recorded && Number(settlementForm.room_cash_taken_amount) !== detail.room_cash_taken_amount)" class="btn btn-primary" :disabled="actionSaving" @click="saveDetail">
              {{ actionSaving ? '保存中...' : '保存' }}
            </button>
          </div>
        </div>
      </div>
    </div>
  </LayoutOperator>
</template>

<style scoped>
.attendance-page-tabs { display:flex; gap:24px; border-bottom:1px solid var(--rk-border); margin-bottom:22px; }
.attendance-page-tabs button { background:transparent; border:0; border-bottom:2px solid transparent; padding:2px 8px 13px; color:var(--rk-muted); font-size:.9rem; }
.attendance-page-tabs button.active { color:var(--rk-primary); border-bottom-color:var(--rk-primary); font-weight:700; }
</style>
