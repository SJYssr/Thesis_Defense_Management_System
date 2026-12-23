<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Calendar, Collection, DocumentChecked, Files, Flag, FolderOpened, Management, Medal, Notebook, User } from '@element-plus/icons-vue'
import { dashboardApi } from '@/api/common'
import { scopeLabel, scopeLabelWithYear } from '@/utils/dashboardScope'
import { usePageSection } from '@/utils/usePageSection'
import { aiEnabled, workflowRevision } from '@/stores/app'
import AiBriefCard from '@/components/AiBriefCard.vue'
import SectionContent from '@/components/SectionContent.vue'
import type { DashboardScopeMeta, DashboardStats } from '@/types/api'
import DashboardHeading from './DashboardHeading.vue'
import MetricStrip from '@/components/MetricStrip.vue'
import DistributionRing from '@/components/DistributionRing.vue'
import NoticeList from './NoticeList.vue'

const router = useRouter()
interface Todo { text: string; cat: string; date: string; kind: string; path: string }
interface Submission { name: string; content: string; time: string; status: string }
interface FocusSession {
  id: number
  title: string | null
  stage: 'OPENING' | 'MIDTERM' | 'FINAL'
  status: 'IN_PROGRESS' | 'PUBLISHED'
  starts_at: string
  ends_at: string
  location: string
  attended: number
}
interface Analytics extends DashboardScopeMeta {
  cards: { student_count: number; selected_count: number; teacher_count: number; topic_count: number; completed_count: number }
  pass_rates: { name: string; value: number }[]
}
const statistics = usePageSection(async () => {
  const [analytics, stats] = await Promise.all([dashboardApi.analytics(), dashboardApi.stats()])
  return { analytics: analytics.data as Analytics, stats: stats.data as DashboardStats }
})
const analytics = computed(() => statistics.data?.analytics)
const stats = computed(() => statistics.data?.stats)
const yearTotals = computed(() => ({
  student_total: stats.value?.student_total ?? analytics.value?.cards.student_count,
  selected_total: stats.value?.selected_total ?? analytics.value?.cards.selected_count,
}))
const rates = computed(() => {
  const counts = stats.value?.pass_counts
  return counts?.length
    ? counts.map(row => ({
      name: row.name,
      value: row.total ? Math.round(row.value / row.total * 1000) / 10 : null,
      raw: `${row.value} / ${row.total}`,
    }))
    : (analytics.value?.pass_rates || []).map(row => ({ ...row, raw: '' }))
})
const stageLabels = { OPENING: '开题答辩', MIDTERM: '中期答辩', FINAL: '终期答辩' }
const focusSession = ref<FocusSession | null>(null)
const focusDate = computed(() => {
  if (!focusSession.value) return null
  const day = new Date(focusSession.value.starts_at)
  return { month: day.getMonth() + 1, day: focusSession.value.starts_at.slice(8, 10),
    weekday: day.toLocaleDateString('zh-CN', { weekday: 'long' }) }
})
const todos = ref<Todo[]>([])
const submissions = ref<Submission[]>([])
const pendingCounts = ref<{ kind: string; label: string; count: number }[]>([])
const queueTotal = computed(() => pendingCounts.value.reduce((sum, item) => sum + item.count, 0))
const queueCount = (kind: string) => todoFailed.value ? undefined : pendingCounts.value.find(row => row.kind === kind)?.count
const metrics = computed(() => [
  { key: '/admin/users?role=STUDENT', label: '学生总数', unit: '人', value: yearTotals.value.student_total, icon: User,
    caption: scopeLabel(stats.value, 'student_total', 'all_years') },
  { key: '/admin/selections', label: '已完成选题', unit: '人', value: yearTotals.value.selected_total, icon: DocumentChecked,
    tone: 'ok', caption: scopeLabel(stats.value, 'selected_total') },
  { key: '/admin/defense-schedule', label: '待核对排期', unit: '人', value: queueCount('schedule'), icon: Calendar,
    tone: 'warn', caption: scopeLabel(analytics.value, 'cards.pending_count', 'all_years') },
  { key: '/admin/score-review', label: '待复核成绩', unit: '份', value: queueCount('score'), icon: Notebook,
    tone: 'violet', caption: scopeLabel(analytics.value, 'cards.pending_count', 'all_years') },
])
const supplemental = computed(() => [
  { path: '/admin/users?role=TEACHER', label: '教师总数', value: analytics.value?.cards.teacher_count,
    scope: scopeLabel(analytics.value, 'cards.teacher_count', 'all_years') },
  { path: '/admin/topics', label: '题目总数', value: analytics.value?.cards.topic_count,
    scope: scopeLabel(analytics.value, 'cards.topic_count', 'all_years') },
  { path: '/admin/progress', label: '已完成', value: analytics.value?.cards.completed_count,
    scope: scopeLabel(analytics.value, 'cards.completed_count') },
])
const todoIcons: Record<string, typeof Files> = {
  topic: Collection, selection: Flag, opening: Notebook, midterm: Files, final: Files, material: FolderOpened,
  schedule: Calendar, score: DocumentChecked, archive: Management, excellence: Medal,
}
const todoTones: Record<string, string> = { schedule: 'warn', selection: 'violet', excellence: 'ok', topic: 'warn' }
const activeChip = ref('')
const todoPage = ref(1)
const todoSize = 6
const todoTotal = ref(0)
const todoLoading = ref(false)
const todoFailed = ref(false)
let activityRequest: AbortController | undefined
function pickChip(kind: string) {
  if (activeChip.value === kind && !todoFailed.value) return
  activeChip.value = kind
  void loadActivity(1, true)
}

async function loadActivity(page = todoPage.value, reset = false) {
  activityRequest?.abort()
  const request = new AbortController()
  activityRequest = request
  todoLoading.value = true
  todoFailed.value = false
  if (reset || page !== todoPage.value) {
    todos.value = []
    if (reset) todoTotal.value = 0
  }
  todoPage.value = page
  try {
    const { data } = await dashboardApi.adminActivity({
      kind: activeChip.value || undefined, page, page_size: todoSize,
    }, request.signal)
    if (request.signal.aborted) return
    const lastPage = Math.max(1, Math.ceil(data.total / todoSize))
    if (page > lastPage) {
      await loadActivity(lastPage)
      return
    }
    pendingCounts.value = data.counts
    todoTotal.value = data.total
    todos.value = data.todos
    focusSession.value = data.focus_session ?? null
    submissions.value = data.submissions
  } catch {
    if (!request.signal.aborted) todoFailed.value = true
  } finally {
    if (activityRequest === request) todoLoading.value = false
  }
}
onScopeDispose(() => activityRequest?.abort())

onMounted(() => loadActivity())
watch(workflowRevision, () => { void Promise.allSettled([statistics.load(), loadActivity()]) })
</script>

<template>
  <div class="dashboard admin-home">
    <DashboardHeading>
      <el-button @click="router.push('/admin/statistics')">数据统计</el-button>
      <el-button type="primary" @click="router.push('/admin/defense-schedule?create=1')">新建答辩场次</el-button>
    </DashboardHeading>

    <MetricStrip :items="metrics" @select="path => router.push(path)" />
    <div class="dash-grid">
      <div class="dash-stack">
        <section v-if="focusSession && focusDate && !todoFailed" class="session-focus">
          <time class="date-sheet" :datetime="focusSession.starts_at">
            <span>{{ focusDate.month }} 月</span>
            <b>{{ focusDate.day }}</b>
            <small>{{ focusDate.weekday }}</small>
          </time>
          <div class="focus-info">
            <span v-if="focusSession.status === 'IN_PROGRESS'">答辩进行中 · {{ focusSession.attended }} 人已到场</span>
            <span v-else>已发布 · {{ stageLabels[focusSession.stage] }}</span>
            <h2>{{ focusSession.title || stageLabels[focusSession.stage] }}</h2>
            <p>{{ focusSession.starts_at.slice(11, 16) }} – {{ focusSession.ends_at.slice(11, 16) }}　/　{{ focusSession.location }}</p>
          </div>
          <RouterLink :to="{ path: '/admin/defense-schedule', query: { review: focusSession.id } }" class="focus-cta">
            {{ focusSession.status === 'IN_PROGRESS' ? '登记出席' : '查看场次' }}
          </RouterLink>
        </section>
        <section v-else-if="!todoLoading && !todoFailed" class="session-focus">
          <span class="calendar-icon"><Calendar /></span>
          <div class="focus-info"><h2>答辩安排</h2><p>本学年暂无进行中或即将开始的场次。</p></div>
          <RouterLink to="/admin/defense-schedule" class="focus-cta">答辩排期</RouterLink>
        </section>

        <section class="dash-panel todo-panel">
          <header class="panel-head">
            <h2>待我处理<small v-if="!todoLoading && !todoFailed">共 {{ todoTotal }} 项</small></h2>
            <RouterLink class="dash-link" to="/admin/progress">查看毕设进度 <el-icon><ArrowRight /></el-icon></RouterLink>
          </header>
          <el-select v-if="pendingCounts.length" class="todo-picker" :empty-values="[null, undefined]" aria-label="按待办类型筛选"
            :model-value="activeChip" @change="pickChip">
            <el-option :label="`全部待办（${queueTotal}）`" value="" />
            <el-option v-for="item in pendingCounts" :key="item.kind" :label="`${item.label}（${item.count}）`" :value="item.kind" />
          </el-select>
          <div v-if="todoFailed" class="dash-empty" role="status">
            待办和场次读取失败。<el-button link type="primary" @click="loadActivity()">重试</el-button>
          </div>
          <el-skeleton v-else-if="todoLoading" :rows="3" aria-busy="true" />
          <template v-else>
            <RouterLink v-for="todo in todos" :key="todo.path" class="dash-row todo-row" :to="todo.path">
              <span class="dash-icon" :class="todoTones[todo.kind]"><component :is="todoIcons[todo.kind] || Files" /></span>
              <span class="row-text">
                <span class="row-label">{{ todo.text }}</span>
                <small>{{ todo.date }}</small>
              </span>
              <span class="dash-flag" :class="todoTones[todo.kind]">{{ todo.cat }}</span>
              <el-icon class="dash-chevron"><ArrowRight /></el-icon>
            </RouterLink>
            <p v-if="!todos.length" class="dash-empty">暂无需要处理的事项</p>
            <el-pagination v-if="todoTotal > todoSize" class="todo-pagination" small layout="prev, pager, next"
              :current-page="todoPage" :page-size="todoSize" :total="todoTotal" :pager-count="5"
              @current-change="loadActivity" />
          </template>
        </section>
        <section v-if="!todoFailed" class="dash-panel recent-panel">
          <header class="panel-head">
            <h2>最近提交</h2>
            <RouterLink to="/admin/progress" class="dash-link">查看进度 <el-icon><ArrowRight /></el-icon></RouterLink>
          </header>
          <div v-for="(item, i) in submissions" :key="i" class="submission">
            <span>{{ item.name }}</span><span>{{ item.content }}</span>
            <time>{{ item.time.slice(5, 16) }}</time>
            <span class="dash-flag" :class="{
              ok: ['已通过', '已归档'].includes(item.status),
              warn: item.status.startsWith('待'),
              alert: ['已退回', '未通过'].includes(item.status),
            }">{{ item.status }}</span>
          </div>
          <p v-if="!submissions.length && !todoLoading" class="dash-empty">暂无提交记录</p>
        </section>
      </div>

      <div class="dash-stack">
        <section class="dash-panel pass-panel">
          <header class="panel-head">
            <h2>各阶段通过率</h2>
            <RouterLink class="dash-link" to="/admin/statistics">查看统计 <el-icon><ArrowRight /></el-icon></RouterLink>
          </header>
          <SectionContent :status="statistics.status" label="统计" @retry="statistics.load">
            <p class="dash-muted">{{ scopeLabelWithYear(stats, 'pass_counts') }} · 通过数 / 统计总数</p>
            <div v-for="item in rates" :key="item.name" class="rate">
              <span>{{ item.name }}</span>
              <span v-if="item.raw" class="raw-rate">{{ item.raw }}</span>
              <span class="track"><i :style="{ width: (item.value ?? 0) + '%' }" /></span>
              <b>{{ item.value == null ? '—' : item.value + '%' }}</b>
            </div>
            <p v-if="!rates.length" class="dash-empty">暂无可统计的审核记录</p>
          </SectionContent>
        </section>
        <NoticeList admin />
        <section v-if="statistics.data" class="dash-panel school-panel">
          <header class="panel-head">
            <h2>学生阶段分布</h2>
            <RouterLink class="dash-link" to="/admin/progress">毕设进度 <el-icon><ArrowRight /></el-icon></RouterLink>
          </header>
          <span class="dash-muted">{{ scopeLabelWithYear(stats, 'stage_distribution') }}</span>
          <DistributionRing :stages="stats?.stage_distribution || []" label="阶段人数" />
          <div class="totals">
            <div><span>学生总数 · {{ scopeLabel(stats, 'student_total') }}</span><b>{{ yearTotals.student_total }}</b></div>
            <div><span>已选题 · {{ scopeLabel(stats, 'selected_total') }}</span><b>{{ yearTotals.selected_total }}</b></div>
            <RouterLink v-for="item in supplemental" :key="item.path" :to="item.path">
              <span>{{ item.label }} · {{ item.scope }}</span><b>{{ item.value }}</b>
            </RouterLink>
          </div>
        </section>
      </div>
    </div>

    <AiBriefCard />
    <nav class="admin-shortcuts" aria-label="管理设置">
      <RouterLink class="dash-link" to="/admin/settings">系统设置</RouterLink>
      <RouterLink class="dash-link" to="/admin/academic-schedule">学年与阶段</RouterLink>
      <RouterLink v-if="aiEnabled" class="dash-link" to="/admin/ai-assistant">智能运维助手</RouterLink>
    </nav>
  </div>
</template>

<style scoped>
.admin-home .dash-grid { grid-template-columns: minmax(0, 1.68fr) minmax(345px, 1fr); }
.session-focus {
  display: flex; gap: 18px; align-items: center;
  min-height: 154px; background: var(--gx-navy); color: white;
  border-radius: var(--gx-radius-lg); padding: 24px;
}
.date-sheet, .calendar-icon {
  flex: none; width: 80px; min-height: 84px; display: grid; place-items: center; line-height: 1.25;
  background: white; padding-block: 6px; color: var(--gx-link); border-radius: 14px; font-size: 13px;
}
.date-sheet b { font-size: 30px; color: var(--gx-navy); }
.date-sheet small { color: var(--gx-text-sub); font-size: 12px; }
.calendar-icon svg { width: 36px; height: 36px; }
.focus-info { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.focus-info span { font-size: 13px; display: flex; align-items: center; gap: 8px; }
.focus-info span::before { content: ''; width: 8px; height: 8px; border-radius: 50%; background: var(--gx-mint); }
.focus-info h2 { margin: 6px 0; font-size: 20px; }
.focus-info p { margin: 0; color: var(--gx-cloud); }
.focus-cta {
  display: inline-flex; align-items: center; justify-content: center; color: var(--gx-navy);
  font-weight: 550; min-height: 40px; background: white; padding: 8px 24px;
  border-radius: 10px; text-decoration: none;
}
.focus-cta:hover { background: var(--gx-cloud); }
.focus-cta:focus-visible { outline-color: white; }
.todo-picker { width: 182px; margin: 6px 0; }
.todo-pagination { justify-content: flex-end; margin-top: 8px; }
.submission {
  display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.1fr) 1fr 90px;
  align-items: center; gap: 10px; padding: 12px 0; color: var(--gx-text-body);
}
.submission + .submission { border-top: 1px solid var(--gx-border); }
.submission .dash-flag { justify-self: end; }
.submission time { color: var(--gx-text-sub); font-size: 13px; }
.pass-panel { padding-bottom: 26px; }
.rate {
  display: grid; grid-template-columns: 56px max-content 1fr 48px;
  align-items: center; gap: 8px; min-height: 39px; font-size: 13px; color: var(--gx-text-body);
}
.rate b { text-align: right; font-weight: 500; color: var(--gx-text-main); }
.raw-rate { font-size: 12px; color: var(--gx-text-sub); }
.track { grid-column: 3; background: var(--gx-page-bg); border-radius: 10px; overflow: hidden; }
.track i { display: block; height: 10px; border-radius: 10px; background: var(--gx-primary); }
.rate:nth-last-child(-n+3) .track i { background: #8794ff; }
.rate:last-child .track i { background: var(--gx-mint); }
.admin-home :deep(.notice) { min-height: 48px; }
.totals { margin-top: 14px; border-top: 1px solid var(--gx-border); padding-top: 12px; }
.totals > * { color: var(--gx-text-sub); display: flex; justify-content: space-between; font-size: 13px; padding-block: 5px; text-decoration: none; }
.totals b { color: var(--gx-text-main); }
.totals a:hover, .totals a:hover b { color: var(--gx-primary); }
.admin-shortcuts { display: flex; gap: 18px; flex-wrap: wrap; justify-content: center; }
@media (max-width: 1160px) {
  .admin-home .dash-grid { grid-template-columns: minmax(0, 1.5fr) minmax(300px, 1fr); }
  .session-focus { padding: 18px; gap: 14px; }
  .date-sheet, .calendar-icon { width: 62px; min-height: 74px; }
  .focus-cta { padding-inline: 12px; }
  .focus-info h2 { font-size: 18px; }
  .rate { grid-template-columns: 42px max-content 1fr 44px; }
}
@media (max-width: 1040px) and (min-width: 901px), (max-width: 760px) {
  .admin-home .dash-grid { grid-template-columns: minmax(0, 1fr); }
  .dash-stack { display: contents; }
  .session-focus { order: -3; }
  .todo-panel { order: -2; }
  .pass-panel { order: -1; }
}
@media (max-width: 580px) {
  .session-focus { flex-wrap: wrap; }
  .focus-cta { width: 100%; }
  .focus-info p, .focus-info span { font-size: 12px; }
  .submission { grid-template-columns: 1fr 1.2fr auto; font-size: 13px; row-gap: 4px; }
  .submission time { grid-area: 2 / 1 / 3 / 3; font-size: 12px; }
  .submission .dash-flag { grid-area: 1 / 3 / 3 / 4; }
}
</style>
