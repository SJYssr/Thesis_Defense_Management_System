<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Calendar, Checked, DocumentChecked, Files, FolderOpened, Mic, Notebook, User } from '@element-plus/icons-vue'
import SectionContent from '@/components/SectionContent.vue'
import AiBriefCard from '@/components/AiBriefCard.vue'
import { usePageSection } from '@/utils/usePageSection'
import { scopeLabel } from '@/utils/dashboardScope'
import { dashboardApi } from '@/api/common'
import { aiEnabled, workflowRevision } from '@/stores/app'
import DashboardHeading from './DashboardHeading.vue'
import MetricStrip from '@/components/MetricStrip.vue'
import NoticeList from './NoticeList.vue'
import DistributionRing from '@/components/DistributionRing.vue'

const router = useRouter()
const home = usePageSection(async () => (await dashboardApi.home()).data)
const activity = usePageSection(async () => (await dashboardApi.teacherActivity()).data)
watch(workflowRevision, () => { void Promise.all([home.load(), activity.load()]) })

const cards = computed(() => home.data?.cards)
const breakdown = computed(() => activity.data?.pending_breakdown)
const metrics = computed(() => [
  { key: '/teacher/students', label: '指导学生', icon: User, value: cards.value?.student_count, unit: '人',
    caption: scopeLabel(home.data, 'cards.student_count') },
  { key: 'pending', label: '待处理任务', icon: Files, tone: 'warn', value: activity.data?.task_counts.pending, unit: '项',
    caption: `待下发任务书 ${breakdown.value?.books_to_issue ?? '—'} 份` },
  { key: '/teacher/guidance', label: '待批周报', icon: Calendar, tone: 'violet', value: cards.value?.pending_guidance, unit: '份',
    caption: scopeLabel(home.data, 'cards.pending_guidance') },
  { key: 'done', label: '已完成审核', icon: Checked, tone: 'ok', value: activity.data?.task_counts.done, unit: '次',
    caption: '个人审核记录' },
])

interface TaskRow {
  type: string
  student: string
  topic: string
  time?: string
  status: string
  path: string
}

type Tab = 'pending' | 'doing' | 'done'
const taskTabsElement = ref<HTMLElement>()
const selected = ref<Tab>()
const tabs = computed(() => [
  { key: 'pending' as const, label: '待处理', count: activity.data?.task_counts.pending ?? '—' },
  { key: 'doing' as const, label: '进行中', count: activity.data?.task_counts.doing ?? '—' },
  { key: 'done' as const, label: '已完成', count: activity.data?.task_counts.done ?? '—' },
])
// 初次没有待办时展示仍在指导的学生。主动切换后保留老师的选择。
const taskTab = computed(() => selected.value || tabs.value.find(tab => tab.count > 0)?.key || 'pending')
const taskRows = computed<TaskRow[]>(() => activity.data?.tasks[taskTab.value] || [])
const taskLimit = 4
const expanded = ref(false)
const visibleRows = computed(() => expanded.value ? taskRows.value : taskRows.value.slice(0, taskLimit))
const scoreTarget = computed(() => activity.data?.tasks.pending.find((row: TaskRow) => row.path?.startsWith('/teacher/review-workbench')))
function selectTab(key: Tab) {
  expanded.value = false
  selected.value = key
}
async function selectMetric(key: string) {
  if (key === 'pending' || key === 'done') {
    selectTab(key)
    await nextTick()
    const tab = taskTabsElement.value?.querySelector<HTMLButtonElement>('.active')
    tab?.focus({ preventScroll: true })
    tab?.scrollIntoView({ block: 'nearest' })
  } else {
    void router.push(key)
  }
}
function taskIcon(path: string) {
  if (path.startsWith('/teacher/guidance')) return Calendar
  if (path.startsWith('/teacher/review-workbench')) return Mic
  if (path.startsWith('/teacher/materials')) return FolderOpened
  if (path.startsWith('/teacher/students')) return User
  if (path.startsWith('/teacher/task-books')) return DocumentChecked
  return Notebook
}
const tone = computed(() => taskTab.value === 'done' ? 'ok' : taskTab.value === 'pending' ? 'warn' : '')
const stages = computed(() => {
  const data = activity.data?.student_stages
  return [
    { name: '选题阶段', value: data?.SELECTION, color: '#7153be' },
    { name: '开题报告', value: data?.OPENING, color: '#8794ff' },
    { name: '中期检查', value: data?.MIDTERM, color: '#ffb473' },
    { name: '终期材料', value: data?.FINAL, color: '#4556db' },
    { name: '毕业材料', value: data?.MATERIAL, color: '#3f82b6' },
    { name: '已完成', value: data?.COMPLETED, color: '#50c2a6' },
  ]
})
</script>

<template>
  <div class="dashboard teacher-home">
    <DashboardHeading>
      <el-button @click="router.push('/teacher/students')">查看学生进度</el-button>
      <el-button type="primary" @click="router.push('/teacher/tasks?create=1')">新建指导任务</el-button>
    </DashboardHeading>

    <MetricStrip :items="metrics" @select="selectMetric" />
    <div v-if="home.status === 'error'" class="dash-panel" role="status">
      指导数据读取失败。<el-button link type="primary" @click="home.load">重试</el-button>
    </div>
    <div class="dash-grid">
      <div class="dash-stack">
        <section class="dash-panel work-list">
          <header class="panel-head">
            <h2>待我处理</h2>
            <RouterLink class="dash-link" to="/teacher/review-workbench">查看评阅与答辩 <el-icon><ArrowRight /></el-icon></RouterLink>
          </header>
          <RouterLink v-if="breakdown?.scores && scoreTarget" class="score-link" :to="scoreTarget.path">
            {{ breakdown.scores }} 个已到场席位待本人评分，进入评阅 <el-icon><ArrowRight /></el-icon>
          </RouterLink>
          <div ref="taskTabsElement" class="task-tabs" role="group" aria-label="任务状态">
            <button v-for="tab in tabs" :key="tab.key" class="task-tab" :class="{ active: tab.key === taskTab }"
              type="button" :aria-pressed="tab.key === taskTab" @click="selectTab(tab.key)">
              {{ tab.label }}<span>{{ tab.count }}</span>
            </button>
          </div>
          <SectionContent :status="activity.status" label="审核任务" @retry="activity.load">
            <div v-if="!taskRows.length" class="dash-empty">当前没有此类任务</div>
            <RouterLink v-for="(row, index) in visibleRows" :key="row.path + index" class="dash-row" :to="row.path">
              <span class="dash-icon" :class="tone"><component :is="taskIcon(row.path)" /></span>
              <span class="row-text">
                <span class="row-label">{{ row.student }} · {{ row.type }}</span>
                <small><span :title="row.topic">{{ row.topic }}</span><time v-if="row.time" :datetime="row.time">{{ row.time.slice(5, 16).replace('T', ' ') }}</time></small>
              </span>
              <span class="dash-flag" :class="tone">{{ row.status }}</span>
              <el-icon class="dash-chevron"><ArrowRight /></el-icon>
            </RouterLink>
            <el-button v-if="taskRows.length > taskLimit" class="show-more" link type="primary"
              :aria-expanded="expanded" @click="expanded = !expanded">
              {{ expanded ? '收起' : `展开其余 ${taskRows.length - taskLimit} 条` }}
            </el-button>
            <p v-if="activity.data.task_counts[taskTab] > taskRows.length" class="dash-muted">
              工作台展示最近 {{ taskRows.length }} 条，完整记录可在相应业务页查看。
            </p>
          </SectionContent>
        </section>
        <AiBriefCard />
        <section class="dash-panel shortcuts">
          <header class="panel-head">
            <h2>指导工作</h2>
            <RouterLink v-if="aiEnabled" class="dash-link" to="/teacher/ai-assistant">智能指导助手 <el-icon><ArrowRight /></el-icon></RouterLink>
          </header>
          <RouterLink to="/teacher/task-books" class="dash-row">
            <span class="dash-icon warn"><DocumentChecked /></span>
            <span class="row-text"><span class="row-label">任务书下发</span>
              <small>待下发 {{ breakdown?.books_to_issue ?? '—' }} 份 · 待学生签收 {{ breakdown?.books_waiting_student ?? '—' }} 份</small>
            </span>
            <el-icon class="dash-chevron"><ArrowRight /></el-icon>
          </RouterLink>
          <RouterLink to="/teacher/topics" class="dash-row">
            <span class="dash-icon violet"><Notebook /></span>
            <span class="row-text"><span class="row-label">我的题目</span>
              <small>共 {{ cards?.topic_count ?? '—' }} 个 · 已发布 {{ activity.data?.published_topics ?? '—' }} 个</small>
            </span>
            <el-icon class="dash-chevron"><ArrowRight /></el-icon>
          </RouterLink>
        </section>
      </div>

      <div class="dash-stack">
        <section class="dash-panel distribution">
          <header class="panel-head">
            <h2>学生阶段分布</h2>
            <RouterLink class="dash-link" to="/teacher/students">完整名单 <el-icon><ArrowRight /></el-icon></RouterLink>
          </header>
          <SectionContent :status="activity.status" label="学生阶段" @retry="activity.load">
            <DistributionRing :stages="stages" label="指导学生" />
          </SectionContent>
        </section>
        <section class="dash-panel agenda">
          <header class="panel-head">
            <h2>近日日程</h2>
            <RouterLink class="dash-link" to="/teacher/review-workbench">答辩安排 <el-icon><ArrowRight /></el-icon></RouterLink>
          </header>
          <SectionContent :status="activity.status" label="日程" @retry="activity.load">
            <div v-if="!activity.data?.schedules?.length" class="dash-empty">暂无即将开始的答辩场次</div>
            <RouterLink v-for="item in activity.data?.schedules" :key="item.id" class="dash-row" to="/teacher/review-workbench">
              <time :datetime="item.starts_at" class="calendar-day">
                {{ Number(item.starts_at.slice(5, 7)) }} 月 <b>{{ item.starts_at.slice(8, 10) }}</b>
              </time>
              <span class="row-text">
                <span class="row-label">{{ item.title }}</span>
                <small>{{ item.starts_at.slice(11, 16) }} – {{ item.ends_at.slice(11, 16) }} · {{ item.location }}</small>
              </span>
              <el-icon class="dash-chevron"><ArrowRight /></el-icon>
            </RouterLink>
          </SectionContent>
        </section>
        <NoticeList />
      </div>
    </div>
  </div>
</template>

<style scoped>
.task-tabs { display: flex; gap: 28px; border-bottom: 1px solid var(--gx-border); }
.task-tab {
  position: relative; font: inherit; font-weight: 500; color: var(--gx-text-sub); border: none;
  background: transparent; cursor: pointer; padding: 15px 0 12px;
}
.task-tab span { margin-left: 6px; }
.task-tab.active, .task-tab:hover { color: var(--gx-primary); }
.task-tab.active::after { content: ''; position: absolute; bottom: -1px; left: 0; right: 0; height: 3px; background: var(--gx-primary); border-radius: 8px; }
.score-link { display: flex; align-items: center; flex-wrap: wrap; color: var(--gx-link); text-decoration: none; margin-top: 14px; }
.work-list .dash-row { min-height: 86px; }
.work-list small { display: flex; gap: 12px; }
.work-list small span { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.work-list time { flex: none; }
.show-more { width: 100%; }
.calendar-day {
  display: grid; align-content: center; place-items: center; width: 46px; min-height: 50px;
  color: var(--gx-link); background: var(--gx-wash); border-radius: 9px; font-size: 11px;
}
.calendar-day b { font-size: 17px; line-height: 1.35; color: var(--gx-text-main); }
.distribution { min-height: 262px; }
@media (max-width: 1160px) {
  .work-list small { flex-direction: column; gap: 2px; }
}
@media (max-width: 1040px) and (min-width: 901px), (max-width: 760px) {
  .dash-stack { display: contents; }
  .work-list { order: -3; }
  .agenda { order: -2; }
  .distribution { min-height: 0; order: -1; }
  .task-tabs { gap: 18px; }
  .task-tab { font-size: 13px; }
  .work-list .dash-row { min-height: 0; }
}
</style>
