<script setup lang="ts">
import { computed, onMounted, shallowReactive } from 'vue'
import { useRouter } from 'vue-router'
import { dashboardApi, announcementApi } from '@/api/common'
import { progressApi } from '@/api/business'
import { useUserStore } from '@/stores/user'
import { aiEnabled } from '@/stores/app'
import ProcessTimeline from '@/components/ProcessTimeline.vue'

const router = useRouter()
const userStore = useUserStore()
function useSection<T>(request: () => Promise<T>) {
  const section = shallowReactive({
    data: null as T | null,
    status: 'loading' as 'loading' | 'ready' | 'error',
    async load() {
      section.status = 'loading'
      try {
        section.data = await request()
        section.status = 'ready'
      } catch {
        section.status = 'error'
      }
    },
  })
  onMounted(section.load)
  return section
}

const home = useSection(async () => (await dashboardApi.home()).data)
const progress = useSection(async () => (await progressApi.mine()).data)
const announcements = useSection(async () => (await announcementApi.list({ page: 1, page_size: 5 })).data.items)
const topic = computed(() => progress.data?.selection?.topic_title || progress.data?.topic_title)
const stage = computed(() => home.data?.cards?.current_stage_cn || progress.data?.current_stage_cn)
const deadline = computed(() => home.data?.deadline_info?.deadline || progress.data?.deadline_info?.deadline)
const percent = computed(() => home.data?.cards?.progress_percent ?? progress.data?.progress_percent)
</script>

<template>
  <div class="student-home">
    <header class="student-heading"><h1>你好，{{ userStore.user?.real_name || '同学' }}</h1><p>按计划推进毕业设计，完成下一项任务</p></header>
    <section class="page-card home-topic">
      <div class="block-title">我的毕业设计<el-tag v-if="stage" size="small">{{ stage }}</el-tag></div>
      <div v-if="progress.status === 'loading'" aria-label="正在加载课题" aria-busy="true"><el-skeleton :rows="1" /></div>
      <div v-else-if="progress.status === 'error'" class="load-error" role="status">
        课题和流程节点读取失败。<el-button link type="primary" @click="progress.load">重试</el-button>
      </div>
      <template v-else>
        <h2>{{ topic || '尚未选择毕业设计题目' }}</h2>
        <p>指导教师：{{ progress.data?.teacher_name || '待确认' }}<span v-if="stage">当前阶段：{{ stage }}</span><span v-if="deadline">下一节点：{{ deadline.slice(0, 10) }}</span></p>
        <el-button v-if="!topic" link type="primary" @click="router.push('/student/topics')">前往题目中心选择题目</el-button>
      </template>
    </section>
    <div class="home-steps">
      <el-skeleton v-if="progress.status === 'loading'" :rows="1" aria-label="正在加载流程节点" aria-busy="true" />
      <template v-else-if="progress.status === 'ready'">
        <ProcessTimeline v-if="progress.data?.timeline?.length" :timeline="progress.data.timeline" />
        <el-empty v-else description="选题后显示各阶段进度" :image-size="45" />
      </template>
    </div>
    <div class="home-bottom" :class="{ 'no-ai': !aiEnabled }">
      <section class="page-card">
        <h3 class="block-title">当前待办</h3>
        <el-skeleton v-if="home.status === 'loading'" :rows="2" aria-label="正在加载待办" aria-busy="true" />
        <div v-else-if="home.status === 'error'" class="load-error" role="status">待办读取失败。<el-button link type="primary" @click="home.load">重试</el-button></div>
        <template v-else-if="home.data?.todos?.length"><div v-for="(t,i) in home.data.todos" :key="i" class="home-todo">{{ t }}</div></template>
        <el-empty v-else description="暂无待办事项" :image-size="60" />
      </section>
      <section class="page-card home-progress">
        <h3 class="block-title">我的进度</h3>
        <el-progress v-if="percent != null" type="circle" :percentage="percent" :stroke-width="24" :width="190" color="#1878fd" />
        <el-skeleton-item v-else-if="home.status === 'loading' || progress.status === 'loading'" variant="circle" class="progress-placeholder" aria-label="正在加载进度" aria-busy="true" />
        <div v-else class="load-error">暂时无法读取进度</div>
        <el-button link type="primary" @click="router.push('/student/progress')">查看完整进度</el-button>
      </section>
      <section v-if="aiEnabled" class="page-card"><h3 class="block-title">AI 助手</h3><div class="assistant-tile"><h4>AI 模拟答辩</h4><p>基于论文内容进行答辩练习</p><el-button type="primary" @click="router.push('/student/ai-defense')">开始训练</el-button></div><div class="assistant-ppt"><h4>PPT 大纲生成</h4><p>生成答辩演示内容与结构</p><el-button @click="router.push('/student/ai-ppt')">生成</el-button></div></section>
      <section class="page-card home-ann">
        <div class="ann-head">
          <h3 class="block-title">系统公告</h3>
          <el-button link type="primary" @click="router.push('/announcements')">更多</el-button>
        </div>
        <el-skeleton v-if="announcements.status === 'loading'" :rows="3" aria-label="正在加载公告" aria-busy="true" />
        <div v-else-if="announcements.status === 'error'" class="load-error" role="status">公告读取失败。<el-button link type="primary" @click="announcements.load">重试</el-button></div>
        <div v-else-if="announcements.data?.length" class="ann-list">
          <div v-for="a in announcements.data" :key="a.id" class="ann-row" @click="router.push('/announcements')">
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
.home-topic { min-height: 138px; }
.load-error { font-size: 14px; color: #687183; }
.progress-placeholder { display: block; width: 190px; height: 190px; margin: 18px auto 14px; }
.home-topic h2 { margin: 8px 0; font-size: 23px; }
.home-topic .block-title { color: #788496; font-size: 14px; margin-bottom: 12px; }
.home-topic p { color: #9aa3b1; font-size: 12px; margin: 8px 0 0; }
.home-topic p span { margin-left: 22px; }
.home-steps { min-height: 150px; padding: 42px 10px 30px; }
.home-bottom { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 20px; }
.home-bottom > section { min-height: 290px; }
.home-todo { padding: 14px; margin-bottom: 10px; background: #f8f9fc; border-radius: 5px; font-size: 13px; }
.home-progress :deep(.el-progress) { display: flex; justify-content: center; margin: 18px 0 14px; }
.home-progress > .el-button { display: block; margin: auto; }
.assistant-tile { padding: 18px; background: #edf4ff; border-radius: 6px; }
h4 { font-size: 14px; margin: 0 0 10px; } .assistant-tile h4 { color: #1878fd; }
.assistant-tile p,.assistant-ppt p { font-size: 12px; color: #939dab; line-height: 1.7; }
.assistant-ppt { position: relative; padding: 22px 0 0; } .assistant-ppt .el-button { position: absolute; right: 0; top: 18px; }
.ann-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; }
.ann-head .block-title { margin-bottom: 0; }
.ann-list { display: flex; flex-direction: column; gap: 8px; }
.ann-row { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 10px 12px; background: #f8f9fc; border-radius: 5px; font-size: 13px; cursor: pointer; }
.ann-row:hover { background: #edf4ff; }
.ann-title { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #1f2d3d; }
.ann-date { flex-shrink: 0; font-size: 12px; color: #8a97ad; }
@media (max-width: 600px) { .home-topic { min-height: 158px; } }
@media(max-width:960px) { .home-bottom { grid-template-columns: 1fr; } .home-bottom > section { min-height: 0; } }
</style>
