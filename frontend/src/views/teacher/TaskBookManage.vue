<template>
  <div class="tb-page">
    <header class="workspace-heading">
      <h1>任务书下发</h1>
      <p>上传任务书并预览，核对后下发给学生。学生签收前可撤回修改。</p>
    </header>
    <div class="table-card">
      <StatusFilters label="任务书状态" :value="query.status" :options="[
        { value: '', label: '全部' }, { value: 'NOT_CREATED', label: '待上传' },
        { value: 'DRAFT', label: '草稿' }, { value: 'ISSUED', label: '待签收' },
        { value: 'ACKNOWLEDGED', label: '已签收' },
      ]" @change="query.status = $event; onSearch()" />
      <div class="record-tools">
        <el-input v-model="query.keyword" placeholder="搜索学生姓名、学号或课题" clearable prefix-icon="Search"
          @clear="onSearch" @keyup.enter="onSearch" />
        <el-button type="primary" @click="onSearch">查询</el-button>
      </div>
      <RecordTable label="任务书下发" :rows="rows" :loading="loading" row-key="cycle_id" empty="当前没有符合条件的学生"
        :columns="[
          { field: 'student', label: '学生', width: '14%', placement: 'title' },
          { field: 'major', label: '专业', width: '12%' },
          { field: 'topic', label: '已通过课题' },
          { field: 'issued', label: '下发时间', width: '14%' },
          { field: 'signed', label: '签收时间', width: '14%' },
          { field: 'status', label: '签收状态', width: '13%', placement: 'status' },
          { field: 'actions', label: '操作', width: '14%', placement: 'actions' },
        ]">
        <template #student="{ row }">
          <div class="cell-stack">
            <strong>{{ row.student_name || '—' }}</strong>
            <small>{{ row.student_no || '' }}</small>
          </div>
        </template>
        <template #major="{ row }">
          {{ row.major_name || '—' }}
        </template>
        <template #topic="{ row }">
          <span class="wrap-text">{{ row.topic_title || '—' }}</span>
        </template>
        <template #issued="{ row }">
          {{ formatDateTime(row.issued_at) }}
        </template>
        <template #signed="{ row }">
          {{ formatDateTime(row.acknowledged_at) }}
        </template>
        <template #status="{ row }">
          <span class="status-tag" :class="statusClass(row.status)">{{ row.status_cn }}</span>
        </template>
        <template #actions="{ row }">
          <el-button
            v-if="row.status === 'NOT_CREATED' || row.status === 'DRAFT'"
            link type="primary"
            @click="openTaskBook(row)"
          >{{ row.status === 'NOT_CREATED' ? '上传任务书' : '预览并下发' }}</el-button>
          <el-button v-else link type="primary" @click="openTaskBook(row)">查看</el-button>
          <el-button v-if="row.status === 'ISSUED'" link type="warning" @click="onRevise(row)">撤回下发</el-button>
          <el-button v-if="row.id && !row.file" link type="primary" @click="onExport(row)">导出 Word</el-button>
        </template>
      </RecordTable>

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
      size="min(920px, 98vw)"
      :show-close="!saving" :close-on-click-modal="false" :close-on-press-escape="!saving"
      append-to-body
      destroy-on-close
    >
      <div v-if="current" class="drawer-body">
        <header class="book-meta">
          <div>
            <strong>{{ current.student_name }} · {{ current.student_no }}</strong>
            <span class="status-tag" :class="statusClass(current.status)">{{ current.status_cn }}</span>
          </div>
          <p>{{ current.topic_title }}</p>
          <p v-if="current.student_ack_note">签收备注　{{ current.student_ack_note }}</p>
        </header>

        <el-alert v-if="stale" type="warning" :closable="false" title="任务书或课题已变更，请核对最新版本后操作。">
          <el-button size="small" plain @click="openTaskBook(current)">重新载入</el-button>
        </el-alert>
        <ReportDocument v-if="canUpload || current.file" label="任务书" :file="current.file"
          :can-upload="canUpload && !stale" :busy="saving" :progress="progress" @upload="upload" />
        <template v-if="current.id && !current.file">
          <el-alert v-if="canUpload" type="info" :closable="false"
            title="这是历史表单草稿。可先导出 Word，上传文件后将替换这份草稿。" />
          <LegacyTaskBook :tb="current" />
        </template>
      </div>
      <template #footer>
        <div v-if="current" class="drawer-footer">
          <el-button :disabled="saving" @click="drawerVisible = false">关闭</el-button>
          <el-button v-if="current.id && !current.file" @click="onExport(current)">导出 Word</el-button>
          <el-button v-if="current.status === 'ISSUED'" type="warning" plain :disabled="stale || saving"
            @click="onRevise(current)">撤回下发</el-button>
          <el-button v-if="canUpload" type="primary" :disabled="stale || !current.file || saving"
            :loading="saving && progress === null" @click="issue">下发任务书</el-button>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import StatusFilters from '@/components/StatusFilters.vue'
import RecordTable from '@/components/RecordTable.vue'
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { taskBookApi } from '@/api/business'
import ReportDocument from '@/components/ReportDocument.vue'
import LegacyTaskBook from '@/components/LegacyTaskBook.vue'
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
const progress = ref<number | null>(null)
const canUpload = computed(() => !!current.value && ['NOT_CREATED', 'DRAFT'].includes(current.value.status))
let latestEditor = 0
async function openTaskBook(row: any) {
  if (saving.value) return
  const requestId = ++latestEditor
  try {
    const res = await taskBookApi.teacherDetail(row.cycle_id)
    if (requestId !== latestEditor) return
    current.value = res.data
    stale.value = false
    drawerVisible.value = true
  } catch { /* 拦截器已提示 */ }
}

async function upload(file: File) {
  const book = current.value
  if (!canUpload.value || stale.value || saving.value) return
  saving.value = true
  progress.value = 0
  try {
    const res = await taskBookApi.upload(book.cycle_id, file, book.version_key, p => { progress.value = p })
    current.value = res.data
    await reload()
  } catch (error: any) {
    if (error?.response?.status === 409) stale.value = true
  } finally {
    progress.value = null
    saving.value = false
  }
}

async function issue() {
  const book = current.value
  if (!book?.file || !canUpload.value || stale.value || saving.value) return
  saving.value = true
  try {
    await taskBookApi.issue(book.cycle_id, book.version_key)
    ElMessage.success('任务书已下发给学生')
    drawerVisible.value = false
    if (route.path === '/teacher/task-books' && route.query.from === 'proposal') {
      await router.replace({ path: '/teacher/topics', query: { tab: 'proposals' } })
    } else if (route.path === '/teacher/task-books' && route.query.from === 'selection') {
      await router.replace('/teacher/selections')
    } else await reload()
  } catch (error: any) {
    if (error?.response?.status === 409) stale.value = true
  } finally { saving.value = false }
}

async function onRevise(row: any) {
  if (saving.value) return
  saving.value = true
  try {
    await ElMessageBox.confirm(`撤回「${row.student_name}」的任务书后，学生要等到重新下发才能查看和签收。确定撤回吗？`, '撤回任务书', { type: 'warning' })
    const res = await taskBookApi.revise(row.cycle_id, row.version_key)
    current.value = res.data
    stale.value = false
    drawerVisible.value = true
    ElMessage.success('已撤回为草稿，可替换文件')
    await reload()
  } catch (error: any) {
    if (error?.response?.status === 409) {
      stale.value = true
      await reload()
    }
  } finally { saving.value = false }
}

async function onExport(row: any) {
  try {
    const res: any = await taskBookApi.exportDocx(row.cycle_id)
    const blob = res instanceof Blob ? res : new Blob([res])
    downloadBlob(blob, `毕业设计任务书_${row.student_no || row.student_id}_${row.student_name || ''}.docx`)
  } catch { /* 已提示 */ }
}

useWorkflowRefresh(reload, () => drawerVisible.value || saving.value || loading.value)
useReviewTarget(() => drawerVisible.value || saving.value, row => openTaskBook({ cycle_id: row.id }))
onMounted(load)
</script>

<style scoped>
.tb-page { min-width: 0; }
.book-meta { margin-bottom: 16px; padding: 16px; border-radius: 12px; background: var(--gx-surface-subtle); color: var(--gx-text-main); overflow-wrap: anywhere; }
.book-meta div { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; }
.book-meta p { margin: 8px 0 0; color: var(--gx-text-body); }
.cell-stack { display: flex; flex-direction: column; gap: 1px; }
.cell-stack small { font-size: 11px; color: var(--gx-text-sub); }
.wrap-text { word-break: break-word; line-height: 1.5; }
.status-tag { display: inline-block; padding: 2px 9px; border-radius: 5px; font-size: 11.5px; font-weight: 500; white-space: nowrap; }
.s-done { color: var(--gx-success); background: var(--gx-success-bg); }
.s-issued { color: var(--gx-primary-hover); background: #eff6ff; }
.s-draft { color: var(--gx-warning); background: var(--gx-warning-bg); }
.s-none { color: var(--gx-text-sub); background: var(--gx-surface-subtle); }
.pagination-bar { display: flex; align-items: center; justify-content: space-between; padding-top: 14px; font-size: 12.5px; color: var(--gx-text-sub); }
.drawer-footer .el-button { margin: 0; }
.drawer-footer { display: flex; justify-content: flex-end; gap: 8px; flex-wrap: wrap; }
</style>
