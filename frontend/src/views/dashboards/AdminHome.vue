<script setup lang="ts">
import { computed, nextTick, onMounted, onScopeDispose, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { usePageCharts } from '@/utils/usePageCharts'
import { STAT_ICONS } from '@/components/statIcons'
import { dashboardApi } from '@/api/common'
import { scopeLabel, scopeLabelWithYear } from '@/utils/dashboardScope'
import { systemName, workflowRevision } from '@/stores/app'
import AiBriefCard from '@/components/AiBriefCard.vue'
import type { DashboardScopeMeta, DashboardStats, PassCountRow } from '@/types/api'

const router = useRouter()

/* ================= 实时业务数据 ================= */
interface NamedValue { name: string; value: number }
interface Todo { text: string; cat: string; date: string; kind: string; path: string; dot: string }
interface Submission { name: string; content: string; time: string; status: string }
const cards = reactive({ student_count: 0, teacher_count: 0, topic_count: 0,
  selected_count: 0, completed_count: 0, pending_count: 0 })
const stageDistribution = ref<NamedValue[]>([])
/** 阶段通过率(P7-B): 优先用 stats.pass_counts 的 {name,value,total} 自算, 缺数据时回退 analytics.pass_rates */
const passCounts = ref<PassCountRow[]>([])
const passRates = ref<NamedValue[]>([])
/** GET /dashboard/stats 汇总(P7-B 起返回, 之前算而未用; P8 起口径由 statsMeta 声明) */
const yearTotals = reactive({ student_total: 0, selected_total: 0 })
/** P8: dashboard 响应的口径声明, 卡片角标与图表标题的「当前学年/全部学年」全部读它 */
const analyticsMeta = ref<DashboardScopeMeta>({})
const statsMeta = ref<DashboardScopeMeta>({})
/** 图表口径同样读 scope_map(stats 接口), 后端把字段放开/收窄时文案自动跟随 */
const chartScope = computed(() => ({
  stage: scopeLabel(statsMeta.value, 'stage_distribution'),
  pass: scopeLabel(statsMeta.value, 'pass_counts'),
  selected: scopeLabelWithYear(statsMeta.value, 'selected_total'),
}))
const announcements = ref<{ tag: string; title: string; date: string }[]>([])
const todos = ref<Todo[]>([])
const submissions = ref<Submission[]>([])
const pendingCounts = ref<{ kind: string; label: string; count: number }[]>([])
const palette = ['#a1a1aa', '#1b5e4a', '#4a6b82', '#c08a34', '#9e474e', '#71717a']
const dotColors: Record<string, string> = {
  选题审核: '#c08a34', 开题审核: '#4a6b82', 中期审核: '#1b5e4a',
  终期审核: '#71717a', 毕业材料: '#9e474e', 题目审核: '#1b5e4a', 归档审核: '#3b5e73', 成绩核对: '#925b0a',
}
function pct(value: number, total: number) { return total ? Math.round(value / total * 100) : 0 }
/**
 * P8: 口径标注不再写死 —— /dashboard/analytics 的 scope_map 逐字段声明「当前学年 / 全部学年」,
 * 卡片角标由它决定(completed_count=current_year, student_count/teacher_count/topic_count=all_years)。
 */
const statCards = computed(() => [
  { label: '学生总数', value: cards.student_count, icon: 'users', color: '#1b5e4a', bg: '#edf5f1',
    scope: scopeLabel(analyticsMeta.value, 'cards.student_count') },
  { label: '教师总数', value: cards.teacher_count, icon: 'person', color: '#3f3f46', bg: '#f3f3ef',
    scope: scopeLabel(analyticsMeta.value, 'cards.teacher_count') },
  { label: '题目总数', value: cards.topic_count, icon: 'doc', color: '#3b5e73', bg: '#eef2f4',
    scope: scopeLabel(analyticsMeta.value, 'cards.topic_count') },
  { label: '已选题人数', value: cards.selected_count, icon: 'case', color: '#925b0a', bg: '#fdf6e7',
    ring: pct(cards.selected_count, cards.student_count), ringColor: '#c08a34',
    scope: scopeLabel(analyticsMeta.value, 'cards.selected_count') },
  { label: '已完成', value: cards.completed_count, icon: 'cap', color: '#1b5e4a', bg: '#edf5f1',
    ring: pct(cards.completed_count, cards.student_count), ringColor: '#1b5e4a',
    scope: scopeLabel(analyticsMeta.value, 'cards.completed_count') },
  { label: '待处理事项', value: pendingCounts.value.length ? todoChips.value[0].count : cards.pending_count, icon: 'bars', color: '#9f2831', bg: '#fceef0',
    scope: scopeLabel(analyticsMeta.value, 'cards.pending_count') },
])
const barRef = ref<HTMLElement>()
const lineRef = ref<HTMLElement>()
const pieRef = ref<HTMLElement>()
const renderCharts = usePageCharts(makeChart => {
  const names = stageDistribution.value.map(item => item.name)
  const values = stageDistribution.value.map(item => item.value)
  makeChart(barRef.value)?.setOption({
    grid: { left: 36, right: 14, top: 26, bottom: 52 }, tooltip: { trigger: 'axis' },
    xAxis: {
      type: 'category',
      data: names,
      axisLabel: {
        interval: 0,
        rotate: names.length > 5 ? 24 : 0,
        fontSize: 10.5,
        lineHeight: 14,
        formatter: (val: string) => (val.length > 4 ? `${val.slice(0, 4)}\n${val.slice(4)}` : val),
      },
    },
    yAxis: { type: 'value', minInterval: 1 },
    series: [{ type: 'bar', barMaxWidth: 26, data: values.map((value, i) => ({ value,
      itemStyle: { color: palette[i % palette.length], borderRadius: [4, 4, 0, 0] } })) }],
  })
  // P7-B: pass_counts 每行是 {name,value,total}, 后端不再直接给百分比, 这里用 value/total 自算
  const rateSource = passCounts.value.length
    ? passCounts.value.map(row => ({
      name: row.name,
      value: row.total ? Math.round(row.value / row.total * 1000) / 10 : 0,
      raw: `${row.value}/${row.total}`,
    }))
    : passRates.value.map(row => ({ name: row.name, value: row.value, raw: '' }))
  makeChart(lineRef.value)?.setOption({
    grid: { left: 45, right: 18, top: 35, bottom: 38 }, tooltip: { trigger: 'axis',
      formatter: (params: any) => {
        const item = Array.isArray(params) ? params[0] : params
        const raw = rateSource[item?.dataIndex ?? 0]?.raw
        return `${item?.name ?? ''}<br/>通过率 ${item?.value ?? 0}%${raw ? ` (${raw})` : ''}`
      } },
    xAxis: { type: 'category', data: rateSource.map(item => item.name) },
    yAxis: { type: 'value', max: 100, axisLabel: { formatter: '{value}%' } },
    series: [{ type: 'line', smooth: true, data: rateSource.map(item => item.value),
      itemStyle: { color: '#1b5e4a' }, lineStyle: { width: 2.2 }, label: { show: true, position: 'top', formatter: '{c}%', color: '#52525b' } }],
  })
  makeChart(pieRef.value)?.setOption({
    title: { text: String(cards.student_count), subtext: '学生总数', left: 'center', top: '32%',
      textStyle: { fontSize: 28, fontWeight: 700 }, subTextStyle: { fontSize: 12 } },
    tooltip: { trigger: 'item' },
    legend: { bottom: 0, icon: 'circle', itemWidth: 8, itemHeight: 8,
      textStyle: { fontSize: 10 }, formatter: (name: string) => {
        const item = stageDistribution.value.find(entry => entry.name === name)
        return `${name} ${item?.value || 0} (${pct(item?.value || 0, cards.student_count)}%)`
      } },
    series: [{ type: 'pie', radius: ['52%', '72%'], center: ['50%', '42%'], label: { show: false },
      data: stageDistribution.value.map((item, i) => ({ ...item,
        itemStyle: { color: palette[i % palette.length] } })) }],
  })
})

const ANN_TAG: Record<string, { label: string; color: string; bg: string }> = {
  IMPORTANT: { label: '重要', color: '#9f2831', bg: '#fceef0' },
  NOTICE: { label: '通知', color: '#1b5e4a', bg: '#edf5f1' },
  NORMAL: { label: '一般', color: '#925b0a', bg: '#fdf6e7' },
  URGENT: { label: '紧急', color: '#9f2831', bg: '#fceef0' },
}
const STATUS_PILL: Record<string, { color: string; bg: string }> = {
  待审核: { color: '#925b0a', bg: '#fdf6e7' },
  审核中: { color: '#3b5e73', bg: '#eef2f4' },
  已通过: { color: '#1b5e4a', bg: '#edf5f1' },
  已退回: { color: '#9f2831', bg: '#fceef0' },
}
const todoChips = computed(() => [{ kind: '', label: '全部', count: pendingCounts.value.reduce((sum, item) => sum + item.count, 0) },
  ...pendingCounts.value])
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

async function loadStatistics() {
  const [analytics, distribution] = await Promise.all([dashboardApi.analytics(), dashboardApi.stats()])
  Object.assign(cards, analytics.data.cards)
  passRates.value = analytics.data.pass_rates
  analyticsMeta.value = (analytics.data || {}) as DashboardScopeMeta
  statsMeta.value = (distribution.data || {}) as DashboardScopeMeta
  const statsData = (distribution.data || {}) as DashboardStats
  passCounts.value = statsData.pass_counts ?? []
  stageDistribution.value = statsData.stage_distribution ?? []
  // student_total / selected_total 是 P7-B 才返回的字段, 本地缺失时回退 analytics 同名口径
  yearTotals.student_total = statsData.student_total ?? cards.student_count
  yearTotals.selected_total = statsData.selected_total ?? cards.selected_count
  if (statsData.student_total != null) cards.student_count = statsData.student_total
  if (statsData.selected_total != null) cards.selected_count = statsData.selected_total
  await nextTick()
  await renderCharts()
}

async function loadAnnouncements() {
  const home = await dashboardApi.home()
  announcements.value = home.data.announcements.map((item: any) => ({
    tag: item.priority || 'NORMAL', title: item.title, date: item.publish_time?.slice(0, 10) || '',
  }))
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
    todos.value = data.todos.map((item: Todo) => ({ ...item, dot: dotColors[item.cat] || '#8b5cf6' }))
    submissions.value = data.submissions
  } catch {
    if (!request.signal.aborted) todoFailed.value = true
  } finally {
    if (activityRequest === request) todoLoading.value = false
  }
}
onScopeDispose(() => activityRequest?.abort())

onMounted(() => Promise.allSettled([loadStatistics(), loadAnnouncements(), loadActivity()]))
watch(workflowRevision, () => { void Promise.allSettled([loadStatistics(), loadActivity()]) })
</script>

<template>
  <div class="admin-home">
    <!-- ===== 顶部简洁文档式页眉 ===== -->
    <header class="editorial-head">
      <div>
        <h1>{{ systemName }}</h1>
        <p>统筹全院毕业设计选题、过程审核、答辩排期与教学数据统计。</p>
      </div>
      <div class="head-actions">
        <el-button type="primary" @click="router.push('/admin/ai-assistant')">智能运维助手</el-button>
        <el-button @click="router.push('/admin/defense-schedule')">答辩排期</el-button>
        <el-button @click="router.push('/admin/settings')">系统设置</el-button>
      </div>
    </header>

    <!-- ===== 统计卡片 ===== -->
    <el-row :gutter="16" class="stat-row">
      <el-col v-for="c in statCards" :key="c.label" :span="4">
        <div class="stat-card">
          <div class="stat-icon" :style="{ background: c.bg, color: c.color }">
            <svg viewBox="0 0 24 24" fill="currentColor" v-html="STAT_ICONS[c.icon]" />
          </div>
          <div class="stat-info">
            <div class="value">{{ c.value }}</div>
            <div class="label">{{ c.label }}<span class="scope-tag">{{ c.scope }}</span></div>
          </div>
          <div v-if="c.ring !== undefined" class="ring" :style="{ '--pct': c.ring, '--ring-color': c.ringColor }">
            <span>{{ c.ring }}%</span>
          </div>
        </div>
      </el-col>
    </el-row>

    <!-- ===== AI 今日行动简报 ===== -->
    <AiBriefCard />

    <!-- ===== 图表区 ===== -->
    <el-row :gutter="16" class="chart-row">
      <el-col :span="8">
        <div class="page-card chart-card">
          <div class="card-head">
            <div class="card-title"><i />各阶段学生人数统计</div>
            <span class="batch-select">{{ chartScope.stage }}</span>
          </div>
          <div ref="barRef" class="chart-box" />
        </div>
      </el-col>
      <el-col :span="8">
        <div class="page-card chart-card">
          <div class="card-head">
            <div class="card-title"><i />各阶段通过率</div>
            <span class="batch-select" :title="`${chartScope.selected} · 已选题 ${yearTotals.selected_total}/${yearTotals.student_total}`">已选题 {{ yearTotals.selected_total }}/{{ yearTotals.student_total }}</span>
          </div>
          <div ref="lineRef" class="chart-box" />
        </div>
      </el-col>
      <el-col :span="8">
        <div class="page-card chart-card">
          <div class="card-head">
            <div class="card-title"><i />学生进度分布</div>
            <span class="batch-select">{{ chartScope.stage }}</span>
          </div>
          <div ref="pieRef" class="chart-box" />
        </div>
      </el-col>
    </el-row>

    <!-- ===== 列表区 ===== -->
    <el-row :gutter="16" class="list-row">
      <!-- 系统公告 -->
      <el-col :span="8">
        <div class="page-card list-card">
          <div class="card-head">
            <div class="card-title">
              <svg viewBox="0 0 24 24" fill="currentColor" class="title-icon">
                <path d="M20.5 4.6c0-.9-1-1.5-1.8-1L8.9 8.2H5.2A2.7 2.7 0 0 0 2.5 11v2.3a2.7 2.7 0 0 0 2.7 2.7h.9l1.1 4.4a1 1 0 0 0 1 .7h1a1 1 0 0 0 .96-1.24L9.4 16l9.3 4.7c.8.4 1.8-.1 1.8-1V4.6z" />
              </svg>
              系统公告
            </div>
            <a class="more" @click="router.push('/announcements')">更多 ></a>
          </div>
          <div v-for="(a, i) in announcements" :key="i" class="ann-item" @click="router.push('/announcements')">
            <span class="ann-tag" :style="{ color: (ANN_TAG[a.tag] || ANN_TAG.NORMAL).color, background: (ANN_TAG[a.tag] || ANN_TAG.NORMAL).bg }">{{ (ANN_TAG[a.tag] || ANN_TAG.NORMAL).label }}</span>
            <span class="ann-title">{{ a.title }}</span>
            <span class="ann-date">{{ a.date }}</span>
          </div>
          <el-empty v-if="!announcements.length" description="暂无公告" :image-size="60" />
        </div>
      </el-col>

      <!-- 待办事项 -->
      <el-col :span="8">
        <div class="page-card list-card">
          <div class="card-head">
            <div class="card-title">
              <svg viewBox="0 0 24 24" fill="currentColor" class="title-icon">
                <path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm-1.1 14.2-3.9-3.9 1.5-1.5 2.4 2.4 5.2-5.2 1.5 1.5-6.7 6.7z" />
              </svg>
              待办事项
            </div>
            <small v-if="!todoFailed && !todoLoading" class="todo-count">共 {{ todoTotal }} 条</small>
          </div>
          <div class="todo-chips" role="group" aria-label="按待办类型筛选">
            <button
              v-for="chip in todoChips"
              :key="chip.kind"
              type="button"
              class="chip"
              :aria-pressed="activeChip === chip.kind"
              :class="{ active: activeChip === chip.kind }"
              @click="pickChip(chip.kind)"
            >
              {{ chip.label }} ({{ chip.count }})
            </button>
          </div>
          <div v-loading="todoLoading" class="todo-list" :aria-busy="todoLoading">
            <div v-if="todoFailed" role="status">
              待办加载失败
              <el-button link type="primary" @click="loadActivity()">重试</el-button>
            </div>
            <template v-else>
              <router-link v-for="t in todos" :key="t.path" :to="t.path" class="todo-item">
                <div class="todo-main">
                  <span class="todo-dot" :style="{ background: t.dot }" />
                  <span class="todo-text">{{ t.text }}</span>
                </div>
                <div class="todo-meta">
                  <span class="todo-cat">{{ t.cat }}</span>
                  <span class="todo-date">{{ t.date }}</span>
                </div>
              </router-link>
              <el-empty v-if="!todoLoading && !todos.length" description="暂无待办" :image-size="60" />
            </template>
          </div>
          <el-pagination v-if="todoTotal > todoSize" :page-size="todoSize" :total="todoTotal"
            :current-page="todoPage" :pager-count="5" layout="prev, pager, next" size="small"
            @current-change="loadActivity($event)" />
        </div>
      </el-col>

      <!-- 最新提交记录 -->
      <el-col :span="8">
        <div class="page-card list-card">
          <div class="card-head">
            <div class="card-title">
              <svg viewBox="0 0 24 24" fill="currentColor" class="title-icon">
                <path d="M6.5 2h7.1l5.9 5.9V20a2 2 0 0 1-2 2H6.5a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2zm6.6 1.8V9h5.2L13.1 3.8zM7.8 12.2h8.4a1 1 0 1 1 0 2H7.8a1 1 0 1 1 0-2zm0 4h8.4a1 1 0 1 1 0 2H7.8a1 1 0 1 1 0-2z" />
              </svg>
              最新提交记录
            </div>
            <a class="more" @click="router.push('/admin/progress')">更多 ></a>
          </div>
          <div class="mini-table">
            <div class="mini-thead">
              <span class="col-name">学生姓名</span>
              <span class="col-content">提交内容</span>
              <span class="col-time">提交时间</span>
              <span class="col-status">状态</span>
            </div>
            <div v-for="(r, i) in submissions" :key="i" class="mini-tr">
              <span class="col-name">{{ r.name }}</span>
              <span class="col-content">{{ r.content }}</span>
              <span class="col-time" :title="r.time">{{ r.time ? r.time.slice(5, 16) : '—' }}</span>
              <span class="col-status">
                <span class="status-pill" :style="{ color: (STATUS_PILL[r.status] || { color: '#52525b', bg: '#f3f3ef' }).color, background: (STATUS_PILL[r.status] || { color: '#52525b', bg: '#f3f3ef' }).bg }">{{ r.status }}</span>
              </span>
            </div>
          </div>
          <el-empty v-if="!submissions.length" description="暂无提交记录" :image-size="60" />
        </div>
      </el-col>
    </el-row>
  </div>
</template>

<style scoped>
.admin-home {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* ---------- 顶部文档式页眉 ---------- */
.editorial-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  padding-bottom: 16px;
  border-bottom: 1px solid #e6e6e1;
}

.editorial-head h1 {
  margin: 0;
  font-size: 22px;
  font-weight: 600;
  color: #18181b;
  letter-spacing: -0.02em;
}

.editorial-head p {
  margin: 5px 0 0;
  font-size: 13.5px;
  color: #71717a;
}

.head-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

/* ---------- 统计卡片 ---------- */
.stat-card {
  position: relative;
  background: #ffffff;
  border: 1px solid #e6e6e1;
  border-radius: 10px;
  padding: 15px 14px;
  display: flex;
  align-items: center;
  gap: 12px;
  transition: border-color 0.16s ease, background-color 0.16s ease;
  min-height: 98px;
}

.stat-card:hover {
  border-color: #d4d4cd;
  background: #fafaf8;
}

.stat-icon {
  width: 40px;
  height: 40px;
  border-radius: 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.stat-icon svg {
  width: 20px;
  height: 20px;
}

.stat-info {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.stat-info .value {
  font-size: 24px;
  font-weight: 600;
  color: #18181b;
  font-variant-numeric: tabular-nums;
  line-height: 1.18;
  margin-top: 3px;
}

.stat-info .label {
  order: -1;
  font-size: 12.5px;
  color: #71717a;
}

/* P8: 口径角标(当前学年/全部学年), 由 scope_map 决定 */
.stat-info .scope-tag {
  margin-left: 5px;
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 10.5px;
  color: #71717a;
  background: #f3f3ef;
}

.ring {
  --pct: 0;
  --ring-color: #c08a34;
  position: absolute;
  right: 12px;
  top: 50%;
  transform: translateY(-50%);
  width: 42px;
  height: 42px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  background:
    radial-gradient(closest-side, #ffffff 74%, transparent 75% 100%),
    conic-gradient(var(--ring-color) calc(var(--pct) * 1%), #ecece6 0);
}

.ring span {
  font-size: 10.5px;
  font-weight: 600;
  color: #18181b;
  font-variant-numeric: tabular-nums;
}

/* ---------- 卡片通用头 ---------- */
.card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 10px;
  margin-bottom: 12px;
}

.card-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14.5px;
  font-weight: 600;
  color: #18181b;
  white-space: nowrap;
  flex-shrink: 0;
}

.card-title i {
  width: 3px;
  height: 14px;
  border-radius: 2px;
  background: #1b5e4a;
}

.title-icon {
  width: 16px;
  height: 16px;
  color: #52525b;
}

.more {
  font-size: 12.5px;
  color: #1b5e4a;
  cursor: pointer;
  text-decoration: none;
}

.more:hover {
  opacity: 0.78;
}

/* ---------- 图表卡片 ---------- */
.chart-row :deep(.el-col) {
  display: flex;
}
.chart-card {
  width: 100%;
  padding: 16px 18px 10px;
  display: flex;
  flex-direction: column;
}

.chart-box {
  height: 244px;
}

.batch-select {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11.5px;
  color: #71717a;
  border: 1px solid #e6e6e1;
  border-radius: 6px;
  padding: 2px 8px;
  cursor: default;
  background: #fafaf8;
  white-space: nowrap;
  flex-shrink: 0;
}

/* ---------- 列表卡片 ---------- */
.list-row :deep(.el-col) {
  display: flex;
}
.list-card {
  width: 100%;
  padding: 16px 18px 12px;
  min-height: 250px;
}

.ann-item {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 9px 2px;
  border-bottom: 1px solid #efefe9;
  cursor: pointer;
}

.ann-item:last-of-type {
  border-bottom: none;
}

.ann-tag {
  flex-shrink: 0;
  margin-top: 2px;
  font-size: 11px;
  line-height: 1;
  padding: 4px 7px;
  border-radius: 5px;
  font-weight: 500;
  white-space: nowrap;
}

.ann-title {
  flex: 1;
  min-width: 0;
  font-size: 13px;
  line-height: 1.5;
  color: #27272a;
  word-break: break-word;
}

.ann-item:hover .ann-title {
  color: #1b5e4a;
}

.ann-date {
  flex-shrink: 0;
  margin-top: 2px;
  font-size: 11.5px;
  color: #71717a;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

/* 待办 */
.todo-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 10px;
}

.chip {
  border: 0;
  font-size: 11.5px;
  line-height: 1;
  padding: 5px 10px;
  border-radius: 6px;
  background: #f3f3ef;
  color: #52525b;
  cursor: pointer;
  white-space: nowrap;
  transition: background-color 0.15s ease, color 0.15s ease;
}

.chip:hover {
  color: #18181b;
}

.chip.active {
  background: #18181b;
  color: #ffffff;
}

.todo-count { font-size: 12px; color: #71717a; }
.todo-list { min-height: 76px; }
.todo-item:hover .todo-text { color: #1b5e4a; text-decoration: underline; }
.todo-item {
  text-decoration: none;
  color: inherit;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 9px 2px;
  border-bottom: 1px solid #efefe9;
}

.todo-item:last-of-type {
  border-bottom: none;
}

.todo-main {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}

.todo-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
  margin-top: 6px;
}

.todo-text {
  flex: 1;
  min-width: 0;
  font-size: 13px;
  line-height: 1.5;
  color: #27272a;
  word-break: break-word;
}

.todo-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-left: 14px;
}

.todo-cat {
  flex-shrink: 0;
  font-size: 11.5px;
  color: #71717a;
  white-space: nowrap;
}

.todo-date {
  flex-shrink: 0;
  font-size: 11.5px;
  color: #a1a1aa;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

/* 提交记录: 紧凑对齐, 状态标签与时间不折行 */
.mini-table { overflow-x: auto; }
.mini-thead,
.mini-tr {
  display: grid;
  grid-template-columns: minmax(48px, 0.8fr) minmax(56px, 1fr) minmax(74px, 1.05fr) auto;
  align-items: center;
  gap: 6px;
  padding: 0 6px;
}

.mini-thead {
  height: 32px;
  background: #fafaf8;
  border: 1px solid #efefe9;
  border-radius: 6px;
  font-size: 12px;
  color: #52525b;
  font-weight: 600;
  white-space: nowrap;
}

.mini-tr {
  min-height: 38px;
  padding-block: 7px;
  border-bottom: 1px solid #efefe9;
  font-size: 12.5px;
  color: #3f3f46;
}

.mini-tr:last-of-type {
  border-bottom: none;
}

.col-name,
.col-content {
  min-width: 0;
  word-break: break-word;
  line-height: 1.4;
}

.col-time {
  color: #71717a;
  font-size: 11.5px;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.col-status {
  text-align: right;
  white-space: nowrap;
}

.status-pill {
  display: inline-block;
  font-size: 11.5px;
  line-height: 1;
  padding: 4px 7px;
  border-radius: 5px;
  font-weight: 500;
  white-space: nowrap;
}

@media (max-width: 1450px) {
  .stat-row :deep(.el-col) { max-width: 33.333%; flex: 0 0 33.333%; margin-bottom: 12px; }
  .stat-card:has(.ring) .stat-info { padding-right: 50px; }
}
@media (max-width: 900px) {
  .chart-row :deep(.el-col), .list-row :deep(.el-col) { max-width: 100%; flex: 0 0 100%; margin-bottom: 12px; }
}
@media (max-width: 600px) {
  .stat-row :deep(.el-col) { max-width: 100%; flex: 0 0 100%; }
  .stat-card:has(.ring) .stat-info { padding-right: 0; }
  .ring { top: auto; bottom: 12px; transform: none; }
}
</style>
