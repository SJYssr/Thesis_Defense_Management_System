<script setup lang="ts">
import { computed, watch } from 'vue'
import { usePageSection } from '@/utils/usePageSection'
import { useRouter } from 'vue-router'
import { dashboardApi, announcementApi } from '@/api/common'
import { progressApi } from '@/api/business'
import { useUserStore } from '@/stores/user'
import { aiEnabled, workflowRevision } from '@/stores/app'
import ProcessTimeline from '@/components/ProcessTimeline.vue'
import AiBriefCard from '@/components/AiBriefCard.vue'

const router = useRouter()
const userStore = useUserStore()
const home = usePageSection(async () => (await dashboardApi.home()).data)
const progress = usePageSection(async () => (await progressApi.mine()).data)
const announcements = usePageSection(async () => (await announcementApi.list({ page: 1, page_size: 5 })).data.items)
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
const taskBookCn = computed(() => home.data?.cards?.task_book_status_cn || '待导师下发')
const guidanceText = computed(() => {
  const confirmed = home.data?.cards?.guidance_confirmed ?? 0
  const minReq = home.data?.cards?.guidance_min_required ?? 0
  const pending = home.data?.cards?.guidance_pending ?? 0
  const progress = minReq > 0 ? `${confirmed} / ${minReq} 次` : `已确认 ${confirmed} 次`
  return pending ? `${progress} · ${pending} 次待批阅` : progress
})
const plagiarismText = computed(() => {
  const rate = home.data?.cards?.plagiarism_rate
  if (rate == null) return '未登记'
  return `${Number(rate).toFixed(1)}%${home.data?.cards?.plagiarism_passed === false ? '（超标）' : '（达标）'}`
})
watch(workflowRevision, () => { void Promise.all([home.load(), progress.load()]) })
</script>

<template>
  <div class="student-home">
    <!-- 简洁文档式页面页眉（无暗色发光块） -->
    <header class="editorial-head">
      <div>
        <h1>你好，{{ userStore.user?.real_name || '同学' }}</h1>
        <p>按阶段节点推进毕业设计材料提交与答辩准备。</p>
      </div>
      <div class="head-actions">
        <el-button v-if="nextAction" type="primary" @click="router.push(nextAction.route)">{{ nextAction.cta_label }} →</el-button>
        <el-button v-else-if="!topic" type="primary" @click="router.push('/student/topics')">前往题目中心</el-button>
        <el-button v-else type="primary" @click="router.push('/student/my-tasks')">查看我的任务</el-button>
        <el-button @click="router.push('/student/progress')">全流程档案</el-button>
        <el-button v-if="aiEnabled" @click="router.push('/student/ai-chat')">知识问答</el-button>
      </div>
    </header>

    <!-- 课题与进度总览卡片 -->
    <AiBriefCard />
    <section class="page-card overview-card">
      <div v-if="progress.status === 'loading'" aria-label="正在加载课题" aria-busy="true">
        <el-skeleton :rows="2" />
      </div>
      <div v-else-if="progress.status === 'error'" class="load-error" role="status">
        课题和流程节点读取失败。<el-button link type="primary" @click="progress.load">重试</el-button>
      </div>
      <template v-else>
        <div class="topic-header">
          <div>
            <div class="topic-kicker">当前课题</div>
            <h2>{{ topic || '尚未选择毕业设计题目' }}</h2>
          </div>
          <el-tag v-if="stage" type="primary" effect="light">{{ stage }}</el-tag>
        </div>

        <div class="meta-strip">
          <div class="meta-cell">
            <span>指导教师</span>
            <strong>{{ progress.data?.teacher_name || '待确认' }}</strong>
          </div>
          <div class="meta-cell">
            <span>当前阶段</span>
            <strong>{{ stage || '待开始' }}</strong>
          </div>
          <div class="meta-cell">
            <span>下一节点</span>
            <strong>{{ deadline ? deadline.slice(0, 10) : '以学院通知为准' }}</strong>
          </div>
          <div class="meta-cell">
            <span>总体完成度</span>
            <strong>{{ percent != null ? `${percent}%` : '—' }}</strong>
          </div>
          <div class="meta-cell clickable" @click="router.push('/student/task-book')">
            <span>任务书状态</span>
            <strong>{{ taskBookCn }}</strong>
          </div>
          <div class="meta-cell clickable" @click="router.push('/student/guidance')">
            <span>过程指导周报</span>
            <strong>{{ guidanceText }}</strong>
          </div>
          <div class="meta-cell clickable" @click="router.push('/student/material')">
            <span>查重状态</span>
            <strong>{{ plagiarismText }}</strong>
          </div>
        </div>

        <div v-if="nextAction" class="next-strip" :class="`u-${nextAction.urgency}`">
          <div>
            <strong>{{ nextAction.title }}</strong>
            <span>{{ nextAction.description }}</span>
          </div>
          <el-button size="small" type="primary" plain @click="router.push(nextAction.route)">{{ nextAction.cta_label }}</el-button>
        </div>

        <div class="timeline-wrap">
          <ProcessTimeline
            v-if="progress.data?.full_lifecycle?.length || progress.data?.timeline?.length"
            :steps="progress.data?.full_lifecycle"
            :timeline="progress.data?.timeline"
          />
          <el-empty v-else description="选题通过后展示各阶段流程节点" :image-size="44" />
        </div>

        <div v-if="blockers.length" class="blocker-bar">
          <span>距离毕业尚需达成：</span>
          <span v-for="b in blockers" :key="b" class="b-chip">{{ b }}</span>
        </div>
      </template>
    </section>

    <!-- 底部平铺网格 -->
    <div class="home-grid" :class="{ 'no-ai': !aiEnabled }">
      <section class="page-card">
        <div class="card-head-row">
          <h3 class="block-title">当前待办</h3>
          <el-button link type="primary" @click="router.push('/student/my-tasks')">全部任务</el-button>
        </div>
        <el-skeleton v-if="home.status === 'loading'" :rows="2" aria-label="正在加载待办" aria-busy="true" />
        <div v-else-if="home.status === 'error'" class="load-error" role="status">
          待办读取失败。<el-button link type="primary" @click="home.load">重试</el-button>
        </div>
        <div v-else-if="todoItems.length" class="todo-list">
          <div
            v-for="(t, i) in todoItems"
            :key="i"
            class="home-todo clickable"
            @click="router.push(t.path)"
          >
            <span class="todo-dot" :class="{ warn: t.level === 'warn' }" />
            <span style="flex: 1">{{ t.text }}</span>
            <span class="tool-go">前往 →</span>
          </div>
        </div>
        <el-empty v-else description="当前暂无待办事项" :image-size="52" />
      </section>

      <section class="page-card home-progress">
        <div class="card-head-row">
          <h3 class="block-title">进度概览</h3>
          <el-button link type="primary" @click="router.push('/student/progress')">查看详情</el-button>
        </div>
        <div class="progress-body">
          <el-progress
            v-if="percent != null"
            type="circle"
            :percentage="percent"
            :stroke-width="10"
            :width="148"
            color="#1b5e4a"
          />
          <el-skeleton-item
            v-else-if="home.status === 'loading' || progress.status === 'loading'"
            variant="circle"
            class="progress-placeholder"
            aria-label="正在加载进度"
            aria-busy="true"
          />
          <div v-else class="load-error">暂时无法读取进度</div>
        </div>
      </section>

      <section v-if="aiEnabled" class="page-card">
        <div class="card-head-row">
          <h3 class="block-title">辅助工具</h3>
          <el-button link type="primary" @click="router.push('/student/ai-knowledge')">知识库管理</el-button>
        </div>
        <div class="tool-list">
          <div class="tool-row" @click="router.push('/student/ai-chat')">
            <div>
              <h4>知识问答</h4>
              <p>检索个人论文、报告与学院答辩规范</p>
            </div>
            <span class="tool-go">进入 →</span>
          </div>
          <div class="tool-row" @click="router.push('/student/ai-defense')">
            <div>
              <h4>模拟答辩练习</h4>
              <p>严格基于本人已索引材料进行答辩模拟并生成改进建议</p>
            </div>
            <span class="tool-go">进入 →</span>
          </div>
          <div class="tool-row" @click="router.push('/student/ai-report')">
            <div>
              <h4>模拟答辩报告</h4>
              <p>回看历次模拟答辩评分、逐题反馈与薄弱点复盘</p>
            </div>
            <span class="tool-go">进入 →</span>
          </div>
        </div>
      </section>

      <section class="page-card">
        <div class="card-head-row">
          <h3 class="block-title">系统公告</h3>
          <el-button link type="primary" @click="router.push('/announcements')">查看全部</el-button>
        </div>
        <el-skeleton v-if="announcements.status === 'loading'" :rows="3" aria-label="正在加载公告" aria-busy="true" />
        <div v-else-if="announcements.status === 'error'" class="load-error" role="status">
          公告读取失败。<el-button link type="primary" @click="announcements.load">重试</el-button>
        </div>
        <div v-else-if="announcements.data?.length" class="ann-list">
          <div v-for="a in announcements.data" :key="a.id" class="ann-row" @click="router.push('/announcements')">
            <span class="ann-title" :title="a.title">{{ a.title }}</span>
            <span class="ann-date">{{ (a.publish_time || '').slice(5, 10) }}</span>
          </div>
        </div>
        <el-empty v-else description="暂无系统公告" :image-size="52" />
      </section>
    </div>
  </div>
</template>

<style scoped>
.student-home {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.editorial-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  padding-bottom: 4px;
}

.editorial-head h1 {
  margin: 0 0 4px;
  font-size: 24px;
  font-weight: 600;
  letter-spacing: -0.025em;
  color: #18181b;
}

.editorial-head p {
  margin: 0;
  font-size: 13.5px;
  color: #71717a;
}

.head-actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

.overview-card {
  padding: 24px 26px;
}

.topic-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
  margin-bottom: 18px;
}

.topic-kicker {
  font-size: 12px;
  color: #71717a;
  margin-bottom: 4px;
}

.topic-header h2 {
  margin: 0;
  font-size: 19px;
  font-weight: 600;
  letter-spacing: -0.015em;
  color: #18181b;
  line-height: 1.4;
}

.meta-strip {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(136px, 1fr));
  border-top: 1px solid #ededeb;
  border-bottom: 1px solid #ededeb;
  padding: 14px 0;
  gap: 14px;
}

.meta-cell.clickable {
  cursor: pointer;
  border-radius: 6px;
  padding: 4px 6px;
  margin: -4px -6px;
  transition: background-color 0.15s ease;
}

.meta-cell.clickable:hover {
  background: #f5f5f1;
}

.home-todo.clickable {
  cursor: pointer;
}

.home-todo.clickable:hover {
  background: #f5f5f1;
}

.todo-dot.warn {
  background: #c08a34;
}

.meta-cell span {
  display: block;
  font-size: 12px;
  color: #71717a;
  margin-bottom: 3px;
}

.meta-cell strong {
  font-size: 14px;
  font-weight: 600;
  color: #18181b;
}

.timeline-wrap {
  padding-top: 22px;
}

.next-strip {
  margin-top: 14px;
  padding: 12px 15px;
  border-radius: 8px;
  border: 1px solid #e6e6e1;
  border-left: 3px solid #18181b;
  background: #fafaf8;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.next-strip.u-done { border-left-color: #1b5e4a; background: #f4faf7; }
.next-strip.u-warning { border-left-color: #c08a34; }
.next-strip.u-danger { border-left-color: #b43c44; background: #fdf7f7; }
.next-strip strong { display: block; font-size: 13.5px; color: #18181b; }
.next-strip span { display: block; margin-top: 2px; font-size: 12.5px; color: #52525b; }

.blocker-bar {
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid #efefe9;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 12px;
  color: #71717a;
}
.b-chip {
  padding: 2px 8px;
  border-radius: 5px;
  background: #f3f3ef;
  color: #52525b;
}

.card-head-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}

.card-head-row .block-title {
  margin-bottom: 0;
}

.home-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 18px;
}

.home-grid > section {
  display: flex;
  flex-direction: column;
  min-height: 256px;
}

.load-error { font-size: 13.5px; color: #71717a; }

.todo-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.home-todo {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 11px 13px;
  background: #fafaf8;
  border: 1px solid #ededeb;
  border-radius: 6px;
  font-size: 13.5px;
  color: #3f3f46;
  line-height: 1.5;
}

.todo-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #1b5e4a;
  margin-top: 7px;
  flex-shrink: 0;
}

.progress-body {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
}

.progress-placeholder {
  display: block;
  width: 148px;
  height: 148px;
}

.tool-list {
  display: flex;
  flex-direction: column;
}

.tool-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 6px;
  border-bottom: 1px solid #efefea;
  cursor: pointer;
  transition: background-color 0.14s ease;
}

.tool-row:last-child {
  border-bottom: 0;
}

.tool-row:hover {
  background: #fafaf8;
}

.tool-row h4 {
  margin: 0 0 2px;
  font-size: 14px;
  font-weight: 600;
  color: #18181b;
}

.tool-row p {
  margin: 0;
  font-size: 12.5px;
  color: #71717a;
}

.tool-go {
  font-size: 12.5px;
  font-weight: 500;
  color: #1b5e4a;
  white-space: nowrap;
}

.ann-list {
  display: flex;
  flex-direction: column;
}

.ann-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 11px 6px;
  border-bottom: 1px solid #efefea;
  font-size: 13.5px;
  cursor: pointer;
  transition: background-color 0.14s ease;
}

.ann-row:last-child {
  border-bottom: 0;
}

.ann-row:hover {
  background: #fafaf8;
}

.ann-title {
  flex: 1;
  min-width: 0;
  line-height: 1.5;
  word-break: break-word;
  color: #27272a;
}

.ann-date {
  flex-shrink: 0;
  margin-top: 2px;
  font-size: 12px;
  white-space: nowrap;
  color: #a1a1aa;
}

@media (max-width: 960px) {
  .meta-strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .home-grid { grid-template-columns: 1fr; }
  .home-grid > section { min-height: 0; }
}
</style>
