<template>
  <div class="progress-page">
    <MetricStrip :items="statCards" :active="query.risk_level" @select="chooseRisk" />

    <!-- 主体两栏 -->
    <div class="review-layout">
      <div class="review-main">
        <!-- 筛选区 -->
        <div class="filter-card">
          <div class="filter-row">
            <div class="filter-item grow">
              <span class="filter-label">学生姓名</span>
              <el-input v-model="query.keyword" placeholder="姓名 / 学号" clearable class="filter-input" @input="onKeyword" @keyup.enter="onSearch" />
            </div>
            <div class="filter-item">
              <span class="filter-label">当前阶段</span>
              <el-select v-model="query.stage" class="filter-select" clearable @change="onSearch" placeholder="全部阶段">
                <el-option v-for="s in STAGE_OPTIONS" :key="s.value" :label="s.label" :value="s.value" />
              </el-select>
            </div>
            <div class="filter-item">
              <span class="filter-label">进度状态</span>
              <el-select v-model="query.risk_level" class="filter-select" clearable @change="onSearch" placeholder="全部状态">
                <el-option label="正常" value="NORMAL" />
                <el-option label="进度滞后" value="WARNING" />
                <el-option label="严重滞后" value="HIGH" />
              </el-select>
            </div>
            <div class="filter-actions">
              <el-button type="primary" @click="onSearch"><el-icon><Search /></el-icon>&nbsp;查询</el-button>
              <el-button class="reset-btn" @click="onReset"><el-icon><Refresh /></el-icon>&nbsp;重置</el-button>
            </div>
          </div>
        </div>

        <!-- 表格卡 -->
        <div class="table-card">
          <div class="legend-row">
            <button type="button" class="queue-toggle" :aria-pressed="query.awaiting" @click="toggleQueue">
              待我批阅 · {{ counts.awaiting ?? '—' }} 人
            </button>
            <span v-if="query.awaiting" class="queue-hint">材料与周报按提交时间排序</span>
            <span><i class="lg-dot lg-done" />已完成</span>
            <span><i class="lg-dot lg-current" />进行中</span>
            <span><i class="lg-dot lg-todo" />未开始</span>
            <span class="legend-risk"><i class="lg-dot lg-warn" />滞后</span>
            <span><i class="lg-dot lg-high" />严重滞后</span>
          </div>

          <el-table v-loading="loading" :data="items" class="prog-table" :empty-text="query.awaiting ? '当前筛选下没有待批阅记录' : '暂无符合条件的学生'">
            <el-table-column prop="index" label="序号" width="44" align="center" />
            <el-table-column label="学生" width="102">
              <template #default="{ row }">
                <div class="stu-cell">
                  <span class="stu-name">{{ row.student_name || '—' }}</span>
                  <span class="stu-no">{{ row.student_no || '—' }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column prop="topic_title" label="题目名称" min-width="165">
              <template #default="{ row }">
                <span class="topic-title">{{ row.topic_title || '暂未选题' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="7 阶段流程全景" min-width="268">
              <template #default="{ row }">
                <div v-if="row.lifecycle_steps?.length" class="matrix-trail">
                  <el-tooltip
                    v-for="s in row.lifecycle_steps"
                    :key="s.key"
                    :content="`${s.short_label}：${s.status_cn}`"
                    placement="top"
                  >
                    <span class="mx-cell" :class="cellClass(s)">{{ s.short_label }}</span>
                  </el-tooltip>
                </div>
                <span v-else class="topic-title">{{ row.current_stage_cn || '—' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="下一步" min-width="128">
              <template #default="{ row }">
                <router-link v-if="row.review_target" class="review-target" :to="row.review_target.route">
                  批阅{{ row.review_target.label }} →
                  <small v-if="row.review_target.count > 1">共 {{ row.review_target.count }} 项待批阅</small>
                </router-link>
                <span v-else-if="row.blockers?.length" class="blocker-text">{{ row.blockers[0] }}</span>
                <span v-else class="blocker-ok">已达成</span>
              </template>
            </el-table-column>
            <el-table-column label="总体进度" width="104" align="center">
              <template #default="{ row }">
                <div class="bar-cell">
                  <el-progress
                    :percentage="row.progress_percent || 0" :stroke-width="7" :show-text="false"
                    :color="barColor(row.risk_level)"
                  />
                  <span class="bar-num">{{ row.progress_percent || 0 }}%</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="进度状态" width="84" align="center">
              <template #default="{ row }">
                <div class="status-cell">
                  <span class="status-tag" :class="riskClass(row.risk_level)">{{ riskCn(row.risk_level) }}</span>
                  <span v-if="row.updated_at" class="cell-subdate">{{ fmtDate(row.updated_at).slice(5) }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="84" align="center">
              <template #default="{ row }">
                <el-button link type="primary" size="small" @click="openDetail(row)">查看</el-button>
                <el-button link type="warning" size="small" @click="remind(row)">提醒</el-button>
              </template>
            </el-table-column>
          </el-table>

          <div class="pagination-bar">
            <span class="page-total">共 {{ total }} 条数据</span>
            <el-select v-model="pageSize" size="small" class="page-size" @change="onSearch">
              <el-option label="10条/页" :value="10" />
              <el-option label="20条/页" :value="20" />
            </el-select>
            <el-pagination
              v-model:current-page="page" :page-size="pageSize" :total="total"
              background layout="prev, pager, next, jumper" class="pager" @current-change="load"
            />
          </div>
        </div>
      </div>

    </div>

    <!-- 详情: 弹窗展示（不再常驻右侧占位） -->
    <el-dialog v-model="detailVisible" title="学生详细信息" width="min(780px, 94vw)" append-to-body destroy-on-close class="detail-dialog">
      <template v-if="detail">
          <div class="panel-body">
            <div v-if="action" class="next-step">
              <div>
                <strong>{{ action.title }}</strong>
                <p>{{ action.detail }}</p>
              </div>
              <router-link v-if="action.route" :to="action.route">
                {{ action.cta }} →
              </router-link>
            </div>
            <div class="sec-title"><i class="sec-icon blue" />基本信息</div>
            <div class="info-rows">
              <div class="info-row"><span class="k">学生姓名</span><span class="v">{{ detail.student_name || '—' }}</span></div>
              <div class="info-row"><span class="k">学号</span><span class="v">{{ detail.student_no || '—' }}</span></div>
              <div class="info-row"><span class="k">所属专业</span><span class="v">{{ detail.major_name || '—' }}</span></div>
              <div class="info-row"><span class="k">题目名称</span><span class="v">{{ detail.topic_title || '暂未选题' }}</span></div>
              <div class="info-row"><span class="k">指导教师</span><span class="v">{{ detail.teacher_name || '—' }}</span></div>
              <div class="info-row">
                <span class="k">总体进度</span>
                <span class="v bar-line">
                  <el-progress
                    :percentage="detail.progress_percent || 0" :stroke-width="8" :show-text="false"
                    :color="barColor(detail.risk_level)" class="bar-inline"
                  />
                  <b>{{ detail.progress_percent || 0 }}%</b>
                </span>
              </div>
              <div class="info-row"><span class="k">进度状态</span><span class="status-tag" :class="riskClass(detail.risk_level)">{{ riskCn(detail.risk_level) }}</span></div>
            </div>

            <div v-if="enabled" class="coach">
              <div class="sec-title">
                <i class="sec-icon purple" />AI 指导建议
                <el-switch v-model="preferences.automatic" size="small" class="sec-action" active-text="自动提示" />
                <el-button v-if="analysing" link type="danger" size="small" @click="stop">停止</el-button>
                <el-button v-else link type="primary" size="small" @click="analyse">
                  {{ analysis ? '重新分析' : '开始分析' }}
                </el-button>
              </div>
              <div v-if="analysing" class="content-block" role="status">
                {{ currentTask?.stageText }}<span v-if="currentTask?.received"> · 已接收 {{ currentTask.received }} 字</span>
              </div>
              <template v-else-if="analysis">
                <ProgressSummary :analysis="analysis" />
                <div v-if="analysis.problems?.length" class="content-block">
                  <strong>存在问题：</strong>
                  <ul><li v-for="(p, i) in analysis.problems" :key="i">{{ p }}</li></ul>
                </div>
                <div v-if="analysis.suggestions?.length" class="content-block">
                  <strong>改进建议：</strong>
                  <ul><li v-for="(s, i) in analysis.suggestions" :key="i">{{ s }}</li></ul>
                </div>
              </template>
              <div v-else class="content-block muted-block" role="status">
                {{ currentTask?.error || (waiting ? '即将核对已交材料和近期周报…' : detail.completed ? '该生已完成全部流程。' : '可手动分析已交材料和近期周报。') }}
              </div>
            </div>

            <div class="sec-title"><i class="sec-icon cyan" />七个阶段的办理进度</div>
            <div v-if="detail.blockers?.length" class="detail-blockers">
              <span>距离毕业尚缺：</span>
              <span v-for="b in detail.blockers" :key="b" class="db-chip">{{ b }}</span>
            </div>
            <div class="stage-list">
              <div v-for="t in (detail.full_lifecycle?.length ? detail.full_lifecycle : detail.timeline || [])" :key="t.key || t.stage" class="stage-item">
                <i class="stage-dot" :class="t.done ? 'done' : t.status === 'NOT_SUBMITTED' || t.locked ? 'todo' : 'doing'" />
                <span class="stage-name">{{ t.label || t.stage_cn }}</span>
                <span class="stage-date">{{ t.reviewed_at || t.submitted_at ? (t.reviewed_at || t.submitted_at).slice(0, 10) : (t.deadline ? `截止 ${t.deadline.slice(0, 10)}` : '—') }}</span>
                <span class="status-tag" :class="t.done ? 's-passed' : (t.status === 'REJECTED' || t.status === 'RESUBMIT_REQUIRED' || t.overdue) ? 's-high' : t.locked || t.status === 'NOT_SUBMITTED' ? 's-withdraw' : 's-warn'">{{ t.status_cn }}</span>
              </div>
            </div>
          </div>
          <div class="panel-footer single">
            <el-button type="primary" class="remind-btn" @click="remind(detail, suggestedReminder, action?.context)">
              <el-icon><Promotion /></el-icon>&nbsp;{{ suggestedReminder ? '编辑建议提醒' : action?.can_remind ? '编辑进度提醒' : '另写消息' }}
            </el-button>
          </div>
        </template>
    </el-dialog>

    <ProgressReminderDialog ref="reminder" />
  </div>
</template>

<script setup lang="ts">
import MetricStrip from '@/components/MetricStrip.vue'
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useProgressAnalysis } from '@/utils/useProgressAnalysis'
import ProgressSummary from '@/components/ProgressSummary.vue'
import ProgressReminderDialog from '@/components/ProgressReminderDialog.vue'
import { Search, Refresh, Promotion, User, CircleCheck, Clock, Warning } from '@element-plus/icons-vue'
import { progressApi } from '@/api/business'
import { usePagedList } from '@/utils/usePagedList'
import { workflowRevision } from '@/stores/app'
import { useRoute } from 'vue-router'
import { currentSessionGeneration } from '@/api/session'

const STAGE_VALUE_CN: Record<string, string> = {
  SELECTION: '选题', OPENING: '开题', MIDTERM: '中期', FINAL: '终期', MATERIAL: '毕业材料', COMPLETED: '已完成',
}
const STAGE_OPTIONS = Object.entries(STAGE_VALUE_CN).map(([value, label]) => ({ value, label }))

const route = useRoute()
const query = reactive({ keyword: '', stage: '', risk_level: route.query.risk_level === 'HIGH' ? 'HIGH' : '',
  awaiting: route.query.awaiting === '1' })
const counts = reactive<Record<string, number | null>>({ all: null, normal: null, warning: null, high: null, awaiting: null })
const statCards = computed(() => [
  { label: '本学年指导学生', key: '', value: counts.all, icon: User },
  { label: '进度正常', key: 'NORMAL', value: counts.normal, icon: CircleCheck, tone: 'ok',
    ratio: pct(counts.normal, counts.all) },
  { label: '进度滞后', key: 'WARNING', value: counts.warning, icon: Clock, tone: 'warn',
    ratio: pct(counts.warning, counts.all) },
  { label: '严重滞后', key: 'HIGH', value: counts.high, icon: Warning, tone: 'alert',
    ratio: pct(counts.high, counts.all) },
])
function pct(value: number | null, all: number | null) {
  return value !== null && all ? Math.round((value / all) * 100) : 0
}

const { page, pageSize, rows, rowOffset, total, loading, load, search, reload } = usePagedList<any>(
  async (params, signal) => {
    const result = await progressApi.teacherStudents(params, signal)
    if (!signal.aborted && result.data.summary) Object.assign(counts, result.data.summary)
    return result
  },
  () => ({
    keyword: query.keyword.trim() || undefined, stage: query.stage || undefined, risk_level: query.risk_level || undefined,
    awaiting_feedback: query.awaiting || undefined, include_summary: true,
  }), 10,
)
const items = computed(() => rows.value.map((row, i) => ({ ...row, index: rowOffset.value + i + 1 })))
let keywordTimer: ReturnType<typeof setTimeout> | undefined
function onKeyword() {
  clearTimeout(keywordTimer)
  keywordTimer = setTimeout(onSearch, 350)
}
onBeforeUnmount(() => clearTimeout(keywordTimer))
function onSearch() { clearTimeout(keywordTimer); return search() }
function onReset() {
  Object.assign(query, { keyword: '', stage: '', risk_level: '', awaiting: false })
  return onSearch()
}
function chooseRisk(level: string) {
  if (!level) return onReset()
  query.risk_level = query.risk_level === level ? '' : level
  return onSearch()
}
function toggleQueue() {
  query.awaiting = !query.awaiting
  return onSearch()
}

function cellClass(step: { done: boolean; status: string; current?: boolean; overdue?: boolean }) {
  if (step.done) return 'mx-done'
  if (step.status === 'REJECTED' || step.status === 'RESUBMIT_REQUIRED' || step.overdue) return 'mx-err'
  if (step.status === 'SUBMITTED' || step.status === 'PENDING' || step.status === 'SCHEDULED') return 'mx-wait'
  if (step.current) return 'mx-cur'
  return 'mx-todo'
}
function barColor(risk: string) {
  if (risk === 'HIGH') return '#9e474e'
  if (risk === 'WARNING') return '#c08a34'
  return '#1b5e4a'
}
function riskCn(risk: string) {
  return risk === 'HIGH' ? '严重滞后' : risk === 'WARNING' ? '进度滞后' : '正常'
}
function riskClass(risk: string) {
  return risk === 'HIGH' ? 's-high' : risk === 'WARNING' ? 's-warn' : 's-passed'
}
function fmtDate(value?: string | null) { return (value || '—').replace('T', ' ').slice(0, 16) }

/* ---------- 右侧详情 + AI 分析 ---------- */
const detail = ref<any>(null)
const detailVisible = ref(false)
const { currentTask, analysis, busy: analysing, waiting, preferences, enabled, suggestedReminder,
  run: analyse, stop } = useProgressAnalysis(() => detailVisible.value ? detail.value : null)
const action = computed(() => analysis.value?.teacher_action || detail.value?.teacher_action)
let detailRequest = 0

function clearDetail() {
  detailRequest++
  detail.value = null
}
watch(detailVisible, visible => { if (!visible) clearDetail() }, { flush: 'sync' })
onBeforeUnmount(clearDetail)

async function openDetail(row: any, refresh = false) {
  if (!refresh) clearDetail()
  else detailRequest++
  const owner = currentSessionGeneration()
  const request = detailRequest
  const { data } = await progressApi.teacherStudentDetail(row.student_id)
  if (request === detailRequest && owner === currentSessionGeneration() && row.student_id === data.student_id) {
    detail.value = data
    detailVisible.value = true
  }
}

const reminder = ref<InstanceType<typeof ProgressReminderDialog>>()
function remind(row: any, preset?: string, expected?: string) {
  return reminder.value?.open(row, preset, expected)
}

watch(workflowRevision, () => {
  void reload()
  if (detailVisible.value && detail.value) void openDetail(detail.value, true)
})
onMounted(load)
</script>

<style scoped>
/* 主体两栏 */
.review-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
  align-items: start;
}
.review-main { min-width: 0; display: flex; flex-direction: column; gap: 12px; }

/* 筛选区 */
.filter-card {
  background: #fff;
  border-radius: 8px;
  padding: 12px 14px;
  box-shadow: 0 1px 4px rgb(24 41 88 / 5%);
}
.filter-row { display: flex; align-items: center; gap: 14px; }
.filter-item { display: flex; align-items: center; gap: 8px; }
.filter-item.grow { flex: 1; min-width: 0; }
.filter-label { font-size: 13px; color: var(--gx-text-body); white-space: nowrap; }
.filter-input { width: 200px; }
.filter-select { width: 140px; }
.filter-actions { margin-left: auto; display: flex; gap: 8px; }
.reset-btn { border: 1px solid var(--gx-border); color: var(--gx-text-body); }

/* 表格卡 */
.table-card {
  background: #fff;
  border-radius: 8px;
  padding: 12px 14px 8px;
  box-shadow: 0 1px 4px rgb(24 41 88 / 5%);
}
.queue-toggle { cursor: pointer; background: #fff; color: var(--gx-primary); border: 1px solid #afcfc0; border-radius: 6px; padding: 6px 10px; font: inherit; font-weight: 600; }
.queue-toggle[aria-pressed="true"] { color: #fff; background: var(--gx-primary); border-color: var(--gx-primary); }
.queue-hint { color: #426756; }
.review-target { font-weight: 600; color: var(--gx-primary); text-underline-offset: 3px; }
.review-target small { display: block; font-size: 12px; font-weight: 400; color: var(--gx-text-body); }
.legend-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 14px;
  font-size: 12px;
  color: var(--gx-text-body);
  margin-bottom: 8px;
}
.legend-row span { display: flex; align-items: center; gap: 5px; }
.lg-dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }
.lg-done { background: var(--gx-success); }
.lg-current { background: var(--gx-primary); }
.lg-todo { background: var(--gx-border-strong); }
.lg-warn { background: #f59e0b; }
.lg-high { background: var(--gx-danger); }

.prog-table :deep(thead th) {
  background: var(--gx-surface-subtle);
  color: var(--gx-text-body);
  font-weight: 600;
  font-size: 12px;
  padding: 8px 0;
}
.prog-table :deep(thead th .cell) { white-space: nowrap; padding: 0 6px; }
.prog-table :deep(td) { font-size: 12px; color: var(--gx-text-body); padding: 9px 0; }
.prog-table :deep(td .cell) { white-space: normal; line-height: 1.45; padding: 0 6px; }
.prog-table :deep(.el-button + .el-button) { margin-left: 6px; }
.stu-cell { display: flex; flex-direction: column; gap: 1px; }
.stu-name { color: var(--gx-text-main); font-weight: 600; }
.stu-no { font-size: 11px; color: var(--gx-text-sub); font-variant-numeric: tabular-nums; }
.topic-title { color: var(--gx-text-main); font-weight: 500; word-break: break-word; }
.status-cell { display: flex; flex-direction: column; align-items: center; gap: 2px; }
.cell-subdate { font-size: 10.5px; color: var(--gx-text-muted); font-variant-numeric: tabular-nums; white-space: nowrap; }

/* 进度节点 */
.dot-trail { display: flex; align-items: center; }
.dot { width: 10px; height: 10px; border-radius: 50%; flex-shrink: 0; }
.dot.done { background: var(--gx-success); }
.dot.current { background: var(--gx-primary); box-shadow: 0 0 0 3px rgba(24, 120, 253, 0.18); }
.dot.todo { background: #d5dde8; }
.dot-line { flex: 1; height: 2px; min-width: 8px; }
.dot-line.done { background: var(--gx-success); }
.dot-line.current { background: var(--gx-primary); }
.dot-line.todo { background: var(--gx-border); }
.dot-label { font-size: 10px; color: var(--gx-text-sub); margin: 0 4px 0 2px; white-space: nowrap; }
.dot-trail .dot-label:last-child { margin-right: 0; }

/* 进度条 */
.bar-cell { display: flex; align-items: center; gap: 8px; }
.bar-cell :deep(.el-progress) { flex: 1; }
.bar-num { font-size: 12px; color: var(--gx-text-body); width: 38px; text-align: right; }

/* 状态标签 */
.status-tag {
  display: inline-block;
  padding: 2px 10px;
  border-radius: 10px;
  font-size: 11px;
  line-height: 18px;
}
.s-passed { color: var(--gx-success); background: var(--gx-success-bg); }
.s-pending { color: var(--gx-warning); background: var(--gx-warning-bg); }
.s-warn { color: #d97706; background: var(--gx-warning-bg); }
.s-high { color: var(--gx-danger); background: var(--gx-danger-bg); }
.s-failed { color: var(--gx-danger); background: var(--gx-danger-bg); }
.s-withdraw { color: var(--gx-text-sub); background: var(--gx-border); }

/* 分页 */
.pagination-bar { display: flex; align-items: center; padding: 10px 4px 2px; }
.page-total { font-size: 12px; color: var(--gx-text-sub); margin-right: 12px; }
.page-size { width: 96px; margin-right: 12px; }
.pager { margin-left: auto; }

/* 右侧详情面板 */
.detail-panel {
  background: #fff;
  border-radius: 8px;
  box-shadow: 0 1px 4px rgb(24 41 88 / 5%);
  display: flex;
  flex-direction: column;
  min-height: 640px;
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 16px 12px;
  border-bottom: 1px solid var(--gx-border);
}
.panel-head h3 { font-size: 15px; color: var(--gx-text-main); margin: 0; }
.panel-close { color: var(--gx-text-sub); cursor: pointer; }
.panel-close:hover { color: var(--gx-primary); }
.panel-empty { flex: 1; display: flex; flex-direction: column; justify-content: center; }
.panel-body { flex: 1; padding: 14px 16px; overflow-y: auto; }
.sec-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--gx-text-main);
  margin: 4px 0 10px;
}
.sec-icon { width: 16px; height: 16px; border-radius: 4px; flex-shrink: 0; }
.sec-icon.blue { background: var(--gx-primary); }
.sec-icon.cyan { background: #0e7490; }
.sec-icon.purple { background: var(--gx-purple); }
.coach { margin: 16px 0; border-block: 1px solid #e2ebe6; padding: 12px 0; }
.coach .sec-title { flex-wrap: wrap; row-gap: 6px; }
.coach .content-block:last-child { margin-bottom: 0; }
.sec-action { margin-left: auto; }
.info-rows { margin-bottom: 16px; }
.info-row { display: flex; padding: 5px 0; font-size: 12.5px; line-height: 1.5; }
.info-row .k { width: 72px; flex-shrink: 0; color: var(--gx-text-sub); }
.info-row .v { flex: 1; min-width: 0; color: var(--gx-text-body); overflow-wrap: anywhere; }
.bar-line { display: flex; align-items: center; gap: 8px; }
.bar-line :deep(.el-progress) { flex: 1; }
.bar-line b { font-size: 12.5px; color: var(--gx-text-main); }

.stage-list { margin-bottom: 16px; }
.stage-item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 7px 0 7px 6px;
  font-size: 12.5px;
}
.stage-item::before {
  content: '';
  position: absolute;
  left: 11px;
  top: 24px;
  bottom: -8px;
  width: 1px;
  background: #e5eaf2;
}
.stage-item:last-child::before { display: none; }
.stage-dot { width: 11px; height: 11px; border-radius: 50%; flex-shrink: 0; }
.stage-dot.done { background: var(--gx-primary); }
.stage-dot.doing { background: var(--gx-warning); }
.stage-dot.todo { background: var(--gx-border-strong); }
.matrix-trail {
  display: flex;
  align-items: center;
  gap: 3px;
  flex-wrap: wrap;
}
.mx-cell {
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 11px;
  line-height: 17px;
  white-space: nowrap;
  border: 1px solid transparent;
}
.mx-done { background: var(--gx-primary-light); color: var(--gx-primary); border-color: var(--gx-primary-border); font-weight: 500; }
.mx-cur { background: var(--gx-text-main); color: #ffffff; font-weight: 500; }
.mx-wait { background: var(--gx-warning-bg); color: var(--gx-warning); border-color: #f0dfba; }
.mx-err { background: var(--gx-danger-bg); color: var(--gx-danger); border-color: #f0ccd1; }
.mx-todo { background: var(--gx-page-bg); color: var(--gx-text-muted); }
.blocker-text { font-size: 12px; color: var(--gx-text-body); }
.blocker-ok { font-size: 12px; color: var(--gx-primary); font-weight: 500; }
.detail-blockers {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 10px;
  padding: 8px 10px;
  border-radius: 7px;
  background: var(--gx-surface-subtle);
  border: 1px solid var(--gx-border);
  font-size: 12px;
  color: var(--gx-text-sub);
}
.db-chip {
  padding: 2px 7px;
  border-radius: 5px;
  background: var(--gx-page-bg);
  color: var(--gx-text-body);
}
.stage-name { color: var(--gx-text-main); font-weight: 500; }
.stage-date { flex: 1; color: var(--gx-text-sub); font-size: 11.5px; text-align: right; margin-right: 8px; }

.ai-risk-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: #5e6d82;
  margin-bottom: 10px;
  flex-wrap: wrap;
}
.muted-note { color: #a8b3c5; }
.content-block {
  background: var(--gx-surface-subtle);
  border-radius: 8px;
  padding: 10px 12px;
  font-size: 12.5px;
  color: var(--gx-text-main);
  line-height: 1.7;
  margin-bottom: 10px;
}
.content-block ul { margin: 4px 0 0; padding-left: 18px; }
.content-block.muted-block { color: var(--gx-text-sub); }
.panel-footer {
  display: flex;
  padding: 12px 16px;
  border-top: 1px solid var(--gx-border);
}
.panel-footer.single { justify-content: stretch; }
.remind-btn { width: 100%; }

@media (max-width: 1200px) {
  .review-layout { grid-template-columns: 1fr; }
  .detail-panel { min-height: 0; }
}
@media (max-width: 900px) {

  .filter-row { flex-wrap: wrap; }
  .filter-item { flex: 1 1 220px; min-width: 0; }
  .filter-item.grow { flex: 1 1 220px; }
  .filter-item :deep(.el-input), .filter-item :deep(.el-select) { width: 100%; }
  .filter-actions { margin-left: 0; }
  .dot-trail .dot-label { display: none; }
  .dot-trail .dot-line { min-width: 12px; }
}
@media (max-width: 600px) {

  .filter-item { flex-basis: 100%; }
  .filter-actions { flex-basis: 100%; }
  .pagination-bar { flex-wrap: wrap; gap: 10px; }
  .pager { margin-left: 0; max-width: 100%; overflow-x: auto; }
}

/* 详情弹窗: 内容区自管滚动, 去掉 el-dialog 默认内边距 */
.panel-body { max-height: 62vh; overflow-y: auto; }
.panel-footer { padding: 12px 16px; border-top: 1px solid var(--gx-border); }
.next-step { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; margin-bottom: 18px; padding: 14px; border-radius: 8px; background: var(--gx-primary-light); color: #164534; }
.next-step div { flex: 1 1 230px; min-width: 0; }
.next-step p { margin: 5px 0 0; font-size: 13px; line-height: 1.55; overflow-wrap: anywhere; white-space: pre-line; max-height: 96px; overflow: auto; }
.next-step a { font-weight: 600; color: #175942; text-underline-offset: 3px; }
</style>
