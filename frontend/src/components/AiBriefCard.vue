<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Loading, Refresh } from '@element-plus/icons-vue'
import { aiEnabled, publicConfigLoaded, workflowRevision } from '@/stores/app'
import { useUserStore } from '@/stores/user'
import { formatDateTime } from '@/utils/datetime'
import { streamDashboardBrief, type DashboardBriefResult } from '@/utils/aiWorkflow'

const router = useRouter()
const userStore = useUserStore()

const loading = ref(false)
const collapsed = ref(true)
const stageMsg = ref('')
const brief = ref<DashboardBriefResult | null>(null)
const errorMsg = ref('')
let abortCtrl: AbortController | null = null

async function loadBrief(force = false) {
  abortCtrl?.abort()
  const controller = new AbortController()
  abortCtrl = controller
  brief.value = null
  errorMsg.value = ''
  loading.value = false
  if (!aiEnabled.value || !publicConfigLoaded.value || !userStore.user?.id) return
  loading.value = true
  stageMsg.value = '正在核对最新待办…'
  const active = () => !controller.signal.aborted && abortCtrl === controller
  function show(data: DashboardBriefResult) {
    if (active() && data.role === userStore.role) brief.value = data
  }
  try {
    await streamDashboardBrief(force, {
      signal: controller.signal,
      onStage: message => { if (active()) stageMsg.value = message },
      onMeta: show,
      onResult: show,
      onError: message => { if (active()) errorMsg.value = message },
    })
    if (active() && !brief.value && !errorMsg.value) errorMsg.value = '简报未完整返回，请重试'
  } catch (e: any) {
    if (active() && e?.name !== 'AbortError') errorMsg.value = '简报暂不可用，可继续处理工作台中的待办。'
  } finally {
    if (active()) {
      loading.value = false
      stageMsg.value = ''
    }
  }
}

function sendToAnnouncementDraft() {
  if (!brief.value) return
  const lines = [
    brief.value.summary,
    brief.value.advice || '',
    ...brief.value.actions.map((a, i) => `${i + 1}. ${a.title} · ${a.detail}`),
    brief.value.basis ? '依据　' + brief.value.basis + ' · ' + formatDateTime(brief.value.generated_at) : '',
  ].join('\n')
  sessionStorage.setItem('ai_announcement_draft', JSON.stringify({
    title: '毕业设计阶段推进与核查提醒',
    content: lines,
    priority: 'IMPORTANT',
  }))
  ElMessage.success('已转为公告草稿，正在跳转公告管理')
  router.push('/admin/announcements')
}

watch([aiEnabled, publicConfigLoaded, workflowRevision, () => userStore.user?.id], () => {
  void loadBrief()
}, { immediate: true })
onBeforeUnmount(() => abortCtrl?.abort())
</script>

<template>
  <section v-if="aiEnabled && publicConfigLoaded" class="ai-brief-card">
    <div class="brief-head">
      <div class="head-left">
        <span class="brief-tag"><img src="/art/spark.svg" alt="" />今日行动简报</span>
        <span v-if="loading" role="status" class="brief-time">
          <el-icon class="is-loading"><Loading /></el-icon> {{ stageMsg }}
        </span>
        <span v-else-if="brief" class="brief-time">
          {{ brief.changed ? '待办已更新，已移除原建议' : brief.degraded || errorMsg ? '仅显示实时待办' : brief.source === 'mock' ? '测试模式 · 模拟建议' : brief.cached ? '已核对待办 · 复用建议' : '已核对待办' }}
          · {{ brief.generated_at.slice(11, 19) }}
        </span>
      </div>
      <div class="head-actions">
        <el-button
          v-if="userStore.role === 'ADMIN' && brief"
          link
          type="primary"
          size="small"
          @click="sendToAnnouncementDraft"
        >转为公告草稿</el-button>
        <el-button link size="small" :disabled="loading" @click="loadBrief(true)">
          <el-icon><Refresh /></el-icon>&nbsp;刷新
        </el-button>
        <el-button link size="small" :aria-expanded="!collapsed" @click="collapsed = !collapsed">
          {{ collapsed ? '查看建议' : '收起建议' }}
        </el-button>
      </div>
    </div>

    <p v-if="brief" class="brief-summary">{{ brief.summary }}</p>
    <p v-if="brief?.basis" class="brief-basis">依据　{{ brief.basis }}</p>
    <div v-if="!collapsed || errorMsg && !brief" class="brief-body">
      <div v-if="errorMsg && !brief" class="brief-error">
        <span>{{ errorMsg }}</span>
        <el-button link type="primary" size="small" @click="loadBrief(true)">重试</el-button>
      </div>
      <template v-else-if="brief">
        <p v-if="brief.advice" class="brief-advice"><strong>AI 建议</strong> {{ brief.advice }}</p>
        <div v-if="brief.actions?.length" class="action-grid">
          <button
            v-for="(act, idx) in brief.actions" type="button"
            :key="idx"
            class="action-item"
            :class="`lv-${act.level || 'normal'}`"
            @click="act.route && router.push(act.route)"
          >
            <div class="act-main">
              <strong class="act-title">{{ act.title }}</strong>
              <span v-if="act.detail" class="act-detail">{{ act.detail }}</span>
            </div>
            <span class="act-cta">{{ act.cta || '前往' }} →</span>
          </button>
        </div>
      </template>
      <div v-else-if="loading" class="brief-streaming">
        <el-skeleton :rows="2" animated />
      </div>
    </div>
  </section>
</template>

<style scoped>
.ai-brief-card {
  padding: 22px 24px; min-width: 0; overflow-wrap: anywhere;
  background: var(--gx-navy); color: white; border-radius: var(--gx-radius-lg);
}
.brief-head, .head-left, .head-actions, .brief-tag, .brief-time, .brief-error {
  display: flex; align-items: center; flex-wrap: wrap; gap: 8px 14px;
}
.brief-head { justify-content: space-between; }
.brief-tag { font-size: 16px; font-weight: 600; gap: 8px; }
.brief-tag img { width: 18px; height: 18px; filter: brightness(0) invert(1); }
.brief-time { font-size: 12px; color: var(--gx-lavender); gap: 4px; }
.ai-brief-card .el-button { margin: 0; padding: 6px 0; color: var(--gx-cloud); font-size: 13px; }
.ai-brief-card .el-button:hover { color: white; text-decoration: underline; text-underline-offset: 4px; }
.ai-brief-card .el-button:focus-visible, .action-item:focus-visible { outline-color: white; }
.brief-body { margin-top: 12px; }
.brief-basis { color: var(--gx-cloud); font-size: 12px; line-height: 1.65; margin: 4px 0 0; }
.brief-advice, .brief-summary { margin: 10px 0 0; line-height: 1.7; color: var(--gx-cloud); }
.brief-advice { margin-bottom: 14px; font-size: 13px; }
.brief-advice strong { color: white; margin-right: 6px; }
.action-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(230px, 100%), 1fr)); gap: 10px; }
.action-item {
  display: flex; align-items: center; justify-content: space-between; min-width: 0;
  gap: 10px; padding: 14px; border-radius: 10px; text-align: left;
  border: 1px solid transparent; background: var(--gx-slate); cursor: pointer; font: inherit; color: white;
}
.action-item:hover { border-color: var(--gx-lavender); }
.action-item.lv-high .act-title { color: var(--gx-butter); }
.act-main { display: flex; flex-direction: column; gap: 4px; min-width: 0; overflow-wrap: anywhere; }
.act-title, .act-cta { font-size: 13px; }
.act-detail { font-size: 12px; color: var(--gx-cloud); }
.act-cta { flex: none; font-weight: 500; }
.brief-error { font-size: 13px; }
@media (max-width: 700px) {
  .ai-brief-card { padding: 16px; }
  .head-left { flex-direction: column; align-items: start; }
  .action-item { flex-wrap: wrap; }
}
</style>
