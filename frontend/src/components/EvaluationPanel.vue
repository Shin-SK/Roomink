<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../api.js'
import CloseChanges from './CloseChanges.vue'

const previous = ref(null)

const props = defineProps({ mine: Boolean })
const data = ref(null)
const busy = ref(false)
const error = ref('')
const query = ref('')
const selected = ref(null)
const form = ref(null)
const rows = computed(() => (data.value?.rows || []).filter(r => r.name.includes(query.value.trim())))
const row = computed(() => props.mine ? rows.value[0] : rows.value.find(r => r.id === selected.value))
const signed = p => (p > 0 ? '+' : '') + p
const units = { '出勤時間延長': '時間', 'スタッフ業務ミス': 'ポイント', '客飛ばし': '名' }
const maxDay = computed(() => {
  const [year, month] = data.value.month.split('-').map(Number)
  return data.value.ended ? data.value.month + '-' + new Date(year, month, 0).getDate() : data.value.today
})
const groups = computed(() => {
  const days = new Map()
  for (const item of row.value?.history || []) {
    if (!days.has(item.date)) days.set(item.date, { date: item.date, sum: 0, items: [] })
    const group = days.get(item.date)
    group.items.push(item)
    group.sum += item.points
  }
  return [...days.values()]
})

async function load(month = '', change = null) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const before = data.value
    let conflict = false
    if (change) {
      try {
        await api.adjustEvaluation(change)
      } catch (e) {
        if (change.action !== 'reviewed_close' && change.action !== 'reopen') throw e
        conflict = e.data?.code === 'review_changed'
        if (!conflict) error.value = e.status ? e.message : '通信が途切れました。最新の締め状態を確認してください。'
      }
    }
    if (change && !change.action) {
      form.value = null
      data.value = null
    }
    const latest = await api.evaluations(props.mine, month)
    previous.value = conflict && !latest.closed ? before.rows : null
    form.value = null
    data.value = latest
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}
function move(delta) {
  const [year, month] = data.value.month.split('-').map(Number)
  const next = new Date(Date.UTC(year, month - 1 + delta, 1))
  load(next.toISOString().slice(0, 7))
}
function select(id) {
  selected.value = id
  form.value = null
  error.value = ''
}
function start() {
  form.value = { cast: row.value.id, date: maxDay.value, reason: '急募出勤', quantity: 1 }
}
function toggleClose() {
  const { month, closed, close_id } = data.value
  if (!closed && !close_id) return load(month)
  const message = closed
    ? '締めを解除し、最新の注文と勤怠で再集計しますか？'
    : '全員の評価ポイントを確定しますか？ 後から解除できます。注文・勤怠・精算はそのまま変更できます。'
  if (window.confirm(month + '　' + message)) {
    load(month, { action: closed ? 'reopen' : 'reviewed_close', month, close_id })
  }
}
function cancel(item) {
  if (window.confirm(row.value.name + '　' + item.date + ' の「' + item.reason + '」を取り消しますか？')) {
    load(data.value.month, { void: item.entry })
  }
}
onMounted(() => load())
</script>

<template>
  <section class="evaluation card mb-3" :class="{ mine }">
    <header class="line">
      <strong>{{ mine || !row ? '評価ポイント' : row.name + ' の評価ポイント' }}</strong>
      <div v-if="data" class="months">
        <button aria-label="前月" :disabled="busy || data.month === '2000-01'" @click="move(-1)">‹</button>
        <b>{{ data.month.replace('-', '年') }}月</b>
        <button aria-label="翌月" :disabled="busy || !data.ended" @click="move(1)">›</button>
      </div>
    </header>
    <div v-if="error" role="alert" class="alert alert-danger mt-2">{{ error }}
      <button v-if="!data" class="btn btn-light btn-sm" @click="load()">再読込</button>
    </div>
    <p v-if="busy" class="small text-muted my-2">更新中…</p>
    <template v-if="data">
      <CloseChanges v-if="previous" :before="previous" :after="data.rows" />
      <div v-if="data.ended" class="line my-2 small">
        <span :class="data.closed ? 'text-success' : 'text-muted'">
          {{ data.closed ? '締め済み · ' + new Date(data.closed_at).toLocaleDateString('ja-JP', {timeZone:'Asia/Tokyo'}) + ' 確定' : '未締め · 最新の記録で集計中' }}
        </span>
        <button v-if="!mine && data.can_close && !row" class="btn btn-sm btn-outline-primary" :disabled="busy || !!query.trim()" @click="toggleClose">
          {{ data.closed ? '締めを解除' : data.close_id ? 'この月を締める' : '締める前に最新の評価を確認' }}
        </button>
      </div>
      <small v-if="data.ended && data.can_close && !row && query.trim()">検索を解除して全員の点数を確認してください。</small>
      <p v-if="mine && !row" class="small">この月の評価記録はありません。</p>
      <div v-if="!mine && !row">
        <div class="line my-3">
          <input v-model="query" type="search" class="form-control search" aria-label="名前で検索" placeholder="名前で検索">
          <span class="small text-muted">{{ rows.length }}名</span>
        </div>
        <div class="grid labels"><span>セラピスト</span><span>実出勤</span><span>遅刻</span><span>加点</span><span>減点</span><span>合計</span><span></span></div>
        <button v-for="r in rows" :key="r.id" class="grid person" @click="select(r.id)">
          <b>{{ r.name }}</b><span>{{ r.days }}日</span><span :class="{ minus:r.late }">{{ r.late }}日</span>
          <span :class="{plus:r.added}">{{ signed(r.added) }}</span><span :class="{minus:r.deducted}">{{ r.deducted }}</span>
          <strong>{{ r.total }}P</strong><span aria-hidden="true">›</span>
        </button>
        <p v-if="!rows.length" class="text-muted text-center my-4">該当するセラピストはいません</p>
      </div>
      <template v-if="row">
        <div v-if="!mine" class="line my-3">
          <button class="btn btn-sm btn-outline-secondary" :disabled="busy" @click="select(null)">一覧へ戻る</button>
          <button v-if="!form && !data.closed" class="btn btn-sm btn-primary" @click="start">加点・減点を登録</button>
        </div>
        <div class="summary">
          <div><small>月間合計</small><strong>{{ row.total }} P</strong></div>
          <div><small>加点</small><b class="plus">{{ signed(row.added) }}</b></div>
          <div><small>減点</small><b :class="{minus:row.deducted}">{{ row.deducted }}</b></div>
          <div><small>実出勤</small><b>{{ row.days }}日</b></div>
        </div>
        <p v-if="row.daily_bonus" class="small my-2">
          出勤加点（遅刻・早退なし）　<b>{{ signed(row.bonus) }}P</b>
        </p>
        <p v-else class="small my-2">
          無遅刻出勤（月単位）{{ data.ended ? '' : 'の見込み' }}　
          <b>{{ row.late ? '対象外（遅刻 ' + row.late + '日）' : signed(row.bonus) + 'P' }}</b>
        </p>
        <form v-if="form" class="border rounded p-3 my-3" @submit.prevent="load(data.month, form)">
          <div class="row g-2">
            <label class="col-sm-4">営業日<input v-model="form.date" class="form-control" type="date" required :min="data.month+'-01'" :max="maxDay"></label>
            <label class="col-sm-5">項目
              <select v-model="form.reason" class="form-select" @change="form.quantity=1">
                <option v-for="(value, key) in data.reasons" :key="key" :value="key">{{ key }}（{{ signed(value) }}P）</option>
              </select>
            </label>
            <label v-if="units[form.reason]" class="col-sm-3">{{ units[form.reason] }}
              <input v-model.number="form.quantity" class="form-control" type="number" min="1" max="100" required>
            </label>
          </div>
          <div class="line mt-3">
            <button type="button" class="btn btn-sm btn-light" @click="form=null">キャンセル</button>
            <button class="btn btn-sm btn-primary" :disabled="busy">{{ signed(data.reasons[form.reason]*form.quantity) }}P を登録</button>
          </div>
        </form>
        <details :open="!mine">
          <summary class="py-2 fw-bold">日別の内訳</summary>
          <p v-if="!groups.length" class="small text-muted">この月の加点・減点はありません。</p>
          <div v-for="group in groups" :key="group.date" class="mb-2">
            <div class="line day"><b>{{ group.date.slice(5).replace('-', '/') }}</b><b>{{ signed(group.sum) }}P</b></div>
            <div v-for="(item,i) in group.items" :key="i" class="line py-2 small">
              <span><small class="text-muted me-2">{{ item.source }}</small>{{ item.reason }}</span>
              <span><button v-if="item.entry && !mine" class="btn btn-link btn-sm me-2" :disabled="busy" @click="cancel(item)">取消</button>
                <b :class="item.points < 0 ? 'minus' : 'plus'">{{ signed(item.points) }}P</b>
              </span>
            </div>
          </div>
        </details>
      </template>
      <footer class="small text-muted">
        <div v-if="data.rows[0]?.daily_bonus">実出勤日ごとに1Pを加算します。評価に反映した遅刻・早退がある日は加算しません。</div>
        <div v-else-if="data.rows.length">評価に反映した遅刻が月に1日でもあると、その月の出勤加点はありません。遅刻がなければ、月末に実出勤日数 × 1P を加算します。{{ data.ended ? '月末分を含む集計です。' : '見込みは合計に含みません。' }}</div>
        <div v-if="data.closed">締めた時点の点数です。以降の変更は締めを解除すると反映されます。</div>
        <div v-else-if="!mine">遅刻・早退は予約タイムラインの「予約不可時間」で評価への反映を選びます。日給の精算には影響しません。</div>
      </footer>
    </template>
  </section>
</template>

<style scoped>
.evaluation{padding:clamp(12px,2vw,24px);font-variant-numeric:tabular-nums}
.line,.months,.summary{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
header strong{font-size:1.1rem;overflow-wrap:anywhere}
.months{font-size:.9rem}
.months button{font-size:22px;background:transparent;color:inherit;line-height:32px;width:34px;border:1px solid var(--bs-border-color);border-radius:8px}
.months button:disabled{opacity:.35}
.search{max-width:220px}
.grid{display:grid;grid-template-columns:2fr repeat(5,1fr) 18px;align-items:center;text-align:right;gap:6px;padding:12px;width:100%}
.grid>:first-child{text-align:left;overflow-wrap:anywhere}
.labels,.day{background:var(--bs-tertiary-bg);border-radius:8px;font-size:.84rem}
.day{padding:6px 10px}
.person{border:0;background:none;color:inherit;border-bottom:1px solid var(--bs-border-color)}
.person:hover,.summary{background:var(--rk-bg)}
.person strong,.summary strong{color:#11695e}
.summary{padding:14px;border-radius:10px;margin:12px 0}
.summary>*{display:grid;gap:4px}
.summary small{font-size:.77rem}
.summary strong{font-size:1.36rem}
.plus{color:var(--bs-success)}
.minus{color:var(--bs-danger)}
footer{padding-top:12px;line-height:1.7}
@media(max-width:650px){
.grid{grid-template-columns:1.6fr 1fr 1fr 1fr 10px;padding:12px 3px;font-size:.83rem}
.grid>:nth-child(4),.grid>:nth-child(5){display:none}
.summary{padding:10px}
.summary strong{font-size:1.1rem}
}
</style>
