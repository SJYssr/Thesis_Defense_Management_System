<template>
  <div class="stats-page">
    <header class="workspace-heading has-actions">
      <div>
        <h1>数据统计</h1>
        <p>终期答辩仅统计已发布的正式结果。各项数据的学年范围见图表标注。</p>
      </div>
      <div class="workspace-actions">
        <el-button @click="$router.push('/admin/progress')">全流程进度</el-button>
        <el-button type="primary" icon="Download" :disabled="!loadedAt || failed || loading" @click="download">导出统计</el-button>
      </div>
    </header>
    <el-alert v-if="failed" type="error" :closable="false" title="统计数据更新失败">
      <el-button link type="primary" @click="load">重新加载</el-button>
    </el-alert>
    <el-skeleton v-if="loading && !loadedAt" :rows="10" animated />
    <template v-else-if="loadedAt">
      <div class="report-controls">
        <span v-if="analyticsMeta.academic_year">生效学年　{{ analyticsMeta.academic_year }}</span>
        <span>读取于 {{ loadedAt }}</span>
        <el-button link type="primary" icon="Refresh" :loading="loading" @click="load">刷新</el-button>
      </div>
      <MetricStrip :items="statCards" />
      <div class="plots">
        <section class="chart-card">
          <h2>各月材料提交量 <small>份 · {{ scopeTags.months }}</small></h2>
          <div class="months" role="group" aria-label="按月份查看提交明细">
            <button v-for="(m, i) in months" :key="m.name" type="button"
              :aria-label="m.name + ' 提交 ' + m.count + ' 份'" :aria-pressed="m.name === pickedMonth"
              @click="pickedMonth = m.name">
              <b>{{ m.count.toLocaleString('zh-CN') }}</b>
              <i :style="{ height: Math.max(3, 110 * m.count / peak) + 'px', background: palette[i % 3] }" />
              {{ Number(m.name.slice(5)) }} 月
            </button>
          </div>
          <div class="breakdown" aria-live="polite">
            <strong>{{ pickedMonth }}</strong>
            <span v-for="stage in stats.month_series" :key="stage.name">
              {{ stage.name }} {{ stage.data[stats.months.indexOf(pickedMonth)] ?? '—' }}
            </span>
          </div>
        </section>

        <section class="chart-card">
          <h2>终期答辩成绩 <small>{{ scopeTags.defense }}</small>
            <router-link to="/admin/score-review">去复核 →</router-link>
          </h2>
          <DistributionRing :stages="defenseResults" label="已发布" unit="份" show-share empty="尚未发布终期答辩结果" />
        </section>

        <section class="chart-card major">
          <div class="major-tools">
            <h2>专业选题对比 <small>{{ scopeTags.majors }}</small></h2>
            <el-input v-model="majorSearch" clearable placeholder="搜索专业" aria-label="搜索专业" prefix-icon="Search" />
          </div>
          <RecordTable label="专业选题对比" :rows="majorRows" empty="暂无符合条件的专业"
            :columns="[
              { field: 'name', label: '专业', placement: 'title' }, { field: 'total', label: '学生人数', width: '14%' },
              { field: 'chosen', label: '已选题', width: '14%' }, { field: 'unchosen', label: '未选题', width: '14%' },
              { field: 'rate', label: '选题率', width: '27%' },
            ]">
            <template #rate="{ row }">
              <div class="rate"><el-progress :percentage="row.rate" :show-text="false" />{{ row.rate }}%</div>
            </template>
          </RecordTable>
        </section>

        <section class="chart-card">
          <h2>阶段通过情况 <small>{{ scopeTags.passRates }}</small></h2>
          <div v-for="row in passRows" :key="row.name" class="progress-line">
            <span>{{ row.name }}</span>
            <span class="amount">{{ row.total ? row.approved + ' / ' + row.total : '—' }}</span>
            <div class="rate"><el-progress :percentage="row.value" :show-text="false" />{{ row.value }}%</div>
          </div>
        </section>
        <section class="chart-card">
          <h2>题目类型分布 <small>{{ scopeTags.topicTypes }}</small></h2>
          <DistributionRing :stages="topicTypes" label="题目总数" unit="项" show-share empty="暂无题目" />
        </section>
        <section class="chart-card major">
          <h2>各学院学生人数 <small>{{ scopeTags.colleges }}</small></h2>
          <div v-for="(college, i) in stats.colleges" :key="i" class="college-line">
            <span>{{ college.name }}</span>
            <el-progress :percentage="Math.min(100, pct(college.value, stats.cards.student_count))" :show-text="false" />
            <span>{{ college.value }} 人</span>
          </div>
        </section>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import MetricStrip from '@/components/MetricStrip.vue'
import { User, Postcard, Files, Collection, Medal, Clock } from '@element-plus/icons-vue'
import { onMounted, computed, reactive, ref } from 'vue'
import RecordTable from '@/components/RecordTable.vue'
import DistributionRing from '@/components/DistributionRing.vue'
import { csvCell } from '@/utils/csv'
import { downloadBlob } from '@/utils/download'
import { dashboardApi } from '@/api/common'
import { scopeLabel } from '@/utils/dashboardScope'
import type { DashboardScopeMeta, DashboardStats, PassCountRow } from '@/types/api'

interface NamedValue { name: string; value: number }
interface Analytics {
  cards: { student_count: number; teacher_count: number; topic_count: number;
           selected_count: number; completed_count: number; pending_count: number }
  colleges: NamedValue[]
  majors: { name: string; total: number; chosen: number; rate: number; unchosen: number }[]
  pass_rates: NamedValue[]
  topic_types: NamedValue[]
  months: string[]
  month_series: { name: string; data: number[] }[]
  defense_results: NamedValue[]
  defense_total: number
}
/** P8: analytics 响应的口径声明(scope/academic_year/scope_map) */
const analyticsMeta = ref<DashboardScopeMeta>({})
const stats = reactive<Analytics>({
  cards: { student_count: 0, teacher_count: 0, topic_count: 0, selected_count: 0,
           completed_count: 0, pending_count: 0 },
  colleges: [], majors: [], pass_rates: [], topic_types: [], months: [], month_series: [],
  defense_results: [], defense_total: 0,
})
const palette = ['#4556db', '#8996ff', '#717be2', '#50c2a6', '#ffb473', '#9372d8']
/**
 * P8: 卡片口径不写死 —— /dashboard/analytics 的 scope_map 逐字段声明 current_year / all_years
 * (completed_count/selected_count 是当前学年, student_count/teacher_count/topic_count/pending_count 是全部学年)。
 */
const statCards = computed(() => [
  { label: '学生总数', value: stats.cards.student_count, icon: User,
    caption: scopeLabel(analyticsMeta.value, 'cards.student_count') },
  { label: '教师总数', value: stats.cards.teacher_count, icon: Postcard, tone: 'violet',
    caption: scopeLabel(analyticsMeta.value, 'cards.teacher_count') },
  { label: '题目总数', value: stats.cards.topic_count, icon: Files,
    caption: scopeLabel(analyticsMeta.value, 'cards.topic_count') },
  { label: '已选题人数', value: stats.cards.selected_count, icon: Collection, tone: 'ok',
    caption: scopeLabel(analyticsMeta.value, 'cards.selected_count') },
  { label: '已完成', value: stats.cards.completed_count, icon: Medal, tone: 'ok',
    caption: scopeLabel(analyticsMeta.value, 'cards.completed_count') },
  { label: '待审核事项', value: stats.cards.pending_count, icon: Clock, tone: 'warn',
    caption: scopeLabel(analyticsMeta.value, 'cards.pending_count') },
])

/** P8: 六张图表的卡头角标同样读 scope_map, 后端放开/收窄字段时文案自动跟随 */
const statsMeta = ref<DashboardStats>({})
const scopeTags = computed(() => ({
  colleges: scopeLabel(analyticsMeta.value, 'colleges'),
  passRates: passCounts.value.length ? scopeLabel(statsMeta.value, 'pass_counts') : scopeLabel(analyticsMeta.value, 'pass_rates'),
  topicTypes: scopeLabel(analyticsMeta.value, 'topic_types'),
  majors: scopeLabel(analyticsMeta.value, 'majors'),
  months: scopeLabel(analyticsMeta.value, 'month_series'),
  defense: scopeLabel(analyticsMeta.value, 'defense_results'),
}))
/** P7-B: stats.pass_counts 每行 {name,value,total}, 通过率必须自己算; 无数据时回退 analytics.pass_rates(百分比) */
const passCounts = ref<PassCountRow[]>([])
const passRows = computed(() => (passCounts.value.length
  ? passCounts.value.map(row => ({
    name: row.name,
    value: row.total ? Math.round(row.value / row.total * 1000) / 10 : 0,
    approved: row.value,
    total: row.total,
  }))
  : stats.pass_rates.map(row => ({ name: row.name, value: row.value, approved: 0, total: 0 }))))

const topicTypes = computed(() => stats.topic_types.map((s, i) => ({ ...s, color: palette[i % palette.length] })))
const defenseResults = computed(() => stats.defense_results.map((s, i) => ({
  ...s, color: ['#4556db', '#8593ff', '#4abf9e', '#ffb473', '#d15868'][i],
})))
const majorSearch = ref('')
const majorRows = computed(() => stats.majors.filter(row => row.name.includes(majorSearch.value.trim())))
const pickedMonth = ref('')
const months = computed(() => stats.months.map((name, index) => ({
  name, count: stats.month_series.reduce((sum, stage) => sum + (stage.data[index] || 0), 0),
})))
const peak = computed(() => Math.max(1, ...months.value.map(row => row.count)))
function pct(value: number, total: number) { return total ? Math.round(value / total * 100) : 0 }

const loadedAt = ref('')
const loading = ref(false)
const failed = ref(false)
async function load() {
  if (loading.value) return
  loading.value = true
  failed.value = false
  try {
    const [response, distribution] = await Promise.all([dashboardApi.analytics(), dashboardApi.stats()])
    Object.assign(stats, response.data)
    analyticsMeta.value = response.data as DashboardScopeMeta
    statsMeta.value = distribution.data as DashboardStats
    passCounts.value = statsMeta.value.pass_counts ?? []
    if (!stats.months.includes(pickedMonth.value)) pickedMonth.value = stats.months.at(-1) || ''
    loadedAt.value = new Date().toLocaleTimeString('zh-CN', { hour12: false })
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}

function download() {
  const scope = scopeTags.value
  const lines = [
    ['生效学年', analyticsMeta.value.academic_year, '读取时间', loadedAt.value],
    ['统计项', '范围', '数量'],
    ...statCards.value.map(item => [item.label, item.caption, item.value]),
    ['月份', '范围', '材料合计', ...stats.month_series.map(stage => stage.name)],
    ...months.value.map((m, i) => [m.name, scope.months, m.count, ...stats.month_series.map(stage => stage.data[i])]),
    ['终期答辩成绩', '范围', '已发布'],
    ...defenseResults.value.map(row => [row.name, scope.defense, row.value]),
    ['专业', '范围', '学生人数', '已选题', '未选题', '选题率'],
    ...stats.majors.map(row => [row.name, scope.majors, row.total, row.chosen, row.unchosen, row.rate + '%']),
    ['阶段', '范围', '通过率'],
    ...passRows.value.map(row => [row.name, scope.passRates, row.value + '%']),
    ['题目类型', '范围', '题目总数'],
    ...topicTypes.value.map(row => [row.name, scope.topicTypes, row.value]),
    ['学院', '范围', '学生人数'],
    ...stats.colleges.map(row => [row.name, scope.colleges, row.value]),
  ]
  const csv = lines.map(line => line.map(csvCell).join(',')).join('\r\n')
  downloadBlob(new Blob(['\uFEFF', csv], { type: 'text/csv;charset=utf-8' }), '毕业设计统计.csv')
}
onMounted(load)
</script>

<style scoped>
.report-controls, h2, .major-tools, .breakdown, .rate, .college-line { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.report-controls, .breakdown, h2 small { font-size: 13px; color: var(--gx-text-sub); font-weight: 400; }
.report-controls { margin-bottom: 15px; }
.report-controls span:first-child { margin-right: auto; font-weight: 550; color: var(--gx-text-body); }
.plots { display: grid; grid-template-columns: minmax(0, 1.3fr) minmax(350px, 1fr); gap: 18px; }
.chart-card { padding: 22px 24px; min-width: 0; }
h2 { font-size: 17px; margin: 0 0 16px; line-height: 1.5; }
h2 a { color: var(--gx-link); margin-left: auto; font-size: 13px; text-decoration: none; }
h2 a:hover { text-decoration: underline; }
.months { display: flex; height: 174px; align-items: stretch; gap: 4px; }
.months button {
  position: relative; padding: 2px 0 7px; border: none; background: none; color: var(--gx-text-body); font-size: 12px;
  display: flex; flex-direction: column; align-items: center; gap: 7px; justify-content: end;
  min-width: 0; flex: 1; cursor: pointer; border-radius: 8px;
}
.months button:hover { background: var(--gx-surface-subtle); }
.months i { width: min(64%, 40px); flex-shrink: 0; border-radius: 6px 6px 2px 2px; }
.months b { font-size: 12px; color: var(--gx-text-sub); font-weight: 550; }
.months button[aria-pressed=true] i { background: var(--gx-apricot) !important; }
.months button[aria-pressed=true] { color: var(--gx-warning); font-weight: 600; }
.breakdown { padding-top: 12px; margin-top: 6px; gap: 6px 16px; border-top: 1px solid var(--gx-border); }
.breakdown strong { color: var(--gx-text-main); }
.major { grid-column: 1/-1; }
.major-tools { margin-bottom: 14px; justify-content: space-between; }
.major-tools h2 { margin: 0; }
.major-tools .el-input { width: 200px; max-width: 100%; }
.progress-line { display: grid; grid-template-columns: 5em 6em 1fr; align-items: center; gap: 10px; padding-block: 9px; color: var(--gx-text-body); }
.amount { font-size: 13px; color: var(--gx-text-sub); }
.rate { flex-wrap: nowrap; min-width: 0; color: var(--gx-link); }
.el-progress { flex: 1; min-width: 0; }
.college-line { padding: 8px 0; color: var(--gx-text-body); }
.college-line span:first-child { width: 28%; overflow-wrap: anywhere; }
@media (max-width: 1080px) and (min-width: 901px), (max-width: 808px) {
  .plots { grid-template-columns: minmax(0, 1fr); gap: 14px; }
  .chart-card { padding: 16px; }
  .major-tools .el-input { width: 100%; }
}
@media (max-width: 520px) {
  .progress-line { font-size: 13px; grid-template-columns: 4.5em 4em 1fr; gap: 6px; }
  .months { gap: 1px; }
  .months button, .months b { font-size: 11px; }
  .months b { max-width: 100%; overflow-wrap: anywhere; }
  h2 { font-size: 16px; }
  .report-controls { gap: 8px; font-size: 12px; }
}
</style>
