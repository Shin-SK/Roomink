<script setup>
import { computed, ref, onMounted, watch } from 'vue'
import LayoutOperator from '../../components/LayoutOperator.vue'
import { api } from '../../api.js'
import { uploadToCloudinary } from '../../cloudinary.js'
import { generateTemporaryPassword } from '../../password.js'

const loading = ref(true)
const error = ref('')
const casts = ref([])
const areas = ref([])

// Form
const showForm = ref(false)
const editingId = ref(null)
const form = ref(emptyForm())
const formError = ref('')
const saving = ref(false)
const uploading = ref(false)
const accountUsername = ref('')
const accountPassword = ref('')
const showAccountPassword = ref(false)
const accountSaving = ref(false)
const accountMessage = ref('')
const issuedCredentialText = ref('')
const currentCast = computed(() => casts.value.find(c => c.id === editingId.value))
const loginLabels = { pending: '初回ログイン待ち', active: '有効', unregistered: '未登録' }
const accountForm = ref(false)

async function copyId() {
  try {
    await navigator.clipboard.writeText(currentCast.value.account_username)
    accountMessage.value = 'ログインIDをコピーしました。'
  } catch {
    accountMessage.value = 'ログインIDを選択してコピーしてください。'
  }
}

function closeAccountForm() {
  accountForm.value = showAccountPassword.value = false
  issuedCredentialText.value = accountPassword.value = accountMessage.value = ''
}

async function refreshAccount(id) {
  await loadCasts()
  if (editingId.value === id && currentCast.value) {
    closeAccountForm()
    accountUsername.value = currentCast.value.account_username || ''
  }
}

async function removeAccount() {
  const cast = currentCast.value
  if (accountSaving.value || !cast?.account_enabled || !cast.account_version) return
  if (!window.confirm(cast.name + 'さんのログイン情報を削除しますか？\n全端末でログインできなくなり、本人による精算提出もできなくなります。\nキャスト・予約・精算履歴は残り、LINE通知は止まりません。')) return
  accountSaving.value = true
  closeAccountForm()
  formError.value = ''
  try {
    const updated = await api.removeCastAccount(cast.id, cast.account_version)
    Object.assign(cast, updated)
    if (editingId.value !== cast.id) return
    accountUsername.value = ''
    accountMessage.value = 'ログイン情報を削除しました。'
  } catch (e) {
    if (editingId.value === cast.id) formError.value = e.message
    await refreshAccount(cast.id)
  } finally {
    accountSaving.value = false
  }
}
watch(showForm, visible => {
  if (!visible) {
    issuedCredentialText.value = ''
    accountPassword.value = ''
  }
})

function credentialMessage(username, password) {
  return `Roominkのログイン情報です！

ログインURL：${window.location.origin}/login
ユーザー名：${username}
パスワード：${password}

ログイン後にパスワードの変更をお願いいたします。`
}

async function showInvitation() {
  const id = editingId.value
  issuedCredentialText.value = ''
  accountMessage.value = ''
  accountSaving.value = true
  try {
    const data = await api.getCastInvitation(id)
    if (editingId.value !== id || !showForm.value) return
    if (data.password) issuedCredentialText.value = credentialMessage(data.username, data.password)
    else {
      await refreshAccount(id)
      accountMessage.value = '再表示できません。必要な場合のみ再発行してください。'
    }
  } catch (e) {
    if (editingId.value === id) formError.value = e.message
  } finally {
    accountSaving.value = false
  }
}

function emptyForm() {
  return {
    name: '',
    avatar_url: '',
    age: '',
    hp_url: '',
    introduction: '',
    staff_memo: '',
    preferred_area_ids: [],
    interval_minutes: 15,
    course_back_rate: 0,
    option_back_rate: 0,
  }
}

async function loadCasts() {
  loading.value = true
  error.value = ''
  try {
    const data = await api.getCasts()
    casts.value = Array.isArray(data) ? data : []
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

async function loadAreas() {
  try {
    const data = await api.getAreas()
    areas.value = Array.isArray(data) ? data.filter(area => area.is_active) : []
  } catch {
    areas.value = []
  }
}

onMounted(() => {
  loadCasts()
  loadAreas()
})

function openCreate() {
  editingId.value = null
  form.value = emptyForm()
  formError.value = ''
  showForm.value = true
  expenseTemplates.value = []
  showExpenseForm.value = false
  showExpenseHistory.value = false
  expenseHistory.value = []
  accountUsername.value = ''
  accountPassword.value = ''
  showAccountPassword.value = false
  accountMessage.value = ''
  issuedCredentialText.value = ''
}

function openEdit(c) {
  accountForm.value = false
  editingId.value = c.id
  form.value = {
    name: c.name,
    avatar_url: c.avatar_url || '',
    age: c.age ?? '',
    hp_url: c.hp_url || '',
    introduction: c.introduction || '',
    staff_memo: c.staff_memo || '',
    preferred_area_ids: (c.preferred_areas || []).map(area => area.id),
    interval_minutes: c.interval_minutes ?? 15,
    course_back_rate: c.course_back_rate ?? 0,
    option_back_rate: c.option_back_rate ?? (c.option_fullback_enabled ? 100 : 0),
  }
  formError.value = ''
  showForm.value = true
  showExpenseForm.value = false
  showExpenseHistory.value = false
  expenseHistory.value = []
  accountUsername.value = c.account_username || ''
  accountPassword.value = ''
  showAccountPassword.value = false
  accountMessage.value = ''
  issuedCredentialText.value = ''
  loadExpenseTemplates(c.id)
}

function generateAccountPassword() {
  accountPassword.value = generateTemporaryPassword(10)
  showAccountPassword.value = true
}

async function provisionAccount() {
  if (accountSaving.value || !editingId.value || !accountUsername.value.trim() || accountPassword.value.trim().length < 8) return
  const id = editingId.value
  if (casts.value.find(c => c.id === id)?.account_enabled &&
    !window.confirm('現在のパスワードが使えなくなります。仮パスワードを再発行しますか？')) return
  accountSaving.value = true
  formError.value = ''
  accountMessage.value = ''
  issuedCredentialText.value = ''
  try {
    const temporaryPassword = accountPassword.value
    const updated = await api.provisionCastAccount(editingId.value, {
      account_version: currentCast.value?.account_version,
      username: accountUsername.value.trim(),
      password: temporaryPassword,
    })
    if (editingId.value !== id || !showForm.value) return await loadCasts()
    accountUsername.value = updated.account_username
    Object.assign(currentCast.value, updated)
    accountForm.value = showAccountPassword.value = false
    accountMessage.value = updated.account_enabled
      ? 'ログイン情報を保存しました。下の内容を本人へ共有してください。'
      : ''
    issuedCredentialText.value = credentialMessage(updated.account_username, temporaryPassword.trim())
    accountPassword.value = ''
  } catch (e) {
    if (editingId.value === id) formError.value = e.message
    await refreshAccount(id)
  } finally {
    accountSaving.value = false
  }
}

async function copyCredentials() {
  if (!issuedCredentialText.value) return
  try {
    await navigator.clipboard.writeText(issuedCredentialText.value)
    accountMessage.value = 'ログイン情報をコピーしました。本人だけに共有してください。'
  } catch {
    accountMessage.value = '下の文章を選択してコピーしてください。'
  }
}

async function onAvatarChange(e) {
  const file = e.target.files[0]
  if (!file) return
  uploading.value = true
  formError.value = ''
  try {
    const url = await uploadToCloudinary(file)
    form.value.avatar_url = url
  } catch (e) {
    formError.value = e.message
  } finally {
    uploading.value = false
  }
}

const showAvatarMenu = ref(false)

function onAvatarTap() {
  if (form.value.avatar_url) {
    showAvatarMenu.value = true
  } else {
    document.getElementById('avatar-file').click()
  }
}

function avatarChooseNew() {
  showAvatarMenu.value = false
  document.getElementById('avatar-file').click()
}

function avatarRemove() {
  showAvatarMenu.value = false
  form.value.avatar_url = ''
}

async function onSave() {
  saving.value = true
  formError.value = ''
  try {
    const payload = {
      name: form.value.name,
      avatar_url: form.value.avatar_url,
      age: form.value.age === '' ? null : Number(form.value.age),
      hp_url: form.value.hp_url,
      introduction: form.value.introduction,
      staff_memo: form.value.staff_memo,
      preferred_area_ids: form.value.preferred_area_ids.filter(Boolean).map(Number),
      interval_minutes: Number(form.value.interval_minutes),
      course_back_rate: Number(form.value.course_back_rate),
      option_back_rate: Number(form.value.option_back_rate),
    }
    if (editingId.value) {
      await api.updateCast(editingId.value, payload)
    } else {
      const created = await api.createCast({
        ...payload,
        expense_templates: expenseTemplates.value.map(t => ({
          name: t.name,
          amount: Number(t.amount),
          memo: t.memo || '',
        })),
      })
      await loadCasts()
      openEdit(created)
      await showInvitation()
      return
    }
    showForm.value = false
    await loadCasts()
  } catch (e) {
    formError.value = e.message
  } finally {
    saving.value = false
  }
}

function preferredAreas(cast) {
  return (cast.preferred_areas || []).map(area => area.name)
}

function updatePreferredArea(rank, value) {
  const ids = [...form.value.preferred_area_ids]
  ids[rank - 1] = value ? Number(value) : null
  form.value.preferred_area_ids = ids.filter((id, index) => id || index < rank - 1)
}

function preferredAreaAt(rank) {
  return form.value.preferred_area_ids[rank - 1] || ''
}

async function onDelete(c) {
  if (!confirm(`「${c.name}」を削除しますか？`)) return
  error.value = ''
  try {
    await api.deleteCast(c.id)
    await loadCasts()
  } catch (e) {
    error.value = e.message
  }
}

// 固定雑費テンプレ
const expenseTemplates = ref([])
const expenseTemplatesLoading = ref(false)
const expenseTemplatesError = ref('')
const showExpenseForm = ref(false)
const editingExpenseTemplateId = ref(null)
const nextPendingExpenseId = ref(1)
const expenseForm = ref(emptyExpenseForm())
const expenseSaving = ref(false)

function emptyExpenseForm() {
  return { name: '', amount: 0, memo: '' }
}

async function loadExpenseTemplates(castId) {
  expenseTemplatesLoading.value = true
  expenseTemplatesError.value = ''
  try {
    const data = await api.getCastExpenseTemplates(castId)
    if (editingId.value !== castId) return
    expenseTemplates.value = Array.isArray(data) ? data : []
  } catch (e) {
    if (editingId.value === castId) expenseTemplatesError.value = e.message
  } finally {
    if (editingId.value === castId) expenseTemplatesLoading.value = false
  }
}

function openExpenseCreate() {
  editingExpenseTemplateId.value = null
  expenseForm.value = emptyExpenseForm()
  showExpenseForm.value = true
}

function openExpenseEdit(t) {
  editingExpenseTemplateId.value = t.id
  expenseForm.value = { name: t.name, amount: t.amount, memo: t.memo || '', expected_updated_at: t.updated_at }
  showExpenseForm.value = true
}

async function onExpenseSave() {
  expenseSaving.value = true
  expenseTemplatesError.value = ''
  try {
    const body = {
      name: expenseForm.value.name,
      amount: Number(expenseForm.value.amount),
      memo: expenseForm.value.memo,
      ...(expenseForm.value.expected_updated_at ? { expected_updated_at: expenseForm.value.expected_updated_at } : {}),
    }
    if (!editingId.value) {
      if (editingExpenseTemplateId.value) {
        const index = expenseTemplates.value.findIndex(
          t => t.id === editingExpenseTemplateId.value,
        )
        if (index !== -1) {
          expenseTemplates.value.splice(index, 1, {
            ...expenseTemplates.value[index],
            ...body,
          })
        }
      } else {
        expenseTemplates.value.push({
          id: `pending-${nextPendingExpenseId.value++}`,
          ...body,
          is_active: true,
        })
      }
    } else if (editingExpenseTemplateId.value) {
      await api.updateCastExpenseTemplate(editingExpenseTemplateId.value, body)
    } else {
      await api.createCastExpenseTemplate({ ...body, cast: editingId.value })
    }
    showExpenseForm.value = false
    if (editingId.value) {
      await loadExpenseTemplates(editingId.value)
      if (showExpenseHistory.value) await loadExpenseHistory()
    }
  } catch (e) {
    expenseTemplatesError.value = e.message
  } finally {
    expenseSaving.value = false
  }
}

function removePendingExpense(t) {
  expenseTemplates.value = expenseTemplates.value.filter(item => item.id !== t.id)
  if (editingExpenseTemplateId.value === t.id) {
    editingExpenseTemplateId.value = null
    showExpenseForm.value = false
  }
}

async function onExpenseToggleActive(t) {
  expenseTemplatesError.value = ''
  try {
    await api.setCastExpenseTemplateActive(t.id, !t.is_active, t.updated_at)
    await loadExpenseTemplates(editingId.value)
    if (showExpenseHistory.value) await loadExpenseHistory()
  } catch (e) {
    expenseTemplatesError.value = e.message
  }
}

// 固定雑費テンプレ履歴
const showExpenseHistory = ref(false)
const expenseHistory = ref([])
const expenseHistoryLoading = ref(false)
const expenseHistoryError = ref('')
const expenseRestoring = ref(false)

const expenseActionLabels = {
  CREATE: '作成',
  UPDATE: '更新',
  ACTIVATE: '有効化',
  DEACTIVATE: '無効化',
  BASELINE: '変更前の設定',
  RESTORE: '復元',
}

function expenseActionLabel(action) {
  return expenseActionLabels[action] || action
}

async function toggleExpenseHistory() {
  showExpenseHistory.value = !showExpenseHistory.value
  if (showExpenseHistory.value) await loadExpenseHistory()
}

async function loadExpenseHistory() {
  const castId = editingId.value
  expenseHistoryLoading.value = true
  expenseHistoryError.value = ''
  try {
    const data = await api.getCastExpenseTemplateHistories(castId)
    if (editingId.value !== castId) return
    expenseHistory.value = Array.isArray(data) ? data : []
  } catch (e) {
    if (editingId.value === castId) expenseHistoryError.value = e.message
  } finally {
    if (editingId.value === castId) expenseHistoryLoading.value = false
  }
}

function canRestoreExpense(h) {
  if (expenseTemplatesLoading.value || expenseHistoryLoading.value || h.cast !== editingId.value) return false
  const current = expenseTemplates.value.find(t => t.id === h.template)
  return current && ['name', 'amount', 'memo', 'is_active'].some(key => current[key] !== h[key])
}

async function restoreExpense(h) {
  if (expenseRestoring.value || expenseSaving.value || !canRestoreExpense(h)) return
  const castId = editingId.value
  const current = expenseTemplates.value.find(t => t.id === h.template)
  if (!confirm(`「${current.name}」をこの履歴の設定に戻しますか？\n${h.name}：¥${Number(h.amount).toLocaleString()}（${h.is_active ? '有効' : '無効'}）\n未提出・差戻しの精算に反映されます。提出済み・日給確定済みの金額は変わりません。`)) return
  expenseRestoring.value = true
  expenseHistoryError.value = ''
  try {
    await api.restoreCastExpenseTemplate(h.template, { history_id: h.id, expected_updated_at: current.updated_at })
    if (editingId.value !== castId) return
    showExpenseForm.value = false
    await loadExpenseTemplates(editingId.value)
    await loadExpenseHistory()
  } catch (e) {
    if (editingId.value !== castId) return
    expenseHistoryError.value = e.message
    if (e.status === 409) await loadExpenseTemplates(editingId.value)
  } finally {
    expenseRestoring.value = false
  }
}
</script>

<template>
  <LayoutOperator>
    <template #title>キャスト管理</template>

    <div v-if="error" class="alert alert-danger">{{ error }}</div>

    <div class="card mb-4">
      <div class="card-header d-flex align-items-center justify-content-between">
        <span><i class="ti ti-users"></i> キャスト一覧</span>
        <button class="btn btn-primary btn-sm" @click="openCreate">
          <i class="ti ti-plus text-white"></i> キャスト追加
        </button>
      </div>
      <div class="card-body table-responsive">
        <div v-if="loading" class="text-center py-3">
          <div class="spinner-border text-primary"></div>
        </div>

        <div v-else-if="!casts.length" class="text-muted text-center py-3">
          キャストが登録されていません
        </div>

        <table v-else class="table table-hover mb-0 cast-table">
          <colgroup>
            <col style="width: 56px">
            <col style="width: 180px">
            <col>
            <col style="width: 64px">
            <col style="width: 64px">
            <col style="width: 72px">
            <col style="width: 72px">
            <col style="width: 80px">
            <col style="width: 48px">
          </colgroup>
          <thead>
            <tr>
              <th></th>
              <th>名前・ログイン状態</th>
              <th>常時メモ</th>
              <th class="text-end">年齢</th>
              <th class="text-end">IV</th>
              <th class="text-end">コース</th>
              <th class="text-end">OP</th>
              <th class="text-center">LINE</th>
              <th class="text-center">編集</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="c in casts" :key="c.id">
              <td>
                <img
                  v-if="c.avatar_url"
                  :src="c.avatar_url"
                  :alt="c.name"
                  style="width: 36px; height: 36px; border-radius: 50%; object-fit: cover;"
                >
                <div
                  v-else
                  class="d-flex align-items-center justify-content-center bg-light"
                  style="width: 36px; height: 36px; border-radius: 50%; color: var(--rk-primary);"
                >
                  <i class="ti ti-user"></i>
                </div>
              </td>
              <td class="cast-name-cell">
                <div>{{ c.name }}</div>
                <span v-if="c.account_status" class="login-state" :class="c.account_status">{{ loginLabels[c.account_status] }}</span>
                <div v-if="preferredAreas(c).length" class="small text-muted mt-1">
                  希望: {{ preferredAreas(c).join(' ＞ ') }}
                </div>
              </td>
              <td class="cast-memo-cell">
                <button
                  v-if="c.staff_memo"
                  type="button"
                  class="cast-memo-text"
                  :title="c.staff_memo"
                  @click="openEdit(c)"
                >{{ c.staff_memo }}</button>
                <button
                  v-else
                  type="button"
                  class="cast-memo-empty"
                  @click="openEdit(c)"
                >＋ メモを追加</button>
              </td>
              <td class="text-end">{{ c.age || '—' }}</td>
              <td class="text-end">{{ c.interval_minutes }}分</td>
              <td class="text-end">{{ c.course_back_rate }}%</td>
              <td class="text-end">{{ c.option_back_rate ?? (c.option_fullback_enabled ? 100 : 0) }}%</td>
              <td class="text-center">
                <span v-if="c.cast_line_enabled === false" class="small text-muted">通知OFF</span>
                <span v-else-if="c.line_linked" class="badge bg-success">連携済</span>
                <span v-else class="badge bg-secondary">未連携</span>
              </td>
              <td class="text-end">
                <button class="btn btn-link p-0 w-100" :aria-label="c.name + 'を編集'" @click="openEdit(c)">
                  <i class="ti ti-edit" style="font-size: 1.25rem;"></i>
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- Form modal -->
    <div v-if="showForm" class="modal d-block" style="background: rgba(0,0,0,0.3);" @click.self="showForm = false">
      <div class="modal-dialog">
        <div class="modal-content">
          <div class="modal-header">
            <h5 class="modal-title">{{ editingId ? 'キャスト編集' : 'キャスト追加' }}</h5>
            <button type="button" class="btn-close" @click="showForm = false"></button>
          </div>
          <div class="modal-body">
            <div v-if="formError" class="alert alert-danger">{{ formError }}</div>
            <p v-if="!editingId" class="small text-muted">登録と同時に本人用ログインを発行します。初回ログインまでは編集画面から再表示できます。</p>
            <section v-if="currentCast && !currentCast.is_booking_queue" class="login-panel mb-3" aria-label="ログイン情報">
              <div class="d-flex align-items-center justify-content-between gap-2 flex-wrap">
                <strong>ログイン情報</strong>
                <span v-if="currentCast.account_status" class="login-state" :class="currentCast.account_status">{{ loginLabels[currentCast.account_status] }}</span>
              </div>
              <div class="small text-break mt-1">{{ currentCast.name }} さん</div>
              <div v-if="currentCast.account_enabled" class="d-flex align-items-center gap-2 my-2 flex-wrap">
                <span class="small text-muted">ログインID</span>
                <strong class="text-break user-select-all">{{ currentCast.account_username }}</strong>
                <button type="button" class="btn btn-sm btn-link p-1" @click="copyId">IDをコピー</button>
              </div>
              <div v-if="!accountForm" class="d-flex flex-wrap gap-2 mt-2">
                <button v-if="currentCast.account_enabled && currentCast.account_status !== 'active'" type="button" class="btn btn-sm btn-outline-primary"
                  :disabled="accountSaving" @click="showInvitation">仮パスワードを表示</button>
                <button type="button" class="btn btn-sm btn-primary" :disabled="accountSaving" @click="closeAccountForm(); accountForm = true">
                  {{ currentCast.account_enabled ? '仮パスワードを再設定' : 'ログイン情報を新規発行' }}
                </button>
              </div>
              <div v-if="accountForm" class="mt-3">
                <div v-if="!currentCast.account_enabled" class="mb-2">
                  <label for="cast-id" class="form-label small">ログインID</label>
                  <input
                    id="cast-id"
                    v-model="accountUsername"
                    type="text"
                    class="form-control"
                    maxlength="150"
                    placeholder="例: rs_cast_001"
                  >
                </div>
                <div class="mb-2">
                  <label for="cast-password" class="form-label small">仮パスワード</label>
                  <div class="input-group">
                    <input
                      id="cast-password"
                      maxlength="128"
                      v-model="accountPassword"
                      :type="showAccountPassword ? 'text' : 'password'"
                      class="form-control"
                      minlength="8"
                      autocomplete="new-password"
                      placeholder="8文字以上"
                    >
                    <button type="button" class="btn btn-outline-secondary" @click="showAccountPassword = !showAccountPassword">
                      {{ showAccountPassword ? '隠す' : '表示' }}
                    </button>
                  </div>
                  <div class="mt-1">
                    <button type="button" class="btn btn-link btn-sm p-0 text-nowrap" @click="generateAccountPassword">
                      安全な仮パスワードを作る
                    </button>
                  </div>
                </div>
                <button
                  type="button"
                  class="btn btn-primary btn-sm"
                  :disabled="accountSaving || !accountUsername.trim() || accountPassword.trim().length < 8"
                  @click="provisionAccount"
                >
                  {{ accountSaving ? '保存中...' : (currentCast.account_enabled ? '再設定する' : '発行する') }}
                </button>
                <button type="button" class="btn btn-sm btn-link ms-2" :disabled="accountSaving" @click="closeAccountForm">キャンセル</button>
              </div>
              <p v-if="accountMessage" role="status" class="small mt-2">{{ accountMessage }}</p>
              <div v-if="issuedCredentialText" class="border rounded p-2 mt-2">
                <pre class="small text-wrap text-break">{{ issuedCredentialText }}</pre>
                <button type="button" class="btn btn-primary btn-sm" @click="copyCredentials">ログイン情報をコピー</button>
                <button type="button" class="btn btn-link btn-sm" @click="issuedCredentialText = ''">隠す</button>
              </div>
              <div v-if="currentCast.account_enabled && currentCast.account_version && !accountForm" class="border-top mt-3 pt-2">
                <button type="button" class="btn btn-sm btn-link text-danger px-0" :disabled="accountSaving" @click="removeAccount">ログイン情報を削除</button>
              </div>
            </section>

            <div class="mb-3 text-center position-relative">
              <div class="avatar-tap" @click="onAvatarTap" style="cursor: pointer; display: inline-block; position: relative;">
                <img
                  v-if="form.avatar_url"
                  :src="form.avatar_url"
                  alt="avatar"
                  style="width: 160px; height: 160px; border-radius: 50%; object-fit: cover;"
                >
                <div
                  v-else
                  class="d-inline-flex align-items-center justify-content-center bg-light"
                  style="width: 160px; height: 160px; border-radius: 50%; font-size: 64px; color: #ccc;"
                >
                  <i class="ti ti-user"></i>
                </div>
                <div class="avatar-overlay">
                  <i class="ti ti-camera"></i>
                </div>
              </div>
              <input
                id="avatar-file"
                type="file"
                accept="image/*"
                :disabled="uploading"
                @change="onAvatarChange"
                style="display: none;"
              />
              <small v-if="uploading" class="text-muted d-block mt-1">アップロード中...</small>

              <!-- アバターメニュー -->
              <div v-if="showAvatarMenu" class="avatar-menu-overlay" @click="showAvatarMenu = false">
                <div class="avatar-menu" @click.stop>
                  <button class="avatar-menu__item" @click="avatarChooseNew">
                    <i class="ti ti-photo"></i> 画像を変更する
                  </button>
                  <button class="avatar-menu__item text-danger" @click="avatarRemove">
                    <i class="ti ti-trash"></i> 画像を削除する
                  </button>
                  <button class="avatar-menu__item text-muted" @click="showAvatarMenu = false">
                    キャンセル
                  </button>
                </div>
              </div>
            </div>

            <div class="mb-3">
              <label class="form-label">名前 <span class="text-danger">*</span></label>
              <input v-model="form.name" type="text" class="form-control" placeholder="キャスト名" />
            </div>
            <div class="mb-3">
              <label class="form-label">年齢</label>
              <input v-model="form.age" type="number" class="form-control" min="0" placeholder="未設定" />
            </div>
            <div class="mb-3">
              <label class="form-label">HP URL</label>
              <input v-model="form.hp_url" type="url" class="form-control" placeholder="https://..." />
            </div>
            <div class="mb-3">
              <label class="form-label">紹介コメント（お客様表示用）</label>
              <textarea v-model="form.introduction" class="form-control" rows="2" placeholder="お客様マイページに表示される紹介文"></textarea>
            </div>
            <div class="mb-3">
              <label class="form-label">運営専用メモ</label>
              <textarea v-model="form.staff_memo" class="form-control" rows="2" placeholder="運営のみが閲覧可能なメモ"></textarea>
            </div>

            <hr class="my-3">
            <h6 class="mb-1">希望エリア</h6>
            <p class="small text-muted mb-3">第1希望から順に、エリア管理で作成済みのエリアだけを選びます。</p>
            <div v-for="rank in 5" :key="rank" class="mb-2">
              <label class="form-label small">第{{ rank }}希望</label>
              <select
                :value="preferredAreaAt(rank)"
                class="form-select"
                @change="updatePreferredArea(rank, $event.target.value)"
              >
                <option value="">未設定</option>
                <option v-for="area in areas" :key="area.id" :value="area.id" :disabled="form.preferred_area_ids.includes(area.id) && preferredAreaAt(rank) !== area.id">{{ area.name }}</option>
              </select>
            </div>

            <hr class="my-3">
            <h6 class="mb-3">運用設定</h6>
            <div class="mb-3">
              <label class="form-label">インターバル時間（分）</label>
              <input v-model.number="form.interval_minutes" type="number" class="form-control" min="0" step="5" />
              <small class="text-muted">予約と予約の間に確保する時間</small>
            </div>
            <div class="mb-3">
              <label class="form-label">コースバック率（%）</label>
              <input v-model.number="form.course_back_rate" type="number" class="form-control" min="0" max="100" />
            </div>
            <div class="mb-3">
              <label class="form-label">オプションバック率（%）</label>
              <input v-model.number="form.option_back_rate" type="number" class="form-control" min="0" max="100" />
              <small class="text-muted">100%にすると全額バックになります</small>
            </div>

            <hr class="my-3">
            <div class="d-flex align-items-center justify-content-between mb-2">
              <div>
                <h6 class="mb-0">固定雑費</h6>
                <small v-if="!editingId" class="text-muted">キャスト登録と同時に保存されます</small>
              </div>
              <div class="d-flex gap-2">
                  <button v-if="editingId" class="btn btn-outline-secondary btn-sm" @click="toggleExpenseHistory">
                    {{ showExpenseHistory ? '履歴を閉じる' : '履歴を見る' }}
                  </button>
                  <button class="btn btn-outline-primary btn-sm" @click="openExpenseCreate">
                    <i class="ti ti-plus"></i> 追加
                  </button>
              </div>
            </div>

              <div v-if="editingId && showExpenseHistory" class="border rounded p-2 mb-2 bg-light">
                <p class="small text-muted mb-2">以前の設定に戻すと、未提出・差戻しの精算に反映されます。提出済み・日給確定済みの金額は変わりません。戻した操作も履歴に残ります。</p>
                <div v-if="expenseHistoryError" class="alert alert-danger py-1 px-2 small mb-2">{{ expenseHistoryError }}</div>
                <div v-if="expenseHistoryLoading" class="text-center py-2">
                  <div class="spinner-border spinner-border-sm text-primary"></div>
                </div>
                <div v-else-if="!expenseHistory.length" class="text-muted small py-1">
                  履歴はありません
                </div>
                <div v-else class="vstack gap-2">
                  <div v-for="h in expenseHistory" :key="h.id" class="border rounded bg-white p-2">
                    <div class="d-flex flex-wrap justify-content-between gap-2">
                      <span class="fw-semibold text-break">{{ h.name }} · ¥{{ Number(h.amount).toLocaleString() }}</span>
                      <span class="small">{{ h.is_active ? '有効' : '無効' }}</span>
                    </div>
                    <div class="small text-muted text-break">{{ new Date(h.edited_at).toLocaleString('ja-JP') }} · {{ expenseActionLabel(h.action) }}</div>
                    <div class="small text-muted text-break">操作者：{{ h.edited_by_name || '-' }}</div>
                    <p v-if="h.memo" class="small text-break my-1">{{ h.memo }}</p>
                    <div class="mt-2">
                      <button v-if="canRestoreExpense(h)" type="button" class="btn btn-outline-primary btn-sm" :disabled="expenseRestoring || expenseSaving" @click="restoreExpense(h)">この設定に戻す</button>
                      <span v-else class="small text-muted">{{ h.template ? '現在と同じ設定' : '復元不可' }}</span>
                    </div>
                  </div>
                </div>
              </div>

              <div v-if="expenseTemplatesError" class="alert alert-danger py-1 px-2 small">{{ expenseTemplatesError }}</div>

              <div v-if="expenseTemplatesLoading" class="text-center py-2">
                <div class="spinner-border spinner-border-sm text-primary"></div>
              </div>
              <div v-else-if="!expenseTemplates.length" class="text-muted small py-1">
                固定雑費は登録されていません
              </div>
              <ul v-else class="list-group mb-0">
                <li
                  v-for="t in expenseTemplates"
                  :key="t.id"
                  class="list-group-item d-flex align-items-center justify-content-between"
                  :class="{ 'expense-inactive': !t.is_active }"
                >
                  <div class="flex-grow-1">
                    <div>
                      <strong>{{ t.name }}</strong> ¥{{ t.amount }}
                      <span v-if="!t.is_active" class="badge bg-secondary ms-1">無効</span>
                    </div>
                    <div v-if="t.memo" class="text-muted small">{{ t.memo }}</div>
                  </div>
                  <div class="text-nowrap">
                    <button class="btn btn-link btn-sm p-1" @click="openExpenseEdit(t)">
                      <i class="ti ti-edit"></i>
                    </button>
                    <button
                      v-if="editingId"
                      class="btn btn-link btn-sm p-1"
                      :class="t.is_active ? 'text-danger' : 'text-success'"
                      @click="onExpenseToggleActive(t)"
                    >
                      {{ t.is_active ? '無効化' : '有効化' }}
                    </button>
                    <button
                      v-else
                      class="btn btn-link btn-sm p-1 text-danger"
                      @click="removePendingExpense(t)"
                    >
                      削除
                    </button>
                  </div>
                </li>
              </ul>

              <!-- 固定雑費 追加/編集フォーム -->
              <div v-if="showExpenseForm" class="border rounded p-2 mt-2">
                <div class="mb-2">
                  <label class="form-label small mb-1">名称</label>
                  <input v-model="expenseForm.name" type="text" class="form-control form-control-sm" placeholder="例: 雑費" />
                </div>
                <div class="mb-2">
                  <label class="form-label small mb-1">金額</label>
                  <input v-model.number="expenseForm.amount" type="number" class="form-control form-control-sm" min="0" />
                </div>
                <div class="mb-2">
                  <label class="form-label small mb-1">メモ</label>
                  <input v-model="expenseForm.memo" type="text" class="form-control form-control-sm" placeholder="任意" />
                </div>
                <div class="d-flex justify-content-end gap-2">
                  <button class="btn btn-secondary btn-sm" @click="showExpenseForm = false">キャンセル</button>
                  <button
                    class="btn btn-primary btn-sm"
                    :disabled="expenseSaving || !expenseForm.name.trim()"
                    @click="onExpenseSave"
                  >
                    {{ expenseSaving ? '保存中...' : '保存' }}
                  </button>
                </div>
              </div>
          </div>
          <div class="modal-footer d-flex">
            <button v-if="editingId" class="btn btn-outline-danger me-auto" @click="onDelete({ id: editingId, name: form.name })">
              <i class="ti ti-trash"></i> 削除
            </button>
            <button class="btn btn-secondary" @click="showForm = false">キャンセル</button>
            <button class="btn btn-primary" :disabled="saving || uploading || !form.name.trim()" @click="onSave">
              {{ saving ? '保存中...' : '保存' }}
            </button>
          </div>
        </div>
      </div>
    </div>
  </LayoutOperator>
</template>

<style scoped>
.login-panel { padding: 16px; border: 1px solid var(--bs-border-color); border-radius: 12px; background: var(--bs-tertiary-bg, #f8fafc); }
.login-state { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; font-weight: 600; white-space: nowrap; }
.login-state::before { content: ''; width: 9px; height: 9px; border-radius: 50%; background: #2274de; }
.login-state.pending::before { background: #f5be18; }
.login-state.unregistered::before { background: #df4452; }
.avatar-overlay {
  position: absolute;
  bottom: 4px;
  right: 4px;
  width: 36px;
  height: 36px;
  border-radius: 50%;
  background: var(--rk-primary, #2A9D8F);
  color: #fff;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 18px;
}

.avatar-menu-overlay {
  position: fixed;
  inset: var(--staging-banner-height, 0px) 0 0 0;
  background: rgba(0,0,0,0.3);
  z-index: 1060;
  display: flex;
  align-items: flex-end;
  justify-content: center;
}

.avatar-menu {
  background: #fff;
  border-radius: 12px 12px 0 0;
  width: 100%;
  max-width: 400px;
  padding: 0.5rem 0;
}

.avatar-menu__item {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  width: 100%;
  padding: 0.875rem 1.25rem;
  border: none;
  background: none;
  font-size: 1rem;
  text-align: left;
  cursor: pointer;
}

.avatar-menu__item:hover {
  background: #f5f5f5;
}

.cast-table {
  table-layout: fixed;
  width: 100%;
  min-width: 780px;
}
.cast-table tr > :last-child {
  position: sticky;
  right: 0;
  background-color: var(--bs-body-bg, white);
  border-left: 1px solid var(--bs-border-color, #dee2e6);
  white-space: nowrap;
  padding-inline: 4px;
}
.cast-table tr > td:last-child button {
  min-height: 40px;
}
.cast-table th,
.cast-table td {
  vertical-align: middle;
}

.cast-name-cell {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.cast-memo-cell {
  overflow: hidden;
}

.cast-memo-text {
  display: block;
  width: 100%;
  max-width: 100%;
  text-align: left;
  border: none;
  background: transparent;
  color: #334155;
  font-size: 0.9rem;
  padding: 4px 0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  cursor: pointer;
  line-height: 1.4;
}
.cast-memo-text:hover {
  color: var(--rk-primary);
  text-decoration: underline;
}

.cast-memo-empty {
  border: 1px dashed #cbd5e1;
  background: transparent;
  color: #94a3b8;
  font-size: 0.8rem;
  padding: 3px 10px;
  border-radius: 4px;
  cursor: pointer;
  white-space: nowrap;
}
.cast-memo-empty:hover {
  background: #f8fafc;
  color: #64748b;
}

.expense-inactive {
  opacity: 0.55;
}
</style>
