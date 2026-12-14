<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import SectionContent from '@/components/SectionContent.vue'
import AiBriefCard from '@/components/AiBriefCard.vue'
import { usePageSection } from '@/utils/usePageSection'
import { usePageCharts } from '@/utils/usePageCharts'
import { useUserStore } from '@/stores/user'
import { dashboardApi } from '@/api/common'
import { systemName, workflowRevision } from '@/stores/app'

const router = useRouter()
const userStore = useUserStore()

const greeting = computed(() => {
  const h = new Date().getHours()
  if (h < 6) return '凌晨好'
  if (h < 12) return '上午好'
  if (h < 18) return '下午好'
  return '晚上好'
})

const teacherName = computed(() => `${userStore.user?.real_name || ''}老师`)

/* ===== 统计卡（5 张，按设计稿） ===== */
const home = usePageSection(async () => (await dashboardApi.home()).data)
const activity = usePageSection(async () => (await dashboardApi.teacherActivity()).data)
const statCards = computed(() => [
  { key: 'topics', label: '我的题目', value: home.data?.cards.topic_count, icon: 'doc', tileBg: '#edf5f1', iconColor: '#1b5e4a', sub: '已发布', detail: activity.data?.published_topics ?? '—' },
  { key: 'students', label: '指导学生', value: home.data?.cards.student_count, icon: 'users', tileBg: '#f3f3ef', iconColor: '#3f3f46', sub: '任务书待学生签收', detail: activity.data?.pending_breakdown?.books_waiting_student ?? '—' },
  { key: 'pending', label: '待处理任务', value: activity.data?.task_counts.pending, icon: 'clipboard', tileBg: '#fdf6e7', iconColor: '#925b0a', sub: '其中任务书待下发', detail: activity.data?.pending_breakdown?.books_to_issue ?? '—' },
  { key: 'done', label: '已完成审核', value: activity.data?.task_counts.done, icon: 'check', tileBg: '#eef2f4', iconColor: '#3b5e73', sub: '本人审核记录' },
  { key: 'notice', label: '近期公告', value: home.data?.announcements.length, icon: 'bell', tileBg: '#fceef0', iconColor: '#9f2831', sub: '未读通知', detail: home.data?.unread ?? '—' },
])
const CARD_PATH: Record<string, string> = {
  topics: '/teacher/topics',
  students: '/teacher/students',
  notice: '/announcements',
}

const ICON_PATHS: Record<string, string> = {
  doc: '<path d="M6.5 2h7.1l5.9 5.9V20a2 2 0 0 1-2 2H6.5a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2zm6.6 1.8V9h5.2L13.1 3.8zM7.8 12.2h8.4a1 1 0 1 1 0 2H7.8a1 1 0 1 1 0-2zm0 4h8.4a1 1 0 1 1 0 2H7.8a1 1 0 1 1 0-2z"/>',
  users: '<circle cx="9" cy="7.8" r="3.3"/><path d="M3.3 19.2c.5-3.1 2.9-4.8 5.7-4.8s5.2 1.7 5.7 4.8c.1.6-.4 1.2-1 1.2H4.3c-.6 0-1.1-.6-1-1.2z"/><circle cx="16.6" cy="8.4" r="2.7"/><path d="M15.3 12.3c2.7.1 4.9 1.7 5.4 4.4.1.6-.4 1.2-1 1.2h-3.1c.4-1.7-.1-4-1.3-5.6z"/>',
  clipboard: '<path d="M9 2.5h6a1.5 1.5 0 0 1 1.5 1.5v.6H18A2 2 0 0 1 20 6.6v13A2.4 2.4 0 0 1 17.6 22H6.4A2.4 2.4 0 0 1 4 19.6v-13a2 2 0 0 1 2-2h1.5V4A1.5 1.5 0 0 1 9 2.5zm.3 6.3a1 1 0 1 0 0 2h5.4a1 1 0 1 0 0-2H9.3zm0 4.2a1 1 0 1 0 0 2h5.4a1 1 0 1 0 0-2H9.3zm0 4.2a1 1 0 1 0 0 2h3.2a1 1 0 1 0 0-2H9.3z"/>',
  check: '<path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm5.1 7.6-6 6.4a1.1 1.1 0 0 1-1.6 0l-3.5-3.6a1.1 1.1 0 1 1 1.6-1.6l2.7 2.8 5.2-5.6a1.1 1.1 0 0 1 1.6 1.6z"/>',
  bell: '<path d="M12 2.5c-3.6 0-6.2 2.8-6.2 6.4v3.6L4.2 15c-.5.7 0 1.7.9 1.7h13.8c.9 0 1.4-1 .9-1.7l-1.6-2.5V8.9c0-3.6-2.6-6.4-6.2-6.4zM9.8 18.6a2.3 2.3 0 0 0 4.4 0H9.8z"/>',
  horn: '<path d="M20.5 4.6c0-.9-1-1.5-1.8-1L8.9 8.2H5.2A2.7 2.7 0 0 0 2.5 11v2.3a2.7 2.7 0 0 0 2.7 2.7h.9l1.1 4.4a1 1 0 0 0 1 .7h1a1 1 0 0 0 .96-1.24L9.4 16l9.3 4.7c.8.4 1.8-.1 1.8-1V4.6z"/>',
}

/* ===== 我的任务 ===== */
const taskTab = ref<'pending' | 'doing' | 'done'>('pending')
const taskTabsElement = ref<HTMLElement>()
async function openCard(key: string) {
  if (key === 'pending' || key === 'done') {
    taskTab.value = key
    await nextTick()
    const tab = taskTabsElement.value?.querySelector<HTMLButtonElement>('.active')
    tab?.focus({ preventScroll: true })
    tab?.scrollIntoView({ block: 'nearest' })
  } else {
    router.push(CARD_PATH[key])
  }
}
const TASK_TABS = computed(() => [
  { key: 'pending' as const, label: '待处理', count: activity.data?.task_counts.pending ?? '—' },
  { key: 'doing' as const, label: '进行中', count: activity.data?.task_counts.doing ?? '—' },
  { key: 'done' as const, label: '已完成', count: activity.data?.task_counts.done ?? '—' },
])

interface TaskRow {
  type: string
  student: string
  topic: string
  time: string
  status: string
  path: string
}

const taskRows = computed<TaskRow[]>(() => activity.data?.tasks[taskTab.value] || [])

/* ===== 我的学生情况（环形图） ===== */
const donutRef = ref<HTMLDivElement>()
const STAGE_DATA = computed(() => [
  { name: '选题中', value: activity.data?.student_stages.SELECTION || 0, color: '#4a6b82' },
  { name: '开题阶段', value: activity.data?.student_stages.OPENING || 0, color: '#1b5e4a' },
  { name: '中期阶段', value: activity.data?.student_stages.MIDTERM || 0, color: '#c08a34' },
  { name: '终期及材料', value: (activity.data?.student_stages.FINAL || 0) + (activity.data?.student_stages.MATERIAL || 0), color: '#71717a' },
  { name: '已完成', value: activity.data?.student_stages.COMPLETED || 0, color: '#d4d4cd' },
])

const renderDonut = usePageCharts(chartOn => {
  chartOn(donutRef.value)?.setOption({
    series: [
      {
        type: 'pie',
        radius: ['62%', '92%'],
        center: ['50%', '50%'],
        avoidLabelOverlap: false,
        label: { show: false },
        labelLine: { show: false },
        itemStyle: { borderColor: '#fff', borderWidth: 3, borderRadius: 2 },
        data: STAGE_DATA.value.map((d) => ({ name: d.name, value: d.value, itemStyle: { color: d.color } })),
      },
    ],
  })
})

/* ===== 系统公告 ===== */
const ANNOUNCEMENTS = computed(() => (home.data?.announcements || []).map((a: any) => ({
  title: a.title, tag: a.priority === 'URGENT' ? '紧急' : a.priority === 'IMPORTANT' ? '重要' : '通知',
  tagClass: a.priority === 'URGENT' || a.priority === 'IMPORTANT' ? 't-important' : 't-notice',
  date: (a.publish_time || '').slice(0, 10),
})))

/* ===== 近期日程 ===== */
const SCHEDULES = computed(() => (activity.data?.schedules || []).map((s: any) => ({
  id: s.id, date: s.starts_at.slice(5, 10), week: '答辩', title: s.title,
  time: `${s.starts_at.slice(11, 16)} - ${s.ends_at.slice(11, 16)}`, place: s.location,
})))

watch(() => activity.status, status => {
  if (status === 'ready') renderDonut()
}, { flush: 'post' })
watch(workflowRevision, () => { void Promise.all([home.load(), activity.load()]) })
</script>

<template>
  <div class="teacher-home">
    <!-- ===== 顶部简洁文档式页眉 ===== -->
    <header class="editorial-head">
      <div>
        <h1>{{ greeting }}，{{ teacherName }}</h1>
        <p>{{ systemName }} · 实时掌握指导学生毕设进度、待审核任务与答辩评阅日程。</p>
      </div>
      <div class="head-actions">
        <el-button type="primary" @click="router.push('/teacher/ai-assistant')">智能指导助手</el-button>
        <el-button @click="router.push('/teacher/task-books')">
          任务书下发
          <el-tag v-if="(home.data?.cards.pending_task_books || 0) > 0" size="small" type="warning" effect="light" style="margin-left: 6px">
            {{ home.data?.cards.pending_task_books }}
          </el-tag>
        </el-button>
        <el-button @click="router.push('/teacher/guidance')">
          指导周报
          <el-tag v-if="(home.data?.cards.pending_guidance || 0) > 0" size="small" type="danger" effect="light" style="margin-left: 6px">
            {{ home.data?.cards.pending_guidance }}
          </el-tag>
        </el-button>
        <el-button @click="router.push('/teacher/review-workbench')">评阅与答辩</el-button>
      </div>
    </header>

    <!-- ===== 统计卡（5 张） ===== -->
    <div class="stat-cards">
      <button v-for="c in statCards" :key="c.key" type="button" class="stat-card" @click="openCard(c.key)">
        <span class="stat-icon" :style="{ background: c.tileBg, color: c.iconColor }">
          <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" v-html="ICON_PATHS[c.icon]" />
        </span>
        <span class="stat-info">
          <span class="stat-label">{{ c.label }}</span>
          <span class="stat-num">{{ c.value ?? '—' }}</span>
          <span class="stat-sub">{{ c.sub }} <b v-if="c.detail !== undefined" :class="c.key">{{ c.detail }}</b></span>
        </span>
      </button>
    </div>

    <!-- ===== AI 今日行动简报 ===== -->
    <AiBriefCard />

    <!-- ===== 我的任务 + 我的学生情况 ===== -->
    <div class="mid-row">
      <div class="card task-card">
        <div class="card-head">
          <span class="card-title"><i class="head-ic"><svg viewBox="0 0 24 24" fill="currentColor" v-html="ICON_PATHS.clipboard" /></i>我的任务</span>
        </div>
        <router-link v-if="activity.data?.pending_breakdown?.scores" class="score-link"
          :to="activity.data.tasks.pending[0].path">
          {{ activity.data.pending_breakdown.scores }} 个已到场席位待本人评分，进入评阅
          <el-icon :size="12"><ArrowRight /></el-icon>
        </router-link>
        <div ref="taskTabsElement" class="task-tabs">
          <button
            v-for="t in TASK_TABS" :key="t.key"
            class="task-tab" :class="{ active: taskTab === t.key }"
            :aria-pressed="taskTab === t.key" @click="taskTab = t.key"
          >
            {{ t.label }}（{{ t.count }}）
          </button>
        </div>
        <SectionContent :status="activity.status" label="审核任务" @retry="activity.load">
          <el-table :data="taskRows" class="task-table" empty-text="暂无此类任务">
            <el-table-column type="index" label="序号" min-width="46" align="center" />
            <el-table-column prop="type" label="任务类型" min-width="100" />
            <el-table-column prop="student" label="学生 / 席位" min-width="86" />
            <el-table-column prop="topic" label="题目 / 事项" min-width="200">
              <template #default="{ row }">
                <span class="topic-text">{{ row.topic }}</span>
              </template>
            </el-table-column>
            <el-table-column label="时间" min-width="130"><template #default="{ row }">{{ row.time ? row.time.replace('T', ' ').slice(0, 16) : '—' }}</template></el-table-column>
            <el-table-column label="状态" min-width="78" align="center">
              <template #default="{ row }">
                <span class="status-tag" :class="row.status.startsWith('待') ? 's-pending' : row.status === '进行中' ? 's-doing' : 's-done'">{{ row.status }}</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" min-width="66" align="center">
              <template #default="{ row }">
                <el-button link type="primary" size="small" @click="router.push(row.path)">查看</el-button>
              </template>
            </el-table-column>
          </el-table>
          <div class="task-mobile-list">
            <div v-if="!taskRows.length" class="home-empty">暂无此类任务</div>
            <article v-for="(row, index) in taskRows" :key="`${taskTab}-${index}`" class="task-mobile-item">
              <div class="task-mobile-top"><strong>{{ row.type }}</strong><span class="status-tag" :class="row.status.startsWith('待') ? 's-pending' : row.status === '进行中' ? 's-doing' : 's-done'">{{ row.status }}</span></div>
              <p>{{ row.student }} · {{ row.topic }}</p>
              <div class="task-mobile-bottom"><time>{{ row.time ? row.time.replace('T', ' ').slice(0, 16) : '—' }}</time><el-button link type="primary" @click="router.push(row.path)">查看</el-button></div>
            </article>
          </div>
        </SectionContent>
      </div>

      <div class="card donut-card">
        <div class="card-head">
          <span class="card-title"><i class="head-ic"><svg viewBox="0 0 24 24" fill="currentColor" v-html="ICON_PATHS.users" /></i>我的学生情况</span>
          <router-link class="more-link" to="/teacher/students">查看更多<el-icon :size="12"><ArrowRight /></el-icon></router-link>
        </div>
        <SectionContent :status="activity.status" label="学生阶段分布" @retry="activity.load">
          <div class="donut-wrap">
            <div class="donut-box">
              <div ref="donutRef" class="donut-chart" />
              <div class="donut-center">
                <div class="donut-num">{{ home.data?.cards.student_count ?? '—' }}</div>
                <div class="donut-label">指导学生总数</div>
              </div>
            </div>
            <div class="donut-legend">
              <div v-for="d in STAGE_DATA" :key="d.name" class="legend-row">
                <span class="dot" :style="{ background: d.color }" />
                <span class="legend-name">{{ d.name }}</span>
                <span class="legend-val">{{ d.value }}</span>
              </div>
            </div>
          </div>
        </SectionContent>
      </div>
    </div>

    <!-- ===== 系统公告 + 近期日程 ===== -->
    <div class="bottom-row">
      <div class="card ann-card">
        <div class="card-head">
          <span class="card-title"><i class="head-ic"><svg viewBox="0 0 24 24" fill="currentColor" v-html="ICON_PATHS.bell" /></i>系统公告</span>
          <router-link class="more-link" to="/announcements">查看更多<el-icon :size="12"><ArrowRight /></el-icon></router-link>
        </div>
        <SectionContent :status="home.status" label="系统公告" @retry="home.load">
          <div class="ann-list">
            <div v-if="!ANNOUNCEMENTS.length" class="home-empty">暂无公告</div>
            <div v-for="a in ANNOUNCEMENTS" :key="a.title" class="ann-row">
              <i class="horn-ic"><svg viewBox="0 0 24 24" fill="currentColor" v-html="ICON_PATHS.horn" /></i>
              <span class="ann-title">{{ a.title }}</span>
              <span class="ann-tag" :class="a.tagClass">{{ a.tag }}</span>
              <span class="ann-date">{{ a.date }}</span>
            </div>
          </div>
        </SectionContent>
      </div>

      <div class="card sched-card">
        <div class="card-head">
          <span class="card-title"><i class="head-ic"><svg viewBox="0 0 24 24" fill="currentColor" v-html="ICON_PATHS.doc" /></i>近期日程</span>
          <router-link class="more-link" to="/teacher/review-workbench">查看答辩安排<el-icon :size="12"><ArrowRight /></el-icon></router-link>
        </div>
        <SectionContent :status="activity.status" label="近期日程" @retry="activity.load">
          <div class="sched-list">
            <div v-if="!SCHEDULES.length" class="home-empty">暂无即将开始的答辩场次</div>
            <div v-for="(s, i) in SCHEDULES" :key="s.id" class="sched-row">
              <div class="date-box">
                <div class="d1">{{ s.date }}</div>
                <div class="d2">{{ s.week }}</div>
              </div>
              <div class="tl">
                <span class="tl-dot" />
                <span v-if="Number(i) < SCHEDULES.length - 1" class="tl-line" />
              </div>
              <div class="sched-title">{{ s.title }}</div>
              <div class="sched-meta">
                <el-icon :size="13"><Clock /></el-icon>
                <span>{{ s.time }}</span>
              </div>
              <div class="sched-meta">
                <el-icon :size="13"><Location /></el-icon>
                <span>{{ s.place }}</span>
              </div>
            </div>
          </div>
        </SectionContent>
      </div>
    </div>
  </div>
</template>

<style scoped>
.teacher-home { container-type: inline-size; }
.home-empty { padding: 24px 12px; color: #71717a; text-align: center; font-size: 13px; }

/* ===== 顶部文档式页眉 ===== */
.editorial-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  margin-bottom: 18px;
  padding-bottom: 16px;
  border-bottom: 1px solid #e6e6e1;
}
.editorial-head h1 {
  margin: 0;
  font-size: 22px;
  font-weight: 600;
  letter-spacing: -0.02em;
  color: #18181b;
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

/* ===== 统计卡（5 张） ===== */
.stat-cards {
  display: grid;
  grid-template-columns: repeat(5, 1fr);
  gap: 12px;
  margin-bottom: 16px;
}
.stat-card {
  font: inherit;
  text-align: left;
  background: #ffffff;
  border: 1px solid #e6e6e1;
  border-radius: 10px;
  padding: 15px 16px;
  display: flex;
  align-items: center;
  gap: 13px;
  min-height: 94px;
  cursor: pointer;
  transition: border-color 0.16s ease, background-color 0.16s ease;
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
.stat-icon svg { width: 20px; height: 20px; }
.stat-info { flex: 1; min-width: 0; }
.stat-info > span { display: block; }
.stat-label {
  font-size: 13px;
  color: #71717a;
}
.stat-num {
  font-size: 26px;
  font-weight: 600;
  color: #18181b;
  font-variant-numeric: tabular-nums;
  line-height: 1.18;
  margin-top: 3px;
}
.stat-sub {
  font-size: 12px;
  color: #71717a;
  margin-top: 4px;
  white-space: nowrap;
}
.stat-sub b { font-weight: 600; color: #3f3f46; }
.stat-sub b.students { color: #1b5e4a; }
.stat-sub b.notice { color: #9f2831; }

/* ===== 卡片通用 ===== */
.mid-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 440px;
  gap: 14px;
  margin-bottom: 14px;
}
.bottom-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.05fr);
  gap: 14px;
}
.card {
  min-width: 0;
  background: #ffffff;
  border: 1px solid #e6e6e1;
  border-radius: 10px;
  padding: 18px 20px;
}
.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 14px;
}
.card-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 15px;
  font-weight: 600;
  color: #18181b;
}
.head-ic {
  width: 24px;
  height: 24px;
  border-radius: 6px;
  background: #f3f3ef;
  color: #3f3f46;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.head-ic svg { width: 13px; height: 13px; }
.more-link {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  font-size: 13px;
  color: #1b5e4a;
  cursor: pointer;
}
.more-link:hover { opacity: 0.78; }

/* ===== 我的任务 ===== */
.task-tabs {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
}
.task-tab {
  border: 1px solid transparent;
  cursor: pointer;
  padding: 6px 14px;
  border-radius: 7px;
  font-size: 13px;
  background: #f3f3ef;
  color: #52525b;
  transition: background-color 0.15s ease, color 0.15s ease;
}
.task-tab:hover { color: #18181b; }
.stat-card:focus-visible, .task-tab:focus-visible { outline: 2px solid #1b5e4a; outline-offset: 2px; }
.task-tab.active {
  background: #edf5f1;
  border-color: #cfe3d9;
  color: #1b5e4a;
  font-weight: 600;
}
.task-table :deep(thead th) {
  background: #fafaf8;
  color: #52525b;
  font-weight: 600;
  font-size: 12.5px;
  padding: 9px 0;
  border-bottom: 1px solid #e6e6e1;
}
.task-table :deep(thead th .cell) { white-space: nowrap; }
.task-table :deep(td .cell) { white-space: normal; line-height: 1.45; }
.task-table :deep(td) {
  font-size: 13px;
  color: #3f3f46;
  padding: 9px 0;
}
.task-table :deep(.cell) { padding: 0 8px; }
.task-table :deep(.el-button.is-link) { font-size: 13px; }
.task-mobile-list { display: none; }
.topic-text {
  color: #52525b;
  word-break: break-word;
  display: block;
}
.status-tag {
  display: inline-block;
  padding: 2px 9px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 18px;
  font-weight: 500;
}
.score-link { display: inline-flex; gap: 4px; align-items: center; color: #1b5e4a; margin-bottom: 12px; font-size: 13px; }
.s-pending { color: #925b0a; background: #fdf6e7; }
.s-doing { color: #3b5e73; background: #eef2f4; }
.s-done { color: #1b5e4a; background: #edf5f1; }

/* ===== 我的学生情况 ===== */
.donut-wrap {
  display: flex;
  align-items: center;
  gap: 18px;
  padding: 6px 4px 2px;
}
.donut-box {
  position: relative;
  width: 200px;
  height: 200px;
  flex-shrink: 0;
}
.donut-chart { width: 100%; height: 100%; }
.donut-center {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  pointer-events: none;
}
.donut-num {
  font-size: 30px;
  font-weight: 600;
  color: #18181b;
  font-variant-numeric: tabular-nums;
  line-height: 1.1;
}
.donut-label {
  font-size: 12px;
  color: #71717a;
  margin-top: 4px;
}
.donut-legend { flex: 1; display: flex; flex-direction: column; gap: 14px; }
.legend-row {
  display: flex;
  align-items: center;
  gap: 9px;
  font-size: 13px;
  color: #3f3f46;
}
.legend-row .dot { width: 8px; height: 8px; border-radius: 50%; }
.legend-name { flex: 1; }
.legend-val { font-weight: 600; color: #18181b; font-variant-numeric: tabular-nums; }

/* ===== 系统公告 ===== */
.ann-list { display: flex; flex-direction: column; }
.ann-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px 2px;
}
.ann-row + .ann-row { border-top: 1px solid #efefe9; }
.horn-ic { color: #71717a; display: inline-flex; margin-top: 3px; flex-shrink: 0; }
.horn-ic svg { width: 15px; height: 15px; }
.ann-title {
  flex: 1;
  min-width: 0;
  font-size: 13.5px;
  line-height: 1.5;
  color: #18181b;
  word-break: break-word;
}
.ann-tag {
  flex-shrink: 0;
  padding: 2px 8px;
  border-radius: 6px;
  font-size: 11.5px;
  line-height: 18px;
  font-weight: 500;
}
.t-important { color: #9f2831; background: #fceef0; }
.t-notice { color: #1b5e4a; background: #edf5f1; }
.t-general { color: #52525b; background: #f3f3ef; }
.ann-date {
  flex-shrink: 0;
  width: 86px;
  text-align: right;
  font-size: 12px;
  color: #71717a;
  font-variant-numeric: tabular-nums;
}

/* ===== 近期日程 ===== */
.sched-list { display: flex; flex-direction: column; }
.sched-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 14px;
  padding: 9px 0;
}
.date-box {
  width: 64px;
  flex-shrink: 0;
  background: #fafaf8;
  border: 1px solid #e6e6e1;
  border-radius: 7px;
  text-align: center;
  padding: 6px 0;
}
.date-box .d1 {
  font-size: 13.5px;
  font-weight: 600;
  color: #18181b;
  font-variant-numeric: tabular-nums;
}
.date-box .d2 {
  font-size: 11px;
  color: #71717a;
  margin-top: 2px;
}
.tl {
  position: relative;
  align-self: stretch;
  width: 10px;
  flex-shrink: 0;
  display: flex;
  justify-content: center;
}
.tl-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #1b5e4a;
  margin-top: 5px;
  position: relative;
  z-index: 1;
}
.tl-line {
  position: absolute;
  top: 14px;
  bottom: -14px;
  width: 1.5px;
  background: #e6e6e1;
}
.sched-title {
  width: 150px;
  overflow-wrap: anywhere;
  max-width: 100%;
  flex-shrink: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: #18181b;
}
.sched-meta {
  display: flex;
  min-width: 0;
  overflow-wrap: anywhere;
  align-items: center;
  gap: 5px;
  font-size: 12.5px;
  color: #71717a;
}
@container (max-width: 1220px) {
  .mid-row { grid-template-columns: minmax(0, 1fr); }
  .stat-card { padding: 13px; gap: 10px; }
  .stat-icon { width: 36px; height: 36px; }
}
@media (max-width: 700px) {
  .task-tabs { flex-wrap: wrap; }
  .task-table { display: none; }
  .task-mobile-list { display: grid; gap: 10px; }
  .task-mobile-item { padding: 12px; border: 1px solid #e6e6e1; border-radius: 8px; min-width: 0; }
  .task-mobile-top, .task-mobile-bottom { display: flex; justify-content: space-between; align-items: center; gap: 10px; }
  .task-mobile-item p { line-height: 1.5; overflow-wrap: anywhere; color: #3f3f46; }
  .task-mobile-bottom time { color: #71717a; font-size: 12px; }
  .donut-wrap { flex-wrap: wrap; justify-content: center; }
  .donut-legend { min-width: 100%; }
  .sched-title { width: auto; flex: 1; }
}
</style>
