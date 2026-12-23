<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElDrawer, ElMessage, ElMessageBox } from 'element-plus'
import { ArrowRight, ChatLineSquare, Clock, CopyDocument, Delete, Document, Download, EditPen, InfoFilled, Loading, MoreFilled, Plus, Promotion, Search } from '@element-plus/icons-vue'
import ChatComposer from '@/components/ChatComposer.vue'
import MarkdownViewer from '@/components/MarkdownViewer.vue'
import { authorizedFetch } from '@/api/sse'
import { aiApi, healthApi } from '@/api/common'
import { useUserStore } from '@/stores/user'
import { useAiTasksStore, type AiConversationSummary, type ChatMessage } from '@/stores/aiTasks'
import { formatDate, formatDateTime } from '@/utils/datetime'
import { promptsForRoute } from '@/utils/aiWorkflow'
import { downloadBlob } from '@/utils/download'
import {
  aiAvailabilityNotice,
  citationLine,
  stepKindMeta,
  stepText,
  toolDisplayLabel,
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
const router = useRouter()
const userStore = useUserStore()
const aiTasks = useAiTasksStore()
const isStudent = computed(() => userStore.role === 'STUDENT')
const isAdmin = computed(() => userStore.role === 'ADMIN')
const config = computed(() => {
  if (isAdmin.value) return {
    title: '智能运维助手', subtitle: '汇总教务待办与当前系统状态，操作前请核对业务记录。',
    scope: '教务与运行记录', link: '/admin/ai-logs', action: 'AI 调用日志',
    placeholder: '继续询问记录或处理建议…',
  }
  if (!isStudent.value) return {
    title: '智能指导助手', subtitle: '依据指导学生当前的任务和材料提出建议。',
    scope: '我的学生', link: '/teacher/ai-progress', action: '进度分析',
    placeholder: '继续询问记录或处理建议…',
  }
  return {
    title: '知识问答', subtitle: '在当前课题材料中查找依据，核对引用原文。',
    scope: '当前课题', link: '/student/ai-knowledge', action: '知识准备',
    placeholder: '继续提问，或要求解释某个段落…',
  }
})
const pageTitle = computed(() => config.value.title)

const messages = computed(() => aiTasks.chat.messages)
const conversations = computed(() => aiTasks.chat.conversations)
const activeConversationId = computed(() => aiTasks.chat.activeConversationId)
const conversationsLoading = computed(() => aiTasks.chat.conversationsLoading)
const messagesLoading = computed(() => aiTasks.chat.messagesLoading)
const narrow = window.matchMedia('(max-width: 960px)')
const compact = ref(narrow.matches)
const historyOpen = ref(false)
const historyProps = computed(() => compact.value ? {
  modelValue: historyOpen.value, title: '历史对话', size: 'min(320px, 92vw)', direction: 'ltr',
  appendToBody: true, 'onUpdate:modelValue': (open: boolean) => { historyOpen.value = open },
} : { 'aria-label': '历史对话' })
function syncLayout() {
  compact.value = narrow.matches
  historyOpen.value = false
}
const composer = ref<InstanceType<typeof ChatComposer>>()
function dateLabel(conv: AiConversationSummary) {
  const date = formatDate(conv.updated_at || conv.created_at)
  const today = new Date()
  const localDate = new Date(today.getTime() - today.getTimezoneOffset() * 60000)
  return date === formatDate(localDate.toISOString()) ? '今天' : date
}
const convKeyword = ref('')
const filteredConversations = computed(() => {
  const kw = convKeyword.value.trim().toLowerCase()
  if (!kw) return conversations.value
  return conversations.value.filter((c) => (c.title || '').toLowerCase().includes(kw))
})
const input = computed({
  get: () => aiTasks.chat.draft,
  set: (value) => { aiTasks.chat.draft = value },
})
function fillQuestion(question: string) {
  input.value = question
  composer.value?.focus()
}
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
  return promptsForRoute(route.path, userStore.role || 'STUDENT').map((q) => ({ label: q, query: q }))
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

/** 一步的副标题: 耗时 */
function stepMetaText(step: AiChatStep): string {
  const ms = Number(step.elapsed_ms)
  if (Number.isFinite(ms) && ms >= 0) return `${ms} ms`
  return ''
}

/** observe/route 步额外展示观察结果或路由依据前 200 字 */
function observationOf(step: AiChatStep): string {
  if (step.kind !== 'observe' && step.kind !== 'route') return ''
  return truncate(step.observation, 200)
}

function handleNewChat() {
  if (sending.value) return
  aiTasks.startNewConversation()
  historyOpen.value = false
  convKeyword.value = ''
  void nextTick(() => composer.value?.focus())
}

async function copyMessage(content: string) {
  try {
    await navigator.clipboard.writeText(content)
    ElMessage.success('回答内容已复制到剪贴板')
  } catch {
    ElMessage.error('复制失败，请手动选中复制')
  }
}

function sendToAnnouncementDraft(msg: Message) {
  const currentConv = conversations.value.find((c) => c.id === activeConversationId.value)
  const title = `【教务通知】${(currentConv?.title || '毕业设计进展提醒').slice(0, 48)}`
  aiTasks.chat.announcementDraft = { title, content: msg.content.slice(0, 5000) }
  void router.push('/admin/announcements')
}

function exportConversationMarkdown() {
  if (!messages.value.length) return
  const currentConv = conversations.value.find((c) => c.id === activeConversationId.value)
  const title = currentConv?.title || pageTitle.value
  const lines: string[] = [
    `# ${title}`,
    '',
    `- 导出时间：${formatDateTime(new Date().toISOString())}`,
    `- 助手模式：${pageTitle.value}`,
    '',
    '---',
    '',
  ]
  for (const m of messages.value) {
    if (m.role === 'user') {
      lines.push(`## 提问`, '', m.content, '')
    } else {
      lines.push(`## AI 回复${m.specialistLabel ? `（${m.specialistLabel}）` : ''}`, '', m.content, '')
      const refs = citationSources(m)
      if (refs.length) {
        lines.push('### 引用来源', '')
        refs.forEach((s, idx) => {
          const line = citationLine(s)
          lines.push(`${idx + 1}. **${line.meta}** ${line.body}`)
        })
        lines.push('')
      }
    }
  }
  const safeTitle = title.replace(/[\\/:*?"<>|]/g, '_').slice(0, 40) || 'AI对话记录'
  downloadBlob(new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' }), `${safeTitle}.md`)
}

async function handleSelectConversation(conv: AiConversationSummary) {
  if (sending.value) {
    ElMessage.warning('当前回答仍在生成中，请稍后再切换历史会话')
    return
  }
  historyOpen.value = false
  if (activeConversationId.value === conv.id && messages.value.length && !messagesLoading.value) return
  try {
    await aiTasks.selectConversation(conv.id)
    followingLatest = true
    requestAnimationFrame(followLatest)
  } catch {
    ElMessage.error('加载历史会话失败')
  }
}

async function handleRenameConversation(conv: AiConversationSummary) {
  try {
    const { value } = await ElMessageBox.prompt('请输入新的会话标题', '重命名会话', {
      confirmButtonText: '保存',
      cancelButtonText: '取消',
      inputValue: conv.title,
      inputValidator: (title) => {
        if (!title.trim()) return '标题不能为空'
        return Array.from(title.trim()).length <= 120 || '标题最多 120 个字'
      },
    })
    await aiTasks.renameConversation(conv.id, value)
    ElMessage.success('会话标题已更新')
  } catch {
    // 取消或失败
  }
}

async function handleDeleteConversation(conv: AiConversationSummary) {
  if (sending.value && activeConversationId.value === conv.id) {
    ElMessage.warning('该会话正在生成回复，请先停止后再删除')
    return
  }
  try {
    await ElMessageBox.confirm(`确认删除会话「${conv.title}」？删除后该会话的所有历史消息将不可恢复。`, '删除会话', {
      confirmButtonText: '确认删除',
      cancelButtonText: '取消',
      type: 'warning',
    })
    await aiTasks.deleteConversation(conv.id)
    ElMessage.success('会话已删除')
  } catch {
    // 取消或失败
  }
}

async function send() {
  const q = input.value.trim()
  if (!q || sending.value || messagesLoading.value) return
  input.value = ''
  followingLatest = true
  const history = aiTasks.chat.messages
    .filter((m) => !m.streaming && m.role)
    .slice(-8)
    .map((m) => ({ role: m.role, content: m.content }))

  aiTasks.chat.messages.push({ role: 'user', content: q, createdAt: new Date().toLocaleTimeString('zh-CN', { hour12: false }), steps: [], citations: null, degraded: false, openSteps: [] })
  const assistantMsg = emptyAssistant()
  aiTasks.chat.messages.push(assistantMsg)
  const reactiveAssistant = aiTasks.chat.messages[aiTasks.chat.messages.length - 1]

  const useStudentRoute = isStudent.value
  const convId = aiTasks.chat.activeConversationId ?? undefined
  const studentBody = JSON.stringify({
    query: q,
    history,
    agent: agentEnabled.value,
    conversation_id: convId,
    persist: true,
  })
  const superAgentBody = JSON.stringify({
    query: q,
    history,
    conversation_id: convId,
    persist: true,
  })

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
        tool_label: typeof data.tool_label === 'string' ? data.tool_label : null,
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
  if (!list) return
  if (!hasMessages.value) {
    list.scrollTop = 0
    return
  }
  if (!followingLatest) return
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

let mounted = false
onMounted(async () => {
  mounted = true
  narrow.addEventListener('change', syncLayout)
  // 复盘问题仅在本次登录的内存中传递，由学生核对后主动发送。
  const reviewing = isStudent.value && !!aiTasks.chat.reviewDraft
  if (reviewing) {
    aiTasks.startNewConversation()
    input.value = aiTasks.chat.reviewDraft
    aiTasks.chat.reviewDraft = ''
  }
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
    aiTasks.loadConversations(),
  ])
  if (!mounted) return
  if (healthRes.status === 'fulfilled') {
    aiNotice.value = aiAvailabilityNotice(healthRes.value as unknown as AiHealthSnapshot)
  } else {
    aiNotice.value = null
  }
  if (capRes.status === 'fulfilled') {
    aiTasks.chat.capabilities = capRes.value?.data ?? null
  }
  if (
    !reviewing && !aiTasks.chat.sending && !aiTasks.chat.newConversation &&
    !input.value && !messagesLoading.value &&
    aiTasks.chat.messages.length === 0 &&
    aiTasks.chat.activeConversationId === null &&
    aiTasks.chat.conversations.length > 0
  ) {
    await handleSelectConversation(aiTasks.chat.conversations[0])
  }
})

onBeforeUnmount(() => {
  mounted = false
  narrow.removeEventListener('change', syncLayout)
  resizeObserver?.disconnect()
})
</script>

<template>
  <div class="chat-space">
    <header class="workspace-heading">
      <div>
        <h1>{{ pageTitle }}</h1>
        <p>{{ config.subtitle }}</p>
      </div>
      <el-button @click="router.push(config.link)">{{ config.action }}</el-button>
    </header>
    <div class="chat-shell">
      <component :is="compact ? ElDrawer : 'aside'" v-bind="historyProps" class="history-panel">
        <div class="conv-sidebar">
          <el-button type="primary" :icon="Plus" :disabled="sending" @click="handleNewChat">新对话</el-button>
          <el-input v-model="convKeyword" clearable :prefix-icon="Search" placeholder="搜索最近的对话" aria-label="搜索对话标题" />
          <div v-if="aiTasks.chat.historyError" class="conv-empty" role="status">
            历史对话未能更新
            <el-button link type="primary" @click="aiTasks.loadConversations()">重试</el-button>
          </div>
          <div class="conv-list" :aria-busy="conversationsLoading">
            <div v-if="!filteredConversations.length && !aiTasks.chat.historyError" class="conv-empty">
              {{ conversationsLoading ? '正在读取…' : convKeyword.trim() ? '没有匹配的对话' : '发送问题后，对话会保存在这里。' }}
            </div>
            <template v-for="(conv, idx) in filteredConversations" :key="conv.id">
              <p v-if="!idx || dateLabel(conv) !== dateLabel(filteredConversations[idx - 1])" class="conv-group">{{ dateLabel(conv) }}</p>
              <div class="conv-item" :class="{ active: activeConversationId === conv.id }">
                <button type="button" :title="conv.title" class="conv-title" :aria-current="activeConversationId === conv.id"
                  :disabled="sending" @click="handleSelectConversation(conv)">
                  <el-icon><ChatLineSquare /></el-icon><span>{{ conv.title }}</span>
                </button>
                <el-dropdown trigger="click" placement="bottom-end">
                  <button type="button" class="conv-more" :aria-label="`管理对话 ${conv.title}`"><el-icon><MoreFilled /></el-icon></button>
                  <template #dropdown>
                    <el-dropdown-menu>
                      <el-dropdown-item disabled>{{ conv.message_count }} 条消息 · {{ formatDateTime(conv.updated_at || conv.created_at) }}</el-dropdown-item>
                      <el-dropdown-item :icon="EditPen" @click="handleRenameConversation(conv)">重命名</el-dropdown-item>
                      <el-dropdown-item :icon="Delete" :disabled="sending || messagesLoading" @click="handleDeleteConversation(conv)">删除会话</el-dropdown-item>
                    </el-dropdown-menu>
                  </template>
                </el-dropdown>
              </div>
            </template>
          </div>
          <div class="export">
            <el-button link :icon="Download" :disabled="!hasMessages || sending || messagesLoading" @click="exportConversationMarkdown">
              导出当前对话
            </el-button>
          </div>
        </div>
      </component>

      <section class="chat-main" :aria-label="pageTitle">
        <header class="chat-header">
          <span class="spark" aria-hidden="true"></span>
          <strong>{{ config.scope }}</strong>
          <el-popover v-if="capabilities" trigger="click" placement="bottom" width="min(330px, 90vw)">
            <template #reference>
              <button class="tool-info" type="button" aria-label="查看检索范围与可用工具"><el-icon><InfoFilled /></el-icon></button>
            </template>
            <strong>{{ capabilities.architecture.orchestration }}</strong>
            <p v-if="vectorModeTag">{{ vectorModeTag.text }}</p>
            <p>可用的只读工具共 {{ capabilities.tools.length }} 项</p>
            <span>{{ capabilities.tools.map((t) => toolDisplayLabel(t.name, t.label)).join('、') }}</span>
          </el-popover>
          <div class="chat-tools">
            <el-tooltip v-if="isStudent" content="关闭后只进行一轮检索，不展示规划与工具调用过程。">
              <label class="agent-switch">
                <el-switch v-model="agentEnabled" size="small" :disabled="sending" aria-label="多步检索" />
                多步检索
              </label>
            </el-tooltip>
            <template v-if="compact">
              <el-button link :icon="Clock" aria-label="历史对话" @click="historyOpen = true" />
              <el-button link :icon="Plus" aria-label="新对话" :disabled="sending" @click="handleNewChat" />
            </template>
          </div>
        </header>

        <el-alert v-if="aiNotice" :type="aiNotice.type" :title="aiNotice.title" :closable="false" show-icon class="ai-notice" />
        <div ref="listRef" class="chat-list" v-loading="messagesLoading" @scroll.passive="updateFollowing">
          <div ref="conversationRef" class="chat-stream">
            <div v-if="!hasMessages && !messagesLoading" class="welcome-stage">
              <span class="spark" aria-hidden="true"></span>
              <h2>想先了解什么？</h2>
              <div class="prompt-grid">
                <button v-for="item in quickPrompts" :key="item.label" type="button" class="prompt-card" @click="fillQuestion(item.query)">
                  <span>
                    <strong>{{ item.label }}</strong>
                    <small v-if="item.query !== item.label">{{ item.query }}</small>
                  </span>
                  <el-icon><ArrowRight /></el-icon>
                </button>
              </div>
            </div>

            <article v-for="(m, i) in messages" :key="i" class="msg" :class="m.role">
              <template v-if="m.role === 'user'">
                <time v-if="m.createdAt">{{ formatDateTime(m.createdAt).slice(-8, -3) }}</time>
                <div class="question">{{ m.content }}</div>
              </template>
              <template v-else>
                <span class="spark" aria-hidden="true"></span>
                <div class="response">
                  <div class="response-by">
                    <strong>AI 助手</strong><span v-if="m.specialistLabel">{{ m.specialistLabel }}</span>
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
                          <span v-if="step.tool" class="step-tool">{{ toolDisplayLabel(step.tool, step.tool_label) }}</span>
                          <span class="step-thought">{{ stepText(step) }}</span>
                          <span class="step-meta">{{ stepMetaText(step) }}</span>
                          <div v-if="observationOf(step)" class="step-observation">{{ observationOf(step) }}</div>
                        </div>
                      </div>
                    </el-collapse-item>
                  </el-collapse>

                  <MarkdownViewer v-if="m.content" :content="m.content" />
                  <span v-if="m.streaming" class="cursor" role="status"><el-icon class="is-loading"><Loading /></el-icon> 正在生成</span>
                  <section v-if="!m.streaming && citationSources(m).length" class="citations" aria-label="引用来源">
                    <div v-for="(s, idx) in citationSources(m)" :key="idx" class="citation-row">
                      <span class="citation-icon"><el-icon><Document /></el-icon></span>
                      <div>
                        <strong>[{{ s.ref ?? idx + 1 }}] {{ citationLine(s).meta }}</strong>
                        <p v-if="s.content && s.content.length <= 160">{{ s.content }}</p>
                        <details v-else-if="s.content">
                          <summary>展开引用原文</summary>
                          <p>{{ s.content }}</p>
                        </details>
                      </div>
                    </div>
                  </section>
                  <!-- citations.checked=false 表示核验未执行: 不显示"重写/移除"提示, 但也不许静默 -->
                  <div v-if="!m.streaming && m.citations && !m.citations.checked" class="unverified-hint">
                    本次回答中的引用尚未核验，请对照原文确认。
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

                  <div v-if="!m.streaming && m.degraded" class="degraded-hint">服务已降级，本次回答未经多步检索。</div>

                  <div v-if="!m.streaming && m.content" class="msg-actions">
                    <el-button link size="small" :icon="CopyDocument" @click="copyMessage(m.content)">复制回答</el-button>
                    <el-button v-if="isAdmin" link size="small" type="primary" :icon="Promotion" @click="sendToAnnouncementDraft(m)">
                      带入公告草稿
                    </el-button>
                  </div>
                </div>
              </template>
            </article>
          </div>
        </div>
        <ChatComposer ref="composer" :scope="config.scope" :placeholder="config.placeholder" @send="send" />
        <p class="chat-note">AI 生成的内容需核对来源，涉及审批与成绩的决定由相关人员确认。</p>
      </section>
    </div>
  </div>
</template>

<style scoped>
.chat-space, .conv-sidebar, .chat-main, .chat-stream, .response { display: flex; flex-direction: column; }
.chat-space { height: 100%; min-height: 530px; }
.workspace-heading, .chat-header, .chat-tools, .agent-switch, .response-by, .msg.user, .step-title, .cursor {
  display: flex; align-items: center; gap: 10px;
}
.workspace-heading { justify-content: space-between; margin-bottom: 20px; }
.workspace-heading .el-button { height: 40px; }
.chat-shell { display: flex; flex: 1; min-height: 0; gap: 18px; }
aside.history-panel, .chat-main {
  min-width: 0;
  background: var(--gx-surface);
  border: 1px solid var(--gx-border);
  border-radius: 16px;
}
aside.history-panel { flex: 0 0 250px; padding: 16px; }
.conv-sidebar { height: 100%; min-height: 0; gap: 14px; }
.conv-sidebar > .el-button { min-height: 40px; }
.conv-list, .chat-list { flex: 1; min-height: 0; overflow-y: auto; overscroll-behavior: contain; }
.conv-empty { padding: 16px 8px; font-size: 13px; line-height: 1.7; color: var(--gx-text-sub); }
.conv-group { margin: 14px 10px 6px; font-size: 12px; color: var(--gx-text-sub); }
.conv-group:first-child { margin-top: 0; }
.conv-item { display: flex; align-items: center; color: var(--gx-text-body); border-radius: 10px; margin-bottom: 4px; }
.conv-title, .conv-more, .tool-info, .prompt-card {
  display: flex;
  align-items: center;
  min-width: 0;
  background: transparent;
  border: none;
  padding: 0;
  cursor: pointer;
  font: inherit;
  text-align: left;
  color: inherit;
}
.conv-title { flex: 1; height: 46px; gap: 8px; padding-left: 10px; font-size: 14px; }
.conv-title .el-icon { font-size: 17px; }
.conv-title span { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.conv-more, .tool-info { width: 32px; height: 34px; justify-content: center; color: var(--gx-text-sub); border-radius: 8px; }
.conv-item:hover, .tool-info:hover { background: var(--gx-surface-subtle); }
.conv-item.active { background: var(--gx-wash); color: var(--gx-link); font-weight: 600; }
.conv-more:hover, .tool-info:hover { color: var(--gx-link); }
.export { padding: 14px 4px 0; border-top: 1px solid var(--gx-border); }
.chat-main { flex: 1; gap: 16px; padding: 20px 26px 16px; }
.chat-header { min-height: 52px; padding-bottom: 16px; border-bottom: 1px solid var(--gx-border); }
.chat-header strong { font-size: 16px; }
.chat-tools { margin-left: auto; }
.chat-tools .el-button { margin: 0; font-size: 18px; height: 34px; width: 30px; }
.agent-switch { gap: 6px; color: var(--gx-text-body); font-size: 13px; cursor: pointer; }
.tool-info { margin-left: -8px; font-size: 15px; }
.spark, .citation-icon { display: grid; flex-shrink: 0; place-items: center; border-radius: 12px; width: 34px; height: 34px; background: var(--gx-wash); color: var(--gx-link); }
.spark::before { content: ""; width: 58%; height: 58%; mask: url('/art/spark.svg') no-repeat center / contain; background: currentColor; }
.chat-stream { gap: 24px; min-height: 100%; padding: 8px 4px 12px 0; }
.welcome-stage { width: min(530px, 100%); margin: auto; }
.welcome-stage .spark { width: 48px; height: 48px; border-radius: 16px; margin: auto; }
.welcome-stage h2 { margin: 14px 0 22px; font-size: 21px; text-align: center; }
.prompt-grid { display: grid; gap: 10px; }
@media (min-width: 701px) and (max-height: 880px) {
  .welcome-stage { width: min(630px, 100%); }
  .prompt-grid { grid-template-columns: 1fr 1fr; }
  .welcome-stage .spark { display: none; }
}
.prompt-card {
  gap: 10px;
  justify-content: space-between;
  background: var(--gx-surface-subtle);
  padding: 13px 18px;
  border: 1px solid transparent;
  border-radius: 12px;
  font-size: 14px;
  line-height: 1.65;
  color: var(--gx-text-main);
  overflow-wrap: anywhere;
}
.prompt-card strong { font-weight: 600; }
.prompt-card small { display: block; color: var(--gx-text-sub); margin-top: 3px; font-size: 13px; }
.prompt-card .el-icon { color: var(--gx-link); }
.prompt-card:hover { background: var(--gx-wash); border-color: var(--gx-primary-border); }
.msg.user { justify-content: flex-end; }
time, .chat-note, .response-by span, .step-meta { font-size: 12px; color: var(--gx-text-sub); }
.question { padding: 12px 18px; border-radius: 14px; line-height: 1.65; max-width: 85%; background: var(--gx-iris); color: white; white-space: pre-wrap; overflow-wrap: anywhere; }
.msg.assistant { display: flex; gap: 16px; padding-right: 12px; align-items: flex-start; }
.assistant .spark { width: 36px; height: 36px; background: var(--gx-navy); color: white; }
.response { flex: 1; gap: 12px; min-width: 0; overflow-wrap: anywhere; }
.response-by { min-height: 32px; }
.response .markdown-body { color: var(--gx-text-body); font-size: 15px; line-height: 1.85; }
.response :deep(.markdown-body > :first-child) { margin-top: 0; }
.response :deep(.markdown-body > :last-child) { margin-bottom: 0; }
.response :deep(.markdown-body > ol) { list-style: none; padding-left: 0; counter-reset: item; }
.response :deep(.markdown-body > ol > li) { position: relative; padding-left: 46px; margin: 12px 0; }
.response :deep(.markdown-body > ol > li::before) {
  content: counter(item, decimal-leading-zero);
  counter-increment: item;
  position: absolute;
  left: 0;
  color: var(--gx-link);
  background: var(--gx-wash);
  border-radius: 6px;
  padding: 0 9px;
  font: 600 13px/26px var(--gx-mono);
}
.cursor, .step-title { color: var(--gx-link); font-size: 13px; gap: 6px; }
.step-collapse { --el-collapse-header-height: 32px; border: 0; }
.step-collapse :deep(.el-collapse-item__header), .step-collapse :deep(.el-collapse-item__wrap) { border: 0; }
.step-collapse :deep(.el-collapse-item__content) { padding: 6px 0; }
.step-list, .citations { display: grid; gap: 9px; }
.step-row { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; font-size: 13px; color: var(--gx-text-body); }
.step-tool { color: var(--gx-link); }
.step-meta { margin-left: auto; }
.step-observation { width: 100%; color: var(--gx-text-sub); }
.citation-row { display: flex; gap: 14px; align-items: flex-start; background: var(--gx-surface-subtle); border-radius: 12px; padding: 14px 16px; font-size: 14px; }
.citation-icon { width: 38px; height: 38px; font-size: 20px; }
.citation-row p, .citation-row summary { margin: 4px 0 0; font-size: 13px; line-height: 1.6; color: var(--gx-text-body); white-space: pre-wrap; }
.citation-row summary { cursor: pointer; color: var(--gx-link); }
.unverified-hint, .degraded-hint { color: var(--gx-warning); font-size: 13px; }
.chat-note { margin: -6px auto 0; text-align: center; line-height: 1.55; }
.ai-notice { flex-shrink: 0; max-height: 90px; overflow: auto; }
@media (max-width: 1200px) {
  .chat-shell { gap: 14px; }
  aside.history-panel { flex-basis: 212px; padding: 14px; }
  .chat-main { padding: 16px; }
}
@media (max-height: 800px), (max-width: 700px) {
  .chat-main { padding: 14px; gap: 12px; }
  .chat-header { padding-bottom: 10px; min-height: 42px; }
  .workspace-heading { margin-bottom: 12px; }
  .chat-stream { gap: 18px; }
}
@media (max-width: 700px) {
  .chat-space { min-height: 476px; }
  .chat-header { gap: 6px; }
  .chat-header strong { font-size: 14px; }
  .chat-header .spark { width: 28px; height: 28px; border-radius: 9px; }
  .chat-tools { gap: 5px; }
  .tool-info { width: 24px; margin-left: -4px; }
  .agent-switch { font-size: 12px; gap: 4px; }
  .workspace-heading .el-button { height: 34px; padding: 0 12px; font-size: 13px; }
  .workspace-heading p { display: none; }
  .msg.assistant { display: block; position: relative; padding-right: 0; }
  .assistant .spark { position: absolute; width: 30px; height: 30px; border-radius: 9px; }
  .response-by { padding-left: 40px; }
  .response { gap: 8px; }
  .response .markdown-body, .question { font-size: 14px; }
  .citation-row, .prompt-card, .question { padding: 10px 12px; gap: 9px; }
  .prompt-card small { display: none; }
  .welcome-stage h2 { font-size: 18px; margin: 10px 0 14px; }
  .welcome-stage .spark { width: 38px; height: 38px; border-radius: 12px; }
  .chat-note { text-align: left; }
}
@media (max-width: 370px) {
  .chat-main { padding: 10px; }
  .chat-header .spark { display: none; }
  .chat-tools { gap: 2px; }
}
</style>
