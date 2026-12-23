<script setup lang="ts">
import StageTimeline from '@/components/StageTimeline.vue'
import { Plus } from '@element-plus/icons-vue'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import request from '@/api/request'
import type { ApiEnvelope, PageResult } from '@/types/api'

interface Schedule {
  id: number
  academic_year: string
  is_active: boolean
  [key: string]: unknown
}

const STAGES = [
  { key: 'selection', label: '选题' },
  { key: 'opening', label: '开题' },
  { key: 'midterm', label: '中期' },
  { key: 'final', label: '终期' },
  { key: 'material', label: '毕业材料' },
]

const rows = ref<Schedule[]>([])
const loading = ref(false)
const saving = ref(false)
const dialogVisible = ref(false)
const compactEditor = ref(false)
watch(dialogVisible, visible => {
  if (visible) compactEditor.value = window.matchMedia('(max-width: 640px)').matches
})
const editingId = ref<number | null>(null)
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)

const form = reactive({
  academic_year: '',
  is_active: false,
  windows: {} as Record<string, string | null>,
})

const selectedId = ref<number>()
const selected = computed(() => rows.value.find(row => row.id === selectedId.value)
  || rows.value.find(row => row.is_active) || rows.value[0])
const periods = computed(() => STAGES.map(stage => ({
  label: stage.label,
  start: selected.value?.[`${stage.key}_start`] as string || null,
  end: selected.value?.[`${stage.key}_end`] as string || null,
})))

function emptyWindows() {
  const w: Record<string, string | null> = {}
  for (const s of STAGES) {
    w[`${s.key}_start`] = null
    w[`${s.key}_end`] = null
  }
  return w
}

let sequence = 0
async function load() {
  const current = ++sequence
  loading.value = true
  try {
    // P7-A: GET /admin/academic-schedules 已改为分页对象 {items,page,page_size,total}
    const res = await request.get<unknown, ApiEnvelope<PageResult<Schedule>>>('/admin/academic-schedules', {
      params: { page: page.value, page_size: pageSize.value },
    })
    if (current !== sequence) return
    const payload = res?.data
    rows.value = payload?.items ?? []
    total.value = payload?.total ?? rows.value.length
  } finally {
    if (current === sequence) loading.value = false
  }
}

function openCreate() {
  editingId.value = null
  form.academic_year = ''
  form.is_active = rows.value.length === 0
  form.windows = emptyWindows()
  dialogVisible.value = true
}

function openEdit(row: Schedule) {
  editingId.value = row.id
  form.academic_year = row.academic_year
  form.is_active = row.is_active
  const w: Record<string, string | null> = {}
  for (const s of STAGES) {
    w[`${s.key}_start`] = (row[`${s.key}_start`] as string) || null
    w[`${s.key}_end`] = (row[`${s.key}_end`] as string) || null
  }
  form.windows = w
  dialogVisible.value = true
}

async function save() {
  if (!form.academic_year.trim()) {
    ElMessage.warning('请填写学年，如 2025-2026')
    return
  }
  if (saving.value) return
  for (const stage of STAGES) {
    const start = form.windows[`${stage.key}_start`]
    const end = form.windows[`${stage.key}_end`]
    if (start && end && Date.parse(start) >= Date.parse(end)) {
      ElMessage.warning(`${stage.label}的开始时间必须早于结束时间`)
      return
    }
  }
  saving.value = true
  try {
    const payload = {
      academic_year: form.academic_year.trim(),
      is_active: form.is_active,
      // 更新接口只覆盖传入的键，清空时间需要明确提交 null。
      windows: Object.fromEntries(Object.entries(form.windows).map(([key, value]) => [key, value || null])),
    }
    if (editingId.value === null) {
      await request.post('/admin/academic-schedules', payload)
      ElMessage.success('学年配置已创建')
    } else {
      await request.put(`/admin/academic-schedules/${editingId.value}`, payload)
      ElMessage.success('学年配置已更新')
    }
    dialogVisible.value = false
    await load()
    selectedId.value = rows.value.find(row => row.academic_year === payload.academic_year)?.id
  } finally {
    saving.value = false
  }
}

async function activate(row: Schedule) {
  if (row.is_active) return
  const confirmed = await ElMessageBox.confirm(
    `激活学年 ${row.academic_year} 后，其他学年将自动停用。选题时间和逾期风险判断立即按新学年执行。`,
    '切换激活学年', { confirmButtonText: '激活', cancelButtonText: '取消', type: 'warning' })
    .then(() => true, () => false)
  if (!confirmed) return
  await request.put(`/admin/academic-schedules/${row.id}`, {
    academic_year: row.academic_year,
    is_active: true,
    windows: Object.fromEntries(
      STAGES.flatMap(s => [`${s.key}_start`, `${s.key}_end`])
        .map(k => [k, (row[k] as string) || null] as [string, string | null])
        .filter(([, v]) => v !== null)
    ),
  })
  ElMessage.success(`学年 ${row.academic_year} 已激活`)
  await load()
}

watch(pageSize, () => {
  if (page.value !== 1) page.value = 1
  else load()
})
watch(page, () => { load() })
onMounted(load)
</script>

<template>
  <div class="schedule-page">
    <header class="workspace-heading has-actions">
      <div>
        <h1>学年与阶段时间</h1>
        <p>当前生效学年用于选题窗口、阶段期限和逾期风险判断。</p>
      </div>
      <div class="workspace-actions">
        <el-button type="primary" :icon="Plus" @click="openCreate">新建学年</el-button>
      </div>
    </header>

    <section v-loading="loading" class="table-card">
      <el-empty v-if="!selected" description="暂无学年配置，点击右上角新建" />
      <template v-else>
        <div class="year-actions">
          <el-select :model-value="selected.id" aria-label="查看学年" @change="selectedId = $event">
            <el-option v-for="year in rows" :key="year.id" :value="year.id" :label="year.academic_year + ' 学年'">
              {{ year.academic_year }} 学年 {{ year.is_active ? ' · 生效中' : '' }}
            </el-option>
          </el-select>
          <el-tag :type="selected.is_active ? 'success' : 'info'">{{ selected.is_active ? '生效中' : '已停用' }}</el-tag>
          <div class="workspace-actions">
            <el-button @click="openEdit(selected)">编辑阶段时间</el-button>
            <el-button v-if="!selected.is_active" type="primary" @click="activate(selected)">激活学年</el-button>
          </div>
        </div>
        <StageTimeline :stages="periods" />
      </template>
      <div class="pagination-bar">
        <span>共 {{ total }} 个学年</span>
        <el-pagination v-if="total > 10" v-model:current-page="page" v-model:page-size="pageSize" :total="total"
          :page-sizes="[10, 20, 50]" layout="sizes, prev, pager, next" :pager-count="5" />
      </div>
    </section>

    <el-dialog v-model="dialogVisible" :title="editingId === null ? '新建学年配置' : `编辑学年 ${form.academic_year}`"
      width="min(660px, 96vw)" destroy-on-close>
      <el-form class="schedule-form" label-position="top">
        <el-form-item label="学年" required>
          <el-input v-model="form.academic_year" placeholder="如 2025-2026" maxlength="32" style="max-width: 260px" />
          <div v-if="editingId !== null" class="field-hint">已有业务记录的学年保留原名称，换届请新建学年配置。</div>
        </el-form-item>
        <el-form-item label="激活（立即生效）">
          <el-switch v-model="form.is_active" active-text="激活" inactive-text="停用" />
          <div class="field-hint">激活后其他学年自动停用，选题提交将按本学年的时间窗口校验。</div>
        </el-form-item>
        <div v-for="stage in STAGES" :key="stage.key" class="window">
          <strong>{{ stage.label }}</strong>
          <template v-for="field in ['start', 'end']" :key="field">
            <label v-if="compactEditor">
              {{ field === 'start' ? '开始' : '结束' }}
              <input v-model="form.windows[stage.key + '_' + field]" type="datetime-local" step="1"
                     :aria-label="stage.label + (field === 'start' ? '开始时间' : '结束时间')" />
            </label>
            <el-date-picker v-else v-model="form.windows[stage.key + '_' + field]"
              type="datetime" format="YYYY-MM-DD HH:mm:ss" value-format="YYYY-MM-DDTHH:mm:ss"
              :placeholder="field === 'start' ? '开始时间' : '结束时间'"
              :aria-label="stage.label + (field === 'start' ? '开始时间' : '结束时间')" />
          </template>
        </div>
        <div class="field-hint">清空起始或结束时间后，该阶段对应的时间限制会解除。</div>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.year-actions, .pagination-bar { display: flex; flex-wrap: wrap; gap: 14px; align-items: center; }
.year-actions { margin-bottom: 22px; }
.year-actions .el-select { width: 200px; max-width: 100%; }
.year-actions .workspace-actions { margin-left: auto; }
.pagination-bar { justify-content: space-between; padding-top: 14px; font-size: 13px; color: var(--gx-text-sub); }
.field-hint { width: 100%; color: var(--gx-text-sub); font-size: 12px; line-height: 1.6; margin-top: 6px; }
.window { display: grid; grid-template-columns: 76px repeat(2, minmax(0, 1fr)); align-items: center; gap: 12px; margin-bottom: 14px; }
.window :deep(.el-date-editor) { width: 100%; min-width: 0; }
.window label { display: grid; grid-template-columns: 34px minmax(0, 1fr); gap: 6px; align-items: center; font-size: 13px; color: var(--gx-text-body); }
.window input { width: 100%; min-width: 0; box-sizing: border-box; appearance: none; font: 13px var(--gx-font); border-radius: 9px; border: 1px solid var(--gx-border-strong); background: white; padding: 8px 5px; height: 40px; color: var(--gx-text-main); }
.window strong { font-size: 14px; color: var(--gx-text-main); font-weight: 550; }
@media (max-width: 640px) {
  .year-actions { gap: 12px 8px; }
  .year-actions .workspace-actions { margin: 0; }
  .year-actions .el-select { width: 177px; }
  .window { grid-template-columns: 1fr; gap: 6px; }
}
</style>
