<script setup lang="ts">
import { computed, watch } from 'vue'
import { usePageSection } from '@/utils/usePageSection'
import { User, Calendar, DocumentChecked, EditPen, Bell, Mic, ChatDotRound, Histogram, Reading, ArrowRight } from '@element-plus/icons-vue'
import { dashboardApi } from '@/api/common'
import { progressApi } from '@/api/business'
import { useUserStore } from '@/stores/user'
import { aiEnabled, workflowRevision } from '@/stores/app'
import CampusArt from '@/components/CampusArt.vue'
import DashboardHeading from './DashboardHeading.vue'
import NoticeList from './NoticeList.vue'
import SectionContent from '@/components/SectionContent.vue'
import ProcessTimeline, { type LifecycleStep } from '@/components/ProcessTimeline.vue'
import AiBriefCard from '@/components/AiBriefCard.vue'

const userStore = useUserStore()
const home = usePageSection(async () => (await dashboardApi.home()).data)
const progress = usePageSection(async () => (await progressApi.mine()).data)

const topic = computed(() => progress.data?.selection?.topic_title || progress.data?.topic_title)
const stage = computed(() => home.data?.cards?.current_stage_cn || progress.data?.current_stage_cn)
const deadline = computed(() => home.data?.deadline_info?.deadline || progress.data?.deadline_info?.deadline)
const percent = computed(() => home.data?.cards?.progress_percent ?? progress.data?.progress_percent)
const nextAction = computed(() => home.data?.next_action || progress.data?.next_action || null)
const blockers = computed<string[]>(() => progress.data?.blockers || [])
const todoItems = computed<{ text: string; path: string; level?: string }[]>(() => {
  const items = home.data?.todo_items
  if (Array.isArray(items) && items.length) return items
  return (home.data?.todos || []).map((text: string) => ({ text, path: '/student/my-tasks', level: 'info' }))
})
const taskBookCn = computed(() => home.data?.cards?.task_book_status_cn || '—')
const guidanceText = computed(() => {
  if (!home.data) return '—'
  const confirmed = home.data?.cards?.guidance_confirmed ?? 0
  const minReq = home.data?.cards?.guidance_min_required ?? 0
  const pending = home.data?.cards?.guidance_pending ?? 0
  const progress = minReq > 0 ? `${confirmed} / ${minReq} 次` : `已确认 ${confirmed} 次`
  return pending ? `${progress} · ${pending} 次待批阅` : progress
})
const plagiarismText = computed(() => {
  if (!home.data) return '—'
  const rate = home.data?.cards?.plagiarism_rate
  if (rate == null) return '未登记'
  return `${Number(rate).toFixed(1)}%${home.data?.cards?.plagiarism_passed === false ? '（超标）' : '（达标）'}`
})
watch(workflowRevision, () => { void Promise.all([home.load(), progress.load()]) })

const steps = computed<LifecycleStep[]>(() => progress.data?.full_lifecycle || [])
const current = computed(() => steps.value.find(step => step.current))
const statusCn = computed(() => home.data?.action_context?.status || current.value?.status_cn)
const detail = computed(() => {
  const grade = progress.data?.grade || userStore.user?.grade
  return [grade && `${grade}级`, progress.data?.major_name].filter(Boolean).join(' ')
})
const deadlineLabel = computed(() => {
  if (!deadline.value) return ''
  const [, month, day] = deadline.value.slice(0, 10).split('-')
  return `${Number(month)} 月 ${Number(day)} 日 ${deadline.value.slice(11, 16)} 截止`
})
const statusTone = computed(() => {
  if (home.data?.action_context?.completed || progress.data?.completed) return 'ok'
  if (home.data?.action_context?.waiting) return 'warn'
  return nextAction.value?.urgency === 'danger' ? 'alert' : ''
})

function todoMeta(path: string) {
  if (path === '/student/guidance') return { icon: Calendar, detail: '过程指导周报', label: '待提交', tone: 'warn' }
  if (path === '/student/task-book') return { icon: DocumentChecked, detail: '任务书签收', label: '待签收', tone: 'warn' }
  if (path === '/student/progress') return { icon: Bell, detail: '查阅阶段要求与时间安排', label: '需关注', tone: 'alert' }
  if (path === nextAction.value?.route) {
    return { icon: EditPen, detail: deadlineLabel.value || stage.value, label: statusCn.value || '待处理', tone: statusTone.value }
  }
  return { icon: EditPen, detail: '查看任务要求', label: '待处理', tone: '' }
}
const todos = computed(() => todoItems.value.map(item => ({ ...item, ...todoMeta(item.path) })))
const tools = [
  { name: '知识问答', icon: ChatDotRound, path: '/student/ai-chat' },
  { name: '知识准备', icon: Reading, path: '/student/ai-knowledge' },
  { name: '模拟答辩', icon: Mic, path: '/student/ai-defense' },
  { name: '练习报告', icon: Histogram, path: '/student/ai-report' },
]
</script>

<template>
  <div class="dashboard student-home">
    <DashboardHeading :detail="detail">
      <RouterLink class="all-tasks" to="/student/my-tasks">查看全部任务</RouterLink>
    </DashboardHeading>

    <section v-if="nextAction" class="next-card" aria-labelledby="next-action">
      <CampusArt class="hero-art" />
      <div class="next-copy">
        <div class="eyebrow">
          <span>{{ stage || '下一步' }}</span>
          <span v-if="deadlineLabel">{{ deadlineLabel }}</span>
        </div>
        <h2 id="next-action">{{ nextAction.title }}</h2>
        <p>{{ nextAction.description }}</p>
        <div class="hero-links">
          <RouterLink :to="nextAction.route" class="hero-cta">{{ nextAction.cta_label }}</RouterLink>
          <RouterLink v-if="nextAction.route !== '/student/progress'" to="/student/progress">
            全流程档案 <el-icon><ArrowRight /></el-icon>
          </RouterLink>
        </div>
      </div>
    </section>
    <div v-else-if="home.status === 'loading' || progress.status === 'loading'" class="dash-panel next-loading" aria-busy="true">
      <el-skeleton :rows="4" />
    </div>

    <div class="dash-grid student-grid">
      <section class="dash-panel todos">
        <header class="panel-head">
          <h2>我的待办<small v-if="home.status === 'ready'">{{ todoItems.length }} 项</small></h2>
          <RouterLink class="dash-link" to="/student/my-tasks">全部任务 <el-icon><ArrowRight /></el-icon></RouterLink>
        </header>
        <SectionContent :status="home.status" label="待办" @retry="home.load">
          <template v-if="todoItems.length">
            <RouterLink v-for="item in todos" :key="item.path + item.text" class="dash-row" :to="item.path">
              <span class="dash-icon" :class="item.tone"><component :is="item.icon" /></span>
              <span class="row-text">
                <span class="row-label">{{ item.text }}</span>
                <small>{{ item.detail }}</small>
              </span>
              <span class="dash-flag" :class="item.tone">{{ item.label }}</span>
              <el-icon class="dash-chevron"><ArrowRight /></el-icon>
            </RouterLink>
          </template>
          <div v-else class="clear-tasks">
            <span class="dash-icon ok"><DocumentChecked /></span>
            <strong>当前暂无待办事项</strong>
            <span class="dash-muted">{{ home.data?.action_context?.waiting ? '等待审核期间无需重复提交。' : '可在全部任务中查看导师下发的要求。' }}</span>
          </div>
        </SectionContent>
      </section>

      <section class="dash-panel progress-card">
        <header class="panel-head">
          <h2>毕业进度</h2>
          <RouterLink class="dash-link" to="/student/progress">查看进度 <el-icon><ArrowRight /></el-icon></RouterLink>
        </header>
        <RouterLink v-if="percent != null" class="progress-summary" to="/student/progress">
          <div class="completion" :style="{ '--portion': percent + '%' }">
            <strong>{{ percent }}%</strong><small>完成度</small>
          </div>
          <div class="stage-summary">
            <span v-if="current && steps.length" class="dash-muted">第 {{ current.step_no }} 阶段 / 共 {{ steps.length }} 阶段</span>
            <strong>{{ stage }}</strong>
            <span v-if="statusCn && statusCn !== stage" class="dash-flag" :class="statusTone">{{ statusCn }}</span>
          </div>
        </RouterLink>
        <el-skeleton v-else-if="home.status === 'loading' || progress.status === 'loading'" :rows="3" />
        <p v-else class="dash-empty">暂时无法读取进度</p>
        <RouterLink to="/student/guidance" class="guidance">
          <span>指导周报</span><b>{{ guidanceText }}</b>
        </RouterLink>
      </section>

      <NoticeList />
      <section class="dash-panel topic-panel">
        <header class="panel-head">
          <h2>我的课题</h2>
          <RouterLink class="dash-link" :to="topic ? '/student/selection' : '/student/topics'">
            {{ topic ? '查看详情' : '题目中心' }} <el-icon><ArrowRight /></el-icon>
          </RouterLink>
        </header>
        <SectionContent :status="progress.status" label="课题" :rows="2" @retry="progress.load">
          <p class="topic-name">{{ topic || '尚未确定毕业设计题目' }}</p>
          <div class="teacher">
            <span class="dash-icon ok">
              <template v-if="progress.data?.teacher_name">{{ progress.data.teacher_name.slice(0, 1) }}</template>
              <User v-else />
            </span>
            <div><strong>{{ progress.data?.teacher_name || '待确认' }}</strong><span class="dash-muted">指导教师</span></div>
          </div>
        </SectionContent>
      </section>
    </div>

    <section class="dash-panel pathway">
      <header class="panel-head">
        <h2>全流程档案</h2>
        <RouterLink class="dash-link" to="/student/progress">查看详情 <el-icon><ArrowRight /></el-icon></RouterLink>
      </header>
      <SectionContent :status="progress.status" label="流程节点" @retry="progress.load">
        <ProcessTimeline v-if="steps.length || progress.data?.timeline?.length" :steps="steps" :timeline="progress.data?.timeline" />
        <p v-else class="dash-empty">选题通过后展示各阶段流程节点</p>
        <div class="records">
          <RouterLink to="/student/task-book">任务书状态 <strong>{{ taskBookCn }}</strong></RouterLink>
          <RouterLink to="/student/guidance">过程指导周报 <strong>{{ guidanceText }}</strong></RouterLink>
          <RouterLink to="/student/material">查重状态 <strong>{{ plagiarismText }}</strong></RouterLink>
        </div>
        <div v-if="blockers.length" class="blockers">
          <span>待完成条件</span><span v-for="b in blockers" :key="b">{{ b }}</span>
        </div>
      </SectionContent>
    </section>
    <nav v-if="aiEnabled" class="dash-panel study-tools" aria-label="AI 学习工具">
      <RouterLink v-for="tool in tools" :key="tool.path" :to="tool.path">
        <span class="dash-icon"><component :is="tool.icon" /></span>
        {{ tool.name }} <el-icon class="dash-chevron"><ArrowRight /></el-icon>
      </RouterLink>
    </nav>
    <AiBriefCard />
  </div>
</template>

<style scoped>
.student-home a { text-decoration: none; }
.all-tasks, .hero-links a {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px; min-height: 40px;
  font-weight: 500; border-radius: var(--gx-radius-md);
}
.all-tasks { padding-inline: 18px; color: var(--gx-text-body); background: white; border: 1px solid var(--gx-border-strong); }
.all-tasks:hover { border-color: var(--gx-primary); color: var(--gx-primary); }
.next-card, .next-loading { min-height: 220px; }
.next-card {
  position: relative; isolation: isolate; overflow: hidden;
  border-radius: 18px; background: var(--gx-navy); color: white;
  display: flex; align-items: center; padding: 26px 32px;
}
.hero-art { position: absolute; width: min(41%, 436px); right: 18px; bottom: -12px; z-index: -1; }
.next-copy { width: 58%; overflow-wrap: anywhere; }
.eyebrow, .hero-links { display: flex; align-items: center; flex-wrap: wrap; font-size: 13px; }
.eyebrow { gap: 8px; font-weight: 500; }
.eyebrow::before { content: ''; width: 8px; height: 8px; border-radius: 50%; background: var(--gx-apricot); }
.eyebrow span + span::before { content: '/'; margin-right: 8px; color: var(--gx-lavender); }
.next-card h2 { margin: 14px 0 12px; font-size: 26px; line-height: 1.45; }
.next-card p { margin: 0; font-size: 14px; color: var(--gx-cloud); }
.hero-links { gap: 8px 22px; margin-top: 16px; }
.hero-links a { color: var(--gx-cloud); }
.hero-links .hero-cta { padding-inline: 24px; background: white; color: var(--gx-navy); font-size: 14px; }
.hero-links .hero-cta:hover { background: var(--gx-cloud); }
.hero-links a:not(.hero-cta):hover { color: white; text-decoration: underline; }
.hero-links a:focus-visible { outline-color: white; }
.clear-tasks { display: grid; justify-items: center; text-align: center; gap: 6px; padding: 32px 0; }
.clear-tasks strong { margin-top: 5px; font-size: 15px; }
.student-grid { grid-template-areas: "todo progress" "notice topic"; }
.todos { grid-area: todo; }
.progress-card { grid-area: progress; }
.topic-panel { grid-area: topic; }
.student-grid .notice-panel { grid-area: notice; }
.progress-card, .todos { min-height: 294px; padding-bottom: 14px; }
.progress-summary, .guidance, .teacher {
  display: flex; align-items: center; gap: clamp(12px, 1.7vw, 24px); color: var(--gx-text-body);
}
.progress-summary { padding-block: 12px 16px; }
.completion {
  --size: 124px;
  position: relative; isolation: isolate; flex: none; width: var(--size); height: var(--size);
  border-radius: 50%; display: grid; align-content: center; justify-items: center;
  background: conic-gradient(var(--gx-iris) var(--portion), var(--gx-wash) 0);
}
.completion::before {
  content: ''; position: absolute; inset: 6%; z-index: -1; border-radius: 50%; background: white;
}
.completion strong { font-size: calc(var(--size) * .235); line-height: 1.4; color: var(--gx-text-main); }
.completion small { font-weight: 500; color: var(--gx-text-sub); }
.stage-summary { display: grid; gap: 8px; }
.stage-summary strong { color: var(--gx-text-main); font-size: 16px; }
.progress-summary:hover .stage-summary strong { color: var(--gx-link); }
.guidance { justify-content: space-between; flex-wrap: wrap; gap: 6px; padding-top: 17px; border-top: 1px solid var(--gx-border); }
.guidance b { color: var(--gx-link); }
.guidance:hover b { text-decoration: underline; }
.topic-panel { min-height: 202px; }
.topic-name { margin: 14px 0; color: var(--gx-text-body); font-weight: 500; }
.teacher { padding-top: 14px; border-top: 1px solid var(--gx-border); gap: 12px; }
.teacher .dash-icon { border-radius: 50%; font-size: 14px; font-weight: 600; }
.teacher strong { font-weight: 550; color: var(--gx-text-main); }
.records, .blockers, .study-tools { display: flex; flex-wrap: wrap; gap: 12px 24px; }
.records { border-block: 1px solid var(--gx-border); padding: 16px 0; }
.records a { color: var(--gx-text-sub); margin-right: auto; }
.records a:hover strong, .study-tools a:hover { color: var(--gx-link); }
.records strong { margin-left: 8px; font-weight: 550; color: var(--gx-text-main); }
.blockers { margin-top: 14px; gap: 8px; align-items: center; font-size: 13px; color: var(--gx-text-sub); }
.blockers span + span { background: var(--gx-page-bg); border-radius: 6px; color: var(--gx-text-body); padding: 3px 8px; }
.study-tools { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); }
.study-tools a { display: flex; gap: 12px; align-items: center; color: var(--gx-text-main); font-weight: 500; }
@media (max-width: 1160px) {
  .completion { --size: 98px; }
  .next-copy { width: 65%; }
  .hero-art { width: 35%; right: 5px; bottom: 6px; }
  .next-card h2 { font-size: 23px; }
  .next-card { padding: 22px 24px; }
  .progress-card, .todos { min-height: 0; }
}
@media (max-width: 1040px) and (min-width: 901px), (max-width: 760px) {
  .student-grid { grid-template-areas: "progress" "todo" "notice" "topic"; }
  .topic-panel { min-height: 0; }
  .study-tools { grid-template-columns: 1fr 1fr; gap: 16px; }
}
@media (max-width: 700px) {
  .next-card, .next-loading { min-height: 192px; }
  .next-card { border-radius: 16px; padding: 18px; }
  .next-card h2 { font-size: 20px; margin: 10px 0; }
  .next-card p { font-size: 13px; }
  .next-copy { width: 100%; }
  .hero-art, .all-tasks, .student-home :deep(.dash-actions), .hero-links a:not(.hero-cta) { display: none; }
  .hero-links { margin-top: 12px; }
  .completion { --size: 76px; }
  .completion small, .progress-card .panel-head, .guidance { display: none; }
  .progress-summary { padding: 0; gap: 18px; }
  .stage-summary { grid-template-columns: 1fr auto; gap: 4px 10px; align-items: center; flex: 1; }
  .stage-summary .dash-muted { grid-column: 1 / -1; }
  .stage-summary strong { font-size: 15px; }
  .stage-summary .dash-flag { font-size: 11px; padding: 2px 6px; }
  .study-tools a { font-size: 13px; gap: 8px; }
  .study-tools .dash-chevron { display: none; }
  .study-tools .dash-icon { width: 32px; height: 32px; }
  .clear-tasks { padding: 10px 0; }
}
</style>
