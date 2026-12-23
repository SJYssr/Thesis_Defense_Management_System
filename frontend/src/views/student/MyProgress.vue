<script setup lang="ts">
import { computed } from 'vue'
import { ArrowRight, Check, Lock } from '@element-plus/icons-vue'
import { progressApi } from '@/api/business'
import { dashboardApi } from '@/api/common'
import { aiEnabled } from '@/stores/app'
import { useWorkflowRefresh } from '@/utils/useWorkflowRefresh'
import { usePageSection } from '@/utils/usePageSection'
import type { LifecycleStep } from '@/components/ProcessTimeline.vue'
import type { WorkflowAction } from '@/types/api'
import ProgressDial from '@/components/ProgressDial.vue'
import SectionContent from '@/components/SectionContent.vue'

interface Stage extends LifecycleStep {
  key: string
  label: string
  route: string
  detail_note?: string
  deadline?: string
  submitted_at?: string
  reviewed_at?: string
}

const progress = usePageSection(async () => (await progressApi.mine()).data)
const records = usePageSection(async () => (await dashboardApi.home()).data?.cards)
const data = computed(() => progress.data)
const steps = computed<Stage[]>(() => data.value?.full_lifecycle || [])
const completed = computed(() => steps.value.filter(step => step.done).length)
const next = computed<WorkflowAction | undefined>(() => data.value?.next_action)
const defense = computed(() => data.value?.formal_defense)
const defenseLabel = computed(() => {
  if (defense.value?.status === 'PUBLISHED') {
    const { decision, score } = defense.value
    const label = ({ PASS: '通过', FAIL: '未通过', POSTPONED: '延期' } as Record<string, string>)[decision] || '已发布'
    return score == null ? label : score + ' 分 · ' + label
  }
  if (['WITHDRAWN', 'UNDER_REVIEW'].includes(defense.value?.status)) return '复核中'
  return defense.value?.status === 'NOT_SCHEDULED' ? '尚未排期' : '尚未发布'
})
const guidance = computed(() => {
  const cards = records.data
  if (cards?.guidance_confirmed == null) return '查看周报'
  return cards.guidance_min_required > 0
    ? cards.guidance_confirmed + ' / ' + cards.guidance_min_required + ' 次'
    : '已确认 ' + cards.guidance_confirmed + ' 次'
})
const risk = computed(() => {
  if (data.value?.risk_level === 'HIGH') return '逾期预警'
  if (data.value?.risk_level === 'WARNING') return '存在滞后'
  return '进度正常'
})
function tone(step: Stage) {
  if (step.done) return 'done'
  if (step.locked) return 'locked'
  if (['REJECTED', 'RESUBMIT_REQUIRED'].includes(step.status) || step.overdue) return 'urgent'
  if (['SUBMITTED', 'PENDING', 'SCHEDULED'].includes(step.status)) return 'waiting'
  return ''
}

useWorkflowRefresh(() => Promise.all([progress.refresh(), records.refresh()]))
</script>

<template>
  <header class="student-heading progress-head">
    <div>
      <h1>全流程进度</h1>
      <p v-if="data">{{ data.academic_year ? data.academic_year + ' 学年' : '当前学年' }}<span v-if="data.teacher_name">指导教师　{{ data.teacher_name }}</span></p>
    </div>
    <el-button v-if="next" type="primary" @click="$router.push(next.route)">{{ next.cta_label }}<el-icon class="el-icon--right"><ArrowRight /></el-icon></el-button>
  </header>

  <SectionContent :status="progress.status" label="毕业进度" :rows="8" @retry="progress.load">
    <div v-if="data" class="progress-layout">
      <section class="page-card milestones">
        <header>
          <h2>毕业设计阶段</h2>
          <small>已完成 {{ completed }} / {{ steps.length }} 项</small>
        </header>
        <p class="topic">{{ data.topic_title || data.selection?.topic_title || '尚未选定毕业设计课题' }}</p>
        <ol>
          <li v-for="(s, index) in steps" :key="s.key" :class="[tone(s), { current: s.current }]">
            <RouterLink :to="s.route" :aria-current="s.current ? 'step' : undefined">
              <span class="marker">
                <el-icon v-if="s.done"><Check /></el-icon>
                <template v-else>{{ String(s.step_no || index + 1).padStart(2, '0') }}</template>
              </span>
              <span class="detail">
                <b>{{ s.label }}</b>
                <span v-if="s.detail_note">{{ s.detail_note }}</span>
                <span v-if="s.deadline || s.submitted_at || s.reviewed_at" class="dates">
                  <time v-if="s.deadline" :datetime="s.deadline" :class="{ late: s.overdue && !s.done && !s.locked }">截止 {{ s.deadline.slice(0, 10) }}</time>
                  <time v-if="s.submitted_at" :datetime="s.submitted_at">提交 {{ s.submitted_at.slice(0, 10) }}</time>
                  <time v-if="s.reviewed_at" :datetime="s.reviewed_at">{{ s.key === 'DEFENSE' ? '发布' : '审核' }} {{ s.reviewed_at.slice(0, 10) }}</time>
                </span>
              </span>
              <span class="badge"><el-icon v-if="s.locked && !s.done"><Lock /></el-icon>{{ s.status_cn }}</span>
              <el-icon class="chevron"><ArrowRight /></el-icon>
            </RouterLink>
          </li>
        </ol>
      </section>

      <section class="page-card overview">
        <header><h2>整体进度</h2>
          <span class="badge" :class="{ urgent: data.risk_level === 'HIGH', waiting: data.risk_level === 'WARNING', done: data.risk_level === 'NORMAL' }">{{ risk }}</span>
        </header>
        <div class="overview-body">
          <ProgressDial :percent="data.progress_percent" />
          <div>
            <b>{{ data.current_stage_cn }}</b>
            <p v-if="next">{{ next.description }}</p>
          </div>
        </div>
        <p v-if="data.risk_reason" class="risk">{{ data.risk_reason }}</p>
        <p v-if="!data.completed && data.deadline_info?.deadline">
          本阶段截止　{{ data.deadline_info.deadline.slice(0, 16).replace('T', ' ') }}
        </p>
      </section>

      <aside>
        <section class="page-card conditions">
          <h2>毕业条件</h2>
          <SectionContent :status="records.status" label="任务书与周报" :rows="2" @retry="records.load">
            <RouterLink to="/student/task-book">任务书<b>{{ records.data?.task_book_status_cn || '查看任务书' }}</b></RouterLink>
            <RouterLink to="/student/guidance">指导周报<b>{{ guidance }}</b></RouterLink>
          </SectionContent>
          <RouterLink to="/student/my-defense">正式答辩<b>{{ defenseLabel }}</b></RouterLink>
          <p v-if="data.completed" class="fulfilled"><el-icon><Check /></el-icon> 已满足全部毕业条件</p>
          <template v-else-if="data.blockers?.length">
            <h3>尚需完成</h3>
            <ul><li v-for="item in data.blockers" :key="item">{{ item }}</li></ul>
          </template>
        </section>

        <section class="page-card reminders">
          <h2>教师提醒</h2>
          <article v-for="r in data.reminders" :key="r.id">
            <header><b>{{ r.title }}</b><small>{{ r.created_at?.slice(0, 10) }}</small></header>
            <p v-if="r.content && r.content !== r.title">{{ r.content }}</p>
          </article>
          <p v-if="!data.reminders?.length">暂无教师提醒</p>
        </section>
        <RouterLink v-if="aiEnabled" class="practice-link" to="/student/ai-defense">模拟答辩练习 <el-icon><ArrowRight /></el-icon></RouterLink>
      </aside>
    </div>
  </SectionContent>
</template>

<style scoped>
.progress-head, .progress-layout header, .conditions a, .practice-link {
  display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px;
}
.progress-head p span::before { content: '/'; color: var(--gx-text-muted); padding-inline: 12px; }
.progress-layout {
  display: grid; align-items: start; gap: 20px; grid-template-columns: minmax(0, 1.8fr) minmax(320px, 1fr);
  grid-template-rows: auto 1fr; overflow-wrap: anywhere; font-variant-numeric: tabular-nums;
}
.progress-layout h2 { font-size: 17px; line-height: 1.6; margin: 0; }
.progress-layout p, .progress-layout small { color: var(--gx-text-sub); margin: 5px 0 0; font-size: 13px; line-height: 1.65; }
.progress-layout b { font-weight: 550; }
.progress-layout a { text-decoration: none; color: inherit; }
.milestones { grid-row: 1 / 3; }
.topic { padding-bottom: 18px; border-bottom: 1px solid var(--gx-border); }
ol, ul { list-style: none; padding: 0; margin: 0; }
ol { margin: 6px -10px -10px; }
ol li { position: relative; }
ol li:not(:last-child)::before {
  content: ''; position: absolute; left: 29px; top: 50%; bottom: -50%; width: 2px; background: var(--gx-border);
}
ol li.done::before { background: #9bdfcf; }
.milestones a {
  position: relative; display: flex; align-items: center; gap: 16px; min-height: 88px; padding: 15px 14px;
  border-radius: 12px; font-size: 13px; color: var(--gx-text-sub); transition: background .16s;
}
.current a { background: var(--gx-primary-light); }
.milestones a:hover { background: var(--gx-surface-subtle); }
.milestones a:hover b, .conditions a:hover b { color: var(--gx-link); }
.marker, .badge { display: inline-flex; align-items: center; justify-content: center; font-weight: 550; }
.marker { flex: none; width: 32px; height: 32px; border-radius: 50%; color: var(--gx-text-sub); background: var(--gx-page-bg); font-family: var(--gx-mono); }
.done .marker { background: var(--gx-success-bg); color: var(--gx-success); font-size: 17px; }
.current .marker { background: var(--gx-primary); color: white; }
.detail { flex: 1; min-width: 0; line-height: 1.6; display: grid; gap: 3px; }
.detail b { font-size: 15px; color: var(--gx-text-main); }
.dates { display: flex; flex-wrap: wrap; gap: 2px 12px; font-size: 12px; }
.late { color: var(--gx-danger); }
.badge { gap: 4px; border-radius: 7px; background: white; color: var(--gx-link); padding: 4px 9px; font-size: 12px; width: fit-content; }
.locked .badge { color: var(--gx-text-sub); background: var(--gx-page-bg); }
.done .badge, .badge.done { background: var(--gx-success-bg); color: var(--gx-success); }
.waiting .badge, .badge.waiting { background: var(--gx-warning-bg); color: var(--gx-warning); }
.urgent .badge, .badge.urgent { background: var(--gx-danger-bg); color: var(--gx-danger); }
.overview-body { display: flex; align-items: center; gap: 20px; margin-top: 16px; }
.overview-body b { font-size: 16px; }
.overview-body p { color: var(--gx-text-body); }
.overview p.risk { margin-top: 16px; padding-top: 14px; border-top: 1px solid var(--gx-border); color: var(--gx-warning); }
aside { display: grid; gap: 18px; }
.conditions h2, .reminders h2 { margin-bottom: 8px; }
.conditions a { font-size: 13px; color: var(--gx-text-sub); padding: 8px 0; }
.conditions a b { color: var(--gx-text-main); }
.conditions h3, .fulfilled { border-top: 1px solid var(--gx-border); padding-top: 14px; margin: 10px 0; font-size: 13px; font-weight: 550; }
.conditions p.fulfilled { color: var(--gx-success); display: flex; align-items: center; gap: 6px; }
.conditions ul { display: flex; flex-wrap: wrap; gap: 6px; }
.conditions li { border-radius: 6px; padding: 4px 8px; color: var(--gx-text-body); background: var(--gx-page-bg); font-size: 12px; }
.reminders article { margin-top: 14px; font-size: 13px; }
.reminders article p { white-space: pre-wrap; color: var(--gx-text-body); }
aside .practice-link { color: var(--gx-link); justify-content: center; font-size: 13px; font-weight: 550; }
@media (max-width: 1000px) {
  .progress-layout { grid-template-columns: minmax(0, 1fr); grid-template-rows: auto; gap: 14px; }
  .milestones { grid-row: 2; }
}
@media (max-width: 610px) {
  .progress-head p { display: grid; }
  .progress-head p span::before, .chevron { display: none; }
  .milestones a { display: grid; grid-template-columns: 32px minmax(0, 1fr) auto; gap: 4px 8px; padding: 14px 8px; }
  .detail { display: contents; }
  .detail b { font-size: 14px; }
  .detail > span { grid-column: 2 / 4; }
  .badge { font-size: 11px; padding: 4px 6px; }
  .marker { grid-column: 1; grid-row: 1; }
  .milestones .badge { grid-column: 3; grid-row: 1; }
  ol li:not(:last-child)::before { left: 23px; top: 32px; bottom: -32px; }
  .overview-body { gap: 14px; }
}
</style>
