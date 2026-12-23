<script setup lang="ts">
import { useReviewTarget } from '@/utils/useReviewTarget'
import RecordTable from '@/components/RecordTable.vue'
import PageSelection from '@/components/PageSelection.vue'
import StatusFilters from '@/components/StatusFilters.vue'
import ResponsiveDateRangePicker from '@/components/ResponsiveDateRangePicker.vue'
import FileDownload from '@/components/FileDownload.vue'
import { downloadBlob } from '@/utils/download'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import SubmissionChanged from '@/components/SubmissionChanged.vue'
import { useMaterialReview, type MaterialSubmission } from '@/utils/useMaterialReview'
import { materialApi } from '@/api/business'
import ReviewStages from '@/components/ReviewStages.vue'

interface MaterialFile { id: number; file_id: number; material_type: string; material_type_cn: string; original_name: string; size: number; url: string }
interface MaterialRow extends MaterialSubmission {
  plagiarism_rate: number | null
  plagiarism_source: string | null
  plagiarism_report_file_id: number | null
  plagiarism_report_name: string | null
  student_name: string; student_no: string; college_name: string | null; major_name: string | null; teacher_name: string | null; academic_year: string | null; status_cn: string; review_comment: string | null; submitted_at: string | null; files: MaterialFile[] }
interface Option { id: number; name: string; college_id?: number }

const loading = ref(false)
const rows = ref<MaterialRow[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)
const selected = ref<MaterialRow[]>([])
const selectable = computed(() => rows.value.filter(row => row.status === 'SUBMITTED'))
const stats = ref({ total: 0, approved: 0, pending: 0, rejected: 0, not_submitted: 0 })
const filters = ref<{ years: string[]; colleges: Option[]; majors: Option[]; teachers: Option[] }>({ years: [], colleges: [], majors: [], teachers: [] })
const query = reactive({ year: '', collegeId: undefined as number | undefined, majorId: undefined as number | undefined,
  teacherId: undefined as number | undefined, student: '', materialType: '', status: '', dateRange: [] as string[] })
const applied = ref({ ...query, dateRange: [] as string[] })
const tabs = computed(() => [
  { label: '全部', value: '', count: stats.value.total + stats.value.not_submitted },
  { label: '已通过', value: 'APPROVED', count: stats.value.approved },
  { label: '审核中', value: 'SUBMITTED', count: stats.value.pending },
  { label: '未通过', value: 'REJECTED,RESUBMIT_REQUIRED', count: stats.value.rejected },
  { label: '未提交', value: 'NOT_SUBMITTED,DRAFT', count: stats.value.not_submitted },
])
const moreFilters = ref(false)
const extraCount = computed(() => [query.collegeId, query.majorId, query.teacherId, query.dateRange?.length].filter(Boolean).length)
const majorOptions = computed(() => filters.value.majors.filter(m => !query.collegeId || m.college_id === query.collegeId))
const detailVisible = ref(false)
const detail = ref<MaterialRow | null>(null)
const { visible: reviewVisible, detail: reviewRow, failed: reviewFailed, openReview,
  retry, comment, previous, reviewing, review, batching, batch } = useMaterialReview<MaterialRow>('admin', async (id, signal) => {
  const { data } = await materialApi.adminList({ record_id: id, page: 1, page_size: 1 }, signal)
  const record = data.items.find((item: MaterialRow) => item.id === id)
  if (!record) throw new Error('毕业材料不存在')
  return record
}, async () => {
  selected.value = []
  await Promise.all([load(), loadStats()])
})

function params(extra: Record<string, unknown> = {}) {
  return { page: page.value, page_size: pageSize.value, status: applied.value.status || undefined,
    academic_year: applied.value.year || undefined, college_id: applied.value.collegeId,
    major_id: applied.value.majorId, teacher_id: applied.value.teacherId,
    student: applied.value.student || undefined, material_type: applied.value.materialType || undefined,
    from_date: applied.value.dateRange?.[0] || undefined, to_date: applied.value.dateRange?.[1] || undefined, ...extra }
}
async function load() {
  loading.value = true
  try {
    const res = await materialApi.adminList(params())
    rows.value = res.data.items || []
    total.value = res.data.total || 0
  } finally { loading.value = false }
}
async function loadStats() {
  const res = await materialApi.adminStats(applied.value.year || undefined)
  stats.value = res.data
}
async function loadFilters() {
  const res = await materialApi.adminFilters()
  filters.value = res.data
}
async function search() {
  applied.value = { ...query, dateRange: [...(query.dateRange || [])] }
  if (page.value !== 1) {
    page.value = 1
    await loadStats()
    return
  }
  await Promise.all([load(), loadStats()])
}
async function chooseTab(value: string) {
  query.status = value
  await search()
}
async function reset() {
  Object.assign(query, { year: '', collegeId: undefined, majorId: undefined, teacherId: undefined,
    student: '', materialType: '', status: '', dateRange: [] })
  await search()
}
watch(pageSize, () => {
  if (page.value !== 1) page.value = 1
  else load()
})
watch(page, () => { load() })
watch(() => query.collegeId, () => { query.majorId = undefined })
function csvCell(value: unknown) { return `"${String(value ?? '').replaceAll('"', '""')}"` }
async function exportCsv() {
  const first = await materialApi.adminList(params({ page: 1, page_size: 100 }))
  const all: MaterialRow[] = [...(first.data.items || [])]
  const pages = Math.ceil((first.data.total || 0) / 100)
  for (let p = 2; p <= pages; p++) {
    const res = await materialApi.adminList(params({ page: p, page_size: 100 }))
    all.push(...(res.data.items || []))
  }
  const lines = [['学年', '学生姓名', '学号', '学院', '专业', '指导教师', '状态', '提交时间', '文件', '审核意见'].join(',')]
  for (const row of all) lines.push([row.academic_year, row.student_name, row.student_no, row.college_name,
    row.major_name, row.teacher_name, row.status_cn, row.submitted_at,
    row.files.map(f => f.original_name).join('；'), row.review_comment].map(csvCell).join(','))
  downloadBlob(new Blob(['\uFEFF', lines.join('\r\n')], { type: 'text/csv;charset=utf-8' }), '毕业材料清单.csv')
}
onMounted(async () => { await loadFilters(); await Promise.all([load(), loadStats()]) })

useReviewTarget(() => detailVisible.value || reviewVisible.value || reviewing.value || batching.value, row => {
  detail.value = row as MaterialRow
  detailVisible.value = true
}, materialApi.adminList)
</script>

<template>
  <div class="materials-page">
    <div class="materials-top">
      <ReviewStages admin />
      <el-button @click="exportCsv">导出数据</el-button>
    </div>
    <div class="table-card">
      <StatusFilters label="按提交状态筛选" stack-counts :options="tabs" :value="applied.status" @change="chooseTab">
        <span class="count-note">{{ applied.year || '全部学年' }} · 已提交 {{ stats.total }} 份</span>
      </StatusFilters>
      <div class="filters">
        <label>学生姓名 / 学号<el-input v-model="query.student" clearable placeholder="输入姓名或学号" @keyup.enter="search" /></label>
        <label>学年<el-select v-model="query.year" clearable placeholder="全部学年"><el-option v-for="year in filters.years" :key="year" :label="year" :value="year" /></el-select></label>
        <label>材料类型<el-select v-model="query.materialType" clearable placeholder="全部类型"><el-option label="毕业论文" value="THESIS" /><el-option label="毕业设计" value="DESIGN" /><el-option label="源代码" value="SOURCE_CODE" /><el-option label="说明文档" value="MANUAL" /><el-option label="演示视频" value="VIDEO" /><el-option label="其他" value="OTHER" /></el-select></label>
        <div class="filter-controls">
          <el-button text type="primary" :aria-expanded="moreFilters" @click="moreFilters = !moreFilters">
            {{ moreFilters ? '收起筛选' : '更多筛选' }}{{ extraCount ? ' (' + extraCount + ')' : '' }}
          </el-button>
          <el-button type="primary" @click="search">查询</el-button>
          <el-button @click="reset">重置</el-button>
        </div>
      </div>
      <div v-show="moreFilters" class="filters extra">
        <label>学院<el-select v-model="query.collegeId" clearable placeholder="全部学院"><el-option v-for="c in filters.colleges" :key="c.id" :label="c.name" :value="c.id" /></el-select></label>
        <label>专业<el-select v-model="query.majorId" clearable placeholder="全部专业"><el-option v-for="m in majorOptions" :key="m.id" :label="m.name" :value="m.id" /></el-select></label>
        <label>指导教师<el-select v-model="query.teacherId" clearable placeholder="全部教师"><el-option v-for="t in filters.teachers" :key="t.id" :label="t.name" :value="t.id" /></el-select></label>
        <label>提交时间<ResponsiveDateRangePicker v-model="query.dateRange" type="daterange" value-format="YYYY-MM-DD" start-placeholder="开始日期" end-placeholder="结束日期" /></label>
      </div>
      <div v-show="selectable.length" class="selected-bar" :class="{ 'has-selection': selected.length }">
        <PageSelection v-model="selected" :rows="selectable" label="全选本页待审核" :disabled="loading || batching" />
        <el-button v-if="selected.length" :loading="batching" :disabled="loading"
          type="primary" @click="batch(selected, true)">批量通过</el-button>
      </div>
      <RecordTable label="毕业材料" :rows="rows" row-key="id" :loading="loading" empty="暂无符合条件的材料记录"
        :columns="[
          { field: 'student', label: '学生', width: '16%', placement: 'title' },
          { field: 'college', label: '学院 / 专业', width: '14%' },
          { field: 'materials', label: '材料类型 / 文件名称', placement: 'wide' },
          { field: 'time', label: '提交时间', width: '12%' },
          { field: 'state', label: '审核状态', placement: 'status', width: '10%' },
          { field: 'review_comment', label: '评审意见', width: '13%' },
          { field: 'actions', label: '操作', width: '11%', placement: 'actions' },
        ]">
        <template #student="{ row, index }">
          <div class="student-name">
            <input v-if="row.status === 'SUBMITTED'" v-model="selected" type="checkbox" :value="row"
              :disabled="batching || loading" :aria-label="'选择' + row.student_name + '的材料'" />
            <span v-else>{{ (page - 1) * pageSize + index + 1 }}</span>
            <div>{{ row.student_name }}<small>{{ row.student_no }}</small></div>
          </div>
        </template>
        <template #college="{ row }">
          <div class="cell-stack">{{ row.major_name || '—' }}<small>{{ row.college_name || '—' }} · {{ row.academic_year || '—' }}</small></div>
        </template>
        <template #materials="{ row }">
          <div v-for="file in row.files" :key="file.id" class="cell-stack filename">
            <span>{{ file.original_name }}</span>
            <small>{{ file.material_type_cn }}</small>
          </div>
          <span v-if="!row.files.length">暂无文件</span>
        </template>
        <template #time="{ row }">
          <div class="cell-stack">{{ row.submitted_at?.slice(0, 10) || '—' }}<small>{{ row.submitted_at?.slice(11, 16) }}</small></div>
        </template>
        <template #state="{ row }">
          <span class="status-tag" :class="row.status === 'APPROVED' ? 's-passed' : row.status === 'SUBMITTED' ? 's-pending'
            : ['DRAFT', 'NOT_SUBMITTED'].includes(row.status) ? 's-missing' : 's-failed'">{{ row.status_cn }}</span>
        </template>
        <template #actions="{ row }">
          <el-button link type="primary" @click="detail = row; detailVisible = true">查看</el-button>
          <el-button v-if="row.status === 'SUBMITTED'" link type="primary" :disabled="batching || loading" @click="openReview(row)">审核</el-button>
        </template>
      </RecordTable>
      <div class="pagination-bar"><span>共 {{ total }} 条数据</span><el-pagination v-model:current-page="page" v-model:page-size="pageSize" :total="total" :page-sizes="[10, 20, 50]" layout="sizes, prev, pager, next" /></div>
    </div>
    <el-dialog v-model="detailVisible" :title="`${detail?.student_name || '学生'}的毕业材料`" width="620px">
      <el-descriptions :column="1" border><el-descriptions-item label="学号">{{ detail?.student_no }}</el-descriptions-item><el-descriptions-item label="指导教师">{{ detail?.teacher_name || '—' }}</el-descriptions-item><el-descriptions-item label="状态">{{ detail?.status_cn }}</el-descriptions-item><el-descriptions-item label="审核意见">{{ detail?.review_comment || '—' }}</el-descriptions-item></el-descriptions>
      <h4>材料文件</h4><div v-if="!detail?.files.length">暂无文件</div><div v-for="file in detail?.files || []" :key="file.id" class="detail-file"><span>{{ file.material_type_cn }} · {{ file.original_name }}</span><FileDownload :file-id="file.file_id" :filename="file.original_name" /></div>
      <template #footer>
        <el-button @click="detailVisible = false">关闭</el-button>
        <el-button v-if="detail?.status === 'SUBMITTED'" type="primary" @click="openReview(detail); detailVisible = false">审核材料</el-button>
      </template>
    </el-dialog>
    <el-dialog v-model="reviewVisible" :title="`审核 ${reviewRow?.student_name || ''} 的毕业材料`" width="580px" destroy-on-close>
      <div v-if="reviewFailed" role="status">详情加载失败。<el-button link type="primary" @click="retry">重试</el-button></div>
      <el-skeleton v-else-if="!reviewRow" :rows="4" aria-label="正在读取毕业材料" aria-busy="true" />
      <template v-else>
        <SubmissionChanged :draft="previous" :can-restore="!comment && reviewRow.status === 'SUBMITTED' && !reviewing"
          @restore="comment = previous || ''" />
        <p>{{ reviewRow.student_no }} · {{ reviewRow.status_cn }} · {{ reviewRow.submitted_at?.replace('T', ' ').slice(0, 19) || '暂无提交时间' }}</p>
        <p v-if="reviewRow.plagiarism_rate != null">查重率 {{ reviewRow.plagiarism_rate }}% · {{ reviewRow.plagiarism_source || '未注明平台' }}</p>
        <FileDownload v-if="reviewRow.plagiarism_report_file_id" :file-id="reviewRow.plagiarism_report_file_id"
          :filename="reviewRow.plagiarism_report_name || '查重报告'">下载查重报告</FileDownload>
        <div v-for="file in reviewRow.files" :key="file.id" class="detail-file">
          <span>{{ file.material_type_cn }} · {{ file.original_name }}</span>
          <FileDownload :file-id="file.file_id" :filename="file.original_name" />
        </div>
        <el-input v-if="reviewRow.status === 'SUBMITTED'" v-model="comment" :disabled="reviewing" type="textarea"
          :rows="4" maxlength="500" show-word-limit placeholder="审核意见（退回或驳回时必填）" />
        <p v-else-if="reviewRow.review_comment">{{ reviewRow.review_comment }}</p>
      </template>
      <template #footer>
        <template v-if="reviewRow?.status === 'SUBMITTED'">
          <el-button :loading="reviewing" @click="review('reject')">驳回</el-button>
          <el-button type="warning" plain :loading="reviewing" @click="review('request_revision')">退回修改</el-button>
          <el-button type="primary" :loading="reviewing" @click="review('approve')">通过</el-button>
        </template>
        <el-button v-else @click="reviewVisible = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.materials-page { min-width: 0; }
.materials-top, .selected-bar, .filter-controls {
  display: flex; flex-wrap: wrap; align-items: center; gap: 10px;
}
.materials-top, .selected-bar { justify-content: space-between; margin-bottom: 16px; }
.selected-bar.has-selection { background: var(--gx-wash); color: var(--gx-link); padding: 10px 14px; border-radius: 10px; }
.count-note { align-self: center; margin-left: auto; padding-bottom: 8px; font-size: 13px; color: var(--gx-text-sub); }
.filters {
  display: grid; grid-template-columns: 1.3fr 1fr 1fr minmax(250px, 1.2fr);
  align-items: end; gap: 14px; margin-bottom: 18px;
}
.filters label { display: grid; gap: 7px; min-width: 0; font-size: 13px; color: var(--gx-text-body); }
.filters :deep(.el-select), .filters :deep(.el-input), .filters :deep(.el-date-editor) { width: 100%; min-width: 0; }
.filter-controls { justify-content: flex-end; }
.filter-controls .el-button { margin-left: 0; }
.student-name { display: flex; gap: 10px; align-items: center; }
.student-name input, .student-name > span { flex-shrink: 0; width: 16px; height: 16px; margin: 0; }
.student-name input { accent-color: var(--gx-primary); }
.student-name > span { font-size: 12px; line-height: 16px; text-align: center; color: var(--gx-text-sub); }
.filename + .filename { margin-top: 8px; }
.filename span { color: var(--gx-text-main); font-weight: 500; }
.cell-stack { display:flex; flex-direction:column; gap:1px; }
.cell-stack small { font-size:12px; color:var(--gx-text-sub); font-variant-numeric:tabular-nums; }
.status-tag { display:inline-block; padding:2px 8px; border-radius:5px; font-size:11.5px; font-weight:500; white-space:nowrap; }
.s-pending { color:var(--gx-warning); background:var(--gx-warning-bg); }.s-passed { color:var(--gx-success); background:var(--gx-success-bg); }.s-failed { color:var(--gx-danger); background:var(--gx-danger-bg); }.s-missing { color:var(--gx-text-sub); background:var(--gx-page-bg); }
.pagination-bar { display:flex; justify-content:space-between; align-items:center; gap:12px; padding-top:12px; color:var(--gx-text-sub); font-size:12px; flex-wrap:wrap; }
.detail-file { display:flex; justify-content:space-between; gap:12px; padding:10px 0; border-bottom:1px solid var(--gx-border); overflow-wrap:anywhere; }
.detail-file a { flex-shrink:0; }
@media (max-width: 1150px) { .filters { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width:640px) {
  .filters { grid-template-columns: minmax(0, 1fr); }
  .filter-controls { justify-content: start; gap: 6px; }
  .filter-controls .el-button { padding-inline: 10px; }
  .count-note { flex-basis: 100%; font-size: 12px; padding-bottom: 8px; }
}
</style>
