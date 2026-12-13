<script setup>
import { ref, onMounted } from 'vue'
import LayoutOperator from '../../components/LayoutOperator.vue'
import { api } from '../../api.js'
import { courseAllowsCast } from '../../utils/courseCastPolicy.js'

const loading = ref(true)
const error = ref('')
const courses = ref([])
const casts = ref([])

// Form
const showForm = ref(false)
const editingId = ref(null)
const form = ref(emptyForm())
const formError = ref('')
const saving = ref(false)

function emptyForm() {
  return { name: '', duration: 60, price: 0, excluded_cast_ids: [] }
}

async function loadCourses() {
  loading.value = true
  error.value = ''
  try {
    const [courseData, castData] = await Promise.all([api.getCourses(), api.getCasts()])
    courses.value = Array.isArray(courseData) ? courseData : []
    casts.value = Array.isArray(castData) ? castData.filter(c => !c.is_booking_queue) : []
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

onMounted(() => loadCourses())

function openCreate() {
  editingId.value = null
  form.value = emptyForm()
  formError.value = ''
  showForm.value = true
}

function openEdit(c) {
  editingId.value = c.id
  form.value = { name: c.name, duration: c.duration, price: c.price, excluded_cast_ids: excludedCasts(c).map(cast => cast.id) }
  formError.value = ''
  showForm.value = true
}

function excludedCasts(course) {
  return casts.value.filter(cast => !courseAllowsCast(course, cast.id))
}

async function onSave() {
  saving.value = true
  formError.value = ''
  try {
    const payload = { ...form.value }
    if (editingId.value) {
      await api.updateCourse(editingId.value, payload)
    } else {
      await api.createCourse(payload)
    }
    showForm.value = false
    await loadCourses()
  } catch (e) {
    formError.value = e.message
  } finally {
    saving.value = false
  }
}

async function onDelete(c) {
  if (!confirm(`「${c.name}」を削除しますか？`)) return
  error.value = ''
  try {
    await api.deleteCourse(c.id)
    await loadCourses()
  } catch (e) {
    error.value = e.message
  }
}
</script>

<template>
  <LayoutOperator>
    <template #title>コース管理</template>

    <div v-if="error" class="alert alert-danger">{{ error }}</div>

    <div class="card mb-4">
      <div class="card-header d-flex align-items-center justify-content-between">
        <span><i class="ti ti-list"></i> コース一覧</span>
        <button class="btn btn-primary btn-sm" @click="openCreate">
          <i class="ti ti-plus text-white"></i> コース追加
        </button>
      </div>
      <div class="card-body">
        <div v-if="loading" class="text-center py-3">
          <div class="spinner-border text-primary"></div>
        </div>

        <div v-else-if="!courses.length" class="text-muted text-center py-3">
          コースが登録されていません
        </div>

        <table v-else class="table table-hover mb-0">
          <thead>
            <tr>
              <th>名前</th>
              <th style="width: 100px;">時間(分)</th>
              <th style="width: 120px;">料金</th>
              <th>対象外キャスト</th>
              <th style="width: 50px;"></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="c in courses" :key="c.id">
              <td>{{ c.name }}</td>
              <td>{{ c.duration }}</td>
              <td>{{ c.price.toLocaleString() }}円</td>
              <td>
                <span v-if="!excludedCasts(c).length" class="text-muted">なし（全員対象）</span>
                <span v-else>{{ excludedCasts(c).map(cast => cast.name).join('、') }}</span>
              </td>
              <td>
                <button class="btn btn-link p-0" @click="openEdit(c)">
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
            <h5 class="modal-title">{{ editingId ? 'コース編集' : 'コース追加' }}</h5>
            <button type="button" class="btn-close" @click="showForm = false"></button>
          </div>
          <div class="modal-body">
            <div v-if="formError" class="alert alert-danger">{{ formError }}</div>

            <div class="mb-3">
              <label class="form-label">名前 <span class="text-danger">*</span></label>
              <input v-model="form.name" type="text" class="form-control" placeholder="コース名" />
            </div>
            <div class="mb-3">
              <label class="form-label">時間(分) <span class="text-danger">*</span></label>
              <input v-model.number="form.duration" type="number" class="form-control" min="1" />
            </div>
            <div class="mb-3">
              <label class="form-label">料金 <span class="text-danger">*</span></label>
              <input v-model.number="form.price" type="number" class="form-control" min="0" />
            </div>
            <div class="mb-3">
              <label class="form-label">対象外キャスト <small class="text-muted">（未選択なら全員対象）</small></label>
              <div class="d-flex flex-wrap gap-2">
                <label v-for="c in casts" :key="c.id" class="form-check">
                  <input type="checkbox" class="form-check-input" v-model="form.excluded_cast_ids" :value="c.id" />
                  {{ c.name }}
                </label>
              </div>
              <small v-if="form.excluded_cast_ids.length" class="text-muted mt-1 d-block">
                {{ form.excluded_cast_ids.length }}名を対象外に設定
              </small>
            </div>
          </div>
          <div class="modal-footer d-flex">
            <button v-if="editingId" class="btn btn-outline-danger me-auto" @click="onDelete({ id: editingId, name: form.name })">
              <i class="ti ti-trash"></i> 削除
            </button>
            <button class="btn btn-secondary" @click="showForm = false">キャンセル</button>
            <button class="btn btn-primary" :disabled="saving || !form.name.trim()" @click="onSave">
              {{ saving ? '保存中...' : '保存' }}
            </button>
          </div>
        </div>
      </div>
    </div>
  </LayoutOperator>
</template>
