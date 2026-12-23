<template>
  <div class="ai-progress-page">
    <section ref="analysisPanel" class="focus-panel" aria-label="进度分析与跟进">
      <div class="summary">
        <div>
          <h2><img src="/art/spark.svg" alt="" />{{ counts.all === null ? '进度概览' : riskStudents.length ? '建议跟进 ' + riskStudents.length + ' 位学生' : '暂无进度滞后的学生' }}</h2>
          <p v-if="riskStudents.length">其中 {{ counts.high }} 人严重滞后。请核对材料和指导记录后再发送提醒。</p>
          <p v-else>选择一位学生，核对当前阶段和待办材料。</p>
        </div>
        <router-link to="/teacher/students">查看学生名单 →</router-link>
      </div>
      <div class="focus-grid">
      <div class="analysis-card">
        <div class="card-head">
          <div class="head-title">个人进度分析</div>
          <span v-if="analysisTime" class="head-time">更新时间：{{ analysisTime }}</span>
        </div>
        <div class="ai-select-row">
          <el-select v-model="selectedId" @change="chosen = $event" filterable placeholder="选择学生" size="default" class="ai-select">
            <el-option v-for="s in students" :key="s.student_id" :label="`${s.student_name} · ${s.student_no}`" :value="s.student_id" />
          </el-select>
          <el-button type="primary" :loading="busy" :disabled="!enabled || !selectedId" @click="analyse()">
            <el-icon><MagicStick /></el-icon>&nbsp;{{ analysis ? '重新分析' : '分析' }}
          </el-button>
          <el-button v-if="busy" type="danger" plain size="default" @click="stopAnalyse()">停止</el-button>
        </div>
        <div v-if="enabled" class="auto-row">
          <el-switch v-model="preferences.automatic" size="small" active-text="自动提示" />
          <span v-if="waiting">即将核对该生进度…</span>
        </div>
        <div v-if="busy" class="ai-conclusion streaming-box" role="status">
          <div class="ai-risk-row">
            <el-icon class="is-loading" color="#36b395"><Loading /></el-icon>
            <span class="stream-stage">{{ currentTask?.stageText || '正在流式分析中…' }}</span>
            <small v-if="currentTask?.snapshot" class="muted-note">
              规则引擎: {{ riskCn(currentTask.snapshot.rule_risk) }} · 进度 {{ currentTask.snapshot.progress_percent }}%
            </small>
          </div>
          <div class="stream-tip">
            <span v-if="currentTask?.received">已接收 {{ currentTask.received }} 字 · </span>
            {{ currentTask?.automatic ? '切换学生时会停止自动分析' : '手动分析可在后台继续' }}
          </div>
        </div>
        <el-alert
          v-else-if="currentTask?.error"
          type="error"
          :title="currentTask.error"
          :closable="false"
          show-icon
        />
        <template v-else-if="analysis">
          <div class="ai-conclusion">
            <div class="ai-risk-row">
              <span>{{ analysis.rule_snapshot?.current_stage_cn }}</span>
              <span class="status-tag" :class="riskClass(analysis.risk_level)">{{ riskCn(analysis.risk_level) }}</span>
              <small class="muted-note">进度 {{ analysis.rule_snapshot?.progress_percent }}%</small>
            </div>
            <ProgressSummary :analysis="analysis" link />
          </div>
        </template>
        <div v-else-if="enabled && completed" class="ai-conclusion empty">该生已完成全部流程。需要复盘时可手动分析。</div>
        <div v-else class="ai-conclusion empty">{{ !enabled ? '当前未开启 AI 服务。' : preferences.automatic ? '选定学生后自动核对已交材料、周报和当前进度。' : '已暂停自动提示。选择学生后可手动分析。' }}</div>
      </div>
      <div class="analysis-card">
        <div class="card-head">
          <div class="head-title">跟进建议</div>
          <el-button v-if="suggestedReminder" size="small" class="gen-btn" @click="useSuggestion">
            <el-icon><Promotion /></el-icon>&nbsp;编辑建议提醒
          </el-button>
        </div>
        <div v-if="analysis?.suggestions?.length" class="suggestion-list">
          <div v-for="(s, i) in analysis.suggestions" :key="i" class="suggestion-item" :class="`sg-${Number(i) % 4}`">
            <span class="sg-no">{{ Number(i) + 1 }}</span>{{ s }}
          </div>
        </div>
        <div v-else class="ai-conclusion empty">分析完成后，可核对建议并编辑发给学生的提醒。</div>
      </div>
      </div>
    </section>

    <MetricStrip :items="statCards" />

    <div class="plot-grid">
      <div class="chart-card">
        <div class="card-head"><div class="head-title">阶段分布</div></div>
        <div class="donut-wrap">
          <div class="donut-chart">
            <div ref="stagePieRef" class="chart-box donut-box" />
            <div class="donut-center"><b>{{ students.length }}</b><span>指导学生</span></div>
          </div>
          <div class="donut-legend">
            <div v-for="s in stageDistribution" :key="s.name" class="dl-item">
              <i :style="{ background: s.color }" />
              <span class="dl-name">{{ s.name }}</span>
              <span class="dl-val">{{ s.value }}（{{ pctOf(s.value, students.length) }}%）</span>
            </div>
          </div>
        </div>
      </div>
      <div class="chart-card">
        <div class="card-head"><div class="head-title">各阶段平均进度</div></div>
        <div ref="stageBarRef" class="chart-box" />
      </div>
      <div class="chart-card">
        <div class="card-head"><div class="head-title">进度风险分布</div></div>
        <div class="donut-wrap">
          <div class="donut-chart">
            <div ref="riskPieRef" class="chart-box donut-box" />
            <div class="donut-center"><b>{{ students.length }}</b><span>指导学生</span></div>
          </div>
          <div class="donut-legend">
            <div v-for="r in riskDistribution" :key="r.name" class="dl-item">
              <i :style="{ background: r.color }" />
              <span class="dl-name">{{ r.name }}</span>
              <span class="dl-val">{{ r.value }}（{{ pctOf(r.value, students.length) }}%）</span>
            </div>
          </div>
        </div>
      </div>
      <div class="chart-card">
        <div class="card-head"><div class="head-title">学生进度明细</div></div>
        <div class="student-bars">
          <div v-for="s in students" :key="s.student_id" class="student-bar-row">
            <span class="sb-name">{{ s.student_name }}</span>
            <el-progress
              :percentage="s.progress_percent || 0" :stroke-width="8" :show-text="false"
              :color="barColor(s.risk_level)" class="sb-bar"
            />
            <span class="sb-num">{{ s.progress_percent || 0 }}%</span>
          </div>
          <el-empty v-if="!students.length" description="暂无学生进度" :image-size="60" />
        </div>
      </div>
    </div>

    <!-- 需要重点关注的学生 -->
    <div class="risk-card">
      <div class="card-head">
        <div class="head-title">需要重点关注的学生<span v-if="riskStudents.length">（共 {{ riskStudents.length }} 人）</span></div>
      </div>
      <RecordTable label="需跟进的学生" :rows="riskStudents" row-key="student_id" empty="当前没有需要重点关注的学生"
        :columns="[
          { field: 'student', label: '学生', width: '15%', placement: 'title' },
          { field: 'topic_title', label: '题目' },
          { field: 'current_stage_cn', label: '当前阶段', width: '12%' },
          { field: 'progress', label: '进度', width: '16%' },
          { field: 'risk', label: '风险等级', width: '12%', placement: 'status' },
          { field: 'actions', label: '操作', width: '17%', placement: 'actions' },
        ]">
        <template #student="{ row }">
          {{ row.student_name || '—' }}
          <small>{{ row.student_no || '—' }}</small>
        </template>
        <template #progress="{ row }">
          <div class="bar-cell">
            <el-progress :percentage="row.progress_percent || 0" :stroke-width="8" :show-text="false" :color="barColor(row.risk_level)" />
            <span class="bar-num">{{ row.progress_percent || 0 }}%</span>
          </div>
        </template>
        <template #risk="{ row }">
          <span class="status-tag" :class="riskClass(row.risk_level)">{{ riskCn(row.risk_level) }}</span>
        </template>
        <template #actions="{ row }">
          <el-button link type="primary" :disabled="!enabled" @click="showAnalysis(row.student_id)">分析</el-button>
          <el-button link type="primary" @click="remind(row)">发送提醒</el-button>
        </template>
      </RecordTable>
    </div>

    <ProgressReminderDialog ref="reminder" />
  </div>
</template>

<script setup lang="ts">
import RecordTable from '@/components/RecordTable.vue'
import MetricStrip from '@/components/MetricStrip.vue'
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { usePageCharts } from '@/utils/usePageCharts'
import { useProgressAnalysis } from '@/utils/useProgressAnalysis'
import ProgressSummary from '@/components/ProgressSummary.vue'
import ProgressReminderDialog from '@/components/ProgressReminderDialog.vue'
import { Loading, MagicStick, Promotion, User, CircleCheck, Clock, Warning } from '@element-plus/icons-vue'
import { loadProgressRoster } from '@/utils/progressRoster'
import { workflowRevision } from '@/stores/app'
import { useAiTasksStore } from '@/stores/aiTasks'

const students = ref<any[]>([])
const counts = reactive<Record<string, number | null>>({ all: null, normal: null, warning: null, high: null })
const statCards = computed(() => [
  { label: '指导学生总数', value: counts.all, icon: User },
  { label: '进度正常', value: counts.normal, icon: CircleCheck, tone: 'ok',
    ratio: pctOf(counts.normal, counts.all) },
  { label: '进度滞后', value: counts.warning, icon: Clock, tone: 'warn',
    ratio: pctOf(counts.warning, counts.all) },
  { label: '存在风险', value: counts.high, icon: Warning, tone: 'alert',
    ratio: pctOf(counts.high, counts.all) },
])
function pctOf(value: number | null | undefined, all: number | null | undefined) {
  return value !== null && value !== undefined && all ? Math.round((value / all) * 100) : 0
}

const STAGE_CN: Record<string, string> = {
  SELECTION: '选题', OPENING: '开题报告', MIDTERM: '中期检查', FINAL: '终期材料', MATERIAL: '毕业材料', COMPLETED: '已完成',
}
const STAGE_COLORS = ['#5668e9', '#ffb473', '#50c2a6', '#9372d8', '#db6477', '#93a1c9']

const stageDistribution = computed(() => {
  const groups = new Map<string, number>()
  students.value.forEach((s) => {
    const name = STAGE_CN[s.current_stage] || s.current_stage_cn || '未知'
    groups.set(name, (groups.get(name) || 0) + 1)
  })
  return [...groups.entries()].map(([name, value], i) => ({ name, value, color: STAGE_COLORS[i % STAGE_COLORS.length] }))
})

const riskDistribution = computed(() => [
  { name: '正常', value: counts.normal || 0, color: '#36b395' },
  { name: '进度滞后', value: counts.warning || 0, color: '#ef9f55' },
  { name: '严重滞后', value: counts.high || 0, color: '#cf5965' },
].filter(r => r.value > 0))

const riskStudents = computed(() => students.value.filter(s => s.risk_level && s.risk_level !== 'NORMAL'))

function barColor(risk: string) {
  if (risk === 'HIGH') return '#cf5965'
  if (risk === 'WARNING') return '#ef9f55'
  return '#36b395'
}
function riskCn(risk: string) {
  return risk === 'HIGH' ? '严重风险' : risk === 'WARNING' ? '轻度滞后' : '正常'
}
function riskClass(risk: string) {
  return risk === 'HIGH' ? 's-high' : risk === 'WARNING' ? 's-warn' : 's-passed'
}

/* ---------- 图表 ---------- */
const stageBarRef = ref<HTMLElement>()
const stagePieRef = ref<HTMLElement>()
const riskPieRef = ref<HTMLElement>()
const renderCharts = usePageCharts(chartOn => {
  const bar = chartOn(stageBarRef.value)
  const stagePie = chartOn(stagePieRef.value)
  const riskPie = chartOn(riskPieRef.value)

  const stageNames = stageDistribution.value.map(item => item.name)
  const avgByStage = stageNames.map((name) => {
    const rows = students.value.filter(s => (STAGE_CN[s.current_stage] || s.current_stage_cn || '未知') === name)
    return Math.round(rows.reduce((acc, r) => acc + (r.progress_percent || 0), 0) / rows.length)
  })
  bar?.setOption({
    grid: { left: 44, right: 16, top: 24, bottom: 32 },
    tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: stageNames, axisLabel: { interval: 0, fontSize: 11, rotate: stageNames.length > 4 ? 25 : 0 } },
    yAxis: { type: 'value', max: 100, axisLabel: { formatter: '{value}%' } },
    series: [{ type: 'bar', barMaxWidth: 30, data: avgByStage.map((v, i) => ({
      value: v, itemStyle: { color: STAGE_COLORS[i % STAGE_COLORS.length], borderRadius: [4, 4, 0, 0] },
    })) }],
  })

  stagePie?.setOption({
    tooltip: { trigger: 'item' },
    series: [{ type: 'pie', radius: ['69%', '85%'], center: ['50%', '50%'],
      data: stageDistribution.value.map(s => ({ name: s.name, value: s.value, itemStyle: { color: s.color } })),
      label: { show: false }, padAngle: 2, stillShowZeroSum: false }],
  })

  riskPie?.setOption({
    tooltip: { trigger: 'item' },
    series: [{ type: 'pie', radius: ['69%', '85%'], center: ['50%', '50%'],
      data: riskDistribution.value.map(r => ({ name: r.name, value: r.value, itemStyle: { color: r.color } })),
      label: { show: false }, padAngle: 2, stillShowZeroSum: false }],
  })

})

/* ---------- 数据加载 ---------- */
let reading: AbortController | undefined
async function load() {
  reading?.abort()
  const controller = new AbortController()
  reading = controller
  try {
    const roster = await loadProgressRoster(controller.signal)
    if (controller.signal.aborted) return
    students.value = roster
  } catch (error) {
    if (controller.signal.aborted) return
    throw error
  }
  counts.all = students.value.length
  counts.normal = students.value.filter(s => s.risk_level === 'NORMAL').length
  counts.warning = students.value.filter(s => s.risk_level === 'WARNING').length
  counts.high = students.value.filter(s => s.risk_level === 'HIGH').length
  await nextTick()
  await renderCharts()
}

/* 自动分析仅响应本页主动选择，恢复手动任务不重复生成。 */
const aiTasks = useAiTasksStore()
const selectedId = computed<number | undefined>({
  get: () => aiTasks.selectedProgressStudentId,
  set: (val) => { aiTasks.selectedProgressStudentId = val },
})
const chosen = ref<number>()
const { currentTask, analysis, analysisTime, busy, waiting, completed, enabled, preferences, suggestedReminder,
  run, stop: stopAnalyse } = useProgressAnalysis(
  () => students.value.find(s => s.student_id === selectedId.value),
  () => !!chosen.value && chosen.value === selectedId.value,
)
function analyse(id?: number) {
  if (id !== undefined) selectedId.value = id
  run()
}

const analysisPanel = ref<HTMLElement>()
function showAnalysis(id: number) {
  analyse(id)
  analysisPanel.value?.scrollIntoView({ block: 'start' })
}

function useSuggestion() {
  const preset = suggestedReminder.value
  const studentId = selectedId.value
  if (studentId === undefined || !preset) return
  const target = students.value.find(s => s.student_id === studentId)
  if (target) return remind(target, preset, analysis.value?.teacher_action?.context)
}

const reminder = ref<InstanceType<typeof ProgressReminderDialog>>()
function remind(row: any, preset?: string, expected?: string) {
  return reminder.value?.open(row, preset, expected)
}

watch(workflowRevision, load)
onBeforeUnmount(() => reading?.abort())
onMounted(load)
</script>

<style scoped>
/* 图表卡 */
.focus-panel { margin-bottom: 18px; border: 1px solid var(--gx-border); border-radius: 16px; background: white; overflow: hidden; scroll-margin-top: 14px; }
.summary, .summary h2 { display: flex; align-items: center; gap: 12px; }
.summary { padding: 20px 24px; background: var(--gx-navy); color: #fff; justify-content: space-between; flex-wrap: wrap; }
.summary h2 { font-size: 19px; margin: 0; }
.summary h2 img { width: 20px; filter: brightness(0) invert(1); }
.summary p { color: var(--gx-cloud); margin: 6px 0 0; font-size: 13px; }
.summary a { text-decoration: none; border-radius: 9px; padding: 8px 14px; color: white; font-weight: 500; border: 1px solid rgb(255 255 255 / 40%); }
.summary a:hover { background: rgb(255 255 255 / 10%); }
.focus-grid, .plot-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 18px; }
.focus-grid { padding: 20px 24px; gap: 24px; }
.plot-grid { margin-bottom: 18px; }
.analysis-card { min-width: 0; overflow-wrap: anywhere; }
.analysis-card + .analysis-card { border-left: 1px solid var(--gx-border); padding-left: 24px; }
.chart-card, .analysis-card { container-type: inline-size; min-width: 0; }

.chart-card {
  background: #ffffff;
  border: 1px solid var(--gx-border);
  border-radius: 10px;
  padding: 16px 18px;
  min-height: 270px;
  display: flex;
  flex-direction: column;
}
.card-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
  flex-wrap: wrap;
}
.head-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 16px;
  font-weight: 600;
  color: var(--gx-text-main);
}
.head-time { margin-left: auto; font-size: 11px; color: var(--gx-text-muted); }
.chart-box { flex: 1; min-height: 210px; }

.donut-wrap { display: flex; align-items: center; gap: 10px; flex: 1; }
.donut-chart { position: relative; width: 180px; height: 200px; flex-shrink: 0; }
.donut-box { min-height: 0; width: 100%; height: 100%; }
.donut-center {
  position: absolute;
  left: 0;
  right: 0;
  top: 50%;
  transform: translateY(-50%);
  text-align: center;
  pointer-events: none;
}
.donut-center b { display: block; font-size: 25px; color: var(--gx-text-main); font-variant-numeric: tabular-nums; line-height: 1.1; }
.donut-center span { font-size: 11px; color: var(--gx-text-sub); }
.donut-legend { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 8px; }
.dl-item { display: flex; align-items: center; gap: 7px; font-size: 12px; color: var(--gx-text-body); }
.dl-item i { width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }
.dl-name { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.dl-val { color: var(--gx-text-main); white-space: nowrap; font-variant-numeric: tabular-nums; }

/* AI 卡 */
.ai-select-row { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 6px; }
.auto-row { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; margin-bottom: 8px; font-size: 12px; color: var(--gx-text-sub); }
.ai-select { flex: 1 1 135px; min-width: 0; }
.ai-conclusion {
  background: var(--gx-surface-subtle);
  border: 1px solid var(--gx-border);
  border-radius: 8px;
  padding: 12px 14px;
  font-size: 13px;
  line-height: 1.75;
  color: var(--gx-text-body);
  flex: 1;
  overflow-y: auto;
}
.ai-conclusion.empty { color: var(--gx-text-sub); }
.ai-risk-row { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; flex-wrap: wrap; }

.muted-note { color: var(--gx-text-sub); }
.gen-btn { border: 1px solid var(--gx-border-strong); color: var(--gx-text-body); }

/* 学生进度明细 */
.student-bars { flex: 1; max-height: 230px; display: flex; flex-direction: column; gap: 12px; overflow-y: auto; }
.student-bar-row { display: flex; align-items: center; gap: 10px; font-size: 12px; }
.sb-name { width: 64px; text-align: right; color: var(--gx-text-body); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; flex-shrink: 0; }
.sb-bar { flex: 1; }
.sb-num { width: 38px; color: var(--gx-text-body); text-align: right; font-variant-numeric: tabular-nums; }

/* 建议列表 */
.suggestion-list { flex: 1; display: flex; flex-direction: column; gap: 8px; overflow-y: auto; }
.suggestion-item {
  display: flex;
  gap: 9px;
  align-items: flex-start;
  background: var(--gx-surface-subtle);
  border: 1px solid var(--gx-border);
  border-radius: 8px;
  padding: 9px 12px;
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--gx-text-body);
}
.sg-no {
  width: 18px;
  height: 18px;
  border-radius: 5px;
  color: #ffffff;
  font-size: 11px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  margin-top: 2px;
}
.sg-0 .sg-no { background: var(--gx-text-main); }
.sg-1 .sg-no { background: var(--gx-primary); }
.sg-2 .sg-no { background: #4a6b82; }
.sg-3 .sg-no { background: var(--gx-warning); }

/* 风险学生表 */
.risk-card {
  background: #fff;
  border: 1px solid var(--gx-border);
  border-radius: 16px;
  padding: 16px 18px 10px;
}
.bar-cell { display: flex; align-items: center; gap: 8px; }
.bar-cell :deep(.el-progress) { flex: 1; }
.bar-num { font-size: 12px; color: var(--gx-text-body); width: 38px; text-align: right; font-variant-numeric: tabular-nums; }

/* 状态标签 */
.status-tag {
  display: inline-block;
  padding: 2px 9px;
  border-radius: 6px;
  font-size: 11.5px;
  line-height: 18px;
  font-weight: 500;
}
.s-passed { color: var(--gx-success); background: var(--gx-success-bg); }
.s-warn { color: var(--gx-warning); background: var(--gx-warning-bg); }
.s-high { color: var(--gx-danger); background: var(--gx-danger-bg); }

.streaming-box {
  background: var(--gx-primary-light);
  border: 1px solid var(--gx-primary-border);
  border-radius: 8px;
  padding: 10px 12px;
}
.stream-stage { font-size: 12px; font-weight: 600; color: var(--gx-primary); }
.stream-tip { font-size: 11px; color: var(--gx-text-sub); margin-top: 4px; }

@container (max-width: 355px) {
  .donut-wrap { flex-direction: column; }
  .donut-legend { width: 100%; }
}
@media (max-width: 760px) {
  .focus-grid, .plot-grid { grid-template-columns: minmax(0, 1fr); gap: 14px; }
  .analysis-card + .analysis-card { border-left: none; border-top: 1px solid var(--gx-border); padding: 14px 0 0; }
  .summary, .focus-grid { padding: 16px; }
  .summary h2 { font-size: 17px; }
  .head-time { margin-left: 0; }
  .summary a { padding: 5px 0; border: 0; font-size: 13px; }
}
</style>
