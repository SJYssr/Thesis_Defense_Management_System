<script setup lang="ts">
import { computed } from 'vue'
import { usePageSection } from '@/utils/usePageSection'
import { useRouter } from 'vue-router'
import { dashboardApi, announcementApi } from '@/api/common'
import { progressApi } from '@/api/business'
import { useUserStore } from '@/stores/user'
import { aiEnabled } from '@/stores/app'
import ProcessTimeline from '@/components/ProcessTimeline.vue'

const router = useRouter()
const userStore = useUserStore()
const home = usePageSection(async () => (await dashboardApi.home()).data)
const progress = usePageSection(async () => (await progressApi.mine()).data)
const announcements = usePageSection(async () => (await announcementApi.list({ page: 1, page_size: 5 })).data.items)
const topic = computed(() => progress.data?.selection?.topic_title || progress.data?.topic_title)
const stage = computed(() => home.data?.cards?.current_stage_cn || progress.data?.current_stage_cn)
const deadline = computed(() => home.data?.deadline_info?.deadline || progress.data?.deadline_info?.deadline)
const percent = computed(() => home.data?.cards?.progress_percent ?? progress.data?.progress_percent)
</script>

<template>
  <div class="student-home">
    <!-- 顶部欢迎与课题主卡 -->
    <section class="hero-card">
      <div class="hero-glow" aria-hidden="true" />
      <div class="hero-main">
        <div class="hero-eyebrow">STUDENT WORKSPACE</div>
        <h1>你好，{{ userStore.user?.real_name || '同学' }}</h1>
        <div v-if="progress.status === 'loading'" aria-label="正在加载课题" aria-busy="true" class="hero-skel">
          <el-skeleton :rows="1" />
        </div>
        <div v-else-if="progress.status === 'error'" class="hero-err" role="status">
          课题和流程节点读取失败。<el-button link type="primary" @click="progress.load">重试</el-button>
        </div>
        <template v-else>
          <p class="hero-topic">{{ topic || '尚未选择毕业设计题目' }}</p>
          <div class="hero-meta">
            <span class="meta-pill">指导教师 · {{ progress.data?.teacher_name || '待确认' }}</span>
            <span v-if="stage" class="meta-pill accent">当前阶段 · {{ stage }}</span>
            <span v-if="deadline" class="meta-pill">下一节点 · {{ deadline.slice(0, 10) }}</span>
          </div>
          <div class="hero-actions">
            <el-button v-if="!topic" type="primary" @click="router.push('/student/topics')">前往题目中心选题</el-button>
            <el-button v-else type="primary" @click="router.push('/student/my-tasks')">查看我的任务</el-button>
            <el-button v-if="aiEnabled" class="ghost-btn" @click="router.push('/student/ai-chat')">进入 Super-Agent 问答</el-button>
          </div>
        </template>
      </div>
    </section>

    <!-- 流程进度轴 -->
    <section class="page-card timeline-card">
      <div class="card-head-row">
        <h3 class="block-title">毕业设计全流程节点</h3>
        <el-button link type="primary" @click="router.push('/student/progress')">查看完整进度</el-button>
      </div>
      <el-skeleton v-if="progress.status === 'loading'" :rows="1" aria-label="正在加载流程节点" aria-busy="true" />
      <template v-else-if="progress.status === 'ready'">
        <ProcessTimeline v-if="progress.data?.timeline?.length" :timeline="progress.data.timeline" />
        <el-empty v-else description="选题后显示各阶段进度" :image-size="45" />
      </template>
    </section>

    <!-- 主体 Bento 网格 -->
    <div class="home-bottom" :class="{ 'no-ai': !aiEnabled }">
      <section class="page-card">
        <div class="card-head-row">
          <h3 class="block-title">当前待办</h3>
          <el-button link type="primary" @click="router.push('/student/my-tasks')">全部任务</el-button>
        </div>
        <el-skeleton v-if="home.status === 'loading'" :rows="2" aria-label="正在加载待办" aria-busy="true" />
        <div v-else-if="home.status === 'error'" class="load-error" role="status">
          待办读取失败。<el-button link type="primary" @click="home.load">重试</el-button>
        </div>
        <div v-else-if="home.data?.todos?.length" class="todo-list">
          <div v-for="(t, i) in home.data.todos" :key="i" class="home-todo">
            <span class="todo-dot" />
            <span>{{ t }}</span>
          </div>
        </div>
        <el-empty v-else description="当前暂无待办事项，保持良好节奏" :image-size="56" />
      </section>

      <section class="page-card home-progress">
        <div class="card-head-row">
          <h3 class="block-title">总体完成度</h3>
          <el-tag v-if="stage" size="small" effect="light">{{ stage }}</el-tag>
        </div>
        <div class="progress-body">
          <el-progress
            v-if="percent != null"
            type="circle"
            :percentage="percent"
            :stroke-width="14"
            :width="156"
            color="#2563eb"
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
        <div class="progress-foot">
          <el-button link type="primary" @click="router.push('/student/progress')">查看阶段详情与风险评估 →</el-button>
        </div>
      </section>

      <section v-if="aiEnabled" class="page-card ai-hub-card">
        <div class="card-head-row">
          <h3 class="block-title">AI 智能工作台</h3>
          <el-tag size="small" type="primary" effect="plain">Agent-RAG</el-tag>
        </div>
        <div class="ai-tile-stack">
          <div class="ai-tile primary" @click="router.push('/student/ai-chat')">
            <div>
              <h4>Super-Agent 知识问答</h4>
              <p>多步检索论文、源码与答辩规范，实时溯源引用</p>
            </div>
            <el-button type="primary" size="small">去提问</el-button>
          </div>
          <div class="ai-tile" @click="router.push('/student/ai-defense')">
            <div>
              <h4>AI 模拟答辩练习</h4>
              <p>基于个人知识库沉浸式演练并生成弱项诊断报告</p>
            </div>
            <el-button size="small">开始训练</el-button>
          </div>
          <div class="ai-tile" @click="router.push('/student/ai-ppt')">
            <div>
              <h4>答辩 PPT 大纲流式生成</h4>
              <p>自动提炼论文亮点与图表建议，一键导出 PPTX</p>
            </div>
            <el-button size="small">去生成</el-button>
          </div>
        </div>
      </section>

      <section class="page-card home-ann">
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
            <span class="ann-dot" />
            <span class="ann-title" :title="a.title">{{ a.title }}</span>
            <span class="ann-date">{{ (a.publish_time || '').slice(5, 10) }}</span>
          </div>
        </div>
        <el-empty v-else description="暂无系统公告" :image-size="55" />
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

.hero-card {
  position: relative;
  border-radius: 16px;
  padding: 28px 32px;
  background: #0b1220;
  color: #f8fafc;
  overflow: hidden;
  border: 1px solid rgba(148, 163, 184, 0.14);
  box-shadow: 0 10px 28px -12px rgba(15, 23, 42, 0.35);
}

.hero-glow {
  position: absolute;
  inset: 0;
  background:
    radial-gradient(520px circle at 90% 15%, rgba(37, 99, 235, 0.35), transparent 62%),
    radial-gradient(400px circle at 15% 100%, rgba(14, 165, 233, 0.18), transparent 60%);
  pointer-events: none;
}

.hero-main {
  position: relative;
  z-index: 1;
}

.hero-eyebrow {
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.12em;
  color: #60a5fa;
  margin-bottom: 8px;
}

.hero-main h1 {
  margin: 0 0 8px;
  font-size: 26px;
  font-weight: 700;
  letter-spacing: -0.025em;
  color: #ffffff;
}

.hero-topic {
  margin: 0 0 16px;
  font-size: 16px;
  font-weight: 500;
  color: #e2e8f0;
  line-height: 1.5;
}

.hero-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 20px;
}

.meta-pill {
  display: inline-flex;
  align-items: center;
  padding: 4px 11px;
  border-radius: 99px;
  font-size: 12px;
  color: #cbd5e1;
  background: rgba(255, 255, 255, 0.08);
  border: 1px solid rgba(148, 163, 184, 0.16);
}

.meta-pill.accent {
  color: #93c5fd;
  background: rgba(37, 99, 235, 0.22);
  border-color: rgba(96, 165, 250, 0.35);
}

.hero-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.ghost-btn {
  background: rgba(255, 255, 255, 0.08) !important;
  border-color: rgba(148, 163, 184, 0.28) !important;
  color: #f8fafc !important;
}

.ghost-btn:hover {
  background: rgba(255, 255, 255, 0.16) !important;
}

.hero-err { color: #cbd5e1; font-size: 13.5px; }
.hero-skel { max-width: 420px; margin-top: 8px; }

.timeline-card {
  padding: 20px 24px 22px;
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

.home-bottom {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 18px;
}

.home-bottom > section {
  display: flex;
  flex-direction: column;
  min-height: 280px;
}

.load-error { font-size: 13.5px; color: #64748b; }

.todo-list {
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.home-todo {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px 14px;
  background: #f8fafc;
  border: 1px solid #edf1f7;
  border-radius: 10px;
  font-size: 13.5px;
  color: #334155;
  line-height: 1.5;
}

.todo-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #2563eb;
  margin-top: 6px;
  flex-shrink: 0;
}

.progress-body {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 8px 0;
}

.progress-placeholder {
  display: block;
  width: 156px;
  height: 156px;
}

.progress-foot {
  text-align: center;
  padding-top: 6px;
}

.ai-tile-stack {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.ai-tile {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 13px 15px;
  border-radius: 10px;
  background: #f8fafc;
  border: 1px solid #e6ebf2;
  cursor: pointer;
  transition: border-color 0.16s ease, background-color 0.16s ease, transform 0.15s ease;
}

.ai-tile:hover {
  border-color: #bfdbfe;
  background: #f0f6ff;
  transform: translateY(-1px);
}

.ai-tile.primary {
  background: #eff6ff;
  border-color: #bfdbfe;
}

.ai-tile h4 {
  margin: 0 0 3px;
  font-size: 14px;
  font-weight: 600;
  color: #0f172a;
}

.ai-tile.primary h4 {
  color: #1d4ed8;
}

.ai-tile p {
  margin: 0;
  font-size: 12px;
  color: #64748b;
  line-height: 1.5;
}

.ann-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ann-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  background: #f8fafc;
  border: 1px solid #edf1f7;
  border-radius: 9px;
  font-size: 13px;
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease;
}

.ann-row:hover {
  background: #eff6ff;
  border-color: #dbeafe;
}

.ann-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #94a3b8;
  flex-shrink: 0;
}

.ann-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #1e293b;
  font-weight: 500;
}

.ann-date {
  flex-shrink: 0;
  font-size: 12px;
  color: #94a3b8;
}

@media (max-width: 960px) {
  .home-bottom { grid-template-columns: 1fr; }
  .home-bottom > section { min-height: 0; }
  .hero-card { padding: 22px 20px; }
}
</style>
