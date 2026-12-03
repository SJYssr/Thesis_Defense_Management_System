import { reactive } from 'vue'
import type { PageResult } from '@/types/api'
import { usePagedList } from './usePagedList'

type ReviewLoader = (params: Record<string, unknown>, signal?: AbortSignal) => Promise<{ data: PageResult<any> }>

export function useReviewList(loader: ReviewLoader) {
  const query = reactive({ keyword: '', status: '', dates: [] as string[] })
  let applied: Record<string, unknown> = {}
  const list = usePagedList(loader, () => applied, 10)
  function search() {
    applied = {
      keyword: query.keyword.trim() || undefined,
      status: query.status || undefined,
      date_from: query.dates?.[0] || undefined,
      date_to: query.dates?.[1] || undefined,
    }
    return list.search()
  }
  function reset() {
    Object.assign(query, { keyword: '', status: '', dates: [] })
    return search()
  }
  return { ...list, query, search, reset }
}
