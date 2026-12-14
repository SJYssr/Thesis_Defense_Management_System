<template>
  <div class="tb-page">
    <header class="page-head">
      <div>
        <h1>毕业设计任务书管理</h1>
        <p>为已确定题目的指导学生起草、下发《毕业设计（论文）任务书》并跟踪签收状态</p>
      </div>
      <div class="head-filters">
        <el-input v-model="query.keyword" placeholder="搜索学生姓名 / 学号 / 题目" clearable style="width: 240px" @keyup.enter="onSearch" />
        <el-select v-model="query.status" placeholder="全部状态" clearable style="width: 140px" @change="onSearch">
          <el-option label="待起草" value="NOT_CREATED" />
          <el-option label="草稿" value="DRAFT" />
          <el-option label="已下发待签收" value="ISSUED" />
          <el-option label="学生已签收" value="ACKNOWLEDGED" />
        </el-select>
        <el-button type="primary" @click="onSearch">查询</el-button>
      </div>
    </header>

    <div class="table-card">
      <el-table v-loading="loading" :data="rows" empty-text="暂无已确定题目的指导学生">
        <el-table-column label="学生" min-width="130">
          <template #default="{ row }">
            <div class="cell-stack">
              <strong>{{ row.student_name || '—' }}</strong>
              <small>{{ row.student_no || '' }}</small>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="专业" min-width="130">
          <template #default="{ row }">{{ row.major_name || '—' }}</template>
        </el-table-column>
        <el-table-column label="题目名称" min-width="240">
          <template #default="{ row }"><span class="wrap-text">{{ row.topic_title || '—' }}</span></template>
        </el-table-column>
        <el-table-column label="状态" width="120" align="center">
          <template #default="{ row }">
            <span class="status-tag" :class="statusClass(row.status)">{{ row.status_cn }}</span>
          </template>
        </el-table-column>
        <el-table-column label="下发时间" width="158" align="center">
          <template #default="{ row }">{{ formatDateTime(row.issued_at) }}</template>
        </el-table-column>
        <el-table-column label="签收时间" width="158" align="center">
          <template #default="{ row }">{{ formatDateTime(row.acknowledged_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="210" align="center">
          <template #default="{ row }">
            <el-button
              v-if="row.status === 'NOT_CREATED' || row.status === 'DRAFT'"
              link type="primary" size="small"
              @click="openEditor(row)"
            >{{ row.status === 'NOT_CREATED' ? '起草任务书' : '编辑/下发' }}</el-button>
            <el-button v-else link type="primary" size="small" @click="openEditor(row)">查看</el-button>
            <el-button v-if="row.status === 'ISSUED'" link type="warning" size="small" @click="onRevise(row)">撤回修改</el-button>
            <el-button v-if="row.id" link type="primary" size="small" @click="onExport(row)">导出Word</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pagination-bar">
        <span class="page-total">共 {{ total }} 名学生</span>
        <el-pagination
          v-model:current-page="page" :page-size="pageSize" :total="total"
          background layout="prev, pager, next" @current-change="load"
        />
      </div>
    </div>

    <el-drawer
      v-model="drawerVisible"
      :title="`${current?.student_name || ''} · 毕业设计任务书`"
      size="min(680px, 98vw)"
      :show-close="!saving" :close-on-click-modal="false" :close-on-press-escape="!saving"
      append-to-body
      destroy-on-close
    >
      <div v-if="current" class="drawer-body">
        <el-descriptions :column="2" border size="small" class="meta-desc">
          <el-descriptions-item label="学生">{{ current.student_name }}（{{ current.student_no }}）</el-descriptions-item>
          <el-descriptions-item label="当前状态">{{ current.status_cn }}</el-descriptions-item>
          <el-descriptions-item label="课题名称" :span="2">{{ current.topic_title }}</el-descriptions-item>
          <el-descriptions-item v-if="current.student_ack_note" label="学生签收备注" :span="2">{{ current.student_ack_note }}</el-descriptions-item>
        </el-descriptions>

        <el-alert v-if="stale" type="warning" :closable="false" title="任务书有新版本，已保留本窗口的输入。请先复制需要的内容，再重新载入。">
          <el-button size="small" plain @click="openEditor(current)">重新载入最新内容</el-button>
        </el-alert>
        <AiSuggestion
          v-if="drawerVisible && isEditable && !saving && !stale"
          scene="task_book_draft" title="任务书草稿" @stale="stale = true"
          :payload="{ cycle_id: current.cycle_id, expected_version: current.version_key }" :auto="autoDraft" :delay="1200"
          hint="草稿已有主要内容，可按需重新生成建议。"
          v-slot="{ result, apply }"
        >
          <p class="suggestion-text">{{ result.main_tasks }}</p>
          <details class="draft-preview">
            <summary>查看基本要求、进度表与参考资料</summary>
            <p class="suggestion-text">{{ result.basic_requirements }}</p>
            <ol>
              <li v-for="row in result.schedule_items" :key="row.seq">{{ row.date_range }} · {{ row.tasks }}</li>
            </ol>
            <p class="suggestion-text">{{ result.reference_materials }}</p>
          </details>
          <el-button v-if="mergeDraft(result)" size="small" type="primary" plain
                     @click="apply(() => adoptDraft(result))">
            {{ current.status === 'NOT_CREATED' ? '采用草稿，保留手写内容' : '仅填入空白栏目' }}
          </el-button>
          <span>请核实周次和参考资料，再保存或下发。</span>
        </AiSuggestion>
        <div v-if="undoDraft" class="draft-undo">
          已填入建议，继续编辑后将无法撤销。
          <el-button link type="primary" size="small" @click="restoreDraft">撤销填入</el-button>
        </div>

        <el-form label-position="top" class="tb-form">
          <el-form-item label="一、研究（设计）目的与任务（必填）">
            <el-input v-model="editForm.main_tasks" type="textarea" :rows="6" :disabled="!isEditable || saving" placeholder="建议按「一、研究目的」+「二、研究任务（系统需求分析、系统设计、功能开发与实现、系统测试与优化）」撰写" />
          </el-form-item>
          <el-form-item label="二、基本要求（必填）">
            <el-input v-model="editForm.basic_requirements" type="textarea" :rows="5" :disabled="!isEditable || saving" placeholder="建议涵盖：调查研究、技术与方法、设计技术要求、原始资料（数据）及注意事项" />
          </el-form-item>
          <el-form-item>
            <template #label>
              <div class="sched-head">
                <span>三、进度安排（校标 9 阶段结构化表格）</span>
                <div v-if="isEditable" class="sched-btns">
                  <el-button link type="primary" size="small" @click="applyDefaultSchedule">套用校标 9 阶段模板</el-button>
                  <el-button link type="primary" size="small" @click="addScheduleRow">+ 添加阶段</el-button>
                </div>
              </div>
            </template>
            <el-table :data="scheduleItems" size="small" border class="sched-table">
              <el-table-column label="序号" width="54" align="center">
                <template #default="{ $index }">{{ $index + 1 }}</template>
              </el-table-column>
              <el-table-column label="起止日期" width="165">
                <template #default="{ row }">
                  <el-input v-model="row.date_range" size="small" :disabled="!isEditable || saving" placeholder="如：2025年10月20日-10月26日" />
                </template>
              </el-table-column>
              <el-table-column label="主要任务" min-width="260">
                <template #default="{ row }">
                  <el-input v-model="row.tasks" type="textarea" :rows="2" size="small" :disabled="!isEditable || saving" placeholder="分条填写该阶段主要任务" />
                </template>
              </el-table-column>
              <el-table-column v-if="isEditable" label="操作" width="56" align="center">
                <template #default="{ $index }">
                  <el-button link type="danger" size="small" :disabled="scheduleItems.length <= 1" @click="removeScheduleRow($index)">删</el-button>
                </template>
              </el-table-column>
            </el-table>
          </el-form-item>
          <el-form-item label="四、主要参考资料（将并入基本要求及导出 Word）">
            <el-input v-model="editForm.reference_materials" type="textarea" :rows="3" :disabled="!isEditable || saving" placeholder="推荐阅读的学术文献、官方技术文档与公开数据集" />
          </el-form-item>
        </el-form>
      </div>
      <template #footer>
        <div class="drawer-footer">
          <TerminologyChecker
            v-if="isEditable"
            :fields="terminologyPayload"
            :field-labels="{ main_tasks: '研究目的与任务', basic_requirements: '基本要求', reference_materials: '主要参考资料' }"
            @apply-fix="applyTerminologyFix"
          />
          <el-button :disabled="saving" @click="drawerVisible = false">关闭</el-button>
          <el-button v-if="current?.id" @click="onExport(current)">导出 Word</el-button>
          <template v-if="isEditable">
            <el-button :disabled="stale" :loading="saving" @click="onSave(false)">保存草稿</el-button>
            <el-button type="primary" :disabled="stale" :loading="saving" @click="onSave(true)">保存并下发给学生</el-button>
          </template>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { taskBookApi } from '@/api/business'
import { aiApi } from '@/api/common'
import AiSuggestion from '@/components/AiSuggestion.vue'
import { mergeTaskBook, type TaskBookDraft, type ScheduleItem } from '@/utils/taskBookDraft'
import TerminologyChecker from '@/components/TerminologyChecker.vue'

import { usePagedList } from '@/utils/usePagedList'
import { useRoute, useRouter } from 'vue-router'
import { useWorkflowRefresh } from '@/utils/useWorkflowRefresh'
import { useReviewTarget } from '@/utils/useReviewTarget'
import { formatDateTime } from '@/utils/datetime'
import { downloadBlob } from '@/utils/download'

const query = reactive({ keyword: '', status: '' })
const { page, pageSize, rows, total, loading, load, reload, search: onSearch } = usePagedList<any>(
  taskBookApi.teacherList,
  () => ({
    keyword: query.keyword.trim() || undefined,
    status: query.status || undefined,
  }),
  15,
)

function statusClass(s: string) {
  if (s === 'ACKNOWLEDGED') return 's-done'
  if (s === 'ISSUED') return 's-issued'
  if (s === 'DRAFT') return 's-draft'
  return 's-none'
}

const route = useRoute()
const router = useRouter()
const stale = ref(false)
const drawerVisible = ref(false)
const saving = ref(false)
const current = ref<any>(null)
const editForm = reactive({
  main_tasks: '',
  basic_requirements: '',
  schedule_arrangement: '',
  reference_materials: '',
})
const scheduleItems = ref<ScheduleItem[]>([])
const initialDraft = ref<TaskBookDraft | null>(null)
const undoDraft = ref<TaskBookDraft | null>(null)
const editedDraft = computed(() => ({
  main_tasks: editForm.main_tasks,
  basic_requirements: editForm.basic_requirements,
  reference_materials: editForm.reference_materials,
  schedule_items: scheduleItems.value.map(item => ({ ...item })),
}))
watch([editedDraft, drawerVisible], () => { undoDraft.value = null }, { flush: 'sync' })
function mergeDraft(draft: TaskBookDraft) {
  return initialDraft.value && mergeTaskBook(
    initialDraft.value, editedDraft.value, draft, current.value.status === 'NOT_CREATED',
  )
}
function setDraft({ schedule_items, ...fields }: TaskBookDraft) {
  Object.assign(editForm, fields)
  scheduleItems.value = schedule_items.map(item => ({ ...item }))
}
function adoptDraft(draft: TaskBookDraft) {
  const merged = mergeDraft(draft)
  if (!merged) return
  const before = editedDraft.value
  setDraft(merged)
  undoDraft.value = before
}
function restoreDraft() {
  if (undoDraft.value) setDraft(undoDraft.value)
}

const isEditable = computed(() => current.value && ['NOT_CREATED', 'DRAFT'].includes(current.value.status))
const autoDraft = computed(() => current.value?.status === 'NOT_CREATED' || (
  current.value?.status === 'DRAFT' && (!initialDraft.value?.main_tasks.trim() || !initialDraft.value?.basic_requirements.trim())
))
const terminologyPayload = computed(() => ({
  main_tasks: editForm.main_tasks,
  basic_requirements: editForm.basic_requirements,
  reference_materials: editForm.reference_materials,
}))

function applyTerminologyFix(fixed: Record<string, string>) {
  if (typeof fixed.main_tasks === 'string') editForm.main_tasks = fixed.main_tasks
  if (typeof fixed.basic_requirements === 'string') editForm.basic_requirements = fixed.basic_requirements
  if (typeof fixed.reference_materials === 'string') editForm.reference_materials = fixed.reference_materials
}

async function applyDefaultSchedule() {
  try {
    const res = await aiApi.terminologySpec()
    const items = res.data?.default_task_book_schedule_items || []
    if (items.length) {
      scheduleItems.value = items.map((it: any, i: number) => ({ seq: i + 1, date_range: it.date_range || '', tasks: it.tasks || '' }))
      ElMessage.success('已套用校标 9 阶段任务书进度安排模板')
    }
  } catch { /* 静默 */ }
}

function addScheduleRow() {
  scheduleItems.value.push({ seq: scheduleItems.value.length + 1, date_range: '', tasks: '' })
}

function removeScheduleRow(idx: number) {
  scheduleItems.value.splice(idx, 1)
  scheduleItems.value.forEach((it, i) => { it.seq = i + 1 })
}

let latestEditor = 0
async function openEditor(row: any) {
  const requestId = ++latestEditor
  try {
    const res = await taskBookApi.teacherDetail(row.cycle_id)
    if (requestId !== latestEditor) return
    current.value = res.data
    stale.value = false
    Object.assign(editForm, {
      main_tasks: res.data.main_tasks || '',
      basic_requirements: res.data.basic_requirements || '',
      schedule_arrangement: res.data.schedule_arrangement || '',
      reference_materials: res.data.reference_materials || '',
    })
    const items = Array.isArray(res.data.schedule_items) && res.data.schedule_items.length
      ? res.data.schedule_items
      : [{ seq: 1, date_range: '', tasks: res.data.schedule_arrangement || '' }]
    scheduleItems.value = items.map((it: any, i: number) => ({
      seq: i + 1,
      date_range: String(it.date_range || ''),
      tasks: String(it.tasks || ''),
    }))
    initialDraft.value = editedDraft.value
    drawerVisible.value = true
  } catch { /* 已提示 */ }
}

async function onSave(andIssue: boolean) {
  if (!current.value || stale.value || saving.value) return
  if (andIssue && (!editForm.main_tasks.trim() || !editForm.basic_requirements.trim())) {
    ElMessage.warning('下发前请填写「研究（设计）目的与任务」和「基本要求」')
    return
  }
  saving.value = true
  try {
    const cleanItems = scheduleItems.value
      .map((it, i) => ({ seq: i + 1, date_range: it.date_range.trim(), tasks: it.tasks.trim() }))
      .filter(it => it.date_range || it.tasks)
    await taskBookApi.save(current.value.cycle_id, {
      issue_now: andIssue, expected_version: current.value.version_key,
      main_tasks: editForm.main_tasks,
      basic_requirements: editForm.basic_requirements,
      reference_materials: editForm.reference_materials,
      schedule_items: cleanItems,
    })
    if (andIssue) {
      ElMessage.success('任务书已下发给学生')
    } else {
      ElMessage.success('任务书草稿已保存')
    }
    drawerVisible.value = false
    if (andIssue && route.path === '/teacher/task-books' && route.query.from === 'proposal') {
      await router.replace({ path: '/teacher/topics', query: { tab: 'proposals' } })
    } else if (andIssue && route.path === '/teacher/task-books' && route.query.from === 'selection') {
      await router.replace('/teacher/selections')
    } else await reload()
  } catch (error: any) {
    if (error?.response?.status === 409) stale.value = true
  }
  finally { saving.value = false }
}

async function onRevise(row: any) {
  try {
    await ElMessageBox.confirm(`确认撤回「${row.student_name}」的已下发任务书以便重新编辑？`, '撤回任务书', { type: 'warning' })
    await taskBookApi.revise(row.cycle_id, row.version_key)
    ElMessage.success('已撤回为草稿状态')
    await Promise.all([reload(), openEditor(row)])
  } catch (error: any) {
    if (error?.response?.status === 409) await reload()
  }
}

async function onExport(row: any) {
  try {
    const res: any = await taskBookApi.exportDocx(row.cycle_id)
    const blob = res instanceof Blob ? res : new Blob([res])
    downloadBlob(blob, `毕业设计任务书_${row.student_no || row.student_id}_${row.student_name || ''}.docx`)
  } catch { /* 已提示 */ }
}

useWorkflowRefresh(reload, () => drawerVisible.value || saving.value || loading.value)
useReviewTarget(() => drawerVisible.value || saving.value, row => openEditor({ cycle_id: row.id }))
onMounted(load)
</script>

<style scoped>
.draft-undo { font-size: 13px; margin: 0 0 12px; color: #526660; }
.tb-page { min-width: 0; }
.page-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 14px; flex-wrap: wrap; margin-bottom: 14px; }
.page-head h1 { margin: 0 0 4px; font-size: 21px; font-weight: 600; color: #18181b; }
.page-head p { margin: 0; font-size: 13px; color: #71717a; }
.head-filters { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
.table-card { background: #fff; border: 1px solid #e6e6e1; border-radius: 10px; padding: 16px; }
.cell-stack { display: flex; flex-direction: column; gap: 1px; }
.cell-stack small { font-size: 11px; color: #71717a; }
.wrap-text { word-break: break-word; line-height: 1.5; }
.status-tag { display: inline-block; padding: 2px 9px; border-radius: 5px; font-size: 11.5px; font-weight: 500; white-space: nowrap; }
.s-done { color: #1b5e4a; background: #edf5f1; }
.s-issued { color: #1d4ed8; background: #eff6ff; }
.s-draft { color: #925b0a; background: #fdf6e7; }
.s-none { color: #71717a; background: #f4f4f5; }
.pagination-bar { display: flex; align-items: center; justify-content: space-between; padding-top: 14px; font-size: 12.5px; color: #71717a; }
.meta-desc { margin-bottom: 12px; }
.draft-preview { margin-bottom: 8px; }
.draft-preview summary { color: #1b5e4a; cursor: pointer; }
.draft-preview ol { padding-left: 18px; }
.tb-form { display: flex; flex-direction: column; gap: 4px; }
.sched-head { display: flex; align-items: center; justify-content: space-between; width: 100%; gap: 8px; }
.sched-btns { display: flex; gap: 8px; }
.sched-table { width: 100%; }
.drawer-footer { display: flex; justify-content: flex-end; gap: 8px; flex-wrap: wrap; }
</style>
