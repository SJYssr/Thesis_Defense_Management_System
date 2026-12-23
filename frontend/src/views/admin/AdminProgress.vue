<script setup lang="ts">
import StatusFilters from '@/components/StatusFilters.vue'
import RecordTable from '@/components/RecordTable.vue'
import { academicYear, loadPublicConfig } from '@/stores/app'
import { csvCell } from '@/utils/csv'
import MetricStrip from '@/components/MetricStrip.vue'
import { User, CircleCheck, Clock, Warning, Medal } from '@element-plus/icons-vue'
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { usePageCharts } from '@/utils/usePageCharts'
import { ElMessage, ElMessageBox } from 'element-plus'
import { progressApi, materialApi, selectionApi, topicApi } from '@/api/business'
import { downloadBlob } from '@/utils/download'
import type { OverdueScanResult } from '@/types/api'

interface Option { id: number; name: string; college_id?: number }
interface ProgressRow { student_id: number; student_name: string; student_no: string; college_name: string | null; major_name: string | null; topic_title: string | null; teacher_name: string | null; completed_at: string | null; current_stage: string; current_stage_cn: string; progress_percent: number; risk_level: string; risk_reason: string | null; updated_at: string | null; academic_year: string | null }
const loading = ref(false)
const rows = ref<ProgressRow[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)
const checked = ref<number[]>([])
watch(rows, () => { checked.value = [] }, { flush: 'sync' })
const summary = ref<any>({ student_total: 0, process_total: 0, not_started: 0, normal: 0, warning: 0, high: 0, completed: 0, stages: [], trend: [] })
const filters = ref<{ years: string[]; colleges: Option[]; majors: Option[]; teachers: Option[] }>({ years: [], colleges: [], majors: [], teachers: [] })
const query = reactive({ year: '', collegeId: undefined as number | undefined, majorId: undefined as number | undefined,
  teacherId: undefined as number | undefined, student: '', status: '' })
const applied = ref({ ...query })
const majorOptions = computed(() => filters.value.majors.filter(m => !query.collegeId || m.college_id === query.collegeId))
const cards = computed(() => [
  { label: '学生总数', value: summary.value.student_total, icon: User },
  { label: '正常推进', value: summary.value.normal, icon: CircleCheck, tone: 'ok' },
  { label: '进度滞后', value: summary.value.warning, icon: Clock, tone: 'warn' },
  { label: '严重滞后', value: summary.value.high, icon: Warning, tone: 'alert' },
  { label: '已完成', value: summary.value.completed, icon: Medal, tone: 'violet' },
])
const tabs = computed(() => [
  { label: '全部', value: '', count: summary.value.process_total },
  { label: '正常推进', value: 'NORMAL', count: summary.value.normal },
  { label: '进度滞后', value: 'WARNING', count: summary.value.warning },
  { label: '严重滞后', value: 'HIGH', count: summary.value.high },
  { label: '已完成', value: 'COMPLETED', count: summary.value.completed },
].map(item => ({
  ...item,
  count: applied.value.collegeId || applied.value.majorId || applied.value.teacherId || applied.value.student ? null : item.count,
})))
const distribution = computed(() => [
  { name: '正常', value: summary.value.normal, color: '#4556db' },
  { name: '进度滞后', value: summary.value.warning, color: '#f3a35c' },
  { name: '严重滞后', value: summary.value.high, color: '#d05a6c' },
  { name: '已完成', value: summary.value.completed, color: '#9274d9' },
  { name: '未开始', value: summary.value.not_started, color: '#d5dced' },
])
const detail = ref<ProgressRow | null>(null)
const detailVisible = ref(false)
const remindVisible = ref(false)
const remindIds = ref<number[]>([])
const remindForm = reactive({ title: '毕业设计进度提醒', content: '' })
const sending = ref(false)
// 未选题调剂抽屉
const unassignedVisible = ref(false)
const unassignedLoading = ref(false)
const unassignedKeyword = ref('')
const unassignedRows = ref<any[]>([])
const unassignedTotal = ref(0)
const allocateVisible = ref(false)
const allocating = ref(false)
const allocateStudent = ref<any>(null)
const availableTopics = ref<any[]>([])
const allocateForm = reactive({ topic_id: null as number | null, reason: '' })

async function loadUnassigned() {
  unassignedLoading.value = true
  try {
    const res = await selectionApi.unassignedStudents({
      page: 1, page_size: 100, keyword: unassignedKeyword.value.trim() || undefined,
    })
    unassignedRows.value = res.data.items || []
    unassignedTotal.value = res.data.total || 0
  } finally { unassignedLoading.value = false }
}
async function openUnassignedDrawer() {
  unassignedVisible.value = true
  await loadUnassigned()
}
async function openAllocateDialog(row: any) {
  allocateStudent.value = row
  allocateForm.topic_id = null
  allocateForm.reason = ''
  allocateVisible.value = true
  try {
    const res = await topicApi.adminList({ page: 1, page_size: 100, status: 'PUBLISHED' })
    availableTopics.value = (res.data.items || []).filter((t: any) => (t.approved_count || 0) < (t.max_students || 1))
  } catch { availableTopics.value = [] }
}
async function submitAllocate() {
  if (!allocateStudent.value || !allocateForm.topic_id) {
    ElMessage.warning('请选择要调剂分配的题目'); return
  }
  allocating.value = true
  try {
    await selectionApi.allocate({
      student_id: allocateStudent.value.student_id,
      topic_id: allocateForm.topic_id,
      reason: allocateForm.reason.trim() || undefined,
    })
    ElMessage.success(`已为 ${allocateStudent.value.student_name} 完成选题调剂`)
    allocateVisible.value = false
    await Promise.all([loadUnassigned(), load(), loadSummary()])
  } catch { /* 拦截器已提示 */ }
  finally { allocating.value = false }
}
const stageChartRef = ref<HTMLElement>()
const distChartRef = ref<HTMLElement>()
const trendChartRef = ref<HTMLElement>()
const drawCharts = usePageCharts(chartOn => {
  chartOn(stageChartRef.value)?.setOption({ grid: { left: 38, right: 10, top: 22, bottom: 38 }, tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: summary.value.stages.map((s: any) => s.name), axisLabel: { fontSize: 10 } },
    yAxis: { type: 'value', minInterval: 1 },
    series: [{ type: 'bar', barMaxWidth: 24, data: summary.value.stages.map((s: any, i: number) => ({
      value: s.value, itemStyle: { color: ['#4556db', '#50c2a6', '#f3a35c', '#d05a6c', '#9274d9'][i], borderRadius: [4, 4, 0, 0] } })) }] })
  chartOn(distChartRef.value)?.setOption({ tooltip: { trigger: 'item' }, series: [{ type: 'pie', radius: ['66%', '81%'], padAngle: 2, stillShowZeroSum: false,
    label: { show: false }, data: distribution.value.map(d => ({ name: d.name, value: d.value, itemStyle: { color: d.color } })) }] })
  chartOn(trendChartRef.value)?.setOption({ grid: { left: 35, right: 10, top: 22, bottom: 38 }, tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: summary.value.trend.map((d: any) => d.date.slice(5)), axisLabel: { fontSize: 10 } },
    yAxis: { type: 'value', minInterval: 1 },
    series: [{ type: 'line', smooth: true, data: summary.value.trend.map((d: any) => d.value),
      itemStyle: { color: '#4556db' }, areaStyle: { color: 'rgba(69,86,219,.11)' } }] })
})
function params(extra: Record<string, unknown> = {}) {
  return { page: page.value, page_size: pageSize.value, academic_year: applied.value.year || undefined,
    college_id: applied.value.collegeId, major_id: applied.value.majorId, teacher_id: applied.value.teacherId,
    student: applied.value.student || undefined, risk_level: applied.value.status || undefined, ...extra }
}
let latestList = 0
async function load() {
  const request = ++latestList
  loading.value = true
  try {
    const res = await progressApi.adminList(params())
    if (request !== latestList) return
    rows.value = res.data.items || []
    total.value = res.data.total || 0
  } finally {
    if (request === latestList) loading.value = false
  }
}
let latestSummary = 0
async function loadSummary() {
  const request = ++latestSummary
  const res = await progressApi.adminSummary(applied.value.year || undefined)
  if (request !== latestSummary) return
  summary.value = res.data
  await nextTick()
  await drawCharts()
}
async function search() {
  query.year ||= academicYear.value
  query.status ||= ''
  applied.value = { ...query }
  if (page.value !== 1) {
    page.value = 1
    await loadSummary()
    return
  }
  await Promise.all([load(), loadSummary()])
}

/** P7-B: 逾期扫描; celery 入队路径 scanned=0, 不能对用户说「扫描 0 条」 */
const scanning = ref(false)
async function runOverdueScan() {
  try {
    await ElMessageBox.confirm('将扫描当前学年的全部毕业流程，把逾期节点标记为滞后并生成提醒任务。', '逾期扫描',
      { confirmButtonText: '开始扫描', cancelButtonText: '取消', type: 'warning' })
  } catch {
    return
  }
  scanning.value = true
  try {
    const res = await progressApi.overdueScan()
    const data = (res.data || {}) as OverdueScanResult
    if (data.mode === 'celery') {
      ElMessage.success(`已提交后台扫描${data.queued ? '（任务已入队）' : ''}，完成后分布会自动更新`)
    } else {
      ElMessage.success(`扫描完成：处理 ${data.scanned ?? 0} 条流程，分 ${data.batches ?? 0} 批`)
    }
    await Promise.all([load(), loadSummary()])
  } finally { scanning.value = false }
}
async function reset() { Object.assign(query, { year: academicYear.value || filters.value.years[0] || '', collegeId: undefined, majorId: undefined,
  teacherId: undefined, student: '', status: '' }); await search() }
async function chooseTab(value: string) { query.status = value; await search() }
watch(pageSize, () => {
  if (page.value !== 1) page.value = 1
  else load()
})
watch(page, () => { load() })
watch(() => query.collegeId, () => { query.majorId = undefined })
function statusLabel(row: ProgressRow) { return row.completed_at ? '已完成' :
  row.risk_level === 'HIGH' ? '严重滞后' : row.risk_level === 'WARNING' ? '进度滞后' : '正常推进' }
function statusClass(row: ProgressRow) { return row.completed_at ? 's-done' :
  row.risk_level === 'HIGH' ? 's-failed' : row.risk_level === 'WARNING' ? 's-pending' : 's-normal' }
function openRemind(ids: number[]) {
  if (!ids.length) { ElMessage.warning('请先勾选要提醒的学生'); return }
  remindIds.value = [...new Set(ids)]; remindForm.content = ''; remindVisible.value = true
}
async function sendRemind() {
  if (!remindForm.content.trim()) { ElMessage.warning('请填写提醒内容'); return }
  try {
    await ElMessageBox.confirm(`确认向 ${remindIds.value.length} 名学生发送提醒？`, '发送进度提醒', { type: 'warning' })
  } catch {
    return
  }
  sending.value = true
  try { await progressApi.adminRemind({ student_ids: remindIds.value, title: remindForm.title, content: remindForm.content })
    ElMessage.success('提醒已发送'); remindVisible.value = false; checked.value = [] }
  finally { sending.value = false }
}
async function exportCsv() {
  // 导出范围以点击时为准，后续分页不再读取页面上的筛选条件。
  const exportParams = params({ page: 1, page_size: 100 })
  const first = await progressApi.adminList(exportParams)
  const all: ProgressRow[] = [...(first.data.items || [])]
  for (let p = 2; p <= Math.ceil((first.data.total || 0) / 100); p++) {
    const res = await progressApi.adminList({ ...exportParams, page: p }); all.push(...(res.data.items || []))
  }
  const lines = [['学年', '学生姓名', '学号', '学院', '专业', '题目', '指导教师', '当前阶段', '进度', '风险', '更新时间'].join(',')]
  for (const row of all) lines.push([row.academic_year, row.student_name, row.student_no, row.college_name,
    row.major_name, row.topic_title, row.teacher_name, row.current_stage_cn, `${row.progress_percent}%`,
    statusLabel(row), row.updated_at].map(csvCell).join(','))
  downloadBlob(new Blob(['\uFEFF', lines.join('\r\n')], { type: 'text/csv;charset=utf-8' }), '毕业设计进度.csv')
}
const exportingXlsx = ref(false)
async function exportXlsx() {
  exportingXlsx.value = true
  const exportYear = applied.value.year
  try {
    const res: any = await progressApi.exportXlsx({
      academic_year: applied.value.year || undefined,
      risk_level: applied.value.status === 'COMPLETED' ? undefined : applied.value.status || undefined,
      stage: applied.value.status === 'COMPLETED' ? 'COMPLETED' : undefined,
      keyword: applied.value.student || undefined,
    })
    downloadBlob(res instanceof Blob ? res : new Blob([res]), `毕设进度台账_${exportYear || '当前学年'}.xlsx`)
  } catch { /* 已提示 */ }
  finally { exportingXlsx.value = false }
}
onMounted(async () => {
  try {
    await loadPublicConfig()
    const res = await materialApi.adminFilters()
    filters.value = res.data
    if (academicYear.value && !filters.value.years.includes(academicYear.value)) {
      filters.value.years.unshift(academicYear.value)
    }
    query.year = academicYear.value || filters.value.years[0] || ''
    applied.value = { ...query }
    await Promise.all([load(), loadSummary()])
  } catch { /* 请求层展示错误 */ }
})
</script>

<template>
  <div class="progress-page">
    <div class="year-overview">
      <span>{{ applied.year ? applied.year + ' 学年概览' : '当前学年概览' }}</span>
      <span>已建立流程 {{ summary.process_total }} 条，尚未开始 {{ summary.not_started }} 人</span>
    </div>
    <MetricStrip :items="cards" />
    <div class="chart-grid">
      <section class="chart-card"><h3>各阶段完成情况</h3><div ref="stageChartRef" class="chart-box" /></section>
      <section class="chart-card"><h3>学生进度分布</h3><div class="donut-wrap"><div class="donut-box"><div ref="distChartRef" class="chart-box" /><div class="donut-center"><strong>{{ summary.student_total }}</strong><small>学生总数</small></div></div><div class="donut-legend"><div v-for="d in distribution" :key="d.name" class="legend-row"><i :style="{ background: d.color }" /><span>{{ d.name }}</span><b>{{ d.value }}</b></div></div></div></section>
      <section class="chart-card"><h3>近 7 天流程更新</h3><div ref="trendChartRef" class="chart-box" /></section>
    </div>
    <div class="filter-card"><div class="filter-grid">
      <label>学年<el-select v-model="query.year" placeholder="当前学年" :aria-label="'学年 ' + (query.year || '当前学年')"><el-option v-for="year in filters.years" :key="year" :label="year" :value="year" /></el-select></label>
      <label>学院<el-select v-model="query.collegeId" clearable placeholder="全部学院"><el-option v-for="c in filters.colleges" :key="c.id" :label="c.name" :value="c.id" /></el-select></label>
      <label>专业<el-select v-model="query.majorId" clearable placeholder="全部专业"><el-option v-for="m in majorOptions" :key="m.id" :label="m.name" :value="m.id" /></el-select></label>
      <label>进度状态<el-select v-model="query.status" clearable placeholder="全部状态"><el-option v-for="tab in tabs.slice(1)" :key="tab.value" :label="tab.label" :value="tab.value" /></el-select></label>
      <label>学生姓名 / 学号<el-input v-model="query.student" clearable placeholder="输入姓名或学号" @keyup.enter="search" /></label>
      <label>指导教师<el-select v-model="query.teacherId" clearable placeholder="全部教师"><el-option v-for="t in filters.teachers" :key="t.id" :label="t.name" :value="t.id" /></el-select></label>
      <div class="filter-actions">
        <el-button type="primary" icon="Search" @click="search">查询</el-button>
        <el-button icon="Refresh" @click="reset">重置</el-button>
      </div>
    </div></div>
    <div class="table-card">
      <StatusFilters label="按进度筛选" :value="applied.status" :options="tabs" @change="chooseTab" />
      <div class="record-tools">
        <el-checkbox v-if="rows.length" :model-value="checked.length === rows.length"
          :indeterminate="!!checked.length && checked.length < rows.length"
          @change="checked = $event ? rows.map(row => row.student_id) : []">全选本页</el-checkbox>
        <el-button v-if="checked.length" type="primary" @click="openRemind(checked)">批量提醒（{{ checked.length }}）</el-button>
        <el-button type="primary" plain @click="openUnassignedDrawer">未选题调剂</el-button>
        <el-button :loading="scanning" @click="runOverdueScan">逾期扫描</el-button>
        <el-button class="tool-end" :loading="exportingXlsx" @click="exportXlsx">导出进度台账（Excel）</el-button>
        <el-button @click="exportCsv">导出 CSV</el-button>
      </div>
      <p v-if="applied.collegeId || applied.majorId || applied.teacherId" class="scope-note">
        CSV 使用列表筛选。Excel 台账不按学院、专业或导师筛选。
      </p>
      <RecordTable label="毕设进度" :rows="rows" :loading="loading" empty="暂无符合条件的流程记录"
        :columns="[
          { field: 'person', label: '学生', width: '16%', placement: 'title' },
          { field: 'department', label: '学院与专业', width: '15%' },
          { field: 'topic', label: '题目' },
          { field: 'teacher_name', label: '指导教师', width: '10%' },
          { field: 'progress', label: '当前阶段', width: '15%' },
          { field: 'status', label: '状态', width: '12%', placement: 'status' },
          { field: 'actions', label: '操作', width: '12%', placement: 'actions' },
        ]">
        <template #person="{ row }">
          <div class="check-person">
            <input type="checkbox" v-model="checked" :value="row.student_id" :aria-label="'选择' + row.student_name" />
            <div>{{ row.student_name }}<small>{{ row.student_no }}</small></div>
          </div>
        </template>
        <template #department="{ row }">
          {{ row.major_name || '—' }}<small class="sub">{{ row.college_name || '—' }}</small>
        </template>
        <template #topic="{ row }">
          {{ row.topic_title || '暂未选题' }}
        </template>
        <template #progress="{ row }">
          {{ row.current_stage_cn }}
          <el-progress :percentage="row.progress_percent || 0" :stroke-width="6" />
        </template>
        <template #status="{ row }">
          <span class="status-tag" :class="statusClass(row)">{{ statusLabel(row) }}</span>
          <small class="sub">{{ row.updated_at?.slice(5, 10) || '' }}</small>
        </template>
        <template #actions="{ row }">
          <el-button link type="primary" @click="detail = row; detailVisible = true">查看</el-button>
          <el-button link type="primary" @click="openRemind([row.student_id])">提醒</el-button>
        </template>
      </RecordTable>
      <div class="pagination-bar"><span>共 {{ total }} 条流程记录</span><el-pagination v-model:current-page="page" v-model:page-size="pageSize" :total="total" :page-sizes="[10, 20, 50]" layout="sizes, prev, pager, next" /></div>
    </div>
    <el-dialog v-model="detailVisible" :title="`${detail?.student_name || '学生'}的毕设进度`" width="620px"><el-descriptions :column="1" border><el-descriptions-item label="学号">{{ detail?.student_no }}</el-descriptions-item><el-descriptions-item label="题目">{{ detail?.topic_title || '—' }}</el-descriptions-item><el-descriptions-item label="指导教师">{{ detail?.teacher_name || '—' }}</el-descriptions-item><el-descriptions-item label="阶段">{{ detail?.current_stage_cn }}</el-descriptions-item><el-descriptions-item label="进度">{{ detail?.progress_percent }}%</el-descriptions-item><el-descriptions-item label="风险原因">{{ detail?.risk_reason || '无' }}</el-descriptions-item></el-descriptions></el-dialog>
    <el-dialog v-model="remindVisible" :title="`向 ${remindIds.length} 名学生发送提醒`" width="520px"><el-input v-model="remindForm.title" maxlength="255" placeholder="提醒标题" /><el-input v-model="remindForm.content" type="textarea" :rows="4" maxlength="2000" placeholder="提醒内容" class="remind-content" /><template #footer><el-button @click="remindVisible = false">取消</el-button><el-button type="primary" :loading="sending" @click="sendRemind">发送提醒</el-button></template></el-dialog>

    <!-- 未选题调剂抽屉 -->
    <el-drawer v-model="unassignedVisible" title="当前学年未选题学生调剂" size="760px" append-to-body>
      <div style="display:flex;gap:10px;margin-bottom:14px;align-items:center">
        <el-input v-model="unassignedKeyword" placeholder="搜索学生姓名 / 学号" clearable style="width:260px" @keyup.enter="loadUnassigned" />
        <el-button type="primary" @click="loadUnassigned">查询</el-button>
        <span style="margin-left:auto;font-size:12.5px;color:#71717a">共 {{ unassignedTotal }} 名未最终选题学生</span>
      </div>
      <el-table v-loading="unassignedLoading" :data="unassignedRows" empty-text="当前学年所有在籍学生均已完成选题">
        <el-table-column label="学生" min-width="130">
          <template #default="{ row }">
            <div class="cell-stack"><strong>{{ row.student_name }}</strong><small>{{ row.student_no }}</small></div>
          </template>
        </el-table-column>
        <el-table-column label="学院 / 专业" min-width="150">
          <template #default="{ row }">
            <div class="cell-stack"><span>{{ row.major_name || '—' }}</span><small>{{ row.college_name || '—' }}</small></div>
          </template>
        </el-table-column>
        <el-table-column label="当前申请状态" min-width="180">
          <template #default="{ row }">
            <span v-if="row.pending_proposal_title" class="status-tag s-pending">自拟待审：{{ row.pending_proposal_title }}</span>
            <span v-else-if="row.has_pending_selection" class="status-tag s-pending" :title="row.pending_topic_title">有待审申请：{{ row.pending_topic_title }}</span>
            <span v-else class="status-tag s-failed">尚未申请</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="100" align="center">
          <template #default="{ row }">
            <el-tooltip v-if="row.pending_proposal_title" content="请等待导师审核或由学生撤回申报">
              <span>待处理申报</span>
            </el-tooltip>
            <el-button v-else link type="primary" size="small" @click="openAllocateDialog(row)">调剂选题</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-drawer>

    <!-- 调剂指派题目弹窗 -->
    <el-dialog v-model="allocateVisible" :title="`为 ${allocateStudent?.student_name || ''} 调剂选题`" width="540px" append-to-body destroy-on-close>
      <el-form label-position="top">
        <el-form-item label="选择有余量的已发布题目" required>
          <el-select v-model="allocateForm.topic_id" filterable placeholder="请选择题目" style="width:100%">
            <el-option
              v-for="t in availableTopics"
              :key="t.id"
              :label="`${t.title}（${t.teacher_name || '导师'} · 余 ${t.max_students - t.approved_count}）`"
              :value="t.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="调剂说明（选填）">
          <el-input v-model="allocateForm.reason" type="textarea" :rows="3" maxlength="500" placeholder="如：选题截止后由教务统一协调分配" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="allocateVisible = false">取消</el-button>
        <el-button type="primary" :loading="allocating" @click="submitAllocate">确认调剂</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.progress-page { min-width:0; }
.chart-card,.filter-card,.table-card { background:#fff; border-radius:8px; box-shadow:0 1px 4px rgb(24 41 88 / 5%); }

.chart-grid { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:12px; margin-bottom:12px; }.chart-card { padding:16px; min-width:0; }.chart-card h3 { margin:0 0 8px; font-size:15px; }.chart-box { width:100%; height:220px; }
.donut-wrap { display:flex; align-items:center; gap:12px; }.donut-box { width:55%; position:relative; min-width:0; }.donut-center { position:absolute; inset:0; display:flex; flex-direction:column; align-items:center; justify-content:center; pointer-events:none; }.donut-center strong { font-size:26px; }.donut-center small { color:var(--gx-text-sub); }.donut-legend { flex:1; }.legend-row { display:flex; align-items:center; gap:6px; font-size:12px; padding:4px 0; }.legend-row i { width:8px; height:8px; border-radius:50%; }.legend-row span { flex:1; }.legend-row b { font-weight:600; }
.filter-card { padding: 18px; margin-bottom: 16px; }
.filter-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; }
.filter-grid label { display: grid; gap: 6px; min-width: 0; font-size: 13px; color: var(--gx-text-body); }
.filter-actions { grid-column: span 2; align-self: end; display: flex; justify-content: flex-end; }
.year-overview, .pagination-bar { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; font-size: 13px; color: var(--gx-text-sub); }
.year-overview { margin-bottom: 12px; }
.year-overview span:first-child { color: var(--gx-text-body); font-weight: 600; }
.check-person { display: flex; align-items: center; gap: 10px; }
.check-person input { margin: 0; width: 17px; height: 17px; cursor: pointer; accent-color: var(--gx-primary); flex: none; }
.record-tools .el-checkbox { margin-right: 6px; }
.scope-note, .sub { display: block; color: var(--gx-text-sub); font-size: 12px; }
.status-tag { display: inline-block; padding: 3px 9px; white-space: nowrap; font-size: 12px; }
.s-normal { color: var(--gx-success); background: var(--gx-success-bg); }
.s-pending { color: var(--gx-warning); background: var(--gx-warning-bg); }
.s-failed { color: var(--gx-danger); background: var(--gx-danger-bg); }
.s-done { color: var(--gx-link); background: var(--gx-primary-light); }
.remind-content { margin-top: 12px; }
@media (max-width: 1200px) {
  .chart-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .chart-grid > :last-child { grid-column: 1/-1; }
  .filter-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 740px) {
  .chart-grid { grid-template-columns: 1fr; }
  .chart-box { height: 185px; }
  .filter-card { padding: 14px; }
  .filter-actions .el-button { flex: 1; }
}
</style>
