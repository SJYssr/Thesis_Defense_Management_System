<script setup lang="ts">
import FileDownload from '@/components/FileDownload.vue'
import { downloadBlob } from '@/utils/download'

const FILE_ROLE_CN: Record<string, string> = {
  THESIS: '毕业论文', DESIGN: '设计作品', SOURCE_CODE: '源代码', MANUAL: '说明文档', VIDEO: '演示视频', OTHER: '其他附件',
}
import { computed, onMounted, reactive, ref } from 'vue'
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
const createForm = reactive({ cycle_id: '' as any, title: '', abstract: '', keywords: '', files: '' })
const detail = ref<any | null>(null)
const detailVisible = ref(false)

const STATUS_TYPE: Record<string, string> = { ARCHIVED: 'success', PENDING: 'warning', REVOKED: 'danger' }

async function load() {
  loading.value = true
  try {
    const res = await archiveApi.search({
      academic_year: query.academic_year || undefined,
      keyword: query.keyword || undefined,
      status: query.status || undefined,
      page: query.page,
      page_size: query.page_size,
    })
    packages.value = res.data.items || []
    total.value = res.data.total || 0
  } finally {
    loading.value = false
  }
}

/** 待确认数量: 单独一次请求取 total, 不从当前页数据数(那只是本页条数) */
async function loadPendingTotal() {
  const res = await archiveApi.search({ status: 'PENDING', page: 1, page_size: 1 })
  pendingTotal.value = res.data.total || 0
}

function search() {
  query.page = 1
  load()
}

async function openDetail(p: any) {
  const res = await archiveApi.detail(p.id)
  detail.value = res.data
  detailVisible.value = true
}

/** 学生自助提交的归档停在 PENDING, 由管理员确认后才 ARCHIVED(才会进检索与毕业判定) */
async function approvePackage(p: any) {
  const { value } = await ElMessageBox.prompt(
    '确认后归档生效: 进入检索库、可被授权下载, 并参与"已完成"统计。可填写确认意见(留空表示无意见)。',
    '确认归档',
    { type: 'warning', inputPlaceholder: '确认意见(可空)', inputValue: '', inputValidator: () => true },
  )
  await archiveApi.approve(p.id, (value || '').trim() || undefined)
  ElMessage.success('归档已确认')
  await Promise.all([load(), loadPendingTotal()])
}

async function createArchive() {
  const files = createForm.files.split(/[,，]/).map((s) => {
    const [file_id, file_role] = s.trim().split(':')
    return { file_id: Number(file_id), file_role: file_role || 'OTHER' }
  }).filter((f) => f.file_id)
  await archiveApi.create({
    cycle_id: Number(createForm.cycle_id), title: createForm.title, abstract: createForm.abstract,
    keywords: createForm.keywords, files,
  })
  ElMessage.success('归档完成')
  createVisible.value = false
  await Promise.all([load(), loadPendingTotal()])
}

async function returnPackage(p: any) {
  const { value } = await ElMessageBox.prompt('请说明需要修改的文件或内容，学生将看到这条意见。', '退回归档申请', {
    inputType: 'textarea',
    inputValidator: (text: string) => (Boolean(text?.trim()) && text.trim().length <= 1000) || '请填写 1 至 1000 字的修改意见',
  })
  await archiveApi.returnPackage(p.id, value.trim())
  ElMessage.success('已退回修改')
  await Promise.all([load(), loadPendingTotal()])
}

async function revokePackage(p: any) {
  try {
    await ElMessageBox.confirm('撤回后检索与下载立即失效, 归档记录保留。确认撤回?', '撤回归档', { type: 'warning' })
  } catch {
    return
  }
  await archiveApi.revokePackage(p.id)
  ElMessage.success('已撤回')
  await Promise.all([load(), loadPendingTotal()])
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
  if (!selectedPendingArchiveIds.value.length) return
  try {
    const { value } = await ElMessageBox.prompt(
      `确认批量归档选中的 ${selectedPendingArchiveIds.value.length} 个待确认归档包？可填写统一确认意见（可留空）。`,
      '批量确认归档',
      { type: 'warning', inputPlaceholder: '统一确认意见(可空)', inputValue: '', inputValidator: () => true },
    )
    const res: any = await archiveApi.batchApprove(selectedPendingArchiveIds.value, (value || '').trim() || undefined)
    ElMessage.success(res?.message || '批量归档完成')
    selectedPackages.value = []
    await Promise.all([load(), loadPendingTotal()])
  } catch { /* 取消或失败 */ }
}

onMounted(async () => {
  const { data } = await academicYearApi.list()
  years.value = data.years
  await Promise.all([load(), loadPendingTotal()])
})
</script>

<template>
  <div class="page-wrap">
    <div class="table-card">
      <div class="tab-bar">
        <div class="tabs">
          <div class="tab active">成果归档</div>
          <el-tag v-if="pendingTotal > 0" type="warning" effect="plain" class="pending-tag">
            {{ pendingTotal }} 条待确认
          </el-tag>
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
        <el-input v-model="query.keyword" placeholder="学号/姓名/课题" clearable style="width: 200px" @keyup.enter="search" />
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
            <el-button v-if="row.status === 'PENDING'" size="small" text type="success" @click="approvePackage(row)">确认归档</el-button>
            <el-button v-if="row.status === 'PENDING'" size="small" text type="warning" @click="returnPackage(row)">退回修改</el-button>
            <el-button v-if="row.status === 'ARCHIVED'" size="small" text type="danger" @click="revokePackage(row)">撤回</el-button>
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

    <el-dialog v-model="detailVisible" title="归档文件" width="680px" destroy-on-close>
      <template v-if="detail">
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
    </el-dialog>

    <el-dialog v-model="createVisible" title="新建归档包" width="560px" destroy-on-close>
      <el-alert type="info" :closable="false" style="margin-bottom: 14px"
                title="前置校验: 正式结论已发布且通过 + 毕业材料审核通过, 不满足将被拒绝" />
      <el-alert type="warning" :closable="false" style="margin-bottom: 14px"
                title="学生可在毕业成果页自助提交归档, 提交后在此确认即可; 本入口用于学院代学生补录。" />
      <el-form label-width="90px">
        <el-form-item label="流程ID"><el-input v-model="createForm.cycle_id" placeholder="graduation_cycle.id" style="width: 200px" /></el-form-item>
        <el-form-item label="成果题名"><el-input v-model="createForm.title" /></el-form-item>
        <el-form-item label="摘要"><el-input v-model="createForm.abstract" type="textarea" :rows="3" /></el-form-item>
        <el-form-item label="关键词"><el-input v-model="createForm.keywords" /></el-form-item>
        <el-form-item label="文件清单">
          <el-input v-model="createForm.files" placeholder="file_id:角色, 如 1:THESIS,2:SOURCE_CODE" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" @click="createArchive">归档</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.filter-row { display: flex; gap: 12px; margin-bottom: 14px; }
.pending-tag { margin-left: 10px; }
.pager-row { display: flex; justify-content: flex-end; margin-top: 14px; }
.d-title { font-weight: 600; font-size: 15px; }
.d-abstract { font-size: 13px; color: #606266; margin-bottom: 12px; }
</style>
