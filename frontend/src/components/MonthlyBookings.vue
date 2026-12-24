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
const standard = new Map([
  ['本指名', '#137d72'], ['写真指名', '#426fbd'], ['Web指名', '#efb64e'], ['Web指名料', '#efb64e'],
])
const palette = ['#9664b8', '#bd526b', '#479fae', '#9f743c', '#84973b']
const types = computed(() => {
  const names = props.data.nomination_counts.map(row => row.name)
  const rank = name => [...standard.keys()].indexOf(name)
  names.sort((a, b) => Number(standard.has(b)) - Number(standard.has(a))
    || rank(a) - rank(b) || a.localeCompare(b, 'ja'))
  const used = new Set()
  let next = 0
  const items = names.map(name => {
    let color = standard.get(name)
    if (!color || used.has(color)) {
      color = palette[next] ?? `hsl(${(next * 137.5) % 360} 46% 49%)`
      next++
    }
    used.add(color)
    return { name, color }
  })
  return [...items, { name: 'フリー', color: '#d9e1e6' }]
})
function toggle(id) {
  opened.value = opened.value === id ? null : id
}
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
        <div v-if="breakdown" class="legend">
          <span v-for="{ name, color } in types" :key="name"><i :style="{ background: color }"></i>{{ name }}</span>
        </div>
        <div class="matrix" :class="{ split: breakdown }">
          <table :aria-label="breakdown ? 'セラピスト別の指名内訳' : 'セラピスト別の接客実績'">
            <thead>
              <tr>
                <th>名前</th><th>接客数</th>
                <th v-if="breakdown" class="composition">接客の内訳（件）</th>
                <template v-else>
                  <th>指名</th><th>フリー</th><th>指名率</th><th class="desktop">売上</th>
                </template>
              </tr>
            </thead>
            <tbody>
              <template v-for="p in people" :key="p.cast_id">
                <tr class="person">
                  <th scope="row">
                    <button :aria-expanded="opened === p.cast_id" @click="toggle(p.cast_id)">{{ p.cast_name }}</button>
                  </th>
                  <td>{{ fmt(p.orders) }}<small v-if="breakdown">件</small></td>
                  <td v-if="breakdown">
                    <button class="chart" :aria-label="p.cast_name + 'の指名内訳'" :aria-expanded="opened === p.cast_id" @click="toggle(p.cast_id)">
                      <span class="stack" aria-hidden="true">
                        <template v-for="{ name, color } in types" :key="name">
                          <span v-if="p.counts.get(name)" :style="{ flex: p.counts.get(name), background: color }"
                            :title="name + ' ' + fmt(p.counts.get(name)) + '件（' + percent(p.counts.get(name) / p.orders) + '）'">
                            <b :class="{ short: p.counts.get(name) < 100, dark: color === '#efb64e' || name === 'フリー' }">{{ fmt(p.counts.get(name)) }}</b>
                          </span>
                        </template>
                      </span>
                      <i class="ti ti-chevron-down" aria-hidden="true"></i>
                    </button>
                  </td>
                  <template v-else>
                    <td>{{ fmt(p.count) }}</td><td>{{ fmt(p.orders - p.count) }}</td>
                    <td><div class="share-line"><meter min="0" max="1" :value="p.rate" aria-hidden="true"></meter><b>{{ percent(p.rate) }}</b></div></td>
                    <td class="desktop">¥{{ fmt(p.sales) }}</td>
                  </template>
                </tr>
                <tr v-if="opened === p.cast_id">
                  <td :colspan="breakdown ? 3 : 6" class="detail">
                    <div>売上 ¥{{ fmt(p.sales) }}</div>
                    <div v-for="{ name, color } in types" :key="name"><i class="swatch" :style="{ background: color }"></i>{{ name }}　{{ p.counts.get(name) || 0 }}件（{{ percent((p.counts.get(name) || 0) / p.orders) }}）</div>
                  </td>
                </tr>
              </template>
            </tbody>
          </table>
        </div>
        <p v-if="breakdown" class="hint">1本がその人の総接客数です。棒を押すと区分ごとの件数と割合を確認できます。</p>
        <p v-else class="hint">名前を押すと売上と指名内訳を確認できます。指名率には指名料が0円の指名も含みます。</p>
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
.monthly { container:monthly / inline-size; color:#253b39; font-size:14px; font-variant-numeric:tabular-nums; margin-bottom:20px; }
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
tbody button:hover { text-decoration:underline; }
.detail { background:#f6faf9; font-size:14px; line-height:1.9; white-space:normal; overflow-wrap:anywhere; }
.legend { display:flex; gap:6px 18px; flex-wrap:wrap; margin:16px 0 4px; font-size:13px; }
.legend span { overflow-wrap:anywhere; }
.legend i,.swatch { display:inline-block; width:10px; height:10px; border-radius:3px; margin-right:6px; }
.split table { table-layout:fixed; }
.split th:first-child { width:20%; }
.split th:nth-child(2) { width:12%; }
.split .composition { text-align:left; }
.chart,.stack { display:flex; align-items:center; }
.chart { gap:10px; min-height:34px; color:#516860; }
.chart[aria-expanded=true] i { transform:rotate(180deg); }
.chart:hover { text-decoration:none; }
.stack { flex:1; overflow:hidden; border-radius:5px; }
.stack > span { min-width:0; text-align:center; height:23px; line-height:23px; color:white; font-size:13px; container-type:inline-size; }
.stack > span + span { box-shadow:inset 1px 0 #fff; }
.stack b { display:block; white-space:nowrap; }
.stack .dark { color:#263c42; }
@container (max-width:48px) { .stack b:not(.short) { display:none; } }
@container (max-width:24px) { .stack b { display:none; } }
.share-line { max-width:180px; margin-left:auto; gap:10px; justify-content:space-between; }
meter { display:block; width:100%; height:13px; min-width:0; }
.share-line meter { width:9cqw; }
meter::-webkit-meter-bar { background:#eaf1ef; border:0; }
meter::-webkit-meter-optimum-value { background:#2e9f90; border-radius:4px; }
meter::-moz-meter-bar { background:#2e9f90; }
.groups { display:grid; grid-template-columns:1fr 1fr; gap:28px; margin-top:26px; }

@container monthly (max-width:760px) {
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
  .desktop { display:none; }
  .share-line { max-width:66px; flex-direction:column-reverse; gap:0; align-items:end; }
  .share-line meter { width:100%; height:8px; }
  .split th:first-child { width:22%; }
  .split th:nth-child(2) { width:58px; }
  .split td { padding-block:6px; }
  .chart { gap:5px; }
  .stack > span { height:16px; }
  .stack b { display:none; }
  .legend { font-size:12px; gap:6px 12px; }
  .hint { font-size:12px; }
  .matrix:not(.split) th:first-child { width:26%; }
  .matrix:not(.split) td { font-size:clamp(12px,3.8cqw,14px); }
}
</style>
