import type { ReportFile } from '@/types/api'

export type Change = 'add' | 'remove' | 'modify'
type Operation = Change | 'equal'
type Edit = [number, number, number, number]

export interface Version {
  version_no: number
  submitted_at?: string | null
  file?: ReportFile | null
  draft?: boolean
}
export interface DocumentGroup {
  material_type: string
  label: string
  versions: (Version & { file: ReportFile })[]
}
interface Line {
  op: Operation
  text: string
  before?: string
  edits?: Edit[]
}
export interface VersionDiff {
  fields: { field: string; label: string; lines: Line[] }[]
  warning?: string | null
  truncated?: boolean
}
interface TextPart { text: string; kind?: Change }

export function collectRows(diff: VersionDiff) {
  const counts: Record<Change, number> = { add: 0, remove: 0, modify: 0 }
  const rows = diff.fields.flatMap(field => {
    // 文件名始终显示在两侧的版本栏，仅在改名时额外标记。
    if (field.field === 'file_name' && field.lines.every(line => line.op === 'equal')) return []
    let left = 0
    let right = 0
    return field.lines.map(line => {
      if (line.op !== 'equal') counts[line.op]++
      return {
        field: field.field, label: field.label, line,
        numbers: [line.op === 'add' ? null : ++left, line.op === 'remove' ? null : ++right],
      }
    })
  })
  return { rows, counts }
}

/** 后端给的是 Unicode 码点位置。只对修改行切片，保留原件里的文本和符号。 */
export function partsFor(line: Line, side: 0 | 1): TextPart[] {
  if (line.op !== 'modify' || !line.edits?.length) return [{ text: line.text }]
  const text = Array.from(side === 0 ? line.before ?? '' : line.text)
  const parts: TextPart[] = []
  let cursor = 0
  for (const [a, b, c, d] of line.edits) {
    const start = side === 0 ? a : c
    const end = side === 0 ? b : d
    if (cursor < start) parts.push({ text: text.slice(cursor, start).join('') })
    if (end > start) parts.push({
      text: text.slice(start, end).join(''),
      kind: a === b ? 'add' : c === d ? 'remove' : 'modify',
    })
    cursor = end
  }
  if (cursor < text.length) parts.push({ text: text.slice(cursor).join('') })
  return parts
}

export type Row = ReturnType<typeof collectRows>['rows'][number]

/** 同一条对齐记录在两篇文档里共用索引。只在实际包含该段落的文档中渲染它。 */
export function documentColumns(rows: Row[]) {
  return ([0, 1] as const).map(side => rows.flatMap(({ field, label, line, numbers }, index) => {
    const number = numbers[side]
    if (number == null) return []
    return [{ index, field, label, number, op: line.op, parts: partsFor(line, side) }]
  }))
}
