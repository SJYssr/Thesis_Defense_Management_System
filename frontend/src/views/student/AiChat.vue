<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { Loading } from '@element-plus/icons-vue'
import MarkdownViewer from '@/components/MarkdownViewer.vue'
import { authorizedFetch } from '@/api/sse'
import { aiApi, healthApi } from '@/api/common'
import { useUserStore } from '@/stores/user'
import { useAiTasksStore, type ChatMessage } from '@/stores/aiTasks'
import {
  aiAvailabilityNotice,
  citationLine,
  stepKindMeta,
  stepText,
  truncate,
  type AiNotice,
} from '@/utils/aiService'
import type {
  AiChatStep,
  AiCitationSource,
  AiChatDonePayload,
  AiHealthSnapshot,
} from '@/types/api'

type Message = ChatMessage

const route = useRoute()
const userStore = useUserStore()
const aiTasks = useAiTasksStore()
const isStudent = computed(() => userStore.role === 'STUDENT')
const pageTitle = computed(() => {
  if (userStore.role === 'ADMIN') return '教务 Super-Agent 运维助手'
  if (userStore.role === 'TEACHER') return '教师 Super-Agent 指导助手'
  return 'Super-Agent 知识问答'
})
const pageSubtitle = computed(() => {
  if (userStore.role === 'ADMIN') return 'PostgreSQL 实时态势 + RediSearch 向量检索 + 教务只读工具'
  if (userStore.role === 'TEACHER') return '严格隔离至本人指导学生与评委场次，辅助审核与风险排查'
  return 'Super-Agent 专家路由 + Agent-RAG 混合检索，切换页面保持后台异步生成'
})

const messages = computed(() => aiTasks.chat.messages)
const input = ref('')
const sending = computed(() => aiTasks.chat.sending)
const listRef = ref<HTMLElement>()
const conversationRef = ref<HTMLElement>()
let followingLatest = true
let lastScrollTop = 0
let resizeObserver: ResizeObserver | undefined
/** 多步检索开关: 默认开启, 关闭时请求体 agent=false 走单轮老路径 */
const agentEnabled = ref(true)
agentEnabled.value = aiTasks.chat.agentEnabled
watch(agentEnabled, (v) => { aiTasks.chat.agentEnabled = v })
const aiNotice = ref<AiNotice | null>(null)
const capabilities = computed(() => aiTasks.chat.capabilities)

const hasMessages = computed(() => messages.value.length > 0)
const vectorModeTag = computed(() => {
  const ve = capabilities.value?.vector_engine
  if (!ve) return null
  if (ve.mode === 'redis' && ve.ready) {
    return { type: 'success' as const, text: `RediSearch HNSW (${ve.num_docs} 片段)` }
  }
  return { type: 'warning' as const, text: 'PostgreSQL 向量回退' }
})
const quickPrompts = computed(() => {
  const list = capabilities.value?.quick_prompts
  if (list && list.length) return list
  return suggestions.map((q) => ({ label: q, query: q }))
})

function emptyAssistant(): Message {
  return {
    role: 'assistant',
    content: '',
    streaming: true,
    steps: [],
    citations: null,
    degraded: false,
    openSteps: [],
  }
}

/** 折叠标题: 运行中给当前步数, 结束后给总步数(降级作答额外标注) */
function stepTitle(m: Message): string {
  const count = m.steps.length
  if (m.streaming) return count > 0 ? `思考中… (第 ${count} 步)` : '思考中…'
  const suffix = m.degraded ? '(降级作答)' : ''
  return `已完成 ${count} 步${suffix}`
}

/** 一步的副标题: 工具名 + 耗时; 没有工具名就只给耗时 */
function stepMetaText(step: AiChatStep): string {
  const parts: string[] = []
  if (step.tool) parts.push(step.tool)
  const ms = Number(step.elapsed_ms)
  if (Number.isFinite(ms) && ms >= 0) parts.push(`${ms} ms`)
  return parts.join(' · ')
}

/** observe/route 步额外展示观察结果或路由依据前 200 字 */
function observationOf(step: AiChatStep): string {
  if (step.kind !== 'observe' && step.kind !== 'route') return ''
  return truncate(step.observation, 200)
}

function stopStream() {
  aiTasks.stopChatStream()
}

function clearMessages() {
  if (sending.value) return
  aiTasks.chat.messages = []
}

async function send() {
  const q = input.value.trim()
  if (!q || sending.value) return
  input.value = ''
  followingLatest = true
  const history = aiTasks.chat.messages
    .filter((m) => !m.streaming && m.role)
    .slice(-8)
    .map((m) => ({ role: m.role, content: m.content }))

  aiTasks.chat.messages.push({ role: 'user', content: q, steps: [], citations: null, degraded: false, openSteps: [] })
  const assistantMsg = emptyAssistant()
  aiTasks.chat.messages.push(assistantMsg)
  const reactiveAssistant = aiTasks.chat.messages[aiTasks.chat.messages.length - 1]

  const useStudentRoute = isStudent.value
  const studentBody = JSON.stringify({ query: q, history, agent: agentEnabled.value })
  const superAgentBody = JSON.stringify({ query: q, history })

  // 交由全局 Pinia Store 托管 SSE 读取与 AbortController，切换路由时不自动取消
  aiTasks.beginChatStream({
    question: q,
    routePath: route.path,
    assistantMsg: reactiveAssistant,
    fetchResponse: (signal) =>
      useStudentRoute
        ? authorizedFetch('/api/v1/ai/chat/stream', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            signal,
            body: studentBody,
          })
        : authorizedFetch('/api/v1/ai/super-agent/stream', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            signal,
            body: superAgentBody,
          }),
    onEvent: handleEvent,
  })
}

/**
 * 单个 SSE 事件 -> 消息状态。
 * 未知事件名一律忽略: 后端将来加事件(或中间网关插入心跳)时前端不能整个聊天崩掉。
 */
function handleEvent(msg: Message, eventType: string, data: any) {
  switch (eventType) {
    case 'meta': {
      // 旧路径把 chunk 引用放在 meta.sources; 新路径 step/citations 另有来源
      const list = Array.isArray(data?.sources) ? data.sources : []
      msg.sources = list
      if (typeof data?.specialist_label === 'string' && data.specialist_label) {
        msg.specialistLabel = data.specialist_label
      }
      return
    }
    case 'step': {
      if (!data || typeof data !== 'object') return
      msg.steps.push({
        index: Number(data.index ?? msg.steps.length),
        kind: String(data.kind ?? ''),
        thought: typeof data.thought === 'string' ? data.thought : '',
        tool: typeof data.tool === 'string' ? data.tool : null,
        args: data.args ?? null,
        observation: typeof data.observation === 'string' ? data.observation : null,
        elapsed_ms: Number(data.elapsed_ms ?? 0),
      })
      return
    }
    case 'delta': {
      msg.content += typeof data === 'string' ? data : String(data?.content ?? '')
      return
    }
    case 'citations': {
      if (!data || typeof data !== 'object') return
      msg.citations = {
        sources: Array.isArray(data.sources) ? data.sources : [],
        checked: data.checked === true,
        regenerated: data.regenerated === true,
        invalid: Array.isArray(data.invalid) ? data.invalid : [],
      }
      return
    }
    case 'error': {
      const detail = typeof data === 'string' ? data : String(data?.message ?? '未知错误')
      msg.content += `\n\n> ⚠️ ${detail}`
      return
    }
    case 'done': {
      const payload = (data && typeof data === 'object' ? data : {}) as AiChatDonePayload
      msg.degraded = payload.degraded === true
      msg.streaming = false
      return
    }
    default:
      // 未知事件(心跳 / 未来新增类型): 忽略, 不抛错
      return
  }
}

function updateFollowing() {
  const list = listRef.value
  if (!list) return
  if (list.scrollHeight - list.clientHeight - list.scrollTop <= 24) followingLatest = true
  else if (list.scrollTop < lastScrollTop) followingLatest = false
  lastScrollTop = list.scrollTop
}

function followLatest() {
  const list = listRef.value
  if (!list || !followingLatest) return
  list.scrollTop = list.scrollHeight
  lastScrollTop = list.scrollTop
}

/** 新路径来源(citations)优先; 没有 citations 时回落到旧路径 meta.sources */
function citationSources(m: Message): AiCitationSource[] {
  const fromCitations = m.citations?.sources
  if (fromCitations && fromCitations.length) return fromCitations
  return m.sources ?? []
}

/** checked=false 表示核验未执行: 只有 checked 为 true 时才显示重写/移除提示 */
function verificationVisible(m: Message): boolean {
  return m.citations?.checked === true
}

onMounted(async () => {
  const list = listRef.value
  const conversation = conversationRef.value
  if (list && conversation) {
    resizeObserver = new ResizeObserver(followLatest)
    resizeObserver.observe(list)
    resizeObserver.observe(conversation)
    followLatest()
  }
  const [healthRes, capRes] = await Promise.allSettled([
    healthApi.ai(),
    aiApi.superAgentCapabilities(),
  ])
  if (healthRes.status === 'fulfilled') {
    aiNotice.value = aiAvailabilityNotice(healthRes.value as unknown as AiHealthSnapshot)
  } else {
    aiNotice.value = null
  }
  if (capRes.status === 'fulfilled') {
    aiTasks.chat.capabilities = capRes.value?.data ?? null
  }
})

onBeforeUnmount(() => resizeObserver?.disconnect())

const suggestions = [
  '我的系统为什么选择 Redis 做向量存储?',
  '我的毕业设计有哪些创新点?',
  '答辩时如何介绍系统架构?',
]
</script>

<template>
  <div class="chat-shell">
    <div class="chat-header">
      <div class="header-left">
        <div class="title-row">
          <span class="ai-emblem" aria-hidden="true">✦</span>
          <h3 class="page-title">{{ pageTitle }}</h3>
        </div>
        <div v-if="capabilities" class="arch-badges">
          <el-tag size="small" effect="plain" type="primary">{{ capabilities.architecture.orchestration }}</el-tag>
          <el-tag v-if="vectorModeTag" size="small" effect="light" :type="vectorModeTag.type">
            {{ vectorModeTag.text }}
          </el-tag>
          <el-tooltip
            :content="capabilities.tools.map((t) => t.name).join('、')"
            placement="bottom"
          >
            <el-tag size="small" effect="plain" type="info">
              已授权只读工具 {{ capabilities.tools.length }} 项
            </el-tag>
          </el-tooltip>
        </div>
      </div>
      <div class="header-right">
        <el-button v-if="hasMessages" link size="small" :disabled="sending" @click="clearMessages">清空对话</el-button>
        <el-tooltip v-if="isStudent" content="关闭后只做单轮检索作答, 不展示规划与工具调用过程" placement="top">
          <span class="agent-switch">
            <el-switch v-model="agentEnabled" size="small" :disabled="sending" />
            <span class="agent-switch-label">多步检索</span>
          </span>
        </el-tooltip>
      </div>
    </div>

    <el-alert
      v-if="aiNotice"
      :type="aiNotice.type"
      :title="aiNotice.title"
      :closable="false"
      show-icon
      class="ai-notice"
    />

    <div ref="listRef" class="chat-list" @scroll.passive="updateFollowing">
      <div ref="conversationRef" class="chat-stream">
        <div v-if="!hasMessages" class="welcome-stage">
          <div class="welcome-badge">SUPER-AGENT · AGENT-RAG</div>
          <h2>{{ pageTitle }}</h2>
          <p class="welcome-sub">{{ pageSubtitle }}</p>
          <div class="prompt-grid">
            <button
              v-for="item in quickPrompts"
              :key="item.label"
              type="button"
              class="prompt-card"
              @click="input = item.query"
            >
              <span class="prompt-title">{{ item.label }}</span>
              <span class="prompt-desc">{{ item.query }}</span>
            </button>
          </div>
        </div>

        <div v-for="(m, i) in messages" :key="i" class="msg" :class="m.role">
          <div v-if="m.role === 'assistant'" class="msg-avatar ai">✦</div>
          <div class="bubble">
            <template v-if="m.role === 'user'">{{ m.content }}</template>
            <template v-else>
              <div v-if="m.specialistLabel" class="specialist-bar">
                <el-tag size="small" type="primary" effect="light">{{ m.specialistLabel }}</el-tag>
              </div>
              <!-- 思考过程: 只有真的收到 step 事件才渲染, 单轮路径不出现空区块; 默认折叠 -->
              <el-collapse v-if="m.steps.length" v-model="m.openSteps" class="step-collapse">
                <el-collapse-item name="steps">
                  <template #title>
                    <span class="step-title">
                      <el-icon v-if="m.streaming" class="is-loading"><Loading /></el-icon>
                      {{ stepTitle(m) }}
                    </span>
                  </template>
                  <div class="step-list">
                    <div v-for="step in m.steps" :key="step.index" class="step-row" :class="{ forced: step.kind === 'forced' }">
                      <el-tag :type="stepKindMeta(step.kind).type" size="small" effect="light">
                        {{ stepKindMeta(step.kind).label }}
                      </el-tag>
                      <span v-if="step.tool" class="step-tool">{{ step.tool }}</span>
                      <span class="step-thought">{{ stepText(step) }}</span>
                      <span class="step-meta">{{ stepMetaText(step) }}</span>
                      <div v-if="observationOf(step)" class="step-observation">{{ observationOf(step) }}</div>
                    </div>
                  </div>
                </el-collapse-item>
              </el-collapse>

              <MarkdownViewer :content="m.content || '...'" />
              <span v-if="m.streaming" class="cursor">▍</span>

              <!-- 引用来源: 编号 + 类型 + section + 摘要 -->
              <div v-if="!m.streaming && citationSources(m).length" class="citations">
                <div class="citations-head">引用来源</div>
                <div v-for="(s, idx) in citationSources(m)" :key="idx" class="citation-row">
                  <span class="citation-no">[{{ idx + 1 }}]</span>
                  <span class="citation-meta">{{ citationLine(s).meta }}</span>
                  <span class="citation-body">{{ citationLine(s).body }}</span>
                </div>
              </div>

              <!-- citations.checked=false 表示核验未执行: 不显示"重写/移除"提示, 但也不许静默 -->
              <div v-if="!m.streaming && m.citations && !m.citations.checked" class="unverified-hint">
                引用未核验: 本次回答未执行引用一致性校验
              </div>

              <!-- 核验提示: checked=false(未核验)时不显示 -->
              <el-alert
                v-if="!m.streaming && verificationVisible(m) && m.citations?.regenerated"
                type="success"
                :closable="false"
                show-icon
                class="verify-alert"
                title="回答已按引用核验重写"
              />
              <el-alert
                v-if="!m.streaming && verificationVisible(m) && m.citations && m.citations.invalid.length"
                type="warning"
                :closable="false"
                show-icon
                class="verify-alert"
                :title="`已移除无法核验的引用 [${m.citations.invalid.join(', ')}]`"
              />

              <div v-if="!m.streaming && m.degraded" class="degraded-hint">降级作答: 未经过多步检索</div>
            </template>
          </div>
        </div>
      </div>
    </div>

    <div class="composer-wrap">
      <div class="input-bar">
        <el-input
          v-model="input"
          :disabled="sending"
          placeholder="输入您的问题，按 Enter 发送（切换页面后仍在后台持续生成）"
          size="large"
          @keyup.enter="send"
        />
        <el-button v-if="sending" type="danger" plain size="large" @click="stopStream">停止</el-button>
        <el-button type="primary" size="large" :loading="sending" @click="send">发送</el-button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.chat-shell {
  height: calc(100dvh - 104px);
  display: flex;
  flex-direction: column;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 16px;
  box-shadow: 0 2px 12px -4px rgba(15, 23, 42, 0.06);
  overflow: hidden;
}

.chat-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding: 14px 22px;
  border-bottom: 1px solid #edf1f7;
  background: #ffffff;
}

.header-left {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.title-row {
  display: flex;
  align-items: center;
  gap: 9px;
}

.ai-emblem {
  width: 28px;
  height: 28px;
  border-radius: 8px;
  background: linear-gradient(135deg, #2563eb, #1d4ed8);
  color: #fff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 13px;
  box-shadow: 0 3px 10px -2px rgba(37, 99, 235, 0.45);
}

.arch-badges {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.specialist-bar {
  margin-bottom: 8px;
}

.header-right {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}

.agent-switch {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 4px 10px;
  border-radius: 99px;
  background: #f8fafc;
  border: 1px solid #e6ebf2;
}

.agent-switch-label {
  color: #475569;
  font-size: 12.5px;
  font-weight: 500;
}

.ai-notice {
  margin: 10px 22px 0;
}

.chat-list {
  flex: 1;
  overflow-y: auto;
  overscroll-behavior-y: contain;
  background: #f8fafc;
  padding: 20px 22px;
}

.chat-stream {
  max-width: 920px;
  margin: 0 auto;
}

.welcome-stage {
  padding: 36px 8px 20px;
  text-align: center;
}

.welcome-badge {
  display: inline-block;
  padding: 4px 11px;
  border-radius: 99px;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.1em;
  color: #2563eb;
  background: #eff6ff;
  border: 1px solid #bfdbfe;
  margin-bottom: 14px;
}

.welcome-stage h2 {
  margin: 0 0 8px;
  font-size: 24px;
  font-weight: 700;
  letter-spacing: -0.025em;
  color: #0f172a;
}

.welcome-sub {
  margin: 0 auto 28px;
  max-width: 56ch;
  font-size: 14px;
  color: #64748b;
}

.prompt-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  text-align: left;
}

.prompt-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 15px 17px;
  border-radius: 12px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  cursor: pointer;
  text-align: left;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
  transition: border-color 0.16s ease, box-shadow 0.16s ease, transform 0.14s ease;
}

.prompt-card:hover {
  border-color: #93c5fd;
  box-shadow: 0 6px 18px -6px rgba(37, 99, 235, 0.14);
  transform: translateY(-1px);
}

.prompt-title {
  font-size: 14px;
  font-weight: 600;
  color: #0f172a;
}

.prompt-desc {
  font-size: 12.5px;
  color: #64748b;
  line-height: 1.55;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.msg {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin-bottom: 18px;
}

.msg.user {
  justify-content: flex-end;
}

.msg-avatar.ai {
  width: 30px;
  height: 30px;
  border-radius: 9px;
  background: #0b1220;
  color: #60a5fa;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 13px;
  flex-shrink: 0;
  margin-top: 2px;
}

.bubble {
  max-width: 82%;
  padding: 13px 17px;
  border-radius: 14px;
  font-size: 14px;
  line-height: 1.75;
}

.msg.user .bubble {
  background: #2563eb;
  color: #ffffff;
  border-bottom-right-radius: 4px;
  box-shadow: 0 4px 14px -4px rgba(37, 99, 235, 0.45);
  white-space: pre-wrap;
}

.msg.assistant .bubble {
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-top-left-radius: 4px;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04);
  flex: 1;
  max-width: 100%;
}

.step-collapse {
  margin-bottom: 12px;
  border-top: none;
  border-bottom: 1px solid #edf1f7;
  background: #f8fafc;
  border-radius: 10px;
  padding: 2px 12px;
}

.step-collapse :deep(.el-collapse-item__header) {
  background: transparent;
  border-bottom: none;
  height: 34px;
  font-size: 13px;
  color: #475569;
  font-weight: 500;
}

.step-collapse :deep(.el-collapse-item__wrap) {
  background: transparent;
  border-bottom: none;
}

.step-collapse :deep(.el-collapse-item__content) {
  padding-bottom: 10px;
}

.step-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
}

.step-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.step-row {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
  color: #475569;
}

.step-row.forced .step-thought {
  color: #d97706;
}

.step-tool {
  color: #2563eb;
  font-weight: 500;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.step-thought {
  flex: 1;
  min-width: 160px;
  word-break: break-word;
}

.step-meta {
  color: #94a3b8;
}

.step-observation {
  flex-basis: 100%;
  margin: 2px 0 0;
  padding: 6px 10px;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-left: 3px solid #94a3b8;
  border-radius: 6px;
  color: #64748b;
  white-space: pre-wrap;
  word-break: break-word;
}

.cursor {
  animation: blink 0.8s infinite;
  color: #2563eb;
}

@keyframes blink {
  50% { opacity: 0; }
}

.citations {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: 10px;
  background: #f8fafc;
  border: 1px solid #e6ebf2;
}

.citations-head {
  color: #475569;
  font-weight: 600;
  font-size: 12px;
  margin-bottom: 6px;
}

.citation-row {
  display: flex;
  gap: 6px;
  font-size: 12px;
  color: #475569;
  line-height: 1.6;
  margin-bottom: 4px;
}

.citation-no {
  color: #64748b;
  font-weight: 600;
}

.citation-meta {
  color: #2563eb;
  font-weight: 500;
  white-space: nowrap;
}

.citation-body {
  flex: 1;
  word-break: break-word;
}

.unverified-hint {
  margin-top: 8px;
  font-size: 12px;
  color: #94a3b8;
}

.verify-alert {
  margin-top: 8px;
}

.degraded-hint {
  margin-top: 8px;
  font-size: 12px;
  color: #b45309;
}

.composer-wrap {
  padding: 14px 22px 16px;
  background: #ffffff;
  border-top: 1px solid #edf1f7;
}

.input-bar {
  max-width: 920px;
  margin: 0 auto;
  display: flex;
  gap: 10px;
  align-items: center;
}

@media (max-width: 720px) {
  .prompt-grid { grid-template-columns: 1fr; }
  .chat-list { padding: 14px; }
  .composer-wrap { padding: 12px 14px; }
  .msg-avatar.ai { display: none; }
}
</style>
