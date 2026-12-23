import { computed, onScopeDispose, reactive, shallowRef } from 'vue'
import type { PageResult } from '@/types/api'
import { useWorkflowRefresh } from './useWorkflowRefresh'
import { usePagedList } from './usePagedList'

interface ReviewSummary { all: number; by_status: Record<string, number> }
type ReviewPage = PageResult<any> & { summary?: ReviewSummary }
type ReviewLoader = (params: Record<string, unknown>, signal?: AbortSignal) => Promise<{ data: ReviewPage }>

export function useReviewList(loader: ReviewLoader, busy: () => boolean, initialSize = 10) {
  const query = reactive({ keyword: '', status: '', dates: [] as string[] })
  const summary = shallowRef<ReviewSummary>()
  const counts = computed(() => {
    const data = summary.value
    const by = data?.by_status || {}
    return {
      all: data?.all ?? null,
      confirmed: data ? by.CONFIRMED || 0 : null,
      approved: data ? by.APPROVED || 0 : null,
      pending: data ? (by.SUBMITTED || 0) + (by.PENDING || 0) + (by.PENDING_FEEDBACK || 0) : null,
      rejected: data ? (by.REJECTED || 0) + (by.RESUBMIT_REQUIRED || 0) : null,
      resubmit: data ? by.RESUBMIT_REQUIRED || 0 : null,
    }
  })
  let applied: Record<string, unknown> = {}
  const list = usePagedList(loader, () => ({ ...applied, include_summary: true, pending_first: true }),
    initialSize, (data: ReviewPage) => { summary.value = data.summary })
  const deferred = useWorkflowRefresh(refresh, busy)
  let timer: ReturnType<typeof setTimeout> | undefined

  function search() {
    clearTimeout(timer)
    deferred.value = false
    applied = {
      keyword: query.keyword.trim() || undefined,
      status: query.status || undefined,
      date_from: query.dates?.[0] || undefined,
      date_to: query.dates?.[1] || undefined,
    }
    return list.search()
  }
  function keywordChanged() {
    clearTimeout(timer)
    timer = setTimeout(() => { void search().catch(() => {}) }, 350)
  }
  function chooseStatus(status: string) {
    query.status = status
    return search()
  }
  function reset() {
    Object.assign(query, { keyword: '', status: '', dates: [] })
    return search()
  }
  async function refresh() {
    deferred.value = false
    const page = list.page.value
    await list.reload()
    const last = Math.max(1, Math.ceil(list.total.value / list.pageSize.value))
    if (page > last && page === list.page.value && !list.loading.value && !list.rows.value.length) {
      list.page.value = last
      await list.load()
    }
  }
  onScopeDispose(() => clearTimeout(timer))
  return { ...list, query, counts, search, keywordChanged, chooseStatus, reset, refresh, deferred }
}

/** 批量确认只在原列表仍生效时执行，取消对话框不提交。 */
export function useReviewBatch(list: ReturnType<typeof useReviewList>,
  execute: (approve: boolean, isCurrent: () => boolean) => Promise<void>) {
  const batching = shallowRef(false)
  let active = true
  onScopeDispose(() => { active = false })
  async function onBatch(approve: boolean) {
    if (!active || batching.value || list.loading.value) return
    const rows = list.rows.value
    batching.value = true
    try {
      await execute(approve, () => active && !list.loading.value && rows === list.rows.value)
    } catch (error) {
      if (error !== 'cancel' && error !== 'close') throw error
    } finally {
      batching.value = false
    }
  }
  return { batching, onBatch }
}
