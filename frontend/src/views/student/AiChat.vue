<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ChatDotRound, CopyDocument, Delete, Download, EditPen, Expand, Fold, Loading, Plus, Promotion, Search } from '@element-plus/icons-vue'
import MarkdownViewer from '@/components/MarkdownViewer.vue'
import { authorizedFetch } from '@/api/sse'
import { aiApi, healthApi } from '@/api/common'
import { useUserStore } from '@/stores/user'
import { useAiTasksStore, type AiConversationSummary, type ChatMessage } from '@/stores/aiTasks'
import { formatDateTime } from '@/utils/datetime'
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
const conversations = computed(() => aiTasks.chat.conversations)
const activeConversationId = computed(() => aiTasks.chat.activeConversationId)
const conversationsLoading = computed(() => aiTasks.chat.conversationsLoading)
const messagesLoading = computed(() => aiTasks.chat.messagesLoading)
const historyOpen = ref(typeof window === 'undefined' ? true : window.innerWidth >= 960)
const convKeyword = ref('')
const filteredConversations = computed(() => {
  const kw = convKeyword.value.trim().toLowerCase()
  if (!kw) return conversations.value
  return conversations.value.filter((c) => (c.title || '').toLowerCase().includes(kw))
})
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

function stopStream() {
  aiTasks.stopChatStream()
}

function handleNewChat() {
  if (sending.value) return
  aiTasks.startNewConversation()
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
  sessionStorage.setItem(
    'ai_announcement_draft',
    JSON.stringify({ title, content: msg.content.slice(0, 4800), priority: 'IMPORTANT' }),
  )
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
  if (activeConversationId.value === conv.id && messages.value.length > 0) return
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
      inputPattern: /\S+/,
      inputErrorMessage: '标题不能为空',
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
  if (healthRes.status === 'fulfilled') {
    aiNotice.value = aiAvailabilityNotice(healthRes.value as unknown as AiHealthSnapshot)
  } else {
    aiNotice.value = null
  }
  if (capRes.status === 'fulfilled') {
    aiTasks.chat.capabilities = capRes.value?.data ?? null
  }
  if (
    !reviewing && !aiTasks.chat.sending &&
    aiTasks.chat.messages.length === 0 &&
    aiTasks.chat.activeConversationId === null &&
    aiTasks.chat.conversations.length > 0
  ) {
    await aiTasks.selectConversation(aiTasks.chat.conversations[0].id).catch(() => {})
    followLatest()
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
    <aside v-show="historyOpen" class="conv-sidebar" v-loading="conversationsLoading">
      <div class="conv-sidebar-head">
        <span class="conv-sidebar-title">历史会话</span>
        <el-button type="primary" size="small" plain :icon="Plus" :disabled="sending" @click="handleNewChat">
          新对话
        </el-button>
      </div>
      <div class="conv-search">
        <el-input
          v-model="convKeyword"
          size="small"
          clearable
          :prefix-icon="Search"
          placeholder="搜索历史会话标题…"
        />
      </div>
      <div class="conv-list">
        <div v-if="!filteredConversations.length" class="conv-empty">
          {{ convKeyword.trim() ? '未找到匹配的历史会话' : '暂无历史会话，发起提问将自动保存' }}
        </div>
        <div
          v-for="conv in filteredConversations"
          :key="conv.id"
          class="conv-item"
          :class="{ active: activeConversationId === conv.id }"
          @click="handleSelectConversation(conv)"
        >
          <div class="conv-item-main">
            <div class="conv-item-title" :title="conv.title">
              <el-icon class="conv-icon"><ChatDotRound /></el-icon>
              <span>{{ conv.title }}</span>
            </div>
            <div class="conv-item-meta">
              <span>{{ conv.message_count }} 条</span>
              <span>{{ formatDateTime(conv.updated_at || conv.created_at) }}</span>
            </div>
          </div>
          <div class="conv-item-actions" @click.stop>
            <el-button link size="small" :icon="EditPen" title="重命名" @click="handleRenameConversation(conv)" />
            <el-button
              link
              size="small"
              type="danger"
              :icon="Delete"
              title="删除会话"
              :disabled="sending && activeConversationId === conv.id"
              @click="handleDeleteConversation(conv)"
            />
          </div>
        </div>
      </div>
    </aside>

    <div class="chat-main">
      <div class="chat-header">
        <div class="header-left">
          <el-button
            link
            class="sidebar-toggle"
            :icon="historyOpen ? Fold : Expand"
            :title="historyOpen ? '收起历史会话' : '展开历史会话'"
            @click="historyOpen = !historyOpen"
          />
          <div class="title-row">
            <h3 class="page-title">{{ pageTitle }}</h3>
          </div>
          <div v-if="capabilities" class="arch-badges">
            <el-tag size="small" effect="plain" type="info">{{ capabilities.architecture.orchestration }}</el-tag>
            <el-tag v-if="vectorModeTag" size="small" effect="light" :type="vectorModeTag.type">
              {{ vectorModeTag.text }}
            </el-tag>
            <el-tooltip
              :content="capabilities.tools.map((t) => toolDisplayLabel(t.name, t.label)).join('、')"
              placement="bottom"
            >
              <el-tag size="small" effect="plain" type="info">
                已授权只读工具 {{ capabilities.tools.length }} 项
              </el-tag>
            </el-tooltip>
          </div>
        </div>
        <div class="header-right">
          <el-button v-if="hasMessages" link size="small" :icon="Download" :disabled="sending" @click="exportConversationMarkdown">导出 Markdown</el-button>
          <el-button v-if="hasMessages" link size="small" :disabled="sending" @click="handleNewChat">新建对话</el-button>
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

      <div ref="listRef" class="chat-list" v-loading="messagesLoading" @scroll.passive="updateFollowing">
      <div ref="conversationRef" class="chat-stream">
        <div v-if="!hasMessages" class="welcome-stage">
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
                      <span v-if="step.tool" class="step-tool">{{ toolDisplayLabel(step.tool, step.tool_label) }}</span>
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

              <div v-if="!m.streaming && m.content" class="msg-actions">
                <el-button link size="small" :icon="CopyDocument" @click="copyMessage(m.content)">复制回答</el-button>
                <el-button v-if="isAdmin" link size="small" type="primary" :icon="Promotion" @click="sendToAnnouncementDraft(m)">
                  带入公告草稿
                </el-button>
              </div>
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
          placeholder="输入您的问题，按 Enter 发送（切换页面后仍在后台持续生成并自动保存到历史会话）"
          size="large"
          @keyup.enter="send"
        />
        <el-button v-if="sending" type="danger" plain size="large" @click="stopStream">停止</el-button>
        <el-button type="primary" size="large" :loading="sending" @click="send">发送</el-button>
      </div>
    </div>
    </div>
  </div>
</template>

<style scoped>
.chat-shell {
  height: calc(100dvh - 104px);
  display: flex;
  flex-direction: row;
  background: #ffffff;
  border: 1px solid #e6e6e1;
  border-radius: 10px;
  overflow: hidden;
}

.conv-sidebar {
  width: 260px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  background: #fafaf8;
  border-right: 1px solid #efefe9;
}

.conv-sidebar-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 13px 14px;
  border-bottom: 1px solid #efefe9;
}

.conv-sidebar-title {
  font-size: 13.5px;
  font-weight: 600;
  color: #18181b;
}

.conv-search {
  padding: 8px 10px 4px;
}

.msg-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed #efefe9;
}

.conv-list {
  flex: 1;
  overflow-y: auto;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.conv-empty {
  padding: 28px 12px;
  text-align: center;
  font-size: 12.5px;
  color: #a1a1aa;
  line-height: 1.6;
}

.conv-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 9px 10px;
  border-radius: 8px;
  cursor: pointer;
  border: 1px solid transparent;
  transition: background-color 0.15s ease, border-color 0.15s ease;
}

.conv-item:hover {
  background: #f2f2ed;
}

.conv-item.active {
  background: #ffffff;
  border-color: #d7e3de;
  box-shadow: 0 1px 2px rgba(27, 94, 74, 0.05);
}

.conv-item-main {
  flex: 1;
  min-width: 0;
}

.conv-item-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 500;
  color: #18181b;
}

.conv-item-title span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.conv-icon {
  flex-shrink: 0;
  color: #1b5e4a;
  font-size: 14px;
}

.conv-item-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 4px;
  font-size: 11px;
  color: #a1a1aa;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.conv-item-actions {
  display: flex;
  align-items: center;
  gap: 2px;
  opacity: 0;
  transition: opacity 0.15s ease;
}

.conv-item:hover .conv-item-actions,
.conv-item.active .conv-item-actions {
  opacity: 1;
}

.chat-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.sidebar-toggle {
  padding: 4px 6px;
  color: #52525b;
}

.chat-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding: 14px 22px;
  border-bottom: 1px solid #efefe9;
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
  border-radius: 7px;
  background: #fafaf8;
  border: 1px solid #e6e6e1;
}

.agent-switch-label {
  color: #52525b;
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
  background: #fafaf8;
  padding: 22px 24px;
}

.chat-stream {
  max-width: 860px;
  margin: 0 auto;
}

.welcome-stage {
  padding: 44px 8px 24px;
  text-align: left;
}

.welcome-stage h2 {
  margin: 0 0 8px;
  font-size: 22px;
  font-weight: 600;
  letter-spacing: -0.02em;
  color: #18181b;
}

.welcome-sub {
  margin: 0 0 26px;
  max-width: 60ch;
  font-size: 13.5px;
  color: #71717a;
}

.prompt-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  text-align: left;
}

.prompt-card {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 14px 16px;
  border-radius: 9px;
  background: #ffffff;
  border: 1px solid #e6e6e1;
  cursor: pointer;
  text-align: left;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.prompt-card:hover {
  border-color: #b4d1c7;
  background: #fbfdfb;
}

.prompt-title {
  font-size: 13.5px;
  font-weight: 600;
  color: #18181b;
}

.prompt-desc {
  font-size: 12.5px;
  color: #71717a;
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

.bubble {
  max-width: 82%;
  padding: 13px 17px;
  border-radius: 10px;
  font-size: 14px;
  line-height: 1.75;
}

.msg.user .bubble {
  background: #efefea;
  border: 1px solid #e4e4de;
  color: #18181b;
  border-bottom-right-radius: 3px;
  white-space: pre-wrap;
}

.msg.assistant .bubble {
  background: #ffffff;
  border: 1px solid #e6e6e1;
  border-top-left-radius: 3px;
  flex: 1;
  max-width: 100%;
}

.step-collapse {
  margin-bottom: 12px;
  border-top: none;
  border: 1px solid #efefe9;
  background: #fafaf8;
  border-radius: 8px;
  padding: 2px 12px;
}

.step-collapse :deep(.el-collapse-item__header) {
  background: transparent;
  border-bottom: none;
  height: 34px;
  font-size: 12.5px;
  color: #52525b;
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
  color: #52525b;
}

.step-row.forced .step-thought {
  color: #925b0a;
}

.step-tool {
  color: #1b5e4a;
  font-weight: 500;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.step-thought {
  flex: 1;
  min-width: 160px;
  word-break: break-word;
}

.step-meta {
  color: #a1a1aa;
}

.step-observation {
  flex-basis: 100%;
  margin: 2px 0 0;
  padding: 6px 10px;
  background: #ffffff;
  border: 1px solid #e6e6e1;
  border-left: 2.5px solid #1b5e4a;
  border-radius: 5px;
  color: #71717a;
  white-space: pre-wrap;
  word-break: break-word;
}

.cursor {
  animation: blink 0.8s infinite;
  color: #1b5e4a;
}

@keyframes blink {
  50% { opacity: 0; }
}

.citations {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: 8px;
  background: #fafaf8;
  border: 1px solid #e6e6e1;
}

.citations-head {
  color: #52525b;
  font-weight: 600;
  font-size: 12px;
  margin-bottom: 6px;
}

.citation-row {
  display: flex;
  gap: 6px;
  font-size: 12px;
  color: #52525b;
  line-height: 1.6;
  margin-bottom: 4px;
}

.citation-no {
  color: #71717a;
  font-weight: 600;
}

.citation-meta {
  color: #1b5e4a;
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
  color: #a1a1aa;
}

.verify-alert {
  margin-top: 8px;
}

.degraded-hint {
  margin-top: 8px;
  font-size: 12px;
  color: #925b0a;
}

.composer-wrap {
  padding: 14px 22px 16px;
  background: #ffffff;
  border-top: 1px solid #efefe9;
}

.input-bar {
  max-width: 860px;
  margin: 0 auto;
  display: flex;
  gap: 10px;
  align-items: center;
}

@media (max-width: 720px) {
  .conv-sidebar {
    position: absolute;
    inset: 0 auto 0 0;
    z-index: 20;
    width: 248px;
    box-shadow: 4px 0 18px rgba(0, 0, 0, 0.08);
  }
  .chat-shell { position: relative; }
  .prompt-grid { grid-template-columns: 1fr; }
  .chat-list { padding: 14px; }
  .composer-wrap { padding: 12px 14px; }
}
</style>
