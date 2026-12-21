<script setup>
import { ref, onMounted } from 'vue'
import { api } from '../api.js'

const props = defineProps({ person: Object, date: String })
const emit = defineEmits(['close', 'saved'])
const dialog = ref(null)
const selected = ref(null)
const amount = ref('')
const title = ref('')
const saving = ref(false)
const error = ref('')

function select(item) {
  selected.value = item
  title.value = item?.title ?? ''
  amount.value = item?.amount ?? ''
  error.value = ''
}
onMounted(() => {
  if (props.person.adjustments.length) select(props.person.adjustments[0])
  dialog.value.showModal()
})
async function save() {
  if (saving.value || !title.value.trim() || !Number.isInteger(amount.value) || !amount.value) return
  saving.value = true
  error.value = ''
  try {
    const body = { title: title.value.trim(), amount: amount.value }
    if (selected.value) {
      await api.updateCastAdjustment(selected.value.id, { ...body, expected_updated_at: selected.value.updated_at })
    } else {
      await api.createCastAdjustment({ ...body, cast: props.person.id, date: props.date, from_daily_list: true })
    }
    emit('saved')
  } catch (e) { error.value = e.message }
  finally { saving.value = false }
}
</script>

<template>
  <dialog ref="dialog" aria-labelledby="adjust-title" @cancel.prevent="!saving && emit('close')">
    <h5 id="adjust-title">{{ person.name }} の調整金</h5>
    <p class="small">{{ date }} ・ 未解消 {{ person.adjustments.length }}件</p>
    <form @submit.prevent="save">
      <fieldset :disabled="saving">
        <label v-if="person.adjustments.length" class="d-block mb-3">対象の明細
          <select class="form-select" :value="selected?.id ?? ''" @change="select(person.adjustments.find(a => a.id === Number($event.target.value)))">
            <option v-for="a in person.adjustments" :key="a.id" :value="a.id">#{{ a.id }} {{ a.title }}（{{ a.amount.toLocaleString() }}円）</option>
            <option value="">新しい明細を追加</option>
          </select>
        </label>
        <label class="d-block mb-2">調整額（円）
          <input v-model.number="amount" type="number" required min="-2147483648" max="2147483647" step="1" class="form-control">
        </label>
        <p class="small text-muted">プラスは店舗から本人へ、マイナスは本人から店舗へ。日給には自動加算されません。</p>
        <label class="d-block mb-3">件名（本人にも表示）
          <input v-model="title" required maxlength="100" class="form-control">
        </label>
        <p v-if="error" role="alert" class="text-danger">{{ error }}</p>
        <div class="d-flex justify-content-end gap-2">
          <button type="button" class="btn btn-light" @click="emit('close')">キャンセル</button>
          <button class="btn btn-primary" :disabled="!title.trim() || !amount">{{ selected ? '変更を保存' : '明細を追加' }}</button>
        </div>
      </fieldset>
    </form>
  </dialog>
</template>

<style scoped>
dialog { width: min(28rem, 94vw); border: 0; border-radius: 1rem; padding: 1.4rem; color: inherit; overflow-wrap: anywhere; }
dialog::backdrop { background: #16293e73; }
fieldset { min-width: 0; }
</style>
