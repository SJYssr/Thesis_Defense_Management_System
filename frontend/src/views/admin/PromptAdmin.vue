<script setup lang="ts">
import RecordTable from '@/components/RecordTable.vue'
import { Search, Tickets } from '@element-plus/icons-vue'
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import request from '@/api/request'
import { formatDateTime } from '@/utils/datetime'

interface PromptRow {
  code: string
  name: string
  description: string
  untrusted: boolean
  output_contract?: string
  disabled_system_prompt: string | null
  customized: boolean
  enabled: boolean
  version: number
  updated_at: string | null
  system_prompt: string
  source: 'DB' | 'BUILT_IN'
}

interface PromptVersion {
  version: number
  action: string
  system_prompt: string | null
  operator_id: number | null
  created_at: string | null
}

const rows = ref<PromptRow[]>([])
const loading = ref(false)

const keyword = ref('')
const source = ref('')
const state = ref('')
const visibleRows = computed(() => {
  const term = keyword.value.trim().toLowerCase()
  return rows.value.filter(row => {
    const status = row.enabled ? 'enabled' : row.customized ? 'disabled' : 'default'
    return (!term || row.name.toLowerCase().includes(term) || row.code.toLowerCase().includes(term))
      && (!source.value || row.source === source.value)
      && (!state.value || status === state.value)
  })
})
function resetFilters() {
  keyword.value = source.value = state.value = ''
}

const editVisible = ref(false)
const editing = ref<PromptRow | null>(null)
const editContent = ref('')
const saving = ref(false)
const editingDisabled = computed(() => editing.value?.customized && !editing.value.enabled)
const pending = ref('')

const historyVisible = ref(false)
const historyCode = ref('')
const historyRows = ref<PromptVersion[]>([])
const historyLoading = ref(false)

const ACTION_LABELS: Record<string, string> = { UPDATE: '修改', RESET: '重置', STATUS: '启停' }

async function load() {
  loading.value = true
  try {
    rows.value = (await request.get('/admin/ai-prompts')).data
  } finally {
    loading.value = false
  }
}

function openEdit(row: PromptRow) {
  editing.value = row
  if (row.customized && !row.enabled && row.disabled_system_prompt == null) {
    ElMessage.warning('未能读取停用中的模板，请刷新后重试')
    return
  }
  editContent.value = row.disabled_system_prompt ?? row.system_prompt
  editVisible.value = true
}

async function saveEdit() {
  if (!editing.value || saving.value) return
  const content = editContent.value.trim()
  if (content.length < 20) {
    ElMessage.warning('提示词至少需要 20 个字符')
    return
  }
  saving.value = true
  try {
    await request.put(`/admin/ai-prompts/${editing.value.code}`, { system_prompt: content })
    ElMessage.success(editingDisabled.value ? '已保存，自定义模板仍处于停用状态' : '提示词已保存并生效')
    editVisible.value = false
    await load()
  } finally {
    saving.value = false
  }
}

async function update(row: PromptRow, action: 'status' | 'reset', enabled?: boolean) {
  if (pending.value) return
  pending.value = row.code
  try {
    await request.post(`/admin/ai-prompts/${row.code}/${action}`, action === 'status' ? { enabled } : undefined)
    ElMessage.success(action === 'reset' ? '已恢复默认内容' : enabled ? '已启用自定义模板' : '已停用，当前使用内置模板')
    await load()
  } finally {
    pending.value = ''
  }
}

async function resetPrompt(row: PromptRow) {
  const confirmed = await ElMessageBox.confirm(
    `将「${row.name}」的内容恢复为系统内置默认？当前自定义内容会保留在版本历史中。`, '恢复默认',
    { type: 'warning', confirmButtonText: '恢复默认', cancelButtonText: '取消' },
  ).then(() => true, () => false)
  if (confirmed) await update(row, 'reset')
}

async function openHistory(row: PromptRow) {
  historyCode.value = row.code
  historyRows.value = []
  historyVisible.value = true
  historyLoading.value = true
  try {
    const { data } = await request.get(`/admin/ai-prompts/${row.code}/versions`)
    if (historyCode.value === row.code) historyRows.value = data
  } finally {
    if (historyCode.value === row.code) historyLoading.value = false
  }
}

function fmtTime(t: string | null) {
  return formatDateTime(t, '-')
}

onMounted(load)
</script>

<template>
  <div class="prompt-page">
    <header class="workspace-heading has-actions">
      <div>
        <h1>提示词配置</h1>
        <p>管理各场景的系统提示词，每次保存都会记录新版本。</p>
      </div>
      <div class="workspace-actions">
        <el-button :icon="Tickets" @click="$router.push('/admin/ai-logs')">查看调用日志</el-button>
      </div>
    </header>

    <div class="table-card">
      <el-alert type="info" :closable="false" show-icon class="tip"
        title="安全声明由系统自动追加，无法在模板中修改。停用自定义模板后，系统使用内置版本。" />
      <div class="record-tools">
        <el-input v-model="keyword" clearable :prefix-icon="Search" aria-label="搜索场景名称或代码" placeholder="搜索场景名称或代码" />
        <el-select v-model="source" clearable placeholder="全部来源" aria-label="当前来源">
          <el-option label="内置" value="BUILT_IN" />
          <el-option label="自定义" value="DB" />
        </el-select>
        <el-select v-model="state" clearable placeholder="全部状态" aria-label="自定义状态">
          <el-option label="未配置" value="default" />
          <el-option label="已启用" value="enabled" />
          <el-option label="已停用" value="disabled" />
        </el-select>
        <el-button link @click="resetFilters">重置</el-button>
        <span class="tool-end">共 {{ visibleRows.length }} 个场景</span>
      </div>
      <RecordTable label="场景模板" :rows="visibleRows" row-key="code" :loading="loading" empty="暂无符合条件的场景"
        :columns="[
          { field: 'scene', label: '使用场景', width: '24%', placement: 'title' },
          { field: 'description', label: '作用', placement: 'wide' },
          { field: 'source', label: '当前来源', width: '10%', placement: 'status' },
          { field: 'enabled', label: '启用自定义', width: '11%' },
          { field: 'version', label: '版本与更新', width: '14%' },
          { field: 'actions', label: '操作', width: '17%', placement: 'actions' },
        ]">
        <template #scene="{ row }">
          {{ row.name }}
          <small class="scene-code">{{ row.code }}</small>
        </template>
        <template #description="{ row }">
          {{ row.description }}
          <el-tag v-if="row.untrusted" size="small" type="info" class="safe-tag">安全声明</el-tag>
        </template>
        <template #source="{ row }">
          <el-tag :type="row.source === 'DB' ? 'primary' : 'info'" size="small">
            {{ row.source === 'DB' ? '自定义' : '内置' }}
          </el-tag>
        </template>
        <template #enabled="{ row }">
          <el-switch v-if="row.customized" :model-value="row.enabled" :disabled="!!pending" :loading="pending === row.code"
            :aria-label="'启用' + row.name + '自定义模板'" @change="update(row, 'status', Boolean($event))" />
          <span v-else class="muted">未配置</span>
        </template>
        <template #version="{ row }">
          <template v-if="row.customized">v{{ row.version }}<small class="version-time">{{ fmtTime(row.updated_at) }}</small></template>
          <span v-else>—</span>
        </template>
        <template #actions="{ row }">
          <el-button link type="primary" :disabled="!!pending" @click="openEdit(row)">配置</el-button>
          <el-button link type="primary" @click="openHistory(row)">历史</el-button>
          <el-button v-if="row.customized" link type="danger" :disabled="!!pending" @click="resetPrompt(row)">恢复默认</el-button>
        </template>
      </RecordTable>
    </div>

    <el-dialog v-model="editVisible" :title="`配置提示词 · ${editing?.name || ''}`" width="720px" top="6vh">
      <el-alert type="warning" :closable="false" show-icon class="dialog-tip"
        :title="`场景说明：${editing?.description || ''}`"
        :description="editing?.untrusted
          ? '该场景运行时会自动追加防注入安全声明（不可通过编辑移除）。'
          : '该场景不涉及检索上下文，无附加安全声明。'" />
      <details v-if="editing?.output_contract" :key="editing.code" class="output-contract">
        <summary>系统会自动附加以下输出要求，优先于模板中的格式说明</summary>
        <pre>{{ editing.output_contract }}</pre>
      </details>
      <p v-if="editingDisabled" class="paused">此模板已停用。保存后仍使用内置版本，需单独开启自定义模板。</p>
      <el-input aria-label="系统提示词" v-model="editContent" type="textarea" :rows="14" maxlength="8000" show-word-limit
        class="prompt-input" spellcheck="false" />
      <div class="length-hint">{{ editContent.trim().length }} / 20~8000 字符</div>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" :disabled="editContent.trim() === (editing?.disabled_system_prompt ?? editing?.system_prompt)?.trim()" @click="saveEdit">{{ editingDisabled ? '保存修改' : '保存并生效' }}</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="historyVisible" :title="`版本历史 · ${historyCode}`" width="680px" top="8vh">
      <div v-loading="historyLoading" class="history-list">
        <el-empty v-if="!historyLoading && !historyRows.length" description="暂无版本记录" />
        <div v-for="(v, i) in historyRows" :key="i" class="history-item">
          <div class="history-head">
            <el-tag size="small" :type="v.action === 'RESET' ? 'warning' : v.action === 'STATUS' ? 'info' : 'primary'"
              effect="plain">{{ ACTION_LABELS[v.action] || v.action }}</el-tag>
            <span class="history-version">v{{ v.version }}</span>
            <span class="history-time">{{ fmtTime(v.created_at) }}</span>
          </div>
          <el-collapse class="history-collapse">
            <el-collapse-item title="内容快照">
              <pre class="history-content">{{ v.system_prompt || '(空)' }}</pre>
            </el-collapse-item>
          </el-collapse>
        </div>
      </div>
      <template #footer>
        <el-button @click="historyVisible = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.tip { margin-bottom: 20px; background: var(--gx-wash); --el-alert-text-color: var(--gx-link); }
.tool-end, .version-time, .muted { font-size: 12px; color: var(--gx-text-sub); }
.version-time { display: block; font-variant-numeric: tabular-nums; }
.safe-tag { margin-left: 6px; }
.paused { color: var(--gx-warning); margin-bottom: 12px; }
.scene-code { font: 11px/1.55 var(--gx-mono); margin-top: 2px; }
.prompt-page :deep(.el-dialog__title) { overflow-wrap: anywhere; }
.dialog-tip { margin-bottom: 14px; }
.output-contract { margin-bottom: 14px; color: var(--el-text-color-regular); font-size: 13px; }
.output-contract summary { cursor: pointer; line-height: 1.6; color: var(--el-color-primary); }
.output-contract pre {
  font: inherit; line-height: 1.7; white-space: pre-wrap; overflow-wrap: anywhere;
  margin: 8px 0 0; padding: 10px 14px; border-radius: 6px; background: var(--el-fill-color-light);
}
.prompt-input :deep(textarea) { font-family: var(--gx-mono); font-size: 12.5px; line-height: 1.7; }
.length-hint { text-align: right; font-size: 12px; color: var(--gx-text-sub); margin-top: 6px; }
.history-list { max-height: 56vh; overflow-y: auto; }
.history-item { border-bottom: 1px dashed #e6ebf2; padding: 10px 2px; }
.history-head { display: flex; align-items: center; gap: 10px; }
.history-version { font-weight: 600; font-size: 13px; color: var(--gx-text-main); }
.history-time { font-size: 12px; color: var(--gx-text-sub); }
.history-collapse { border: none; margin-top: 6px; }
.history-content { white-space: pre-wrap; word-break: break-all; font-size: 12px; color: #5a6a80;
  background: var(--gx-surface-subtle); border-radius: 6px; padding: 10px; margin: 0; max-height: 200px; overflow-y: auto; }
@media (max-width: 700px) {
  .prompt-page :deep(.el-dialog) { width: 94% !important; }
}
</style>
