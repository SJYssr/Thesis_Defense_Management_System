import { computed, reactive, ref } from 'vue'
import { defineStore } from 'pinia'
import { ElNotification } from 'element-plus'
import { SESSION_EXPIRED_MESSAGE, authorizedFetch } from '@/api/sse'
import type {
  AiChatStep,
  AiCitationSource,
  AiCitationsPayload,
  SuperAgentCapabilities,
} from '@/types/api'

export interface ChatMessage {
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
  /** done.degraded === true: 降级作答(未经过多步检索) */
  degraded: boolean
  /** el-collapse 的展开项: 默认空数组 = 默认折叠 */
  openSteps: string[]
}

export interface PptTaskState {
  outline: any
  selectedPage: number
  streaming: boolean
  stageText: string
  streamPreview: string
  error: string
  updatedAt: string
  hydratedUserId: number | null
}

export interface ProgressTaskState {
  studentId: number
  studentName: string
  streaming: boolean
  stageText: string
  streamPreview: string
  snapshot: any
  data: any
  time: string
  error: string
}

export interface BackgroundTaskItem {
  id: string
  kind: 'chat' | 'ppt' | 'progress'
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
  let previewTimer: ReturnType<typeof setTimeout> | undefined

  function flushText() {
    clearTimeout(previewTimer)
    previewTimer = undefined
    if (!pendingText) return
    onEvent('delta', pendingText)
    pendingText = ''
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
          pendingText += typeof data === 'string' ? data : String(data?.content ?? '')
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
    sending: false,
    agentEnabled: true,
    capabilities: null as SuperAgentCapabilities | null,
    routePath: '/student/ai-chat',
    lastQuestion: '',
    completedUnread: false,
  })
  let chatAbort: AbortController | null = null

  // ---------- 2. PPT 大纲流式生成 ----------
  const ppt = reactive<PptTaskState>({
    outline: null,
    selectedPage: 0,
    streaming: false,
    stageText: '',
    streamPreview: '',
    error: '',
    updatedAt: '',
    hydratedUserId: null,
  })
  let pptAbort: AbortController | null = null
  const pptCompletedUnread = ref(false)

  // ---------- 3. 教师 AI 进度分析（按学生 ID 独立持久化，互不取消） ----------
  const progressTasks = reactive<Record<number, ProgressTaskState>>({})
  const selectedProgressStudentId = ref<number | undefined>(undefined)
  const progressAborts = new Map<number, AbortController>()
  const progressCompletedUnread = reactive<Record<number, boolean>>({})

  function setCurrentRoute(path: string) {
    currentRoutePath.value = path
    if (path === chat.routePath) chat.completedUnread = false
    if (path === '/student/ai-ppt') pptCompletedUnread.value = false
    if (path === '/teacher/ai-progress') {
      for (const key of Object.keys(progressCompletedUnread)) {
        delete progressCompletedUnread[Number(key)]
      }
    }
  }

  function stopChatStream() {
    chatAbort?.abort()
  }

  function stopPptStream() {
    pptAbort?.abort()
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
    stopChatStream()
    stopPptStream()
    chatAbort = null
    pptAbort = null
    for (const ctrl of progressAborts.values()) ctrl.abort()
    progressAborts.clear()

    chat.messages = []
    chat.sending = false
    chat.capabilities = null
    chat.lastQuestion = ''
    chat.completedUnread = false

    ppt.outline = null
    ppt.selectedPage = 0
    ppt.streaming = false
    ppt.stageText = ''
    ppt.streamPreview = ''
    ppt.error = ''
    ppt.updatedAt = ''
    ppt.hydratedUserId = null
    pptCompletedUnread.value = false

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
    chat.routePath = opts.routePath
    chat.lastQuestion = opts.question
    chat.completedUnread = false

    const target = opts.assistantMsg
    void (async () => {
      try {
        const resp = await opts.fetchResponse(controller.signal)
        await consumeSseResponse(resp, (ev, data) => {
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
        }
      }
    })()
  }

  // ---------- PPT 大纲流式执行（跨页面不取消） ----------
  function hydratePpt(userId?: number | null) {
    if (!userId || ppt.hydratedUserId === userId) return
    ppt.hydratedUserId = userId
    if (ppt.outline) return
    try {
      const saved = JSON.parse(sessionStorage.getItem(`defense-ppt-${userId}`) || 'null')
      if (saved) ppt.outline = saved
    } catch {
      /* ignore stale draft */
    }
  }

  function startPptStream(userId?: number | null) {
    if (ppt.streaming) return
    stopPptStream()
    const controller = new AbortController()
    pptAbort = controller
    ppt.streaming = true
    ppt.stageText = '正在连接 AI 服务并检索论文材料…'
    ppt.streamPreview = ''
    ppt.error = ''
    pptCompletedUnread.value = false

    void (async () => {
      try {
        const resp = await authorizedFetch('/api/v1/ai/ppt-outline/stream', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          signal: controller.signal,
        })
        await consumeSseResponse(resp, (ev, data) => {
          if (pptAbort !== controller) return
          if (ev === 'stage' && data && typeof data === 'object') {
            ppt.stageText = String(data.message || '')
          } else if (ev === 'delta') {
            ppt.streamPreview += typeof data === 'string' ? data : String(data?.content ?? '')
          } else if (ev === 'result' && data && typeof data === 'object') {
            ppt.outline = data
            ppt.selectedPage = 0
            ppt.updatedAt = nowShort()
            if (userId) {
              try {
                sessionStorage.setItem(`defense-ppt-${userId}`, JSON.stringify(data))
              } catch {
                /* ignore quota error */
              }
            }
          } else if (ev === 'error') {
            ppt.error = typeof data === 'string' ? data : String(data?.message ?? 'PPT 大纲生成失败')
          }
        })
        if (pptAbort !== controller || controller.signal.aborted) return
        if (!ppt.error && currentRoutePath.value !== '/student/ai-ppt') {
          pptCompletedUnread.value = true
          ElNotification({
            title: 'AI 答辩 PPT 大纲已生成',
            message: '后台生成已完成，可随时切回「PPT 大纲」查看或导出 PPTX',
            type: 'success',
            duration: 4000,
          })
        }
      } catch (e: any) {
        if (pptAbort !== controller) return
        if (e?.name === 'AbortError') {
          ppt.stageText = '已手动停止生成'
          return
        }
        ppt.error = e?.message || 'PPT 大纲生成失败，请稍后重试'
      } finally {
        if (pptAbort === controller) {
          pptAbort = null
          ppt.streaming = false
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
        streamPreview: '',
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

  function startProgressStream(studentId: number, studentName?: string) {
    const task = ensureProgressTask(studentId, studentName)
    if (task.streaming) return

    const controller = new AbortController()
    progressAborts.set(studentId, controller)
    task.streaming = true
    task.stageText = '正在核对规则引擎进度与阶段材料…'
    task.streamPreview = ''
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
            task.streamPreview += typeof data === 'string' ? data : String(data?.content ?? '')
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
        task.data = result
        task.time = nowShort()
        if (currentRoutePath.value !== '/teacher/ai-progress') {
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
    if (ppt.streaming || pptCompletedUnread.value) {
      items.push({
        id: 'ppt',
        kind: 'ppt',
        title: 'AI 答辩 PPT 大纲',
        status: ppt.streaming ? 'running' : ppt.error ? 'error' : 'done',
        detail: ppt.streaming
          ? (ppt.stageText || '正在后台流式生成大纲…')
          : (ppt.error || '大纲已生成，点击查看'),
        path: '/student/ai-ppt',
      })
    }
    for (const task of Object.values(progressTasks)) {
      if (task.streaming || progressCompletedUnread[task.studentId]) {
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
    ppt,
    progressTasks,
    selectedProgressStudentId,
    backgroundTasks,
    runningCount,
    setCurrentRoute,
    syncOwner,
    clearAll,
    beginChatStream,
    stopChatStream,
    hydratePpt,
    startPptStream,
    stopPptStream,
    startProgressStream,
    stopProgressStream,
  }
})
