<script setup>
import { computed, ref } from 'vue'

const props = defineProps({ data: { type: Object, required: true } })
const sort = ref('count')
const expanded = ref(false)
const total = computed(() => props.data.total_orders)
const count = rows => rows.reduce((n, row) => n + row.count, 0)
const nominated = computed(() => count(props.data.nomination_counts))
const fmt = value => value.toLocaleString('ja-JP')
const percent = fraction => fmt(Math.round(fraction * 1000) / 10) + '%'
const people = computed(() => props.data.by_cast.filter(c => c.orders > 0).map(c => {
  const n = count(c.nominations)
  return { ...c, count: n, rate: n / c.orders }
}).sort((a, b) => b[sort.value] - a[sort.value] || b.orders - a.orders || a.cast_id - b.cast_id))
const peak = computed(() => Math.max(1, ...people.value.map(c => c.orders)))
const shown = computed(() => expanded.value ? people.value : people.value.slice(0, 6))
</script>

<template>
  <section class="monthly" aria-label="月別分析">
    <div v-if="!total" class="empty">この月の条件に合う会計確定済みの接客はありません。</div>
    <template v-else>
      <div class="overview">
        <div class="primary-stat">
          <span>指名率</span>
          <strong>{{ percent(nominated / total) }}</strong>
        </div>
        <div><span>総接客</span><strong>{{ fmt(total) }}<small>件</small></strong></div>
        <div><span>指名</span><strong>{{ fmt(nominated) }}<small>件</small></strong></div>
        <div><span>フリー</span><strong>{{ fmt(total - nominated) }}<small>件</small></strong></div>
      </div>
      <div class="panels">
        <section class="panel">
          <div class="heading">
            <h3><i class="ti ti-users"></i>セラピスト別</h3>
            <select aria-label="セラピストの並び順" v-model="sort">
              <option value="count">指名数順</option>
              <option value="rate">指名率順</option>
              <option value="orders">接客数順</option>
            </select>
          </div>
          <div class="legend"><span>指名</span><span>フリー</span><span>接客数と指名率</span></div>
          <details v-for="person in shown" :key="person.cast_id" class="person">
            <summary>
              <div class="line">
                <b><i class="ti ti-chevron-right"></i>{{ person.cast_name }}</b>
                <span>{{ fmt(person.orders) }}件</span>
                <strong>{{ percent(person.rate) }}</strong>
              </div>
              <div class="track" aria-hidden="true">
                <div class="bar" :style="{width: person.orders / peak * 100 + '%'}">
                  <div :style="{width: person.rate * 100 + '%'}"></div>
                </div>
              </div>
              <div class="counts">指名 {{ fmt(person.count) }}件　フリー {{ fmt(person.orders - person.count) }}件</div>
            </summary>
            <div class="tags">
              <span v-for="part in person.nominations" :key="part.name">{{ part.name }} <b>{{ fmt(part.count) }}件</b></span>
              <span v-if="!person.count">すべてフリー</span>
            </div>
          </details>
          <button v-if="people.length > 6" class="more" @click="expanded = !expanded">
            {{ expanded ? '上位6名に戻す' : '全' + people.length + '名を見る' }}
          </button>
        </section>
        <div class="side">
          <section class="panel courses">
            <h3><i class="ti ti-clock"></i>コース別</h3>
            <div v-for="course in data.course_counts" :key="course.name" class="course">
              <div class="line">
                <b>{{ course.name }}</b>
                <strong>{{ fmt(course.count) }}件</strong>
                <span>{{ percent(course.count / total) }}</span>
              </div>
              <div class="track" aria-hidden="true">
                <div :style="{width: course.count / total * 100 + '%'}"></div>
              </div>
            </div>
          </section>
          <section class="panel types">
            <h3><i class="ti ti-star"></i>指名の内訳</h3>
            <div v-for="part in data.nomination_counts" :key="part.name" class="line">
              <b>{{ part.name }}</b><strong>{{ fmt(part.count) }}件</strong>
              <span>{{ percent(part.count / nominated) }}</span>
            </div>
            <p v-if="!nominated" class="mt-3 mb-0">指名はありません。</p>
          </section>
        </div>
      </div>
      <p class="note">指名率は指名件数を総接客数で割った割合です。指名料が0円でも指名区分があれば含みます。名前を押すと区分別の件数が開きます。</p>
    </template>
  </section>
</template>

<style scoped>
.monthly { --mint:#0c9986; --blue:#98c9fa; --ink:#183445; color:var(--ink); margin:14px 0 26px; font-variant-numeric:tabular-nums; container-type:inline-size; }
.overview { display:grid; grid-template-columns:1.25fr repeat(3,1fr); align-items:center; border-radius:18px; background:linear-gradient(115deg,#103b49,#164f55); color:white; padding:20px 0; }
.overview div { padding-inline:clamp(14px,3cqw,36px); display:grid; gap:5px; }
.overview div + div { border-left:1px solid #ffffff35; }
.overview span { font-size:.82rem; color:#d4ebec; }
.overview strong { font-size:clamp(21px,3.4cqw,33px); line-height:1.15; letter-spacing:-.03em; }
.primary-stat strong { color:#84f5d3; }
.overview small { margin-left:4px; font-size:.77rem; font-weight:500; }
.panels,.side { display:grid; gap:16px; align-items:start; min-width:0; }
.panels { grid-template-columns:minmax(0,1.32fr) minmax(0,1fr); margin-top:16px; }
.panel,.empty { border:1px solid #dde8ec; padding:20px; border-radius:18px; background:#fff; min-width:0; }
.heading,.line,.legend,h3 { display:flex; gap:10px; align-items:center; }
.heading { justify-content:space-between; flex-wrap:wrap; }
h3 { font-size:1rem; font-weight:700; margin:0; }
h3 i { display:grid; place-items:center; width:34px; height:34px; border-radius:11px; font-size:20px; color:#087c70; background:#dbf7ef; }
.courses h3 i { background:#eeeaff; color:#6950ce; }
.types h3 i { background:#fff1d9; color:#a65b07; }
select { font-size:.8rem; font-weight:600; color:var(--ink); background:#f6f9fa; border:1px solid #dfe9ef; border-radius:9px; padding:7px; }
.legend,.counts,.note { font-size:.76rem; color:#516775; }
.legend { margin-top:16px; flex-wrap:wrap; }
.legend span:not(:last-child)::before { content:""; display:inline-block; width:10px; height:10px; background:var(--mint); border-radius:3px; margin-right:5px; }
.legend span:nth-child(2)::before { background:var(--blue); }
.legend span:last-child { margin-left:auto; }
.person { padding:13px 0; }
.person + .person { border-top:1px solid #eaf0f4; }
.person:last-child { padding-bottom:0; }
summary { display:block; cursor:pointer; }
summary::-webkit-details-marker { display:none; }
summary i { display:inline-block; margin-right:5px; color:#627784; }
details[open] summary i { transform:rotate(90deg); }
.line { font-size:.91rem; }
.line b { margin-right:auto; overflow-wrap:anywhere; }
.line span,.line strong { white-space:nowrap; }
.line span { color:#546679; font-size:.8rem; }
.person strong,.side .line span { min-width:4.1em; text-align:right; }
.person strong { color:#077969; }
.track { background:#f1f5f8; margin-top:8px; }
.track,.track div { height:11px; border-radius:6px; overflow:hidden; }
.bar { background:var(--blue); }
.bar div { background:var(--mint); border-radius:0; }
.counts { margin-top:5px; }
.tags { display:flex; gap:6px; flex-wrap:wrap; margin-top:9px; }
.tags span { font-size:.78rem; border-radius:8px; background:#ecf9f5; padding:5px 9px; overflow-wrap:anywhere; }
.more { width:100%; background:#eaf8f5; color:#046e60; padding:10px; border:0; border-radius:10px; font-weight:600; font-size:.86rem; }
.course { margin-top:19px; }
.course .track div { background:#8973ed; }
.types .line { margin-top:14px; }
.note { margin:12px 2px 0; line-height:1.7; }
@container (max-width: 690px) {
  .panels { grid-template-columns:minmax(0,1fr); }
  .panel { padding:15px; }
}
@container (max-width: 460px) {
  .overview { grid-template-columns:1fr 1fr; row-gap:18px; padding:16px 0; }
  .overview div:nth-child(3) { border-left:0; }
  .heading { gap:5px; }
  h3 { font-size:.9rem; gap:6px; }
  h3 i { width:28px; height:28px; font-size:17px; }
  select { padding:6px 3px; }
  .line { gap:6px; }
}
</style>
