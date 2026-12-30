<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { aiApi } from '@/api/common'
import { syncObservations } from '@/api/practiceObservations'
import { Reading, RefreshRight } from '@element-plus/icons-vue'
import type { PracticeReadyReport, PracticeSession, PracticeTurn } from '@/types/api'
import { useUserStore } from '@/stores/user'
import { aiEnabled } from '@/stores/app'
import { useAiTasksStore } from '@/stores/aiTasks'
import { formatDateTime } from '@/utils/datetime'
import PracticeTurnReview from '@/components/PracticeTurnReview.vue'
import StatusFilters from '@/components/StatusFilters.vue'
import SourceNotes from '@/components/SourceNotes.vue'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const observationsPending = ref(false)
const DIM_CN: Record<string, string> = { accuracy: '知识准确性', logic: '逻辑完整性', clarity: '表达清晰度', depth: '技术深度' }
const aiTasks = useAiTasksStore()
const sessions = ref<PracticeSession[]>([])
const sessionsReady = ref(false)
const sessionsFailed = ref(false)
const selected = computed(() => {
  const value = route.query.session
  if (value === undefined) return sessions.value[0]?.id
  if (typeof value !== 'string' || !/^[1-9]\d*$/.test(value)) return undefined
  return sessions.value.find(session => String(session.id) === value)?.id
})
const unavailable = computed(() => sessionsReady.value && route.query.session !== undefined && !selected.value)
function selectReport(id: number) {
  void router.push({ query: { ...route.query, session: String(id) } })
}
const report = ref<PracticeReadyReport | null>(null)
const turnIndex = ref(0)
const groups = computed(() => {
  const items: { main: PracticeTurn; followUps: PracticeTurn[] }[] = []
  for (const turn of report.value?.turns || []) {
    const previous = items.at(-1)
    if (turn.is_follow_up && previous) previous.followUps.push(turn)
    else items.push({ main: turn, followUps: [] })
  }
  return items
})
const turnTabs = computed(() => groups.value.map(({ main }, index) => ({
  value: String(index), label: main.is_follow_up ? '追问' : `第 ${index + 1} 题`,
})))
const active = computed(() => groups.value[turnIndex.value])
const reviewPanel = ref<HTMLElement | null>(null)
const priority = computed(() => {
  const number = report.value?.review_turn
  if (!number) return null
  const index = groups.value.findIndex(g => [g.main, ...g.followUps].some(t => t.turn_no === number))
  return index < 0 ? null : { index, number }
})
async function openPriority() {
  const target = priority.value
  if (!target) return
  turnIndex.value = target.index
  await nextTick()
  const section = reviewPanel.value?.querySelector<HTMLElement>(`[data-turn="${target.number}"]`)
  if (section instanceof HTMLDetailsElement) section.open = true
  section?.focus({ preventScroll: true })
  section?.scrollIntoView({ block: 'nearest' })
}
const session = computed(() => sessions.value.find(s => s.id === selected.value))
const subtitle = computed(() => {
  const turns = report.value?.turns || []
  const follow = turns.filter(t => t.is_follow_up).length
  return [
    session.value?.finished_at ? formatDateTime(session.value.finished_at) : '',
    session.value ? '练习 #' + session.value.id : '',
    turns.length ? `${turns.length - follow} 道主问题，${follow} 次追问` : '',
  ].filter(Boolean).join('　/　') || '选择一份报告，核对回答、评分依据与复习建议。'
})
const reviewSections = computed(() => [
  { title: '建议优先复习', items: report.value?.suggestions },
  { title: '需要补强', items: report.value?.weaknesses },
  { title: '建议再练的问题', items: report.value?.risky_questions },
  { title: '优势表现', items: report.value?.strengths },
].filter(s => s.items?.length))
const canAsk = computed(() => !aiTasks.chat.sending && !aiTasks.chat.messagesLoading)
function askAboutTurn() {
  if (!canAsk.value || !active.value || !aiEnabled.value) return
  const question = active.value.main.question.slice(0, 600)
  aiTasks.chat.reviewDraft = `我想复习模拟答辩中的问题「${question}」。请结合我的课题材料，指出回答时需要说明的要点，并列出可以核对的依据。`
  void router.push('/student/ai-chat')
}
const reportStatus = ref<'pending' | 'failed' | null>(null)
const requeueFailed = ref(false)
const requeueBusy = ref(false)
const loading = ref(false)
const dimensions = computed(() => Object.entries(report.value?.dimension_scores || {}).map(([key, value]) => ({ key, label: DIM_CN[key] || key, value: Number(value) })))
const score = computed(() => Math.max(0, Math.min(100, report.value?.overall_score ?? 0)))
const weakest = computed(() => {
  const dims = dimensions.value
  return new Set(dims.map(d => d.value)).size > 1 ? dims.reduce((min, d) => (d.value < min.value ? d : min)).key : null
})
let reportRequest: AbortController | null = null
let pollTimer: ReturnType<typeof setTimeout> | undefined
const loadFailed = ref(false)

function stopReport() {
  clearTimeout(pollTimer)
  reportRequest?.abort()
  reportRequest = null
}

async function loadReport() {
  stopReport()
  const sessionId = selected.value
  turnIndex.value = 0
  report.value = reportStatus.value = null
  loadFailed.value = requeueFailed.value = requeueBusy.value = observationsPending.value = false
  loading.value = Boolean(sessionId)
  if (!sessionId) return
  const controller = new AbortController()
  reportRequest = controller
  const current = () => reportRequest === controller && selected.value === sessionId
  const owner = userStore.user?.id
  if (owner) {
    void syncObservations(owner, sessionId).then(saved => {
      if (current()) {
        observationsPending.value = !saved
        // Refresh already-loaded counts once after the pending observations are committed.
        if (saved && report.value) void poll()
      }
    }).catch(() => { if (current()) observationsPending.value = true })
  }
  let delay = 3000
  async function poll() {
    try {
      const { data } = await aiApi.report(sessionId!, controller.signal)
      if (!current()) return
      if (data.report_status === 'pending' || data.report_status === 'failed') {
        reportStatus.value = data.report_status
        if (data.report_status === 'pending') {
          pollTimer = setTimeout(() => void poll(), delay)
          delay = Math.min(12000, delay * 2)
        }
      } else {
        reportStatus.value = null
        report.value = data as PracticeReadyReport
      }
    } catch {
      if (current()) loadFailed.value = true
    } finally { if (current()) loading.value = false }
  }
  await poll()
}

async function retryReport() {
  const sessionId = selected.value
  if (!sessionId || !reportRequest || requeueBusy.value) return
  const controller = reportRequest
  requeueBusy.value = true
  requeueFailed.value = false
  try {
    await aiApi.retryReport(sessionId, controller.signal)
    if (reportRequest === controller) await loadReport()
  } catch {
    if (reportRequest === controller) requeueFailed.value = true
  } finally {
    if (reportRequest === controller) requeueBusy.value = false
  }
}

async function loadSessions() {
  sessionsFailed.value = false
  try {
    sessions.value = (await aiApi.sessions()).data.filter((s: PracticeSession) => s.status === 'FINISHED')
    sessionsReady.value = true
  } catch {
    sessionsFailed.value = true
  }
}
watch(selected, loadReport, { flush: 'sync' })
onMounted(loadSessions)
onBeforeUnmount(stopReport)
</script>

<template>
  <header class="workspace-heading has-actions report-heading">
    <div>
      <h1>模拟答辩报告</h1>
      <p>{{ subtitle }}</p>
    </div>
    <div class="workspace-actions">
      <el-select v-if="sessions.length" :model-value="selected" aria-label="选择练习报告" placeholder="选择本人的报告" @change="selectReport">
        <el-option v-for="s in sessions" :key="s.id" :value="s.id" :label="`练习 #${s.id} · ${s.finished_at?.slice(0, 10) || '已完成'}`" />
      </el-select>
      <el-button v-if="report" type="primary" :icon="RefreshRight" @click="router.push('/student/ai-defense')">再练一次</el-button>
    </div>
  </header>
  <div v-if="report" class="report">
    <section class="score-card" aria-label="模拟答辩评分">
      <div class="score" :style="{ '--portion': score + '%' }">
        <strong>{{ report.overall_score ?? '—' }}</strong>
        <span>练习得分</span>
      </div>
      <div class="summary">
        <h2>练习总评</h2>
        <p>{{ report.summary }}</p>
        <p>练习分不计入正式成绩。</p>
      </div>
      <dl v-if="dimensions.length" class="dimensions">
        <div v-for="d in dimensions" :key="d.key" :class="{ weakest: d.key === weakest }">
          <dt>{{ d.label }}</dt>
          <dd><meter min="0" max="100" :value="d.value" :aria-label="d.label"></meter><b>{{ d.value }}</b></dd>
        </div>
      </dl>
    </section>

    <div class="report-grid">
      <section class="table-card review-turns" ref="reviewPanel">
        <header>
          <h2>逐题复盘</h2>
          <span v-if="report.score_basis === 'main_questions'">只按主问题计分，追问单独反馈。</span>
          <span v-else-if="report.score_basis === 'all_turns'">综合分按全部已评分轮次取平均值。</span>
        </header>
        <SourceNotes :notes="report.source_notes" title="查看分数计算与复习依据" />
        <template v-if="active">
          <StatusFilters label="切换练习题" :options="turnTabs" :value="String(turnIndex)" @change="turnIndex = Number($event)" />
          <div :key="active.main.turn_no">
            <h3 tabindex="-1" :data-turn="active.main.turn_no">第 {{ active.main.turn_no }} 轮 · {{ active.main.question }}</h3>
            <PracticeTurnReview :turn="active.main" />
            <details v-for="turn in active.followUps" :key="turn.turn_no" class="follow-up"
                     tabindex="-1" :data-turn="turn.turn_no">
              <summary>第 {{ turn.turn_no }} 轮追问 · {{ turn.question }}</summary>
              <PracticeTurnReview :turn="turn" />
            </details>
          </div>
        </template>
        <p v-else>这份报告没有逐题记录。</p>
      </section>
      <aside class="table-card advice">
        <el-button v-if="priority" type="primary" plain @click="openPriority">回看第 {{ priority.number }} 轮回答</el-button>
        <section v-for="section in reviewSections" :key="section.title">
          <h2>{{ section.title }}</h2>
          <ul>
            <li v-for="(text, index) in section.items" :key="index">
              <el-icon><Reading /></el-icon>
              <span>{{ text }}</span>
            </li>
          </ul>
        </section>
        <p v-if="!reviewSections.length">暂无额外建议，可在逐题记录中查看反馈。</p>
        <template v-if="aiEnabled && active">
          <el-button type="primary" plain :disabled="!canAsk" @click="askAboutTurn">围绕本题提问</el-button>
          <small>{{ canAsk ? '在知识问答中确认并发送问题。' : '请等待当前对话完成。' }}</small>
        </template>
      </aside>
    </div>

    <section v-if="report.observation_counts || observationsPending" class="table-card environment">
      <h2>练习环境回顾</h2>
      <p v-if="observationsPending" role="status">本机还有未同步的提醒。<el-button link type="primary" @click="loadReport">重试同步</el-button></p>
      <template v-if="report.observation_counts">
        <dl class="observation-counts">
          <div><dt>持续未检测到人脸</dt><dd>{{ report.observation_counts.no_face }} 次</dd></div>
          <div><dt>持续检测到多张人脸</dt><dd>{{ report.observation_counts.multiple_faces }} 次</dd></div>
          <div><dt>答题页转入后台</dt><dd>{{ report.observation_counts.tab_hidden }} 次</dd></div>
        </dl>
        <p class="report-summary">仅统计你启用观察期间的提示，光线、遮挡也会影响识别。数据来自本次练习设备记录的提醒，仅供本人复盘，不参与评分。</p>
      </template>
    </section>
  </div>
  <section v-else-if="sessionsFailed" class="page-card" role="status">
    练习记录读取失败。<el-button @click="loadSessions">重试</el-button>
  </section>
  <section v-else-if="unavailable" class="page-card" role="status">
    该报告不可用。<span v-if="sessions.length">请从上方选择本人的练习报告。</span>
    <el-button v-else @click="$router.push('/student/ai-defense')">前往模拟答辩</el-button>
  </section>
  <section v-else-if="reportStatus === 'failed'" class="page-card" role="status">
    后台评阅没有完成，已保存本次回答，无需重新答辩。
    <el-button :loading="requeueBusy" @click="retryReport">重试生成报告</el-button>
    <p v-if="requeueFailed">未能提交重试，请稍后再试。</p>
  </section>
  <section v-else-if="reportStatus === 'pending' && !loadFailed" class="page-card" role="status">
    答辩已经结束，正在后台评阅。你可以先离开，稍后再看报告。
  </section>
  <section v-else-if="!sessionsReady || loading || loadFailed" class="page-card" role="status">
    {{ loadFailed ? '报告读取失败。' : '正在读取练习报告…' }}
    <el-button v-if="loadFailed" @click="loadReport">重试</el-button>
  </section>
  <section v-else class="page-card"><el-empty description="完成一次模拟答辩后生成报告"><el-button type="primary" @click="$router.push('/student/ai-defense')">开始模拟答辩</el-button></el-empty></section>
</template>

<style scoped>
.report-heading p, .summary p { text-wrap: balance; }
.report-heading .el-select { width: 218px; max-width: 100%; }
.report, .advice { display: grid; gap: 20px; min-width: 0; overflow-wrap: anywhere; }
.report .table-card { margin: 0; min-width: 0; }
.report h2, .report h3 { margin: 0; font-weight: 600; font-size: 18px; line-height: 1.7; }
.report h3 { font-size: 16px; }
.report p { line-height: 1.8; margin: 8px 0 0; font-size: 14px; }
.score-card {
  display: flex; align-items: center; gap: clamp(18px, 2.2vw, 32px); min-height: 206px; padding: 26px 28px;
  background: var(--gx-navy); color: white; border-radius: var(--gx-radius-lg);
}
.score {
  position: relative; isolation: isolate; width: 142px; aspect-ratio: 1; flex: none; border-radius: 50%;
  display: grid; justify-items: center; align-content: center; font-size: 13px; gap: 4px;
  background: conic-gradient(var(--gx-apricot) var(--portion), var(--gx-slate) 0);
}
.score::before { content: ''; position: absolute; inset: 8px; background: var(--gx-navy); border-radius: 50%; z-index: -1; }
.score strong { font-size: 34px; line-height: 1.25; font-variant-numeric: tabular-nums; }
.summary { flex: 1; min-width: 0; }
.summary p { color: var(--gx-cloud); }
.dimensions { flex: 1.25; display: grid; gap: 15px; margin: 0; min-width: 0; }
.dimensions div, .dimensions dd { display: flex; align-items: center; gap: 16px; font-size: 13px; }
.dimensions dt { width: 6.5em; }
.dimensions dd { flex: 1; min-width: 0; margin: 0; }
.dimensions b { width: 2em; font-variant-numeric: tabular-nums; }
meter {
  appearance: none; height: 8px; width: 100%; border: none; background: var(--gx-slate); border-radius: 12px;
  min-width: 0; --ink: #909dff;
}
.weakest meter { --ink: var(--gx-apricot); }
meter::-webkit-meter-bar { border: none; background: var(--gx-slate); height: 8px; }
meter::-webkit-meter-optimum-value { background: var(--ink); border-radius: 12px; }
meter::-moz-meter-bar { background: var(--ink); border-radius: 12px; }
.report-grid { display: grid; grid-template-columns: minmax(0, 1.76fr) minmax(292px, 1fr); align-items: start; gap: 20px; }
.review-turns header { display: flex; align-items: center; gap: 4px 12px; flex-wrap: wrap; margin-bottom: 18px; }
.review-turns .source-notes { margin: -8px 0 14px; }
.review-turns [data-turn] { scroll-margin-top: 96px; }
.review-turns header span, .report-summary, small { color: var(--gx-text-sub); font-size: 13px; }
.follow-up { border-radius: 12px; border: 1px solid var(--gx-border); margin-top: 14px; padding: 14px; }
.follow-up summary { font-size: 14px; font-weight: 550; cursor: pointer; line-height: 1.7; }
.follow-up summary::marker { color: var(--gx-primary); }
.advice ul { display: grid; gap: 10px; padding: 0; list-style: none; margin: 14px 0 0; }
.advice li { display: flex; gap: 12px; padding: 12px; border-radius: 12px; color: var(--gx-text-body); background: var(--gx-surface-subtle); font-size: 14px; line-height: 1.7; }
.advice .el-icon { flex: none; width: 32px; height: 32px; background: var(--gx-wash); color: var(--gx-link); font-size: 16px; border-radius: 10px; }
.advice .el-button { min-height: 42px; width: 100%; }
.advice small { margin-top: -12px; text-align: center; }
.observation-counts { display: flex; flex-wrap: wrap; gap: 14px 26px; font-size: 14px; }
.observation-counts div { display: flex; gap: 10px; color: var(--gx-text-body); }
.observation-counts dd { margin: 0; font-weight: 600; }
@media (max-width: 1180px) {
  .score { width: 108px; }
  .score strong { font-size: 28px; }
  .score-card { padding: 20px; }
  .dimensions div, .dimensions dd { gap: 8px; }
}
@media (max-width: 1000px) {
  .report-grid { grid-template-columns: minmax(0, 1fr); }
  .score-card { flex-wrap: wrap; }
  .dimensions { flex-basis: 100%; }
}
@media (max-width: 700px) {
  .report, .report-grid { gap: 14px; }
  .report h2 { font-size: 16px; }
  .score-card { padding: 16px; gap: 14px; }
  .score { width: 84px; font-size: 11px; }
  .score strong { font-size: 22px; }
  .score::before { inset: 5px; }
  .summary p { font-size: 13px; }
  .report-heading .workspace-actions { width: 100%; }
  .report-heading .el-select { flex: 1 1 150px; min-width: 0; }
}
</style>
