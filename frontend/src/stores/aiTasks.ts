import { computed, reactive, ref } from 'vue'
import { defineStore } from 'pinia'
import { ElNotification } from 'element-plus'
import { SESSION_EXPIRED_MESSAGE, authorizedFetch } from '@/api/sse'
import { aiApi } from '@/api/common'
import type {
  AiChatStep,
  AiCitationSource,
  AiCitationsPayload,
  SuperAgentCapabilities,
} from '@/types/api'

export interface AiConversationSummary {
  id: number
  title: string
  type: string
  message_count: number
  created_at: string | null
  updated_at: string | null
}

export interface ChatMessage {
  createdAt?: string
  role: 'user' | 'assistant'
  content: string
  /** 旧单轮路径: meta 事件里的 chunk 引用(保持原样显示, 不与 citations 重复) */
  sources?: AiCitationSource[]
  streaming?: boolean
  /** Super-Agent 路由出的主专家标签 */
  specialistLabel?: string
  /** Agent 多步路径: step 事件按到达顺序累积; 为空表示后端走了单轮, 不渲染思考区块 */
  steps: AiChatStep[]
  /** citations 事件; checked=false 表示核验没跑, 此时不显示重写/移除提示 */
  citations: AiCitationsPayload | null
  /** 降级可能由生成中断、拒绝部分断言或检索重试触发，核验情况另读 citations。 */
  degraded: boolean
  /** el-collapse 的展开项: 默认空数组 = 默认折叠 */
  openSteps: string[]
}

export interface ProgressTaskState {
  studentId: number
  studentName: string
  streaming: boolean
  stageText: string
  automatic: boolean
  received: number
  finishedAt: number
  snapshot: any
  data: any
  time: string
  error: string
}

export interface BackgroundTaskItem {
  id: string
  kind: 'chat' | 'progress'
  title: string
  status: 'running' | 'done' | 'error'
  detail: string
  path: string
  studentId?: number
}

function nowShort(): string {
  return new Date().toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

async function consumeSseResponse(
  resp: Response,
  onEvent: (eventType: string, data: any) => void,
): Promise<void> {
  if (!resp.ok || !resp.body) {
    const errBody = await resp.json().catch(() => null)
    const msg =
      (errBody && typeof errBody.message === 'string' && errBody.message) ||
      `HTTP ${resp.status}`
    throw new Error(msg)
  }
  const reader = resp.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let pendingText = ''
  let pendingCharacters = 0
  let previewTimer: ReturnType<typeof setTimeout> | undefined

  function flushText() {
    clearTimeout(previewTimer)
    previewTimer = undefined
    if (pendingCharacters) onEvent('delta', { characters: pendingCharacters })
    if (pendingText) onEvent('delta', pendingText)
    pendingText = ''
    pendingCharacters = 0
  }

  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const normalized = buffer.replace(/\r\n/g, '\n')
      const events = normalized.split('\n\n')
      buffer = events.pop() || ''
      for (const evt of events) {
        const lines = evt.split('\n')
        let eventType = ''
        let dataStr = ''
        for (const line of lines) {
          if (line.startsWith('event:')) eventType = line.slice(6).trim()
          else if (line.startsWith('data:')) dataStr += line.slice(5).trim()
        }
        if (!eventType) continue
        let data: any
        try {
          data = JSON.parse(dataStr)
        } catch {
          continue
        }
        if (eventType === 'delta') {
          if (Number.isSafeInteger(data?.characters) && data.characters > 0) pendingCharacters += data.characters
          else pendingText += typeof data === 'string' ? data : String(data?.content ?? '')
          // 合并短时间内的多个网络分片，避免长回答每收到一个词就重新解析整段 Markdown。
          previewTimer ??= setTimeout(flushText, 50)
        } else {
          flushText()
          onEvent(eventType, data)
        }
      }
    }
  } finally {
    flushText()
    reader.releaseLock()
  }
}

export const useAiTasksStore = defineStore('aiTasks', () => {
  const ownerUserId = ref<number | null>(null)
  const currentRoutePath = ref<string>('')

  // ---------- 1. Super-Agent / Agent-RAG 对话 ----------
  const chat = reactive({
    messages: [] as ChatMessage[],
    conversations: [] as AiConversationSummary[],
    activeConversationId: null as number | null,
    conversationsLoading: false,
    messagesLoading: false,
    sending: false,
    agentEnabled: true,
    capabilities: null as SuperAgentCapabilities | null,
    routePath: '/student/ai-chat',
    lastQuestion: '',
    reviewDraft: '',
    draft: '',
    announcementDraft: null as { title: string; content: string } | null,
    historyError: false,
    newConversation: false,
    completedUnread: false,
  })
  let chatAbort: AbortController | null = null
  // 切换账号、新建会话和快速切换历史记录时，过期响应不得覆盖当前页面。
  let ownerVersion = 0
  let listVersion = 0
  let selectionVersion = 0
  let requestedConversation: number | null = null

  // ---------- 2. 教师 AI 进度分析（按学生 ID 独立持久化，互不取消） ----------
  const progressTasks = reactive<Record<number, ProgressTaskState>>({})
  const selectedProgressStudentId = ref<number | undefined>(undefined)
  const progressAborts = new Map<number, AbortController>()
  const progressCompletedUnread = reactive<Record<number, boolean>>({})

  function setCurrentRoute(path: string) {
    currentRoutePath.value = path
    if (path === chat.routePath) chat.completedUnread = false
    if (path === '/teacher/ai-progress') {
      for (const key of Object.keys(progressCompletedUnread)) {
        delete progressCompletedUnread[Number(key)]
      }
    }
  }

  function stopChatStream() {
    chatAbort?.abort()
  }

  function stopProgressStream(studentId: number) {
    const ctrl = progressAborts.get(studentId)
    if (!ctrl) return
    progressAborts.delete(studentId)
    ctrl.abort()
    const task = progressTasks[studentId]
    task.streaming = false
    task.stageText = '已手动停止分析'
  }

  function clearAll() {
    ownerVersion++
    listVersion++
    selectionVersion++
    requestedConversation = null
    stopChatStream()
    chatAbort = null
    for (const ctrl of progressAborts.values()) ctrl.abort()
    progressAborts.clear()

    chat.messages = []
    chat.conversations = []
    chat.activeConversationId = null
    chat.conversationsLoading = false
    chat.messagesLoading = false
    chat.sending = false
    chat.capabilities = null
    chat.reviewDraft = ''
    chat.draft = ''
    chat.announcementDraft = null
    chat.historyError = false
    chat.newConversation = false
    chat.agentEnabled = true
    chat.lastQuestion = ''
    chat.completedUnread = false

    for (const key of Object.keys(progressTasks)) {
      delete progressTasks[Number(key)]
    }
    for (const key of Object.keys(progressCompletedUnread)) {
      delete progressCompletedUnread[Number(key)]
    }
    selectedProgressStudentId.value = undefined
  }

  /** 切换账号或退出登录时自动中止并清理上一个用户的后台流式任务 */
  function syncOwner(userId: number | null | undefined) {
    const nextId = userId ?? null
    if (ownerUserId.value !== nextId) {
      clearAll()
      ownerUserId.value = nextId
    }
  }

  async function loadConversations() {
    const version = ++listVersion
    chat.conversationsLoading = true
    try {
      const res: any = await aiApi.listConversations()
      if (version !== listVersion) return
      chat.historyError = false
      chat.conversations = Array.isArray(res?.data) ? res.data : []
    } catch {
      if (version === listVersion) chat.historyError = true
    } finally {
      if (version === listVersion) chat.conversationsLoading = false
    }
  }

  async function selectConversation(id: number) {
    if (chat.sending) return
    const version = ++selectionVersion
    requestedConversation = id
    chat.messagesLoading = true
    try {
      const res: any = await aiApi.conversationMessages(id)
      if (version !== selectionVersion) return
      chat.activeConversationId = id
      chat.newConversation = false
      chat.draft = ''
      const rawMsgs = Array.isArray(res?.data?.messages) ? res.data.messages : []
      chat.messages = rawMsgs.map((m: any) => ({
        role: m.role === 'user' ? 'user' : 'assistant',
        content: String(m.content || ''),
        createdAt: m.created_at,
        sources: Array.isArray(m.sources) ? m.sources : undefined,
        streaming: false,
        specialistLabel: typeof m.specialist_label === 'string' ? m.specialist_label : undefined,
        steps: Array.isArray(m.steps) ? m.steps : [],
        citations: m.citations && typeof m.citations === 'object' ? m.citations : null,
        degraded: Boolean(m.degraded),
        openSteps: [],
      }))
    } catch (error) {
      if (version === selectionVersion) throw error
    } finally {
      if (version === selectionVersion) {
        requestedConversation = null
        chat.messagesLoading = false
      }
    }
  }

  function startNewConversation() {
    if (chat.sending) return
    selectionVersion++
    requestedConversation = null
    chat.messagesLoading = false
    chat.newConversation = true
    chat.draft = ''
    chat.activeConversationId = null
    chat.messages = []
    chat.lastQuestion = ''
  }

  async function renameConversation(id: number, title: string) {
    const clean = title.trim()
    if (!clean) return
    const owner = ownerVersion
    const res: any = await aiApi.renameConversation(id, clean)
    if (owner !== ownerVersion) return
    const updated = res?.data
    const idx = chat.conversations.findIndex((c) => c.id === id)
    if (idx >= 0 && updated) {
      chat.conversations[idx] = { ...chat.conversations[idx], ...updated }
      if (chat.conversationsLoading) void loadConversations()
    } else {
      await loadConversations()
    }
  }

  async function deleteConversation(id: number) {
    if (chat.sending && chat.activeConversationId === id) return
    const owner = ownerVersion
    await aiApi.deleteConversation(id)
    if (owner !== ownerVersion) return
    chat.conversations = chat.conversations.filter((c) => c.id !== id)
    if (requestedConversation === id) {
      selectionVersion++
      requestedConversation = null
      chat.messagesLoading = false
    }
    if (chat.activeConversationId === id) startNewConversation()
    if (chat.conversationsLoading) void loadConversations()
  }

  // ---------- 对话流式执行（跨页面不取消） ----------
  function beginChatStream(opts: {
    question: string
    routePath: string
    assistantMsg: ChatMessage
    fetchResponse: (signal: AbortSignal) => Promise<Response>
    onEvent: (msg: ChatMessage, eventType: string, data: any) => void
  }) {
    stopChatStream()
    const controller = new AbortController()
    chatAbort = controller
    chat.sending = true
    chat.newConversation = false
    chat.routePath = opts.routePath
    chat.lastQuestion = opts.question
    chat.completedUnread = false

    const target = opts.assistantMsg
    void (async () => {
      try {
        const resp = await opts.fetchResponse(controller.signal)
        await consumeSseResponse(resp, (ev, data) => {
          if (chatAbort !== controller || controller.signal.aborted) return
          if (ev === 'conversation' && data && typeof data === 'object' && data.id) {
            const cid = Number(data.id)
            chat.activeConversationId = cid
            if (!chat.conversations.some((c) => c.id === cid)) {
              chat.conversations.unshift({
                id: cid,
                title: String(data.title || opts.question.slice(0, 28) || '新对话'),
                type: 'QA',
                message_count: 1,
                created_at: new Date().toISOString(),
                updated_at: new Date().toISOString(),
              })
            }
          }
          opts.onEvent(target, ev, data)
        })
        target.streaming = false
        if (chatAbort !== controller || controller.signal.aborted) return
        if (currentRoutePath.value !== opts.routePath) {
          chat.completedUnread = true
          ElNotification({
            title: 'AI 对话回复已完成',
            message: `「${opts.question.slice(0, 24)}${opts.question.length > 24 ? '…' : ''}」已在后台生成完毕`,
            type: 'success',
            duration: 3500,
          })
        }
      } catch (e: any) {
        if (e?.name === 'AbortError') {
          if (!target.content) target.content = '（已停止生成）'
          target.streaming = false
          return
        }
        target.content +=
          e?.message === SESSION_EXPIRED_MESSAGE
            ? `\n\n> ⚠️ ${SESSION_EXPIRED_MESSAGE}`
            : `\n\n> ⚠️ 请求失败: ${e?.message || '网络异常'}`
        target.streaming = false
      } finally {
        if (chatAbort === controller) {
          chatAbort = null
          chat.sending = false
          void loadConversations()
        }
      }
    })()
  }

  // ---------- 教师 AI 进度分析流式执行（按学生独立、跨页面不取消） ----------
  function ensureProgressTask(studentId: number, studentName?: string): ProgressTaskState {
    if (!progressTasks[studentId]) {
      progressTasks[studentId] = {
        studentId,
        studentName: studentName || `学生 #${studentId}`,
        streaming: false,
        stageText: '',
        automatic: false,
        received: 0,
        finishedAt: 0,
        snapshot: null,
        data: null,
        time: '',
        error: '',
      }
    } else if (studentName) {
      progressTasks[studentId].studentName = studentName
    }
    return progressTasks[studentId]
  }

  function startProgressStream(studentId: number, studentName?: string, automatic = false) {
    const task = ensureProgressTask(studentId, studentName)
    if (task.streaming) return

    const controller = new AbortController()
    progressAborts.set(studentId, controller)
    task.streaming = true
    task.stageText = '正在核对规则引擎进度与阶段材料…'
    task.automatic = automatic
    task.received = 0
    task.finishedAt = 0
    task.snapshot = null
    task.data = null
    task.time = ''
    task.error = ''
    delete progressCompletedUnread[studentId]

    void (async () => {
      try {
        const resp = await authorizedFetch(`/api/v1/ai/progress/student/${studentId}/analyse/stream`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          signal: controller.signal,
        })
        let result: ProgressTaskState['data'] = null
        let completed = false
        await consumeSseResponse(resp, (ev, data) => {
          if (progressAborts.get(studentId) !== controller || controller.signal.aborted) return
          if (ev === 'stage' && data && typeof data === 'object') {
            task.stageText = String(data.message || '')
          } else if (ev === 'snapshot' && data && typeof data === 'object') {
            task.snapshot = data
          } else if (ev === 'delta') {
            task.received += Number.isSafeInteger(data?.characters) ? data.characters
              : typeof data === 'string' ? data.length : String(data?.content ?? '').length
          } else if (ev === 'result' && data && typeof data === 'object') {
            result = data
          } else if (ev === 'done') {
            completed = data?.status === 'SUCCESS'
          } else if (ev === 'error') {
            task.error = typeof data === 'string' ? data : String(data?.message ?? 'AI 进度分析失败')
          }
        })
        if (progressAborts.get(studentId) !== controller || controller.signal.aborted) return
        if (task.error) return
        if (!result || !completed) {
          task.error = '分析中断，未收到完整结果，请重试'
          return
        }
        if (result.rule_snapshot?.student_id != null && result.rule_snapshot.student_id !== studentId) {
          task.error = '分析对象已变化，请重新核对学生'
          return
        }
        task.finishedAt = Date.now()
        task.data = result
        task.time = nowShort()
        if (!automatic && currentRoutePath.value !== '/teacher/ai-progress' && currentRoutePath.value !== '/teacher/students') {
          progressCompletedUnread[studentId] = true
          ElNotification({
            title: 'AI 进度分析已完成',
            message: `${task.studentName} 的进度分析已在后台完成`,
            type: 'success',
            duration: 4000,
          })
        }
      } catch (e: any) {
        if (progressAborts.get(studentId) !== controller) return
        if (e?.name === 'AbortError') {
          task.stageText = '已手动停止分析'
          return
        }
        task.error = e?.message || 'AI 进度分析失败，请稍后重试'
      } finally {
        if (progressAborts.get(studentId) === controller) {
          progressAborts.delete(studentId)
          task.streaming = false
        }
      }
    })()
  }

  // ---------- 顶栏聚合后台任务视图 ----------
  const backgroundTasks = computed<BackgroundTaskItem[]>(() => {
    const items: BackgroundTaskItem[] = []
    if (chat.sending || chat.completedUnread) {
      const q = chat.lastQuestion || 'Super-Agent 智能问答'
      items.push({
        id: 'chat',
        kind: 'chat',
        title: `Super-Agent 问答`,
        status: chat.sending ? 'running' : 'done',
        detail: chat.sending
          ? `正在流式输出：${q.slice(0, 24)}${q.length > 24 ? '…' : ''}`
          : `已完成回复：${q.slice(0, 24)}${q.length > 24 ? '…' : ''}`,
        path: chat.routePath,
      })
    }
    for (const task of Object.values(progressTasks)) {
      if (!task.automatic && (task.streaming || progressCompletedUnread[task.studentId])) {
        items.push({
          id: `progress-${task.studentId}`,
          kind: 'progress',
          title: `AI 进度分析 · ${task.studentName}`,
          status: task.streaming ? 'running' : task.error ? 'error' : 'done',
          detail: task.streaming
            ? (task.stageText || '正在后台流式分析…')
            : (task.error || '分析结论已生成，点击查看'),
          path: '/teacher/ai-progress',
          studentId: task.studentId,
        })
      }
    }
    return items
  })

  const runningCount = computed(() =>
    backgroundTasks.value.filter((t) => t.status === 'running').length,
  )

  return {
    chat,
    progressTasks,
    selectedProgressStudentId,
    backgroundTasks,
    runningCount,
    setCurrentRoute,
    syncOwner,
    clearAll,
    loadConversations,
    selectConversation,
    startNewConversation,
    renameConversation,
    deleteConversation,
    beginChatStream,
    stopChatStream,
    startProgressStream,
    stopProgressStream,
  }
})
