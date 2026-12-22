<script setup>
defineProps({ row: { type: Object, required: true }, operator: Boolean, date: String })
const yen = amount => Number(amount).toLocaleString('ja-JP') + '円'
</script>

<template>
  <section class="forecast mb-3">
    <div class="d-flex flex-wrap gap-2 align-items-baseline justify-content-between">
      <strong>{{ operator ? row.cast_name : '本日の精算見込み' }}</strong>
      <small>{{ date }} · 確定以降 {{ row.count }}件</small>
    </div>
    <div v-if="row.hold" class="text-danger">繰越未確定です。投函前に店舗へご確認ください。</div>
    <div v-else-if="row.pending" class="alert alert-warning my-2 py-2" role="status">
      決済方法が未設定の予約が{{ row.pending }}件あります。投函額と持ち帰り額は確認後に表示します。
    </div>
    <dl v-else class="amounts my-3">
      <div><dt>金庫への投函額</dt><dd>{{ yen(row.deposit) }}</dd></div>
      <div><dt>現金の持ち帰り額</dt><dd>{{ yen(row.take_home) }}</dd></div>
    </dl>
    <p v-if="row.rounding_amount" class="mb-2">投函の切り上げ分 {{ yen(row.rounding_amount) }} は翌月返金{{ row.settled ? '分' : '予定' }}です。</p>
    <p v-if="row.shortfall < 0" class="text-danger fw-bold mb-2">受取不足 {{ yen(row.shortfall) }}（見込み）</p>
    <p v-if="row.pay < 0" class="text-danger mb-2">雑費が報酬を超えています。投函前に店舗へご確認ください。</p>
    <div class="small">予約売上 {{ yen(row.sales) }} ／ 雑費控除後の報酬 {{ yen(row.pay) }}</div>
    <div v-if="row.carry != null" class="small mt-1"> {{ row.hold ? "調整金を確認中" : "調整金 " + yen(row.carry) + (row.settled ? " ／ 実受取確認済み" : " を反映") }}</div>
    <div v-else class="small mt-1 text-secondary">当日分のみ。繰越・調整金・受取済みの金額は反映していません。</div>
  </section>
</template>

<style scoped>
.forecast { padding: 1rem; border: 1px solid #bcdcd5; background: #f3fbf9; border-radius: 1rem; color: #173b35; }
.amounts { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 8rem), 1fr)); gap: .65rem; }
.amounts div { background: white; border-radius: .75rem; padding: .7rem; }
dt { font-size: .8rem; }
dd { font-size: clamp(1.15rem, 5vw, 1.6rem); font-weight: 750; color: #096353; margin: .25rem 0 0; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
</style>
