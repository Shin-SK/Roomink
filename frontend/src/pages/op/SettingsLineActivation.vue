<script setup>
import { computed, onMounted, ref } from 'vue'
import LayoutOperator from '../../components/LayoutOperator.vue'
import { api } from '../../api.js'

const loading = ref(true)
const starting = ref(false)
const error = ref('')
const activation = ref({ status: 'preparing', can_start: false, started_at: null })

const startedAtLabel = computed(() => {
  if (!activation.value.started_at) return ''
  return new Intl.DateTimeFormat('ja-JP', {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(new Date(activation.value.started_at))
})

async function load() {
  loading.value = true
  error.value = ''
  try {
    activation.value = await api.getLineActivation()
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

async function changeNotifications(event) {
  const enabled = event.target.checked
  event.target.checked = !enabled
  if (!window.confirm(enabled
    ? '個別通知をONにします。LINE連携開始済みの場合、予約確定と出勤の通知が有効になります。'
    : '個別通知をOFFにします。予約確定と出勤の通知が止まり、未連携の案内も消えます。')) return
  starting.value = true
  error.value = ''
  try {
    activation.value = await api.setCastLine(enabled)
  } catch (e) {
    error.value = e.message
  } finally {
    starting.value = false
  }
}

async function startLine() {
  if (!window.confirm('現在の通知設定でLINE連携を開始します。よろしいですか？')) return
  starting.value = true
  error.value = ''
  try {
    activation.value = await api.startLineActivation()
  } catch (e) {
    error.value = e.message
  } finally {
    starting.value = false
  }
}

onMounted(load)
</script>

<template>
  <LayoutOperator>
    <template #title>LINE連携・個別通知</template>

    <div v-if="error" class="alert alert-danger">{{ error }}</div>

    <div v-if="loading" class="text-center py-5">
      <div class="spinner-border text-secondary"></div>
    </div>

    <div v-else class="activation-wrap">
      <div v-if="typeof activation.cast_line_enabled === 'boolean'" class="card mb-3">
        <div class="card-body">
          <div class="form-check form-switch">
            <input type="checkbox" role="switch" class="form-check-input" id="castLine"
              :checked="activation.cast_line_enabled" :disabled="starting" @change="changeNotifications">
            <label class="form-check-label fw-bold" for="castLine">セラピストへの個別LINE通知</label>
          </div>
          <p class="small mt-2 mb-1" v-if="activation.cast_line_enabled">
            ON ｜ {{ activation.status === 'active' ? '予約確定と出勤の通知を設定に従って送ります。' : 'LINE連携を開始するまで通知は送られません。' }}
          </p>
          <p class="small mt-2 mb-1" v-else>OFF ｜ 予約確定・出勤の通知と、未連携の案内を停止しています。</p>
          <p class="small text-muted mb-0">予約連絡文のコピーと運営宛の退勤確認は引き続き利用できます。連携情報は保持されます。</p>
        </div>
      </div>
      <div v-if="activation.status === 'preparing'" class="card activation-card">
        <div class="card-body text-center py-5">
          <div class="status-icon status-icon--preparing mb-3">
            <i class="ti ti-tool"></i>
          </div>
          <h5 class="mb-2">Roomink運営が接続準備中です</h5>
          <p class="text-muted mb-0">
            接続テストが完了すると、こちらからLINE連携を開始できるようになります。
          </p>
        </div>
      </div>

      <div v-else-if="activation.status === 'ready'" class="card activation-card border-primary">
        <div class="card-body text-center py-5">
          <div class="status-icon status-icon--ready mb-3">
            <i class="ti ti-circle-check"></i>
          </div>
          <div class="badge text-bg-primary mb-3">接続準備完了</div>
          <h5 class="mb-2">お好きなタイミングで開始できます</h5>
          <p class="text-muted mb-4">
            ボタンを押すまでは自動通知は始まりません。店舗内の準備が整ってから開始してください。
          </p>
          <button
            class="btn btn-primary btn-lg w-100"
            type="button"
            :disabled="starting || !activation.can_start"
            @click="startLine"
          >
            <span v-if="starting" class="spinner-border spinner-border-sm me-1"></span>
            LINE連携を開始する
          </button>
        </div>
      </div>

      <div v-else class="card activation-card border-success">
        <div class="card-body text-center py-5">
          <div class="status-icon status-icon--active mb-3">
            <i class="ti ti-check"></i>
          </div>
          <div class="badge text-bg-success mb-3">店舗のLINE接続</div>
          <h5 class="mb-2">店舗の公式LINEは接続済みです</h5>
          <p class="text-muted mb-0">
            <template v-if="startedAtLabel">{{ startedAtLabel }}から利用しています。</template>
            <template v-else>通知は現在の設定に従います。</template>
          </p>
        </div>
      </div>

      <p class="small text-muted text-center mt-3 mb-0">
        店舗全体のLINE連携を停止する場合はRoomink運営へご連絡ください。
      </p>
    </div>
  </LayoutOperator>
</template>

<style scoped>
.activation-wrap {
  max-width: 560px;
  margin: 0 auto;
}
.activation-card {
  border-radius: 16px;
  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.06);
}
.status-icon {
  width: 64px;
  height: 64px;
  margin: 0 auto;
  border-radius: 50%;
  display: grid;
  place-items: center;
  font-size: 2rem;
}
.status-icon--preparing {
  color: #64748b;
  background: #f1f5f9;
}
.status-icon--ready {
  color: #2563eb;
  background: #dbeafe;
}
.status-icon--active {
  color: #15803d;
  background: #dcfce7;
}

@media (max-width: 576px) {
  .activation-card .card-body {
    padding-left: 1.25rem;
    padding-right: 1.25rem;
  }
}
</style>
