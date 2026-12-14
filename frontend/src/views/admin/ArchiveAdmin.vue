<script setup lang="ts">
import FileDownload from '@/components/FileDownload.vue'
import { downloadBlob } from '@/utils/download'

const FILE_ROLE_CN: Record<string, string> = {
  THESIS: '毕业论文', DESIGN: '设计作品', SOURCE_CODE: '源代码', MANUAL: '说明文档', VIDEO: '演示视频', OTHER: '其他附件',
}
import { computed, onMounted, onScopeDispose, reactive, ref } from 'vue'
import { useReviewTarget } from '@/utils/useReviewTarget'
import { useWorkflowRefresh } from '@/utils/useWorkflowRefresh'
import ArchiveCreateDialog from './ArchiveCreateDialog.vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { archiveApi } from '@/api/defense'
import { academicYearApi } from '@/api/common'

const packages = ref<any[]>([])
const years = ref<string[]>([])
const total = ref(0)
const loading = ref(false)
const pendingTotal = ref(0)
const query = reactive({ academic_year: '', keyword: '', status: '', page: 1, page_size: 20 })
const createVisible = ref(false)
const detail = ref<any | null>(null)
const detailVisible = ref(false)

const STATUS_TYPE: Record<string, string> = { ARCHIVED: 'success', PENDING: 'warning', REVOKED: 'danger' }

const acting = ref(false)
const opening = ref(false)
let listRequest = 0
let timer: ReturnType<typeof setTimeout> | undefined
let disposed = false
onScopeDispose(() => { disposed = true; clearTimeout(timer); listRequest++ })

async function load() {
  clearTimeout(timer)
  const request = ++listRequest
  loading.value = true
  try {
    const res = await archiveApi.search({
      academic_year: query.academic_year || undefined,
      keyword: query.keyword.trim() || undefined,
      status: query.status || undefined, include_summary: true,
      page: query.page, page_size: query.page_size,
    })
    if (listRequest !== request) return
    if (query.page > 1 && !res.data.items.length) {
      query.page = Math.max(1, Math.ceil(res.data.total / query.page_size))
      await load()
      return
    }
    packages.value = res.data.items
    total.value = res.data.total
    pendingTotal.value = res.data.pending_total ?? 0
  } finally {
    if (request === listRequest) loading.value = false
  }
}

function search() {
  query.page = 1
  void load()
}

function searchLater() {
  listRequest++
  clearTimeout(timer)
  timer = setTimeout(search, 320)
}

function pendingOnly() {
  query.status = 'PENDING'
  search()
}

function busy() {
  return acting.value || opening.value || detailVisible.value || createVisible.value || !!selectedPackages.value.length
}

async function openDetail(p: { id: number }) {
  if (acting.value || opening.value) return
  opening.value = true
  try {
    const res = await archiveApi.detail(p.id)
    if (disposed || createVisible.value) return
    detail.value = res.data
    detailVisible.value = true
  } finally { opening.value = false }
}

async function decide(p: any, action: 'approve' | 'return' | 'revoke') {
  if (acting.value) return
  acting.value = true
  try {
    const who = `${p.student_name}（${p.student_no}）`
    if (action === 'revoke') {
      await ElMessageBox.confirm(`撤回 ${who} 的归档后，检索、下载和公开授权立即失效。确认撤回？`, '撤回归档', { type: 'warning' })
      await archiveApi.revokePackage(p.id, p.review_version)
      ElMessage.success('已撤回')
    } else if (action === 'return') {
      const { value } = await ElMessageBox.prompt(`请说明 ${who} 需要修改的内容。`, '退回修改', {
        type: 'warning', inputType: 'textarea', inputPlaceholder: '请输入退回意见',
        inputValidator: (input: string) => !!input?.trim() && input.length <= 1000 || '请填写 1 至 1000 字的修改意见',
      })
      await archiveApi.returnPackage(p.id, p.review_version, value.trim())
      ElMessage.success('已退回修改')
    } else {
      const { value } = await ElMessageBox.prompt(
        `确认 ${who} 的 ${p.file_count} 个文件归档？归档将参与毕业判定，公开范围由学生决定。`,
        '确认归档', { type: 'warning', inputPlaceholder: '确认意见（可选）', inputValue: '' })
      await archiveApi.approve(p.id, p.review_version, value?.trim() || undefined)
      ElMessage.success('归档已确认')
    }
    detailVisible.value = false
    await load()
  } catch (error: any) {
    if (error?.response?.status === 409) {
      detailVisible.value = false
      await load()
    }
  } finally { acting.value = false }
}

async function exportList() {
  const res: any = await archiveApi.exportList()
  downloadBlob(new Blob([res as any], { type: 'text/csv;charset=utf-8' }), 'archive_list.csv')
}

const zippingId = ref<number | null>(null)
async function exportZip(p: any) {
  if (zippingId.value === p.id) return
  zippingId.value = p.id
  try {
    const res: any = await archiveApi.exportZip(p.id)
    const blob = res instanceof Blob ? res : new Blob([res], { type: 'application/zip' })
    downloadBlob(blob, `毕业归档包_${p.academic_year || ''}_${p.student_no || p.id}_${p.student_name || ''}.zip`)
    ElMessage.success('归档包 ZIP 导出成功')
  } catch { /* 已提示 */ }
  finally { zippingId.value = null }
}

const selectedPackages = ref<any[]>([])
const selectedPendingArchiveIds = computed(() => selectedPackages.value.filter((p) => p.status === 'PENDING').map((p) => p.id))

async function batchApprove() {
  const pending = selectedPackages.value.filter(p => p.status === 'PENDING')
  if (!pending.length || acting.value) return
  acting.value = true
  try {
    const { value } = await ElMessageBox.prompt(
      `确认归档选中的 ${pending.length} 份申请？系统会逐份复核资格和版本。`,
      '批量确认归档', { type: 'warning', inputPlaceholder: '统一确认意见（可选）', inputValue: '' })
    const versions = Object.fromEntries(pending.map(p => [p.id, p.review_version]))
    const { data } = await archiveApi.batchApprove(pending.map(p => p.id), versions, value?.trim() || undefined)
    selectedPackages.value = []
    await load()
    if (data.failed) {
      const errors = data.errors.map((e: { id: number; reason: string }) => {
        const student = pending.find(p => p.id === e.id)
        return `${student?.student_name}（${student?.student_no}）${e.reason}`
      })
      await ElMessageBox.alert(errors.join('；'), `成功 ${data.succeeded.length} 份，需处理 ${data.failed} 份`, { type: 'warning' })
    } else ElMessage.success(`已确认 ${data.succeeded.length} 份归档`)
  } catch { /* 取消或请求层已提示 */ }
  finally { acting.value = false }
}

useReviewTarget(busy, p => { void openDetail(p) })
useWorkflowRefresh(load, () => busy() || loading.value)
onMounted(() => {
  void load()
  void academicYearApi.list().then(({ data }) => { years.value = data.years })
})
</script>

<template>
  <div class="page-wrap">
    <div class="table-card">
      <div class="tab-bar">
        <div class="tabs">
          <div class="tab active">成果归档</div>
          <el-button v-if="pendingTotal > 0" type="warning" plain size="small" class="pending-tag" @click="pendingOnly">
            {{ pendingTotal }} 条待确认
          </el-button>
        </div>
        <div class="tab-actions">
          <el-button v-if="selectedPendingArchiveIds.length" type="success" plain @click="batchApprove">
            批量确认归档（{{ selectedPendingArchiveIds.length }}）
          </el-button>
          <el-button @click="exportList">导出清单</el-button>
          <el-button type="primary" @click="createVisible = true">新建归档</el-button>
        </div>
      </div>

      <div class="filter-row">
        <el-select v-model="query.academic_year" placeholder="全部学年" clearable style="width: 140px" @change="search">
          <el-option v-for="year in years" :key="year" :label="year" :value="year" />
        </el-select>
        <el-select v-model="query.status" placeholder="全部状态" clearable style="width: 130px" @change="search">
          <el-option label="待确认" value="PENDING" />
          <el-option label="已归档" value="ARCHIVED" /><el-option label="已撤回" value="REVOKED" />
        </el-select>
        <el-input v-model="query.keyword" placeholder="学号/姓名/课题" clearable style="width: 200px" @input="searchLater" @keyup.enter="search" />
        <el-button type="primary" @click="search">查询</el-button>
      </div>

      <el-empty v-if="!packages.length && !loading" description="暂无归档成果" />
      <el-table v-else v-loading="loading" :data="packages" class="mat-table" @selection-change="(val: any[]) => selectedPackages = val">
        <el-table-column type="selection" width="42" :selectable="(row: any) => row.status === 'PENDING'" />
        <el-table-column label="学生" width="102">
          <template #default="{ row }"><div><strong>{{ row.student_name }}</strong><div style="font-size:11px;color:#71717a">{{ row.student_no }}</div></div></template>
        </el-table-column>
        <el-table-column prop="topic_title" label="课题" min-width="190" />
        <el-table-column label="学年 / 专业" min-width="126">
          <template #default="{ row }"><div>{{ row.major || '—' }}<div style="font-size:11px;color:#71717a">{{ row.academic_year || '—' }}</div></div></template>
        </el-table-column>
        <el-table-column prop="teacher_name" label="导师" width="76" />
        <el-table-column label="答辩成绩" width="84" align="center">
          <template #default="{ row }">{{ row.result_score != null ? `${row.result_score} 分` : '—' }}</template>
        </el-table-column>
        <el-table-column label="状态" width="84" align="center">
          <template #default="{ row }"><el-tag size="small" :type="(STATUS_TYPE[row.status] as any)">{{ row.status_cn }}</el-tag></template>
        </el-table-column>
        <el-table-column label="公开范围" width="94" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="row.visibility === 'PRIVATE' ? 'info' : 'warning'">{{ row.visibility_cn }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="220">
          <template #default="{ row }">
            <el-button size="small" text type="primary" @click="openDetail(row)">文件</el-button>
            <el-button v-if="row.status === 'ARCHIVED'" size="small" text type="primary" :loading="zippingId === row.id" @click="exportZip(row)">打包ZIP</el-button>
            <el-button v-if="row.status === 'PENDING'" size="small" text type="success" @click="decide(row, 'approve')">确认归档</el-button>
            <el-button v-if="row.status === 'PENDING'" size="small" text type="warning" @click="decide(row, 'return')">退回修改</el-button>
            <el-button v-if="row.status === 'ARCHIVED'" size="small" text type="danger" @click="decide(row, 'revoke')">撤回</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div v-if="total > 0" class="pager-row">
        <el-pagination
          v-model:current-page="query.page"
          v-model:page-size="query.page_size"
          :total="total"
          :page-sizes="[20, 50, 100]"
          layout="total, sizes, prev, pager, next"
          @current-change="load"
          @size-change="search"
        />
      </div>
    </div>

    <el-dialog v-model="detailVisible" title="归档文件" width="min(680px, 95vw)" destroy-on-close>
      <template v-if="detail">
        <strong>{{ detail.student_name }} · {{ detail.student_no }} · {{ detail.academic_year }} 学年 · {{ detail.status_cn }}</strong>
        <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:8px">
          <p class="d-title" style="margin:0">{{ detail.title || detail.topic_title }}</p>
          <el-button v-if="detail.can_download" size="small" type="primary" plain :loading="zippingId === detail.id" @click="exportZip(detail)">一键打包 ZIP（含 SHA-256 清单）</el-button>
        </div>
        <p class="d-abstract">{{ detail.abstract }}</p>
        <el-table :data="detail.files" size="small">
          <el-table-column label="类型" width="110">
            <template #default="{ row }">{{ FILE_ROLE_CN[row.file_role] || row.file_role }}</template>
          </el-table-column>
          <el-table-column prop="original_name" label="文件" min-width="180" />
          <el-table-column prop="sha256" label="SHA256" width="110" show-overflow-tooltip />
          <el-table-column label="下载" width="70">
            <template #default="{ row }"><FileDownload :file-id="row.id" :filename="row.original_name" :disabled="!detail.can_download" archive /></template>
          </el-table-column>
        </el-table>
      </template>
      <template #footer>
        <el-button @click="detailVisible = false">关闭</el-button>
        <template v-if="detail?.status === 'PENDING'">
          <el-button type="warning" plain :disabled="acting" @click="decide(detail, 'return')">退回修改</el-button>
          <el-button type="primary" :disabled="acting" @click="decide(detail, 'approve')">确认归档</el-button>
        </template>
      </template>
    </el-dialog>
    <ArchiveCreateDialog v-model="createVisible" :year="query.academic_year" :file-roles="FILE_ROLE_CN" @done="search" />
  </div>
</template>

<style scoped>
.filter-row { display: flex; gap: 12px; margin-bottom: 14px; }
.pending-tag { margin-left: 10px; }
.pager-row { display: flex; justify-content: flex-end; margin-top: 14px; }
.d-title { font-weight: 600; font-size: 15px; }
.d-abstract { font-size: 13px; color: #606266; margin-bottom: 12px; }
</style>
