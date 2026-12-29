<script setup>
import { settlementList, selectPeople } from '../../settlementList.js'
import SettlementLedger from '../../components/SettlementLedger.vue'
import DailyAdjustment from '../../components/DailyAdjustment.vue'
import SettlementForecast from '../../components/SettlementForecast.vue'
import { canSettle, settlementDate } from '../../router.js'
import { settlementStoreShare } from '../../settlementDisplay.js'
import { ref, computed, onMounted, watch, nextTick } from 'vue'
import { useRoute } from 'vue-router'
import LayoutOperator from '../../components/LayoutOperator.vue'
import EnvelopeReceiptCell from '../../components/EnvelopeReceiptCell.vue'
import SettlementHandover from '../../components/SettlementHandover.vue'
import CastAccountingCard from '../../components/CastAccountingCard.vue'
import { api } from '../../api.js'
import CloseChanges from '../../components/CloseChanges.vue'

const review = ref(null)
const previous = ref(null)

const loading = ref(true)
const error = ref('')
const route = useRoute()
const selectedDate = ref(/^\d{4}-\d{2}-\d{2}$/.test(route.query.date || '') ? route.query.date : settlementDate())
const ledger = ref({})
const showBalance = computed(() => ledger.value.active || canSettle('adjust'))
async function toggleRounding() {
  const kind = ledger.value.rounding ? 'round_off' : 'round_on'
  if (!confirm(kind === 'round_on' ? '本営業日から投函額を千円単位に切り上げます。確認した端数は翌月返金として別に集計します。' :
    '本営業日から切り上げを停止します。既存の返金残高と履歴は残ります。')) return
  try {
    await api.recordSettlement({ kind, gate: ledger.value.revision, version: ledger.value.policy_version,
      date: selectedDate.value, request_id: crypto.randomUUID() })
    await fetchSettlement()
  } catch (e) { error.value = e.message }
}
const hasRefunds = computed(() => ledger.value.people?.some(r => r.refunds?.some(m => m.amount)))
async function toggleLedger() {
  const kind = ledger.value.enabled ? 'pause' : 'enable'
  if (!confirm(kind === 'pause' ? 'この店舗の繰越記録を停止し、履歴を残して旧表示へ戻します。' :
    'この店舗で調整金の繰越を開始します。旧台帳は閲覧のみになります。開始残高は各人の明細で確認してください。')) return
  try {
    await api.recordSettlement({ kind, version: ledger.value.revision, date: selectedDate.value, request_id: crypto.randomUUID() })
    await fetchSettlement()
  } catch (e) { error.value = e.message }
}
async function reloadDetail() {
  const id = detail.value
  detailDialog.value?.close()
  await savedAdjustment()
  if (detailDialog.value && people.value.some(p => p.id === id)) showDetail(id)
}
const forecasts = ref([])
const rows = ref([])
const envelopeRows = ref([])
const accountingRows = ref([])
const accountingData = ref({})
const addedAccountingIds = ref([])
const accountingCast = ref('')
const accountingMode = computed(() => accountingData.value.deferred || accountingRows.value.length || rows.value.some(row => row.settlement_mode === 'DEFERRED'))
const accountingCards = computed(() => {
  const result = new Map(rows.value.filter(row => row.settlement_mode === 'DEFERRED' && Number(row.total_sales) !== 0).map(row => [row.cast_id, row]))
  for (const id of addedAccountingIds.value) {
    const cast = accountingRows.value.find(row => row.cast_id === id) || accountingData.value.casts?.find(cast => cast.cast_id === id)
    if (cast && !result.has(id)) result.set(id, { ...cast, confirmed_unpaid: accountingData.value.unpaid_balances?.[id] ?? null })
  }
  return [...result.values()]
})
const availableAccountingCasts = computed(() => {
  const casts = new Map((accountingData.value.casts || []).map(cast => [cast.cast_id, cast]))
  for (const entry of accountingRows.value) if (!casts.has(entry.cast_id)) casts.set(entry.cast_id, entry)
  return [...casts.values()].filter(cast => !accountingCards.value.some(row => row.cast_id === cast.cast_id))
})
function addAccountingCast() {
  if (accountingCast.value) addedAccountingIds.value.push(Number(accountingCast.value))
  showDetail(Number(accountingCast.value))
  accountingCast.value = ''
}
async function refreshAccounting() {
  if (ledger.value.active) return reloadDetail()
  const date = selectedDate.value
  try {
    const data = await api.getCastAccounting(date)
    if (date === selectedDate.value) {
      accountingRows.value = data.rows || []
      accountingData.value = data
      rows.value = rows.value.map(row => ({ ...row, confirmed_unpaid: data.unpaid_balances?.[row.cast_id] ?? null }))
    }
  } catch (e) { if (date === selectedDate.value) error.value = e.message }
}
let fetchNumber = 0
async function refreshEnvelopes() {
  const date = selectedDate.value
  try {
    const data = await api.getEnvelopeReceipts(date)
    if (date === selectedDate.value) envelopeRows.value = data.rows || []
  } catch (e) { if (date === selectedDate.value) error.value = e.message }
}
const totals = ref({})
const settlementStatus = ref('OPEN')
const lockedAt = ref(null)
const lockedBy = ref(null)
const locking = ref(false)
const unlockReason = ref('')
const csvExportUrl = computed(() => api.getDailySettlementExportUrl(selectedDate.value))

async function fetchSettlement() {
  const number = ++fetchNumber
  previous.value = null
  review.value = null
  loading.value = true
  error.value = ''
  try {
    ledger.value = {}
    adjustments.value = []
    rows.value = []
    forecasts.value = []
    envelopeRows.value = []
    accountingRows.value = []
    accountingData.value = {}
    addedAccountingIds.value = []
    accountingCast.value = ''
    const [data, envelopes, accounting] = await Promise.all([api.getDailySettlement(selectedDate.value), api.getEnvelopeReceipts(selectedDate.value), api.getCastAccounting(selectedDate.value)])
    if (number !== fetchNumber) return
    ledger.value = data.ledger || {}
    adjustments.value = ledger.value.active ? [] : data.open_adjustments || []
    forecasts.value = data.forecasts || []
    envelopeRows.value = envelopes.rows || []
    accountingRows.value = accounting.rows || []
    accountingData.value = accounting
    rows.value = (data.rows || []).map(row => ({ ...row, confirmed_unpaid: accounting.unpaid_balances?.[row.cast_id] ?? null }))
    totals.value = data.totals || {}
    review.value = data.review
    settlementStatus.value = data.settlement_status || 'OPEN'
    lockedAt.value = data.locked_at || null
    lockedBy.value = data.locked_by || null
  } catch (e) {
    if (number !== fetchNumber) return
    error.value = e.message
    rows.value = []
    totals.value = {}
    settlementStatus.value = 'OPEN'
  } finally {
    if (number === fetchNumber) loading.value = false
  }
}

async function doLock() {
  if (locking.value || loading.value) return
  if (!review.value) return fetchSettlement()
  const date = selectedDate.value
  const before = rows.value
  if (!confirm(date + ' の清算を確定しますか？ 報酬 ' + yen(totals.value.compensation) + ' ／ 売上 ' + yen(totals.value.total_sales))) return
  locking.value = true
  error.value = ''
  try {
    let failure
    try {
      await api.lockDailySettlement({ reviewed_date: date, review: review.value })
    } catch (e) {
      failure = e
    }
    if (date !== selectedDate.value) return
    const refresh = fetchSettlement()
    const number = fetchNumber
    await refresh
    if (number !== fetchNumber || !failure || error.value) return
    if (failure.data?.code === 'review_changed' && settlementStatus.value === 'OPEN') {
      previous.value = before
    } else {
      error.value = failure.status ? failure.message : '通信が途切れました。最新の確定状態を確認してください。'
    }
  } finally {
    locking.value = false
  }
}

async function doUnlock() {
  if (!unlockReason.value.trim()) {
    error.value = 'ロック解除の理由を入力してください。'
    return
  }
  if (!confirm('この日の清算確定を解除しますか？都度計算に戻ります。')) return
  locking.value = true
  error.value = ''
  try {
    await api.unlockDailySettlement({ date: selectedDate.value, reason: unlockReason.value.trim() })
    unlockReason.value = ''
    await fetchSettlement()
  } catch (e) {
    error.value = e.message
  } finally {
    locking.value = false
  }
}

onMounted(fetchSettlement)
watch(selectedDate, fetchSettlement)
watch(() => route.query.date, date => {
  if (/^\d{4}-\d{2}-\d{2}$/.test(date || '') && date !== selectedDate.value) selectedDate.value = date
})

const adjustments = ref([])
const editing = ref(null)
const detail = ref(null)
const detailDialog = ref(null)
const search = ref('')
const filter = ref('')
const sort = ref('name')
const direction = ref(1)
const columns = computed(() => [
  ['name', 'キャスト'], ['status', '状況'],
  ...(showBalance.value ? [['adjustment', '調整金']] : []),
  ...(hasRefunds.value ? [['refund', '未返金']] : []),
  ...(forecasts.value.length || ledger.value.active ? [['deposit', '投函'], ['take', '持ち帰り'], ['shortage', '受取不足'], ['cash', '現金預り']] : []),
  ['sales', '売上'], ['pay', '報酬'], ['share', '店落ち'], ['net', '当日差引']
])
const people = computed(() => settlementList({
  ledger: ledger.value.people || [], actual: rows.value, estimate: forecasts.value, accounting: accountingCards.value,
  entry: accountingRows.value, envelope: envelopeRows.value, adjustments: adjustments.value
}))
const visible = computed(() => selectPeople(people.value, search.value, filter.value, sort.value, direction.value))
const active = computed(() => people.value.find(p => p.id === detail.value))
function orderBy(key) {
  direction.value = sort.value === key ? -direction.value : ['name', 'status', 'shortage'].includes(key) ? 1 : -1
  sort.value = key
}
function showDetail(id) {
  detail.value = id
  detailDialog.value.showModal()
}
const scroller = ref(null)
async function savedAdjustment() {
  const { scrollTop, scrollLeft } = scroller.value || {}
  editing.value = null
  await fetchSettlement()
  await nextTick()
  scroller.value?.scrollTo(scrollLeft, scrollTop)
}
watch(selectedDate, () => {
  detail.value = editing.value = null
  detailDialog.value?.close()
  search.value = filter.value = ''
  sort.value = 'name'
  direction.value = 1
})

function yen(n) {
  if (n == null) return '—'
  return `¥${Number(n || 0).toLocaleString()}`
}

function formatDt(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')} ${String(d.getHours()).padStart(2,'0')}:${String(d.getMinutes()).padStart(2,'0')}`
}
</script>

<template>
  <LayoutOperator>
    <template #title>日給一覧</template>

    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <CloseChanges v-if="previous" daily :before="previous" :after="rows" />
    <button v-if="error && !rows.length && !loading" class="btn btn-outline-primary" @click="fetchSettlement">営業日を再確認</button>

    <div class="card mb-4">
      <div class="card-header d-flex align-items-center justify-content-between flex-wrap gap-1 text-nowrap">
        <span>
          <i class="ti ti-calculator"></i> 日給一覧
          <span v-if="settlementStatus === 'LOCKED'" class="badge bg-success ms-2">確定済</span>
          <span v-else class="badge bg-secondary ms-2">未確定</span>
        </span>
        <div v-if="canSettle('manage')" class="d-flex gap-2">
          <a
            v-if="rows.length"
            :href="csvExportUrl"
            class="btn btn-outline-secondary btn-sm"
            target="_blank"
          >
            <i class="ti ti-download"></i> CSV
          </a>
          <button
            v-if="settlementStatus === 'OPEN' && rows.length"
            class="btn btn-success btn-sm"
            :disabled="locking"
            @click="doLock"
          >
            <i class="ti ti-lock"></i> {{ review ? 'この日を確定' : '確定前に最新の清算を確認' }}
          </button>
          <button
            v-if="settlementStatus === 'LOCKED'"
            class="btn btn-outline-warning btn-sm"
            :disabled="locking"
            @click="doUnlock"
          >
            <i class="ti ti-lock-open"></i> ロック解除
          </button>
        </div>
      </div>
      <div class="card-body">
        <div class="daily-filters">
          <input v-model="selectedDate" :disabled="locking" type="date" aria-label="営業日" class="form-control form-control-sm" />
          <template v-if="!loading">
            <input type="search" class="form-control form-control-sm" v-model="search" aria-label="名前で検索" placeholder="名前で検索">
            <button v-for="[key,label] in [['','全員'],['review','要確認'],['short','受取不足'],['waiting','確認待ち']]" :key="key"
              class="btn btn-sm" :class="filter === key ? 'btn-primary' : 'btn-outline-secondary'"
              :aria-pressed="filter === key" @click="filter = key">{{ label }} {{ people.filter(p => !key || p[key]).length }}</button>
            <span role="status">{{ visible.length }} / {{ people.length }}人</span>
          </template>
        </div>
        <p v-if="settlementStatus === 'LOCKED'" class="small text-muted mb-2">
          <i class="ti ti-lock"></i>
          {{ formatDt(lockedAt) }} に {{ lockedBy || '—' }} が確定
        </p>
        <div v-if="canSettle('manage') && settlementStatus === 'LOCKED'" class="mb-3">
          <label class="form-label small fw-bold" for="settlement-unlock-reason">ロック解除理由</label>
          <textarea
            id="settlement-unlock-reason"
            v-model="unlockReason"
            class="form-control"
            rows="2"
            maxlength="500"
            placeholder="訂正が必要な理由を記録してください（必須）"
          ></textarea>
          <div class="form-text">解除前の確定内容・実行者・理由は監査記録として保存されます。</div>
        </div>

        <div v-if="loading" class="text-center py-3">
          <div class="spinner-border text-primary"></div>
        </div>

        <template v-else>
          <div v-if="ledger.manager && accountingMode && selectedDate === settlementDate()" class="mb-2 text-end">
            <button v-if="ledger.active" class="btn btn-sm btn-outline-primary me-2"
              :disabled="settlementStatus === 'LOCKED' || ledger.people.some(r => r.closed)" @click="toggleRounding">
              千円切り上げを{{ ledger.rounding ? '停止' : '開始' }}
            </button>
            <button class="btn btn-sm btn-outline-secondary" @click="toggleLedger">{{ ledger.enabled ? '繰越を停止' : '調整金の繰越を開始' }}</button>
          </div>
          <div v-if="ledger.active" class="small mb-2">
            投函の千円切り上げ　{{ ledger.rounding ? 'オン' : 'オフ' }}（本日の最初の実受取確認前に変更可）
            <button v-if="hasRefunds" class="btn btn-sm ms-2" :class="filter === 'due' ? 'btn-primary' : 'btn-outline-primary'"
              @click="filter = filter === 'due' ? '' : 'due'">返金対象 {{ people.filter(p => p.due).length }}人</button>
          </div>
          <p v-if="ledger.active" class="small">調整金は本人の残高です。不足はマイナス。金額から実受取・直接払い・履歴を確認できます。</p>
          <p v-else class="small text-muted mb-2">名前で詳細を表示。<template v-if="canSettle('adjust')">調整金は選択日の未解消分。{{ canSettle('adjust', selectedDate) && settlementStatus === 'OPEN' ? '金額から編集できます。' : '閲覧のみです。' }}</template>
            <template v-if="forecasts.length">投函・持ち帰り・受取不足・現金預りは予約分を含む見込み。決済未設定は「—」。</template>
          </p>
          <div v-if="visible.length" ref="scroller" class="list-scroll" tabindex="0" role="region" aria-label="日給一覧の明細表">
            <table class="daily">
              <thead>
                <tr>
                  <th v-for="[key,label] in columns" :key="key" :class="{estimate: ['deposit','take','shortage','cash'].includes(key)}"
                    :aria-sort="sort === key ? (direction > 0 ? 'ascending' : 'descending') : 'none'">
                    <button @click="orderBy(key)">{{ label }}{{ sort === key ? (direction > 0 ? '↑' : '↓') : '↕' }}</button>
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="p in visible" :key="p.id">
                  <td><button class="person" :title="p.name" @click="showDetail(p.id)">{{ p.name }} ›</button></td>
                  <td :class="p.short ? 'text-danger' : p.review ? 'attention' : 'text-muted'">{{ p.status }}</td>
                  <td v-if="ledger.active"><button v-if="p.ledger" class="adjust" @click="showDetail(p.id)">{{ p.ledger.opening ? '要照合' : yen(p.adjustment) }}</button><span v-else>—</span></td>
                  <td v-else-if="canSettle('adjust')">
                    <button v-if="canSettle('adjust', selectedDate) && settlementStatus === 'OPEN'" class="adjust"
                      :aria-label="p.name + 'の調整金 ' + yen(p.adjustment)" @click="editing = p">{{ yen(p.adjustment) }}</button>
                    <span v-else>{{ yen(p.adjustment) }}</span>
                  </td>
                  <td v-for="[key] in columns.slice(showBalance ? 3 : 2)" :key="key"
                    :class="{ estimate: ['deposit','take','shortage','cash'].includes(key), 'text-danger': p[key] < 0 }">{{ yen(p[key]) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p v-else class="p-3 text-muted">{{ people.length ? '条件に合うキャストはいません' : 'この日の明細はありません' }}</p>
          <div v-if="rows.length" class="tools mt-2">
            <strong>全員の当日実績</strong>
            <span>売上 {{ yen(totals.total_sales) }}</span><span>報酬 {{ yen(totals.compensation) }}</span>
            <span>店落ち {{ yen(settlementStoreShare(totals)) }}</span><span>差引 {{ yen(totals.net_pay) }}</span>
          </div>
          <details v-if="rows.length" class="small my-2">
            <summary>全員の内訳</summary>
            コース {{ yen(totals.course_sales) }} ／ OP {{ yen(totals.options_sales) }} ／ バック {{ yen(totals.back_amount) }} ／
            雑費 {{ yen(totals.expense_total) }} ／ ポイント {{ totals.point_total }} ／ 現金 {{ totals.cash_order_count }}件 ／ 現金預り {{ yen(totals.cash_sales_total) }}
          </details>
          <div v-if="accountingMode && availableAccountingCasts.length" class="tools mt-3">
            <label for="accounting-add-cast">当日の売上がないキャスト</label>
            <select id="accounting-add-cast" v-model="accountingCast" class="form-select form-select-sm">
              <option value="">キャストを選択</option>
              <option v-for="cast in availableAccountingCasts" :key="cast.cast_id" :value="cast.cast_id">{{ cast.cast_name }}</option>
            </select>
            <button class="btn btn-sm btn-outline-primary" :disabled="!accountingCast" @click="addAccountingCast">確認欄を表示</button>
          </div>
        </template>
        <DailyAdjustment v-if="editing" :person="editing" :date="selectedDate" @close="editing = null" @saved="savedAdjustment" />
        <dialog ref="detailDialog" aria-label="日給の詳細" @close="detail = null">
          <template v-if="active">
            <div class="d-flex justify-content-between mb-3 align-items-center">
              <strong>{{ active.name }} ／ {{ selectedDate }}</strong>
              <button class="btn btn-sm btn-light" @click="detailDialog.close()">閉じる</button>
            </div>
            <SettlementLedger v-if="active.ledger" :row="active.ledger" :date="selectedDate" @saved="reloadDetail" />
            <SettlementForecast v-if="active.estimate" :row="active.estimate" :date="selectedDate" operator />
            <div v-if="active.actual" class="small mb-3">
              <strong>当日実績　{{ active.actual.shift }} ／ {{ active.actual.order_count }}件</strong>
              <p>コース {{ yen(active.actual.course_sales) }}（{{ active.actual.course_back_rate }}%） ／ OP {{ yen(active.actual.options_sales) }}（{{ active.actual.option_back_rate ?? (active.actual.option_fullback_enabled ? 100 : 0) }}%）<br>
              バック {{ yen(active.actual.back_amount) }} − 雑費 {{ yen(active.actual.expense_total) }} ＝ 報酬 {{ yen(active.pay) }}<br>
              ポイント {{ active.actual.point_total }} ／ 現金 {{ active.actual.cash_order_count }}件 ／ 現金預り {{ yen(active.actual.cash_sales_total) }}<br>
              当日差引 {{ yen(active.net) }} ／ 現金精算 {{ yen(active.actual.cash_settlement_amount) }}（正は店へ残す、負は店から支払う）</p>
            </div>
            <template v-if="active.accounting || active.entry">
              <p class="small">後日の経理確認です。回収後に実額を記録してください。未受取残額は選択日時点の記録です。現在の残額は今日を選択してください。前回分はLINEで相談し、当日分には加算しません。ルーム残金も別の記録です。</p>
              <CastAccountingCard :allow-collect="canSettle('collect')" :allow-correct="canSettle('correct')" :row="active.accounting || active.entry" :entry="active.entry" :date="selectedDate" @saved="refreshAccounting" />
            </template>
            <SettlementHandover v-if="active.actual?.receivable_amount !== undefined" :row="active.actual" :date="selectedDate"
              :allow-confirm="canSettle('confirm', selectedDate)" :locked="settlementStatus === 'LOCKED'" @saved="fetchSettlement" />
            <EnvelopeReceiptCell v-if="active.envelope || (active.actual && active.actual.settlement_mode !== 'DEFERRED')"
              :entry="active.envelope" :allow-collect="canSettle('collect')" :allow-correct="canSettle('correct')" @saved="refreshEnvelopes" />
          </template>
        </dialog>
        <p v-if="envelopeRows.length" class="small text-muted mt-3">封筒の受領確認は給与・繰越・金庫残高を変更しません。過去日の封筒は、その営業日を選択して確認してください。</p>

        <div v-if="rows.length" class="mt-3 text-muted" style="font-size: 0.75rem;">
          <i class="ti ti-info-circle"></i>
          当日分だけの計算です。前回の未受取・受取済みの額は含みません。振込額 = 報酬 + ポイント - 現金預り。現金預りには、カード払いの際に現金で受け取るオプション代も含みます。現金精算額は振込額の符号を反転した金額です。
          <span v-if="settlementStatus === 'LOCKED'" class="fw-bold"> この日は確定済みのため、スナップショットを表示しています。</span>
        </div>
      </div>
    </div>
  </LayoutOperator>
</template>

<style scoped>
.card-header .btn-success .ti-lock { color: currentColor; }
.daily-filters {
  display:flex; align-items:center; flex-wrap:wrap; gap:.45rem; margin-bottom:.6rem;
  font-size:.82rem; white-space:nowrap;
}
.daily-filters input[type=date] { width:10rem; min-width:0; }
.daily-filters input[type=search] { flex:1 1 9rem; min-width:0; max-width:18rem; }
.daily-filters .btn { white-space:nowrap; }
@media(max-width: 767px) {
  .daily-filters { gap:.4rem; }
  .daily-filters input[type=date] { flex:0 0 49%; }
  .daily-filters input[type=search] { flex:1 1 45%; max-width:none; }
  .daily-filters .btn { flex:auto; font-size:.76rem; padding:.4rem .25rem; }
}
.tools { display:flex; gap:.45rem; align-items:center; flex-wrap:wrap; font-size:.82rem; margin-bottom:.5rem; }
.tools input,.tools select { width: 12rem; max-width:100%; }
.list-scroll { max-height: max(45vh, calc(100dvh - 275px)); overflow:auto; border:1px solid #dae3eb; border-radius:.55rem; }
.daily { width:100%; font-size:.82rem; font-variant-numeric:tabular-nums; border-collapse:separate; border-spacing:0; }
.daily :is(td,th) { white-space:nowrap; text-align:right; padding:0 .55rem; height:30px; border-bottom:1px solid #e6ecf0; }
.daily th { background:#f1f5fa; position:sticky; top:0; z-index:2; height:36px; }
.daily :is(td,th):first-child { position:sticky; left:0; text-align:left; box-shadow:1px 0 #dde5ec; }
.daily td:first-child { background:white; z-index:1; }
.daily th:first-child { z-index:3; }
.daily button { background:transparent; border:none; padding:0; color:inherit; min-height:29px; }
.daily .person { display:block; max-width:9rem; text-overflow:ellipsis; overflow:hidden; font-weight:600; }
.daily .adjust { color:#235ca3; text-decoration:underline dotted; text-underline-offset:3px; min-width:3rem; text-align:right; }
.daily .attention { color:#925109; }
.daily td.estimate { background:#f5fbf9; }
.daily th.estimate { color:#176554; background:#def3ed; }
.daily tr:hover td { background:#edf5ff; }
dialog { border:none; border-radius:1rem; padding:1.2rem; width:min(45rem,95vw); color:inherit; overflow-wrap:anywhere; }
dialog::backdrop { background:#16293e73; }
@media(max-width: 767px) {
  .card-header { padding:.6rem; }
  .card-header .btn { padding:.35rem .45rem; font-size:.78rem; }
  .daily .person { max-width:6rem; }
  .list-scroll { max-height: max(45vh, calc(100dvh - 380px)); }
  .daily button { min-height:42px; }
  .tools input { width:100%; }
  .tools .btn { padding:.4rem; font-size:.76rem; }
  .daily :is(th,td) { padding:0 .4rem; }
  .card-body { padding: .75rem; }
}
</style>
