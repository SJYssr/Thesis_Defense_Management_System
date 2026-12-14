import { progressApi } from '@/api/business'

/** 图表与选人器只拉取名单。分页取齐本学年指导学生，防止第 101 位起被静默遗漏。 */
export async function loadProgressRoster(signal: AbortSignal) {
  const byId = new Map<number, any>()
  for (let page = 1; !signal.aborted; page++) {
    const { data } = await progressApi.teacherStudents({ page, page_size: 100, compact: true }, signal)
    if (signal.aborted) break
    for (const row of data.items) byId.set(row.student_id, row)
    if (!data.items.length || page * data.page_size >= data.total) break
  }
  return [...byId.values()]
}
