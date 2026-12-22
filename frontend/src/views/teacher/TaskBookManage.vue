<template>
  <div class="tb-page">
    <header class="page-head">
      <div>
        <h1>毕业设计任务书管理</h1>
        <p>上传任务书并预览，核对后下发给学生。学生签收前可撤回换件。</p>
      </div>
      <div class="head-filters">
        <el-input v-model="query.keyword" placeholder="搜索学生姓名 / 学号 / 题目" clearable style="width: 240px" @keyup.enter="onSearch" />
        <el-select v-model="query.status" placeholder="全部状态" clearable style="width: 140px" @change="onSearch">
          <el-option label="待上传" value="NOT_CREATED" />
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
              @click="openTaskBook(row)"
            >{{ row.status === 'NOT_CREATED' ? '上传任务书' : '预览并下发' }}</el-button>
            <el-button v-else link type="primary" size="small" @click="openTaskBook(row)">查看</el-button>
            <el-button v-if="row.status === 'ISSUED'" link type="warning" size="small" @click="onRevise(row)">撤回下发</el-button>
            <el-button v-if="row.id && !row.file" link type="primary" size="small" @click="onExport(row)">导出Word</el-button>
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
      size="min(920px, 98vw)"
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
.drawer-footer { display: flex; justify-content: flex-end; gap: 8px; flex-wrap: wrap; }
</style>
