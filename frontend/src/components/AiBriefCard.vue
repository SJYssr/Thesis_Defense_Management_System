<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Loading, Refresh } from '@element-plus/icons-vue'
import { aiEnabled } from '@/stores/app'
import { useUserStore } from '@/stores/user'
import { streamDashboardBrief, type DashboardBriefResult } from '@/utils/aiWorkflow'

const router = useRouter()
const userStore = useUserStore()

const loading = ref(false)
const collapsed = ref(false)
const stageMsg = ref('')
const streamText = ref('')
const brief = ref<DashboardBriefResult | null>(null)
const errorMsg = ref('')
let abortCtrl: AbortController | null = null

async function loadBrief(force = false) {
  if (!aiEnabled.value) return
  abortCtrl?.abort()
  abortCtrl = new AbortController()
  loading.value = true
  errorMsg.value = ''
  stageMsg.value = force ? '正在实时重算态势...' : '正在获取今日行动简报...'
  streamText.value = ''
  try {
    const res = await streamDashboardBrief(force, {
      signal: abortCtrl.signal,
      onStage: (m) => { stageMsg.value = m },
      onDelta: (chunk) => { streamText.value += chunk },
      onResult: (data) => { brief.value = data },
      onError: (m) => { errorMsg.value = m },
    })
    if (res) brief.value = res
  } catch (e: any) {
    if (e?.name !== 'AbortError') {
      errorMsg.value = e?.message || 'AI 行动简报暂不可用'
    }
  } finally {
    loading.value = false
    stageMsg.value = ''
  }
}

function sendToAnnouncementDraft() {
  if (!brief.value) return
  const lines = [
    brief.value.summary,
    '',
    ...brief.value.actions.map((a, i) => `${i + 1}. ${a.title}：${a.detail}`),
  ].join('\n')
  sessionStorage.setItem('ai_announcement_draft', JSON.stringify({
    title: '毕业设计阶段推进与核查提醒',
    content: lines,
    priority: 'IMPORTANT',
  }))
  ElMessage.success('已转为公告草稿，正在跳转公告管理')
  router.push('/admin/announcements')
}

onMounted(() => {
  if (aiEnabled.value) void loadBrief(false)
})
onBeforeUnmount(() => abortCtrl?.abort())
</script>

<template>
  <section v-if="aiEnabled" class="ai-brief-card">
    <div class="brief-head">
      <div class="head-left">
        <span class="brief-tag">AI 今日行动简报</span>
        <span v-if="brief?.generated_at" class="brief-time">
          {{ brief.cached ? '缓存' : '已更新' }} · {{ brief.generated_at.slice(11, 19) }}
        </span>
        <span v-else-if="loading" class="brief-time">
          <el-icon class="is-loading"><Loading /></el-icon> {{ stageMsg || '生成中...' }}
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
          <el-icon><Refresh /></el-icon>&nbsp;刷新诊断
        </el-button>
        <el-button link size="small" @click="collapsed = !collapsed">
          {{ collapsed ? '展开' : '收起' }}
        </el-button>
      </div>
    </div>

    <div v-if="!collapsed" class="brief-body">
      <div v-if="errorMsg && !brief" class="brief-error">
        <span>{{ errorMsg }}</span>
        <el-button link type="primary" size="small" @click="loadBrief(true)">重试</el-button>
      </div>
      <template v-else-if="brief">
        <p class="brief-summary">{{ brief.summary }}</p>
        <div v-if="brief.actions?.length" class="action-grid">
          <div
            v-for="(act, idx) in brief.actions"
            :key="idx"
            class="action-item"
            :class="`lv-${act.level || 'normal'}`"
            @click="act.route && router.push(act.route)"
          >
            <div class="act-main">
              <strong class="act-title">{{ act.title }}</strong>
              <span class="act-detail">{{ act.detail }}</span>
            </div>
            <span class="act-cta">{{ act.cta || '前往' }} →</span>
          </div>
        </div>
      </template>
      <div v-else-if="loading" class="brief-streaming">
        <span v-if="streamText">{{ streamText }}</span>
        <el-skeleton v-else :rows="2" animated />
      </div>
    </div>
  </section>
</template>

<style scoped>
.ai-brief-card {
  background: #fff;
  border: 1px solid #e6e6e1;
  border-left: 3px solid #1b5e4a;
  border-radius: 10px;
  padding: 14px 18px;
  margin-bottom: 16px;
}
.brief-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.head-left { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.brief-tag {
  font-size: 13px;
  font-weight: 600;
  color: #1b5e4a;
  letter-spacing: .01em;
}
.brief-time {
  font-size: 12px;
  color: #71717a;
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.head-actions { display: flex; align-items: center; gap: 6px; }
.brief-body { margin-top: 10px; }
.brief-summary {
  margin: 0 0 12px;
  font-size: 13.5px;
  line-height: 1.65;
  color: #27272a;
}
.action-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
  gap: 10px;
}
.action-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid #ecece6;
  background: #fafaf8;
  cursor: pointer;
  transition: border-color .15s, background .15s;
}
.action-item:hover { border-color: #1b5e4a; background: #f4faf7; }
.action-item.lv-high { border-color: #f3d6c8; background: #fff9f6; }
.action-item.lv-high:hover { border-color: #c2410c; }
.act-main { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.act-title { font-size: 13px; color: #18181b; }
.act-detail { font-size: 12px; color: #52525b; line-height: 1.45; }
.act-cta { flex: none; font-size: 12px; font-weight: 600; color: #1b5e4a; white-space: nowrap; }
.brief-error { display: flex; align-items: center; gap: 8px; font-size: 12.5px; color: #71717a; }
.brief-streaming { font-size: 13px; color: #52525b; line-height: 1.6; }
</style>
