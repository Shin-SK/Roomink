<script setup>
import { ref } from 'vue'
import { api } from '../api.js'
import { canSettle, settlementDate } from '../router.js'

const props = defineProps({ row: Object, date: String })
const emit = defineEmits(['saved'])
const names = { opening: '開始残高', close: '実受取', payment: '直接払い', refund: '端数返金', correct: '訂正' }
const money = n => Number(n).toLocaleString('ja-JP') + '円'
const form = ref(null)
const saving = ref(false)
const error = ref('')
function begin(kind, target, month) {
  error.value = ''
  const close = (target?.type || kind) === 'close'
  form.value = { kind, month: month || target?.month, extra: close && props.row.rounding ? target?.extra ?? props.row.suggested : undefined,
    target: target?.id, amount: target?.amount ?? '', reason: '',
    request_id: crypto.randomUUID(), date: props.date, cast: props.row.cast_id, version: props.row.version }
}
async function submit() {
  if (saving.value || !Number.isSafeInteger(form.value.amount)) return
  saving.value = true
  try {
    await api.recordSettlement(form.value)
    emit('saved')
  } catch (e) { error.value = e.message }
  finally { saving.value = false }
}
</script>

<template>
  <section class="border rounded-3 p-3 mb-3 small">
    <strong>調整金残高　{{ row.opening ? '開始前' : money(row.balance) }}</strong>
    <div class="text-secondary">不足はマイナス。封筒の差額は自動で加算されません。</div>
    <p v-if="row.missing" class="text-danger">{{ row.missing }} の営業締めが未確定です。先にその日の実受取と確定を確認してください。</p>
    <p v-if="row.unfinished" class="text-danger">未完了または決済未設定の予約があります。</p>
    <p v-if="row.stale" class="text-danger">実績が変更されました。履歴から実受取を再確認してください。</p>
    <div v-for="m in row.refunds" :key="m.month" class="border-top mt-2 pt-2">
      <strong>{{ m.month }} 営業月　{{ m.due ? '未返金' : '翌月返金予定' }} {{ money(m.amount) }}</strong>
      <div>端数合計 {{ money(m.accrued) }} ／ 返金済み {{ money(m.accrued - m.amount) }}</div>
      <button v-if="m.due && m.amount && date === settlementDate() && canSettle('pay')" class="btn btn-sm btn-outline-primary"
        @click="begin('refund', null, m.month)">{{ m.month }}分の返金を入力</button>
    </div>
    <div v-if="row.opening" class="my-2">
      旧台帳（本人基準） {{ money(row.legacy) }} ／ 経理 {{ row.accounting ? money(row.accounting.balance) + '（' + row.accounting.date + '）' : '未確認' }}
      <p>重複分を除いた残高を入力してください。</p>
      <button v-if="canSettle('adjust')" class="btn btn-sm btn-primary" @click="begin('opening')">開始残高を確認</button>
    </div>
    <template v-else>
      <p v-if="row.required && !row.unfinished && !row.missing" class="my-2">
        現金預り {{ money(row.cash) }} ／ 報酬 {{ money(row.pay) }}<br>
        {{ row.closed ? '確認済み' : '目安' }}　投函 {{ money(row.deposit) }} ／ 持ち帰り {{ money(row.take_home) }}
      </p>
      <p v-if="row.rounding_amount && !row.unfinished && !row.missing" class="text-primary">投函の切り上げ分 {{ money(row.rounding_amount) }} は翌月返金</p>
      <p v-if="row.difference != null" :class="{'text-danger':row.difference}">経理回収 − 投函予定　{{ money(row.difference) }}</p>
      <button v-if="row.required && !row.closed && !row.unfinished && !row.missing && canSettle('confirm', date)"
        class="btn btn-sm btn-primary me-2" @click="begin('close')">実受取を確認</button>
      <button v-if="row.balance < 0 && date === settlementDate() && canSettle('pay')"
        class="btn btn-sm btn-outline-primary" @click="begin('payment')">直接払い・一部精算</button>
    </template>
    <form v-if="form" class="my-3" @submit.prevent="submit">
      <div v-if="form.month">対象月 {{ form.month }}</div>
      <label class="w-100">{{ names[form.kind] }}（円）{{ form.kind === 'correct' ? '訂正後の総額' : form.kind === 'close' ? '本日の現金預りから実際に受け取った額のみ' : '' }}
        <input v-model.number="form.amount" type="number" step="1" required class="form-control">
      </label>
      <label v-if="form.extra !== undefined" class="w-100">翌月返金に分ける端数（上限 {{ money(row.suggested) }}）
        <input v-model.number="form.extra" type="number" min="0" :max="row.suggested" step="1" required class="form-control">
      </label>
      <input v-model="form.reason" class="form-control my-2" maxlength="500" aria-label="確認理由" placeholder="確認理由（受取超過・開始・支払・返金・訂正は必須）">
      <div role="alert" class="text-danger">{{ error }}</div>
      <button :disabled="saving" class="btn btn-sm btn-primary">{{ names[form.kind] }}を記録</button>
      <button type="button" :disabled="saving" class="btn btn-sm" @click="form=null">キャンセル</button>
    </form>
    <div v-for="e in row.history" :key="e.id" class="border-top mt-2 pt-2 text-break">
      #{{ e.id }} {{ e.date }} {{ names[e.type] }} {{ money(e.amount) }} {{ e.replaces ? '（#' + e.replaces + ' を訂正）' : '' }}
      <span v-if="e.extra"> ／ 翌月返金 {{ money(e.extra) }}</span>
      <span v-if="e.type === 'refund'">（{{ e.month }}分）</span>
      <button v-if="e.current && e.date === date && canSettle('correct') && (e.type !== 'refund' || canSettle('pay'))" class="btn btn-sm btn-link" @click="begin('correct', e)">訂正</button>
      <div class="text-secondary">残高増減 {{ money(e.delta) }} ／ {{ e.actor }} ／ {{ new Date(e.at).toLocaleString('ja-JP') }} {{ e.reason }}</div>
    </div>
  </section>
</template>
