import type { AiHealthSnapshot } from '@/types/api'

export interface AiNotice {
  type: 'info' | 'warning'
  title: string
  paused?: boolean
  direct?: boolean
}

/** 状态提示只说明本角色能做的事。供应商和排障细节留给系统设置。 */
export function aiAvailabilityNotice(health?: AiHealthSnapshot | null, role = 'STUDENT', keyword?: boolean): AiNotice | null {
  if (!health) return null
  const llm = health.llm?.status
  const vector = health.embedding?.status
  if (llm === 'disabled' && health.llm?.provider !== 'mock') {
    return { type: 'info', paused: true, title: '学校已暂停智能问答，仍可查看历史对话。' }
  }
  const unavailable = (state?: string) => !!state && !['ok', 'disabled'].includes(state)
  const noChat = unavailable(llm)
  const noVector = unavailable(vector)
  if (!noChat && !noVector) return null
  const warning = [llm, vector].some(s => unavailable(s) && s !== 'not_configured')
  const type = warning ? 'warning' : 'info'
  const retrieval = noVector ? keyword === true ? '可按关键词查原文' : '' : '可查原文'
  if (noChat) {
    const records = role === 'STUDENT' ? '进度、正式成绩和排版条款' : '学校排版条款'
    const title = retrieval ? '当前' + retrieval + '，也可核对' + records + '。' : '当前可核对' + records + '。'
    return { type, direct: true, title: '对话模型暂不可用。' + title }
  }
  return { type, title: keyword ? '语义检索暂不可用，仍可按关键词查原文。' : '语义检索暂不可用，仍可查询校内业务记录。' }
}
