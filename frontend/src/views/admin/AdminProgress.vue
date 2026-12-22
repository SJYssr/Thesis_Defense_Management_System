<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { usePageCharts } from '@/utils/usePageCharts'
import { ElMessage, ElMessageBox } from 'element-plus'
import { progressApi, materialApi, selectionApi, topicApi } from '@/api/business'
import { STAT_ICONS } from '@/components/statIcons'
import { downloadBlob } from '@/utils/download'
import type { OverdueScanResult } from '@/types/api'

interface Option { id: number; name: string; college_id?: number }
interface ProgressRow { student_id: number; student_name: string; student_no: string; college_name: string | null; major_name: string | null; topic_title: string | null; teacher_name: string | null; current_stage: string; current_stage_cn: string; progress_percent: number; risk_level: string; risk_reason: string | null; updated_at: string | null; academic_year: string | null }
const loading = ref(false)
const rows = ref<ProgressRow[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)
const selected = ref<ProgressRow[]>([])
const summary = ref<any>({ student_total: 0, process_total: 0, not_started: 0, normal: 0, warning: 0, high: 0, completed: 0, stages: [], trend: [] })
const filters = ref<{ years: string[]; colleges: Option[]; majors: Option[]; teachers: Option[] }>({ years: [], colleges: [], majors: [], teachers: [] })
const query = reactive({ year: '', collegeId: undefined as number | undefined, majorId: undefined as number | undefined,
  teacherId: undefined as number | undefined, student: '', status: '' })
const applied = ref({ ...query })
const majorOptions = computed(() => filters.value.majors.filter(m => !query.collegeId || m.college_id === query.collegeId))
const cards = computed(() => [
  { label: '学生总数', value: summary.value.student_total, icon: STAT_ICONS.users, color: '#2563eb', bg: '#d7f0fe' },
  { label: '正常推进', value: summary.value.normal, icon: STAT_ICONS.case, color: '#22c55e', bg: '#ddfef0' },
  { label: '进度滞后', value: summary.value.warning, icon: STAT_ICONS.bars, color: '#f59e0b', bg: '#fef5ea' },
  { label: '严重滞后', value: summary.value.high, icon: STAT_ICONS.doc, color: '#ef4444', bg: '#fee7ed' },
  { label: '已完成', value: summary.value.completed, icon: STAT_ICONS.cap, color: '#8b5cf6', bg: '#edeafd' },
])
const tabs = computed(() => [
  { label: '全部', value: '', count: summary.value.process_total },
  { label: '正常推进', value: 'NORMAL', count: summary.value.normal },
  { label: '进度滞后', value: 'WARNING', count: summary.value.warning },
  { label: '严重滞后', value: 'HIGH', count: summary.value.high },
  { label: '已完成', value: 'COMPLETED', count: summary.value.completed },
])
const distribution = computed(() => [
  { name: '正常', value: summary.value.normal, color: '#2e97fe' },
  { name: '进度滞后', value: summary.value.warning, color: '#f59e0b' },
  { name: '严重滞后', value: summary.value.high, color: '#ef4444' },
  { name: '已完成', value: summary.value.completed, color: '#8b5cf6' },
  { name: '未开始', value: summary.value.not_started, color: '#b8c4d4' },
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
      value: s.value, itemStyle: { color: ['#2e97fe', '#22c55e', '#f59e0b', '#ef4444', '#8b5cf6'][i], borderRadius: [4, 4, 0, 0] } })) }] })
  chartOn(distChartRef.value)?.setOption({ tooltip: { trigger: 'item' }, series: [{ type: 'pie', radius: ['55%', '78%'],
    label: { show: false }, data: distribution.value.map(d => ({ name: d.name, value: d.value, itemStyle: { color: d.color } })) }] })
  chartOn(trendChartRef.value)?.setOption({ grid: { left: 35, right: 10, top: 22, bottom: 38 }, tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: summary.value.trend.map((d: any) => d.date.slice(5)), axisLabel: { fontSize: 10 } },
    yAxis: { type: 'value', minInterval: 1 },
    series: [{ type: 'line', smooth: true, data: summary.value.trend.map((d: any) => d.value),
      itemStyle: { color: '#2e97fe' }, areaStyle: { color: 'rgba(46,151,254,.12)' } }] })
})
function params(extra: Record<string, unknown> = {}) {
  return { page: page.value, page_size: pageSize.value, academic_year: applied.value.year || undefined,
    college_id: applied.value.collegeId, major_id: applied.value.majorId, teacher_id: applied.value.teacherId,
    student: applied.value.student || undefined, risk_level: applied.value.status || undefined, ...extra }
}
async function load() {
  loading.value = true
  try { const res = await progressApi.adminList(params()); rows.value = res.data.items || []; total.value = res.data.total || 0 }
  finally { loading.value = false }
}
async function loadSummary() {
  // P7-B: 不传 academic_year 时后端按当前学年(academic_year_for)统计, 不再全学年累计
  const res = await progressApi.adminSummary(query.year || undefined)
  summary.value = res.data
  await nextTick()
  await drawCharts()
}
async function search() {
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
async function reset() { Object.assign(query, { year: filters.value.years[0] || '', collegeId: undefined, majorId: undefined,
  teacherId: undefined, student: '', status: '' }); await search() }
async function chooseTab(value: string) { query.status = value; await search() }
watch(pageSize, () => {
  if (page.value !== 1) page.value = 1
  else load()
})
watch(page, () => { load() })
watch(() => query.collegeId, () => { query.majorId = undefined })
function statusLabel(row: ProgressRow) { return row.current_stage === 'COMPLETED' ? '已完成' :
  row.risk_level === 'HIGH' ? '严重滞后' : row.risk_level === 'WARNING' ? '进度滞后' : '正常推进' }
function statusClass(row: ProgressRow) { return row.current_stage === 'COMPLETED' ? 's-done' :
  row.risk_level === 'HIGH' ? 's-failed' : row.risk_level === 'WARNING' ? 's-pending' : 's-normal' }
function selectMobile(row: ProgressRow, checked: boolean) { selected.value = checked ?
  [...selected.value.filter(item => item.student_id !== row.student_id), row] :
  selected.value.filter(item => item.student_id !== row.student_id) }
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
    ElMessage.success('提醒已发送'); remindVisible.value = false; selected.value = [] }
  finally { sending.value = false }
}
function csvCell(value: unknown) { return `"${String(value ?? '').replaceAll('"', '""')}"` }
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
  try {
    const res: any = await progressApi.exportXlsx({
      academic_year: applied.value.year || undefined,
      risk_level: applied.value.status || undefined,
      keyword: applied.value.student || undefined,
    })
    downloadBlob(res instanceof Blob ? res : new Blob([res]), `毕设进度台账_${applied.value.year || '当前学年'}.xlsx`)
  } catch { /* 已提示 */ }
  finally { exportingXlsx.value = false }
}
onMounted(async () => {
  try {
    const res = await materialApi.adminFilters()
    filters.value = res.data
    query.year = filters.value.years[0] || ''
    applied.value = { ...query }
    await Promise.all([load(), loadSummary()])
  } catch { /* 请求层展示错误 */ }
})
</script>

<template>
  <div class="progress-page">
    <div class="stat-cards"><div v-for="card in cards" :key="card.label" class="stat-card"><div class="stat-icon" :style="{ background: card.bg, color: card.color }"><svg viewBox="0 0 24 24" fill="currentColor" v-html="card.icon" /></div><div><div class="stat-label">{{ card.label }}</div><div class="stat-num">{{ card.value }}</div></div></div></div>
    <div class="chart-grid">
      <section class="chart-card"><h3>各阶段完成情况</h3><div ref="stageChartRef" class="chart-box" /></section>
      <section class="chart-card"><h3>学生进度分布</h3><div class="donut-wrap"><div class="donut-box"><div ref="distChartRef" class="chart-box" /><div class="donut-center"><strong>{{ summary.student_total }}</strong><small>学生总数</small></div></div><div class="donut-legend"><div v-for="d in distribution" :key="d.name" class="legend-row"><i :style="{ background: d.color }" /><span>{{ d.name }}</span><b>{{ d.value }}</b></div></div></div></section>
      <section class="chart-card"><h3>近 7 天流程更新</h3><div ref="trendChartRef" class="chart-box" /></section>
    </div>
    <div class="filter-card"><div class="filter-grid">
      <label>学年<el-select v-model="query.year" clearable placeholder="当前学年"><el-option v-for="year in filters.years" :key="year" :label="year" :value="year" /></el-select></label>
      <label>学院<el-select v-model="query.collegeId" clearable placeholder="全部学院"><el-option v-for="c in filters.colleges" :key="c.id" :label="c.name" :value="c.id" /></el-select></label>
      <label>专业<el-select v-model="query.majorId" clearable placeholder="全部专业"><el-option v-for="m in majorOptions" :key="m.id" :label="m.name" :value="m.id" /></el-select></label>
      <label>进度状态<el-select v-model="query.status" clearable placeholder="全部状态"><el-option v-for="tab in tabs.slice(1)" :key="tab.value" :label="tab.label" :value="tab.value" /></el-select></label>
      <label>学生姓名 / 学号<el-input v-model="query.student" clearable placeholder="输入姓名或学号" @keyup.enter="search" /></label>
      <label>指导教师<el-select v-model="query.teacherId" clearable placeholder="全部教师"><el-option v-for="t in filters.teachers" :key="t.id" :label="t.name" :value="t.id" /></el-select></label>
    </div><div class="filter-actions"><el-button type="primary" @click="search">查询</el-button><el-button @click="reset">重置</el-button></div></div>
    <div class="table-card"><div class="tab-bar"><div class="tabs"><button v-for="tab in tabs" :key="tab.label" class="tab" :class="{ active: applied.status === tab.value }" @click="chooseTab(tab.value)">{{ tab.label }}（{{ tab.count }}）</button></div><div class="tab-actions"><el-button type="primary" plain @click="openUnassignedDrawer">未选题调剂</el-button><el-button :loading="scanning" @click="runOverdueScan">逾期扫描</el-button><el-button :loading="exportingXlsx" @click="exportXlsx">导出进度台账（Excel）</el-button><el-button @click="exportCsv">导出 CSV</el-button><el-button @click="openRemind(selected.map(row => row.student_id))">批量提醒</el-button></div></div>
      <p class="scope-note">{{ query.year || '当前学年' }} · 已建立流程 {{ summary.process_total }} 条，未开始 {{ summary.not_started }} 人。未开始的学生尚无流程记录。</p>
      <el-table v-loading="loading" :data="rows" class="pg-table" empty-text="暂无符合条件的流程记录" @selection-change="(value: ProgressRow[]) => selected = value">
        <el-table-column type="selection" width="38" />
        <el-table-column type="index" label="序号" width="44" align="center" :index="(i: number) => (page - 1) * pageSize + i + 1" />
        <el-table-column label="学生" min-width="102">
          <template #default="{ row }"><div class="cell-stack"><strong>{{ row.student_name }}</strong><small>{{ row.student_no }}</small></div></template>
        </el-table-column>
        <el-table-column label="学院 / 专业" min-width="136">
          <template #default="{ row }"><div class="cell-stack"><span>{{ row.major_name || '—' }}</span><small>{{ row.college_name || '—' }}</small></div></template>
        </el-table-column>
        <el-table-column prop="topic_title" label="题目名称" min-width="176">
          <template #default="{ row }"><span class="wrap-text">{{ row.topic_title || '暂未选题' }}</span></template>
        </el-table-column>
        <el-table-column prop="teacher_name" label="指导教师" width="76" align="center" />
        <el-table-column prop="current_stage_cn" label="当前阶段" width="84" align="center" />
        <el-table-column label="进度" width="102" align="center"><template #default="{ row }"><el-progress :percentage="row.progress_percent || 0" :stroke-width="7" /></template></el-table-column>
        <el-table-column label="状态" width="88" align="center">
          <template #default="{ row }"><div class="cell-stack center"><span class="status-tag" :class="statusClass(row)">{{ statusLabel(row) }}</span><small>{{ row.updated_at?.slice(5, 10) || '' }}</small></div></template>
        </el-table-column>
        <el-table-column label="操作" width="86" align="center"><template #default="{ row }"><el-button link type="primary" size="small" @click="detail = row; detailVisible = true">查看</el-button><el-button link type="primary" size="small" @click="openRemind([row.student_id])">提醒</el-button></template></el-table-column>
      </el-table>
      <div class="progress-mobile-list"><div v-if="!rows.length" class="mobile-empty">暂无符合条件的流程记录</div><article v-for="row in rows" :key="row.student_id" class="progress-mobile-item"><div class="mobile-top"><el-checkbox :model-value="selected.some(item => item.student_id === row.student_id)" @change="(checked: string | number | boolean) => selectMobile(row, Boolean(checked))" /><strong>{{ row.student_name }} <small>{{ row.student_no }}</small></strong><span class="status-tag" :class="statusClass(row)">{{ statusLabel(row) }}</span></div><p>{{ row.topic_title || '尚未确定题目' }}</p><div class="mobile-meta">{{ row.current_stage_cn }} · {{ row.progress_percent }}% · {{ row.teacher_name || '待分配导师' }}</div><div class="mobile-actions"><el-button link type="primary" @click="detail = row; detailVisible = true">查看</el-button><el-button link type="primary" @click="openRemind([row.student_id])">提醒</el-button></div></article></div>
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
.progress-page { min-width:0; }.stat-cards { display:grid; grid-template-columns:repeat(5,minmax(0,1fr)); gap:12px; margin-bottom:12px; }
.stat-card,.chart-card,.filter-card,.table-card { background:#fff; border-radius:8px; box-shadow:0 1px 4px rgba(15,46,93,.06); }
.stat-card { display:flex; align-items:center; gap:12px; padding:16px; min-width:0; }.stat-icon { width:42px; height:42px; border-radius:10px; display:grid; place-items:center; flex-shrink:0; }.stat-icon svg { width:22px; height:22px; }.stat-label { color:#8a97ad; font-size:12px; }.stat-num { font-size:24px; font-weight:700; color:#1f2d3d; }
.chart-grid { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:12px; margin-bottom:12px; }.chart-card { padding:16px; min-width:0; }.chart-card h3 { margin:0 0 8px; font-size:15px; }.chart-box { width:100%; height:220px; }
.donut-wrap { display:flex; align-items:center; gap:12px; }.donut-box { width:55%; position:relative; min-width:0; }.donut-center { position:absolute; inset:0; display:flex; flex-direction:column; align-items:center; justify-content:center; pointer-events:none; }.donut-center strong { font-size:26px; }.donut-center small { color:#8a97ad; }.donut-legend { flex:1; }.legend-row { display:flex; align-items:center; gap:6px; font-size:12px; padding:4px 0; }.legend-row i { width:8px; height:8px; border-radius:50%; }.legend-row span { flex:1; }.legend-row b { font-weight:600; }
.filter-card { padding:18px; margin-bottom:12px; }.filter-grid { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:16px; }.filter-grid label { display:grid; gap:7px; min-width:0; font-size:13px; color:#3b4a5f; }.filter-grid :deep(.el-select),.filter-grid :deep(.el-input) { width:100%; }.filter-actions { display:flex; justify-content:flex-end; gap:8px; margin-top:16px; }
.table-card { padding:14px; min-width:0; }.tab-bar { display:flex; justify-content:space-between; align-items:center; gap:12px; flex-wrap:wrap; border-bottom:1px solid #ebeef5; }.tabs { display:flex; gap:18px; overflow-x:auto; }.tab { border:0; background:transparent; white-space:nowrap; cursor:pointer; color:#5a6b80; padding:8px 2px 10px; }.tab.active { color:#1878fd; border-bottom:2px solid #1878fd; font-weight:600; }.tab-actions { display:flex; gap:8px; }.scope-note { color:#8a97ad; font-size:12px; }.pg-table :deep(thead th) { background:#fafaf8; color:#52525b; font-size:12px; }
.pg-table :deep(thead th .cell) { white-space:nowrap; padding:0 6px; }
.pg-table :deep(td) { font-size:12px; }
.pg-table :deep(td .cell) { white-space:normal; line-height:1.45; padding:0 6px; }
.cell-stack { display:flex; flex-direction:column; gap:1px; }
.cell-stack.center { align-items:center; }
.cell-stack small { font-size:11px; color:#71717a; font-variant-numeric:tabular-nums; }
.wrap-text { word-break:break-word; }
.status-tag { display:inline-block; padding:2px 8px; border-radius:5px; white-space:nowrap; font-size:11.5px; font-weight:500; }.s-normal { color:#1b5e4a; background:#edf5f1; }.s-pending { color:#925b0a; background:#fdf6e7; }.s-failed { color:#9f2831; background:#fceef0; }.s-done { color:#1b5e4a; background:#edf5f1; }
.pagination-bar { display:flex; justify-content:space-between; align-items:center; gap:12px; flex-wrap:wrap; padding-top:12px; font-size:12px; color:#8a97ad; }.progress-mobile-list { display:none; }.remind-content { margin-top:12px; }
@media (max-width:1200px) { .stat-cards { grid-template-columns:repeat(2,minmax(0,1fr)); }.chart-grid { grid-template-columns:1fr; }.filter-grid { grid-template-columns:repeat(2,minmax(0,1fr)); } }
@media (max-width:640px) { .stat-cards,.filter-grid { grid-template-columns:1fr; }.pg-table { display:none; }.progress-mobile-list { display:grid; gap:12px; }.progress-mobile-item { padding:14px; border:1px solid #e5eaf2; border-radius:8px; min-width:0; }.mobile-top { display:flex; align-items:center; gap:8px; }.mobile-top strong { flex:1; min-width:0; overflow-wrap:anywhere; }.mobile-top small,.mobile-meta { font-size:12px; color:#8995a7; font-weight:400; }.mobile-top .status-tag { flex-shrink:0; }.progress-mobile-item p { overflow-wrap:anywhere; line-height:1.5; }.mobile-actions { display:flex; gap:12px; }.mobile-empty { padding:20px; text-align:center; color:#8995a7; }.tab-actions { width:100%; } }
</style>
