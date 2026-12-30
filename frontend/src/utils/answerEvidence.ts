import type { ChatMessage } from '@/stores/aiTasks'
import { formatDateTime } from './datetime.ts'

/** 文档类型中文名(与后端 AIDocumentType 枚举一一对应; AiChat 引用来源展示用) */
export const DOCUMENT_TYPE_CN: Record<string, string> = {
  THESIS: '论文', OPENING_REPORT: '开题报告', MIDTERM_REPORT: '中期报告', FINAL_REPORT: '终期报告',
  TOPIC: '题目信息', TEACHER_COMMENT: '教师评语', DEFENSE_RULE: '答辩规范', REFERENCE: '参考资料',
}

export function documentTypeLabel(type?: string | null): string {
  const key = String(type ?? '').trim()
  if (!key) return '校内材料'
  return DOCUMENT_TYPE_CN[key] ?? key
}

export type EvidenceMessage = Pick<ChatMessage, 'content' | 'citations' | 'sources' | 'degraded'>
export type AnswerPart = { text: string; index?: number }

/** 服务端的编号贯穿正文、原文、历史记录、复制与导出。不得按当前数组位置重编号。 */
export function evidenceRows(message: EvidenceMessage) {
  const citations = message.citations
  const sources = citations?.faithfulness || citations?.sources?.length ? citations?.sources : message.sources
  const seen = new Set<number>()
  return (Array.isArray(sources) ? sources : []).flatMap((source, position) => {
    if (!source || typeof source !== 'object') return []
    const index = Number(source.index ?? source.ref ?? (citations?.faithfulness ? 0 : position + 1))
    if (!Number.isSafeInteger(index) || index <= 0 || seen.has(index)) return []
    seen.add(index)
    const title = String(source.document_name || '').trim() || documentTypeLabel(source.document_type)
    const kind = ({ record: '业务记录', standard: '学校规范', measurement: '原件实测', document: '校内材料' })[source.kind || 'document']
    const version = source.kind === 'document' && Number.isSafeInteger(source.document_version) && Number(source.document_version) > 0
      ? '文档版本 ' + source.document_version : ''
    const location = [version, String(source.section ?? '').trim()].filter(Boolean).join(' · ')
    const queried = source.as_of ? '查询于 ' + formatDateTime(source.as_of) : ''
    const quotes = Array.isArray(source.quotes)
      ? source.quotes.filter((q): q is string => typeof q === 'string' && !!q.trim())
      : source.content ? [source.content] : []
    return [{ index, title, location, queried, kind, quotes }]
  })
}

/** 窄屏下将句末的数字、单位和紧邻的来源编号一起换行，保留原有标点和空格。 */
export function citationRuns(parts: AnswerPart[]) {
  const runs: Array<{ lead: string; tail: string; refs: { text: string; index: number }[]; end: string }> = []
  for (const part of parts) {
    let last = runs.at(-1)
    if (!part.index) {
      let text = part.text
      if (last?.refs.length && text.startsWith('。')) {
        last.end = '。'
        text = text.slice(1)
      }
      if (text) runs.push({ lead: text, tail: '', refs: [], end: '' })
      continue
    }
    if (!last || last.end || last.refs.length >= 2) {
      last = { lead: '', tail: '', refs: [], end: '' }
      runs.push(last)
    }
    if (!last.refs.length) {
      const tail = last.lead.match(/(?:[-+−]?\d{1,9}(?:[.:\-/]\d{1,4}){0,2}[ \t]?(?:[%‰]|[\u3400-\u9fffA-Za-z]{1,3})?|[\u3400-\u9fff]{1,6}|[^\s])[ \t]*$/u)
      if (tail) {
        last.tail = tail[0]
        last.lead = last.lead.slice(0, -last.tail.length)
      }
    }
    last.refs.push({ text: part.text, index: part.index })
  }
  return runs
}

export function evidenceView(message: EvidenceMessage) {
  const rows = evidenceRows(message)
  const { citations: info, content } = message
  const available = new Set(rows.map(r => r.index))
  const parts: AnswerPart[] = []
  const markers: number[] = []
  let offset = 0
  for (const match of content.matchAll(/\[(\d{1,8})\]/g)) {
    const index = Number(match[1])
    markers.push(index)
    if (!available.has(index)) continue
    if (offset < match.index) parts.push({ text: content.slice(offset, match.index) })
    parts.push({ text: match[0], index })
    offset = match.index + match[0].length
  }
  if (offset < content.length) parts.push({ text: content.slice(offset) })
  const checks = info?.checks
  const complete = info?.checked && rows.length && rows.every(r => r.quotes.length && markers.includes(r.index))
    && Array.isArray(checks) && info.supported === markers.length && checks.length === markers.length
    && checks.every((c, i) => c?.source === markers[i] && available.has(c.source)
      && ['literal', 'reviewed', 'excerpt'].includes(c.method))
    && (info.faithfulness !== 'verified' || content.split('\n\n').every(line => /\[\d+\]。$/.test(line)))
  const state = info?.faithfulness
  // 对旧版只有 checked 的编号检查，以及传输中断导致的正文不完整，都不显示逐句核对成功。
  let label = ''
  if (state === 'insufficient') label = info?.reason === 'internal_only' ? '仅限校内查询' : '依据不足'
  else if (complete && state === 'verified') {
    if (rows.every(r => r.kind === '业务记录')) label = '已核对记录'
    else if (rows.every(r => r.kind === '学校规范')) label = '已核对条款'
    else if (rows.some(r => r.kind === '原件实测') && rows.some(r => r.kind === '学校规范')) label = '已核对原件与条款'
    else label = checks.some(c => c.method === 'reviewed') ? '已逐句核对' : '已核对原文'
  } else if (complete && state === 'partial') label = '仅保留有依据的结论'
  else if (complete && state === 'excerpt') label = '仅展示原文'
  else if (state) label = '核对信息不完整'
  else if (info || rows.length) label = '未做逐句核对'
  else if (message.degraded) label = '未能完成全部查询'
  return { rows, parts, label, verified: Boolean(complete && state === 'verified') }
}

export function answerTopic(message: Pick<ChatMessage, 'citations' | 'specialistLabel'>) {
  if (message.citations?.sources?.some(row => row.kind === 'measurement')) return '排版分析'
  const source = message.citations?.sources?.[0]
  if (source?.kind === 'standard') return '学校规范'
  if (source?.kind === 'record') return '业务查询'
  return ({
    'Agent-RAG 知识检索专家': '材料问答',
    '毕设流程与答辩专家': '毕设流程',
    '答辩准备与诊断顾问': '答辩准备',
  } as Record<string, string>)[message.specialistLabel || ''] || message.specialistLabel || ''
}

export function answerWithEvidence(message: EvidenceMessage) {
  const { rows, label } = evidenceView(message)
  if (!label && !rows.length) return message.content
  const lines = [message.content, '', label]
  for (const row of rows) {
    lines.push('', ['[' + row.index + '] ' + row.title, row.location, row.queried].filter(Boolean).join(' · '), ...row.quotes)
  }
  return lines.join('\n')
}

/** Markdown 导出也保留纯文字，禁止把用户问题、旧消息或文档中的链接语法变成远程图片。 */
export function markdownText(value: string) {
  return value.replace(/[\\`*_{}\[\]()<>#!~|]/g, '\\$&')
}
