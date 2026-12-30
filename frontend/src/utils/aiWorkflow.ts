import { authorizedFetch } from '@/api/sse'

export type WorkflowAssistScene =
  | 'topic_audit'
  | 'task_book_draft'
  | 'opening_assist'
  | 'guidance_polish'
  | 'guidance_feedback'
  | 'stage_review_assist'
  | 'defense_questions'
  | 'defense_minutes_polish'
  | 'excellence_reason'
  | 'showcase_digest'

export interface StreamHandlers<T = any> {
  onStage?: (msg: string) => void
  onMeta?: (meta: any) => void
  onDelta?: (chunk: string) => void
  onResult?: (result: T) => void
  onError?: (msg: string) => void
  onDone?: (done: any) => void
  signal?: AbortSignal
}

async function consumeSse<T>(resp: Response, handlers: StreamHandlers<T>): Promise<T | null> {
  if (!resp.ok || !resp.body) {
    const errBody = await resp.json().catch(() => null)
    const msg =
      (errBody && typeof errBody.message === 'string' && errBody.message) ||
      `请求失败（HTTP ${resp.status}）`
    if (resp.status === 409 && errBody?.code === 40900) throw Object.assign(new Error(msg), { code: 'STALE_CONTEXT' })
    throw new Error(msg)
  }
  const reader = resp.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let finalResult: T | null = null
  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const blocks = buffer.replace(/\r\n/g, '\n').split('\n\n')
      buffer = blocks.pop() || ''
      for (const blk of blocks) {
        if (!blk.trim()) continue
        let ev = ''
        let dataStr = ''
        for (const line of blk.split('\n')) {
          if (line.startsWith('event:')) ev = line.slice(6).trim()
          else if (line.startsWith('data:')) dataStr += line.slice(5).trim()
        }
        if (!ev) continue
        let data: any = dataStr
        try {
          data = JSON.parse(dataStr)
        } catch { /* raw string */ }
        if (ev === 'stage') handlers.onStage?.(String(data?.message || ''))
        else if (ev === 'meta') handlers.onMeta?.(data)
        else if (ev === 'delta') handlers.onDelta?.(typeof data === 'string' ? data : String(data?.content ?? ''))
        else if (ev === 'result') {
          finalResult = data as T
          handlers.onResult?.(finalResult)
        } else if (ev === 'error') {
          handlers.onError?.(String(data?.message || 'AI 生成异常'))
          if (data?.code === 'STALE_CONTEXT') throw Object.assign(new Error('记录已变化'), { code: data.code })
        } else if (ev === 'done') {
          handlers.onDone?.(data)
        }
      }
    }
  } finally {
    reader.releaseLock()
  }
  return finalResult
}

export async function streamWorkflowAssist<T = any>(
  scene: WorkflowAssistScene,
  payload: Record<string, unknown>,
  handlers: StreamHandlers<T> = {},
): Promise<T | null> {
  const resp = await authorizedFetch('/api/v1/ai/workflow-assist/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ scene, payload }),
    signal: handlers.signal,
  })
  return consumeSse<T>(resp, handlers)
}

export interface BriefActionItem {
  title: string
  detail: string
  route: string
  cta: string
  level: 'high' | 'normal' | 'info'
}

export interface DashboardBriefResult {
  role: string
  basis?: string
  changed?: boolean
  summary: string
  actions: BriefActionItem[]
  generated_at: string
  advice?: string
  source?: 'rules' | 'mock' | 'model'
  degraded?: boolean
  cached?: boolean
}

export async function streamDashboardBrief(
  force = false,
  handlers: StreamHandlers<DashboardBriefResult> = {},
): Promise<DashboardBriefResult | null> {
  const resp = await authorizedFetch('/api/v1/ai/dashboard-brief/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ force }),
    signal: handlers.signal,
  })
  return consumeSse<DashboardBriefResult>(resp, handlers)
}

export function promptsForRoute(path: string, role: string): string[] {
  const p = (path || '').toLowerCase()
  if (role === 'ADMIN') {
    if (p.includes('defense-schedule')) {
      return [
        '统计当前学年答辩排期、缺评委场次以及待处理缓答辩数量',
        '列出目前进度严重滞后的学生名单和所属指导教师',
        '帮我起草一份面向全校的正式答辩资格核查提醒公告',
      ]
    }
    if (p.includes('score-review') || p.includes('excellence')) {
      return [
        '总结本学年换题申请、缓答辩申请与优秀论文评选的当前概况',
        '查询全校答辩归档完成率及查重率超标情况',
        '帮我检查全校任务书下发与学生签收率',
      ]
    }
    return [
      '给我一份当前学年全校毕业设计进度与高风险学生总览',
      '汇总待教务审批的换题、缓答辩、自拟题目及优秀论文推优情况',
      '检查 PostgreSQL 与 RediSearch 知识库向量索引健康状态',
    ]
  }
  if (role === 'TEACHER') {
    if (p.includes('review-workbench')) {
      return [
        '列出我作为评委的近期正式答辩场次与时间地点',
        '我名下目前有哪些待审批的缓答辩和自拟题目？',
        '总结我指导的学生当前的整体进度和滞后名单',
      ]
    }
    if (p.includes('task-books') || p.includes('guidance')) {
      return [
        '查询我名下学生任务书的下发与签收情况',
        '查看我指导学生的周报打卡与待批阅条数',
        '有哪些指导学生的查重率尚未登记或超标？',
      ]
    }
    return [
      '汇总我目前全部待审核事项（选题、阶段报告、周报与评阅）',
      '分析我指导的学生里谁最需要优先跟进？',
      '查看我名下学生的换题、缓答辩与优秀论文推优概况',
    ]
  }
  // STUDENT
  if (p.includes('opening')) {
    return [
      '对照校标 8 章开题报告规范，检查我当前开题还缺哪些关键点？',
      '开题报告里常见英文大小写和专业术语（如 JSP、HTML5、MySQL）有哪些易错点？',
      '查询我的任务书签收状态与开题截止时间',
    ]
  }
  if (p.includes('defense')) {
    return [
      '查询我的正式答辩安排、席位状态与评委评分细则',
      '结合我最近模拟答辩表现，给我 3 条最有效的临场改进建议',
      '答辩迟到、请假缓答辩或二辩的学校规范是什么？',
    ]
  }
  return [
    '查看我当前的毕业设计进度百分比和下一步最优先动作',
    '检查我的任务书、周报次数与查重率是否满足答辩资格要求',
    '结合我已上传的论文材料，总结核心创新点与可能被追问的薄弱环节',
  ]
}
