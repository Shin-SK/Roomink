<script setup>
import { ref, onMounted } from 'vue'
import LayoutOperator from '../../components/LayoutOperator.vue'
import { api } from '../../api.js'
import { uploadToCloudinary } from '../../cloudinary.js'
import { generateTemporaryPassword } from '../../password.js'

const loading = ref(true)
const error = ref('')
const staffs = ref([])
const invitations = ref([])
const inviteUsername = ref('')
const inviteRole = ref('staff')
const inviting = ref(false)
const inviteMessage = ref('')
const accountEditable = ref(true)

async function loadInvitations() {
  try { invitations.value = (await api.getStoreInvitations()).results }
  catch (e) { error.value = e.message }
}

async function invite() {
  inviting.value = true
  error.value = ''
  inviteMessage.value = ''
  try {
    const result = await api.inviteToStore({ username: inviteUsername.value.trim(), role: inviteRole.value })
    inviteMessage.value = result.detail
    inviteUsername.value = ''
    await loadInvitations()
  } catch (e) { error.value = e.message }
  finally { inviting.value = false }
}

async function revoke(invitation) {
  if (!confirm('この招待を取り消しますか？')) return
  try { await api.revokeStoreInvitation(invitation.id); await loadInvitations() }
  catch (e) { error.value = e.message }
}

// Form
const showForm = ref(false)
const editingId = ref(null)
const grants = {
  view: '精算金額の閲覧', confirm: '当日の精算確定', collect: '回収金額の確認',
  adjust: '調整金の変更', pay: '直接支払いの記録', correct: '過去・確定済みの訂正',
}
const presets = { 権限なし: [], 受付: ['view', 'confirm'], 経理: Object.keys(grants) }
const form = ref(emptyForm())
const formError = ref('')
const saving = ref(false)
const uploading = ref(false)
const showPassword = ref(false)

function emptyForm() {
  return { username: '', password: '', email: '', role: 'staff', avatar_url: '', settlement_permissions: [] }
}

async function loadStaffs() {
  loading.value = true
  error.value = ''
  try {
    const data = await api.getStaffs()
    staffs.value = Array.isArray(data) ? data : []
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

onMounted(() => { loadStaffs(); loadInvitations() })

function openCreate() {
  accountEditable.value = true
  editingId.value = null
  form.value = emptyForm()
  formError.value = ''
  showPassword.value = false
  showForm.value = true
}

function openEdit(s) {
  accountEditable.value = s.account_editable !== false
  editingId.value = s.id
  form.value = {
    username: s.username,
    password: '',
    email: s.email || '',
    role: s.role,
    settlement_permissions: [...(s.settlement_permissions || [])],
    avatar_url: s.avatar_url || '',
  }
  formError.value = ''
  showPassword.value = false
  showForm.value = true
}

function generatePassword() {
  form.value.password = generateTemporaryPassword(14)
  showPassword.value = true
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
    document.getElementById('staff-avatar-file').click()
  }
}

function avatarChooseNew() {
  showAvatarMenu.value = false
  document.getElementById('staff-avatar-file').click()
}

function avatarRemove() {
  showAvatarMenu.value = false
  form.value.avatar_url = ''
}

async function onSave() {
  saving.value = true
  formError.value = ''
  try {
    if (editingId.value) {
      const payload = { settlement_permissions: form.value.settlement_permissions, email: form.value.email, role: form.value.role, avatar_url: form.value.avatar_url }
      if (!accountEditable.value) { delete payload.email; delete payload.avatar_url }
      if (form.value.password) payload.password = form.value.password
      await api.updateStaff(editingId.value, payload)
    } else {
      await api.createStaff({
        settlement_permissions: form.value.settlement_permissions,
        username: form.value.username,
        password: form.value.password,
        email: form.value.email,
        role: form.value.role,
        avatar_url: form.value.avatar_url,
      })
    }
    showForm.value = false
    await loadStaffs()
  } catch (e) {
    formError.value = e.message
  } finally {
    saving.value = false
  }
}

async function onDelete(s) {
  if (!confirm(`「${s.username}」のこの店舗への所属を解除しますか？他店舗の所属と本人のログインは維持されます。`)) return
  error.value = ''
  try {
    await api.deleteStaff(s.id)
    showForm.value = false
    await loadStaffs()
  } catch (e) {
    error.value = e.message
  }
}

const roleLabel = (role) => role === 'manager' ? 'マネージャー' : 'スタッフ'
</script>

<template>
  <LayoutOperator>
    <template #title>スタッフ管理</template>

    <div v-if="error" class="alert alert-danger">{{ error }}</div>

    <section class="card mb-4">
      <div class="card-body">
        <h2 class="h5">既存のスタッフをこの店舗へ招待</h2>
        <p class="small text-muted">相手が今使っているユーザー名を入力してください。本人が「所属店舗・招待」で承認すると参加できます。有効期限は7日間です。</p>
        <div v-if="inviteMessage" class="alert alert-info" role="status">{{ inviteMessage }}</div>
        <form class="d-flex flex-wrap gap-2" @submit.prevent="invite">
          <input v-model="inviteUsername" class="form-control flex-grow-1" style="flex-basis: 220px; width: auto"
            aria-label="招待するユーザー名" placeholder="既存のユーザー名" maxlength="150" required>
          <select v-model="inviteRole" class="form-select w-auto" aria-label="招待する権限">
            <option value="staff">スタッフ</option><option value="manager">マネージャー</option>
          </select>
          <button class="btn btn-primary" :disabled="inviting || !inviteUsername.trim()">{{ inviting ? '処理中...' : '招待する' }}</button>
        </form>
        <div v-for="invitation in invitations" :key="invitation.id" class="d-flex flex-wrap gap-2 align-items-center mt-3">
          <span class="text-break">{{ invitation.username }}（{{ roleLabel(invitation.role) }}）</span>
          <span class="small text-muted">承認待ち</span>
          <button class="btn btn-outline-secondary btn-sm ms-auto" @click="revoke(invitation)">招待を取り消す</button>
        </div>
      </div>
    </section>

    <div class="card mb-4">
      <div class="card-header d-flex align-items-center justify-content-between">
        <span><i class="ti ti-user-shield"></i> スタッフ一覧</span>
        <button class="btn btn-primary btn-sm" @click="openCreate">
          <i class="ti ti-plus text-white"></i> スタッフ追加
        </button>
      </div>
      <div class="card-body">
        <div v-if="loading" class="text-center py-3">
          <div class="spinner-border text-primary"></div>
        </div>

        <div v-else-if="!staffs.length" class="text-muted text-center py-3">
          スタッフが登録されていません
        </div>

        <div v-else class="table-responsive">
        <table class="table table-hover mb-0">
          <thead>
            <tr>
              <th style="width: 50px;"></th>
              <th>ユーザー名</th>
              <th>権限</th>
              <th style="width: 50px;"></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="s in staffs" :key="s.id">
              <td>
                <img
                  v-if="s.avatar_url"
                  :src="s.avatar_url"
                  :alt="s.username"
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
              <td>{{ s.username }}</td>
              <td><span class="badge" :class="s.role === 'manager' ? 'bg-warning text-dark' : 'bg-secondary'">{{ roleLabel(s.role) }}</span></td>
              <td>
                <button class="btn btn-link p-0" @click="openEdit(s)">
                  <i class="ti ti-edit" style="font-size: 1.25rem;"></i>
                </button>
              </td>
            </tr>
          </tbody>
        </table>
        </div>
      </div>
    </div>

    <!-- Form modal -->
    <div v-if="showForm" class="modal d-block" style="background: rgba(0,0,0,0.3);" @click.self="showForm = false">
      <div class="modal-dialog modal-dialog-scrollable">
        <div class="modal-content">
          <div class="modal-header">
            <h5 class="modal-title">{{ editingId ? 'スタッフ編集' : 'スタッフ追加' }}</h5>
            <button type="button" class="btn-close" @click="showForm = false"></button>
          </div>
          <div class="modal-body">
            <div v-if="formError" class="alert alert-danger">{{ formError }}</div>
            <p v-if="!accountEditable" class="alert alert-info small">このアカウントは他店舗でも利用されています。変更できるのは、この店舗での権限だけです。パスワードなどは本人が変更してください。</p>

            <div v-if="accountEditable" class="mb-3 text-center position-relative">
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
                id="staff-avatar-file"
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
              <label class="form-label">ユーザー名 <span class="text-danger">*</span></label>
              <input v-model="form.username" type="text" class="form-control" placeholder="ログイン用ユーザー名" :disabled="!!editingId" />
              <small v-if="editingId" class="text-muted">ユーザー名は変更できません</small>
            </div>

            <div class="mb-3">
              <label v-if="accountEditable" class="form-label">パスワード <span v-if="!editingId" class="text-danger">*</span></label>
              <div class="input-group">
                <input
                  v-model="form.password"
                  :type="showPassword ? 'text' : 'password'"
                  class="form-control"
                  :placeholder="editingId ? '変更する場合のみ入力' : '10文字以上'"
                  minlength="10"
                  autocomplete="new-password"
                  :disabled="!accountEditable"
                >
                <button type="button" class="btn btn-outline-secondary" @click="showPassword = !showPassword">
                  {{ showPassword ? '隠す' : '表示' }}
                </button>
              </div>
              <div class="d-flex justify-content-between align-items-center gap-2 mt-1">
                <small class="text-muted">10文字以上。大文字や記号は必須ではありません。</small>
                <button type="button" class="btn btn-link btn-sm p-0 text-nowrap" :disabled="!accountEditable" @click="generatePassword">
                  安全な仮パスワードを作る
                </button>
              </div>
            </div>

            <div class="mb-3">
              <label class="form-label">メールアドレス</label>
              <input v-model="form.email" type="email" class="form-control" placeholder="メールアドレス（任意）" :disabled="!accountEditable" />
            </div>

            <div class="mb-3">
              <label class="form-label">権限 <span class="text-danger">*</span></label>
              <select v-model="form.role" class="form-select" @change="form.settlement_permissions = []">
                <option value="staff">スタッフ</option>
                <option value="manager">マネージャー</option>
              </select>
            </div>
            <fieldset v-if="form.role === 'staff'" class="border rounded-3 p-3">
              <legend class="float-none w-auto px-1 fs-6 fw-bold">この店舗の精算権限</legend>
              <div class="d-flex flex-wrap gap-2 mb-3">
                <button v-for="(keys, label) in presets" :key="label" type="button"
                  class="btn btn-sm btn-outline-primary" @click="form.settlement_permissions = [...keys]">{{ label }}</button>
              </div>
              <label v-for="(label, key) in grants" :key="key" class="d-flex gap-2 mb-2">
                <input v-model="form.settlement_permissions" type="checkbox" class="form-check-input" :value="key"
                  :disabled="key !== 'view' && !form.settlement_permissions.includes('view')"
                  @change="key === 'view' && !$event.target.checked && (form.settlement_permissions = [])">
                {{ label }}
              </label>
              <div class="form-text">ひな型を選んでから個別に変更できます。閲覧を外すとすべて解除されます。</div>
            </fieldset>
            <p v-else class="small text-muted">マネージャーはすべての精算操作と権限管理ができます。</p>
          </div>
          <div class="modal-footer d-flex">
            <button v-if="editingId" class="btn btn-outline-danger me-auto" @click="onDelete({ id: editingId, username: form.username })">
              <i class="ti ti-trash"></i> この店舗の所属を解除
            </button>
            <button class="btn btn-secondary" @click="showForm = false">キャンセル</button>
            <button
              class="btn btn-primary"
              :disabled="saving || uploading || !form.username.trim() || (!editingId && !form.password)"
              @click="onSave"
            >
              {{ saving ? '保存中...' : '保存' }}
            </button>
          </div>
        </div>
      </div>
    </div>
  </LayoutOperator>
</template>

<style scoped>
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
</style>
