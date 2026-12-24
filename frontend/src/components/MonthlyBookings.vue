<script setup>
import { computed, ref } from 'vue'

const props = defineProps({ data: { type: Object, required: true } })
const section = defineModel('section', { type: String, required: true })
const sections = { people: '接客・指名', sales: '売上内訳', rooms: 'ルーム・エリア', payments: '決済方法' }
const sort = defineModel('sort', { type: String, required: true })
const breakdown = defineModel('breakdown', { type: Boolean, required: true })
const opened = ref(null)
const total = computed(() => props.data.total_orders)
const count = rows => rows.reduce((sum, row) => sum + row.count, 0)
const nominated = computed(() => count(props.data.nomination_counts))
const fmt = value => value.toLocaleString('ja-JP')
const percent = fraction => (fraction * 100).toFixed(1) + '%'
const types = computed(() => [...props.data.nomination_counts.map(row => row.name), 'フリー'])
const people = computed(() => props.data.by_cast.filter(c => c.orders > 0).map(c => {
  const n = count(c.nominations)
  const counts = new Map(c.nominations.map(row => [row.name, row.count]))
  counts.set('フリー', c.orders - n)
  return { ...c, count: n, rate: n / c.orders, counts }
}).sort((a,b) => b[sort.value] - a[sort.value] || b.orders - a.orders || a.cast_id - b.cast_id))
const groups = computed(() => [
  { title:'コース別', rows:props.data.course_counts, base:total.value },
  { title:'指名の内訳', rows:props.data.nomination_counts, base:nominated.value }
])
</script>

<template>
  <section class="monthly" aria-label="月別分析">
    <div class="stats">
      <div>売上合計<strong>¥{{ fmt(data.total_sales) }}</strong></div>
      <div>総接客<strong>{{ fmt(total) }}<small>件</small></strong></div>
      <div>指名<strong>{{ fmt(nominated) }}<small>件</small></strong></div>
      <div>フリー<strong>{{ fmt(total - nominated) }}<small>件</small></strong></div>
      <div>指名率<strong>{{ total ? percent(nominated / total) : '—' }}</strong></div>
    </div>
    <nav aria-label="月別の集計項目">
      <button v-for="(label,key) in sections" :key="key" :aria-pressed="section === key" @click="section = key">{{ label }}</button>
    </nav>
    <template v-if="section === 'people'">
      <p v-if="!total" class="empty">この月の条件に合う会計確定済みの接客はありません。</p>
      <template v-else>
        <header>
          <h2>セラピスト別 <small>{{ people.length }}名</small></h2>
          <div class="switch">
            <button :aria-pressed="!breakdown" @click="breakdown = false">一覧</button>
            <button :aria-pressed="breakdown" @click="breakdown = true">指名内訳</button>
          </div>
          <select aria-label="セラピストの並び順" v-model="sort">
            <option value="orders">接客数順</option>
            <option value="count">指名数順</option>
            <option value="rate">指名率順</option>
            <option value="sales">売上順</option>
          </select>
        </header>
        <p v-if="breakdown" class="hint">割合は本人の総接客数（フリーを含む）を基準にしています。</p>
        <div class="matrix" :class="{ split: breakdown }">
          <table :aria-label="breakdown ? 'セラピスト別の指名内訳' : 'セラピスト別の接客実績'">
            <thead>
              <tr>
                <th>名前</th><th>接客数</th>
                <template v-if="breakdown">
                  <th v-for="name in types" :key="name">{{ name }}</th>
                </template>
                <template v-else>
                  <th>指名</th><th>フリー</th><th>指名率</th><th class="desktop">売上</th>
                </template>
              </tr>
            </thead>
            <tbody>
              <template v-for="p in people" :key="p.cast_id">
                <tr class="person">
                  <th scope="row">
                    <template v-if="breakdown">{{ p.cast_name }}</template>
                    <button v-else :aria-expanded="opened === p.cast_id" @click="opened = opened === p.cast_id ? null : p.cast_id">{{ p.cast_name }}</button>
                  </th>
                  <td>{{ fmt(p.orders) }}<small v-if="breakdown">件</small></td>
                  <template v-if="breakdown">
                    <td v-for="name in types" :key="name" class="category">
                      <span class="mobile">{{ name }}</span>
                      <b>{{ fmt(p.counts.get(name) || 0) }}件</b>
                      <small>{{ percent((p.counts.get(name) || 0) / p.orders) }}</small>
                      <meter min="0" :max="p.orders" :value="p.counts.get(name) || 0" aria-hidden="true"></meter>
                    </td>
                  </template>
                  <template v-else>
                    <td>{{ fmt(p.count) }}</td><td>{{ fmt(p.orders - p.count) }}</td>
                    <td><div class="share-line"><meter min="0" max="1" :value="p.rate" aria-hidden="true"></meter><b>{{ percent(p.rate) }}</b></div></td>
                    <td class="desktop">¥{{ fmt(p.sales) }}</td>
                  </template>
                </tr>
                <tr v-if="!breakdown && opened === p.cast_id">
                  <td colspan="6" class="detail">
                    <div>売上 ¥{{ fmt(p.sales) }}</div>
                    <div v-for="name in types" :key="name">{{ name }}　{{ p.counts.get(name) || 0 }}件（{{ percent((p.counts.get(name) || 0) / p.orders) }}）</div>
                  </td>
                </tr>
              </template>
            </tbody>
          </table>
        </div>
        <p v-if="!breakdown" class="hint">名前を押すと売上と指名内訳を確認できます。指名率には指名料が0円の指名も含みます。</p>
        <div class="groups">
          <section v-for="group in groups" :key="group.title">
            <h2>{{ group.title }} <small>全{{ fmt(group.base) }}件</small></h2>
            <table v-if="group.base">
              <thead><tr><th>区分</th><th>件数</th><th>構成比</th></tr></thead>
              <tbody>
                <tr v-for="row in group.rows" :key="row.name">
                  <th scope="row">{{ row.name }}</th><td>{{ fmt(row.count) }}件</td>
                  <td><div class="share-line"><meter min="0" :max="group.base" :value="row.count" aria-hidden="true"></meter>{{ percent(row.count / group.base) }}</div></td>
                </tr>
              </tbody>
            </table>
            <p v-else class="hint">指名はありません。</p>
          </section>
        </div>
      </template>
    </template>
  </section>
</template>

<style scoped>
.monthly { container-type:inline-size; color:#253b39; font-size:14px; font-variant-numeric:tabular-nums; margin-bottom:20px; }
.stats { display:grid; grid-template-columns:1.4fr repeat(4,1fr); border:1px solid #dae5e2; border-radius:9px; padding:17px 0; margin:0 0 12px; }
.stats div { padding:0 2cqw; color:#526963; }
.stats div+div { border-left:1px solid #dfe8e6; }
strong { display:block; font-size:clamp(18px,2.5cqw,26px); color:#203732; margin-top:4px; line-height:1.25; }
.stats div:first-child strong,tbody button { color:#0d796a; }
small,.hint { color:#536b65; font-size:13px; font-weight:400; }
small { margin-left:4px; }
.hint { margin:9px 0 0; }
nav,header,.switch,.share-line { display:flex; align-items:center; }
button { color:inherit; border:none; padding:0; background:transparent; font-weight:600; }
nav { gap:24px; border-bottom:1px solid #d9e6e3; margin-bottom:14px; color:#526560; }
nav button { padding:9px 4px; border-bottom:3px solid transparent; }
nav [aria-pressed=true] { color:#08786a; border-color:#239786; }
header { gap:12px; flex-wrap:wrap; }
h2 { margin:0 auto 0 0; font-size:16px; font-weight:700; }
.switch,select { padding:2px; border:1px solid #d6e3e0; border-radius:6px; font-size:13px; background:white; color:inherit; }
.switch button { padding:5px 12px; border-radius:4px; }
.switch [aria-pressed=true] { background:#def3ef; color:#086d60; }
select { padding:7px; }
.matrix { overflow:auto; }
table { width:100%; border-collapse:collapse; margin-top:11px; }
th,td { text-align:right; padding:11px 15px; border-bottom:1px solid #e5eceb; font-size:15px; white-space:nowrap; }
th { font-weight:600; white-space:normal; overflow-wrap:anywhere; }
th:first-child,.detail { text-align:left; }
thead th { background:#f4f8f7; color:#526661; font-size:13px; padding-block:9px; }
tbody button { text-align:left; width:100%; }
tbody button:hover { text-decoshare-linen:underline; }
.detail { background:#f6faf9; font-size:14px; line-height:1.9; white-space:normal; overflow-wrap:anywhere; }
.split th { min-width:108px; }
.split th:first-child { position:sticky; left:0; }
.split tbody th { background:white; }
.category { min-width:140px; }
.category small { display:inline-block; min-width:4.5em; }
.share-line { max-width:180px; margin-left:auto; gap:10px; justify-content:space-between; }
meter { display:block; width:100%; height:13px; min-width:0; }
.share-line meter { width:9cqw; }
meter::-webkit-meter-bar { background:#eaf1ef; border:0; }
meter::-webkit-meter-optimum-value { background:#2e9f90; border-radius:4px; }
meter::-moz-meter-bar { background:#2e9f90; }
.groups { display:grid; grid-template-columns:1fr 1fr; gap:28px; margin-top:26px; }
.mobile { display:none; }
@container (max-width:760px) {
  .groups { grid-template-columns:100%; }
  .stats { grid-template-columns:repeat(4,1fr); padding:12px 0; row-gap:12px; }
  .stats div { font-size:12px; text-align:center; padding:0; }
  .stats div:first-child { grid-column:1/-1; margin:0 14px; border-bottom:1px solid #e4ecea; padding-bottom:10px; display:flex; align-items:center; justify-content:space-between; font-size:14px; }
  .stats div:nth-child(2) { border:0; }
  strong small { font-size:11px; margin-left:1px; }
  .stats div:first-child strong { font-size:23px; margin:0; }
  nav { justify-content:space-between; gap:0; margin-bottom:15px; font-size:clamp(11px,3.6cqw,14px); }
  nav button { padding:9px 1px; }
  header { gap:6px; }
  h2 { font-size:15px; }
  .switch button,select { padding:6px 5px; font-size:12px; }
  td,th { padding:10px 4px; font-size:14px; }
  thead th { font-size:12px; white-space:nowrap; }
  .desktop,.split thead { display:none; }
  .share-line { max-width:66px; flex-direction:column-reverse; gap:0; align-items:end; }
  .share-line meter { width:100%; height:8px; }
  .mobile { display:block; color:#526661; font-size:12px; }
  .split table,.split tbody { display:block; }
  .split .person { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,125px),1fr)); border-bottom:1px solid #dce8e5; padding-bottom:8px; }
  .split th,.split td { min-width:0; border:none; padding:7px; text-align:left; white-space:normal; overflow-wrap:anywhere; }
  .split .person th { grid-column:1/-2; background:#f4f8f7; position:static; }
  .split td:nth-child(2) { background:#f4f8f7; text-align:right; }
  .category small { text-align:right; float:right; }
  .hint { font-size:12px; }
  .matrix:not(.split) th:first-child { width:26%; }
  .matrix:not(.split) td { font-size:clamp(12px,3.8cqw,14px); }
}
</style>
