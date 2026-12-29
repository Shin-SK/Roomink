<script setup>
import { computed } from 'vue'

const props = defineProps({ before: Array, after: Array, daily: Boolean })
const changes = computed(() => {
  const fields = props.daily
    ? { total_sales: '売上', expense_total: '雑費', compensation: '報酬', store_allocation: '店落ち', net_pay: '差引' }
    : { total: '合計', added: '加点', deducted: '減点' }
  const display = n => n == null ? 'なし' : Number(n).toLocaleString('ja-JP') + (props.daily ? '円' : 'P')
  const index = rows => new Map(rows.map(r => [r.cast_id ?? r.id, r]))
  const previous = index(props.before)
  const latest = index(props.after)
  const result = []
  for (const id of new Set([...previous.keys(), ...latest.keys()])) {
    const a = previous.get(id)
    const b = latest.get(id)
    if (JSON.stringify(a) === JSON.stringify(b)) continue
    const name = b?.cast_name ?? b?.name ?? a.cast_name ?? a.name
    const values = Object.entries(fields).filter(([key]) => a?.[key] !== b?.[key])
      .map(([key, label]) => label + ' ' + display(a?.[key]) + ' → ' + display(b?.[key]))
    result.push({ id, name, text: values.join(' ／ ') || '明細に変更があります' })
  }
  return result
})
</script>

<template>
  <div role="alert" class="alert alert-warning my-2 d-block text-break">
    <strong>変更があったため、確定していません。</strong>
    <div v-for="item in changes" :key="item.id">{{ item.name }}　{{ item.text }}</div>
    <div v-if="!changes.length">締め状態または集計内容が更新されました。</div>
    最新の一覧を確認してから、もう一度確定してください。
  </div>
</template>
