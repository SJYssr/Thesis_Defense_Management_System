import { computed, onScopeDispose, reactive, ref, shallowRef, watch } from 'vue'
import type { PageResult } from '@/types/api'
import { workflowRevision } from '@/stores/app'
import { usePagedList } from './usePagedList'

interface ReviewSummary { all: number; by_status: Record<string, number> }
type ReviewPage = PageResult<any> & { summary?: ReviewSummary }
type ReviewLoader = (params: Record<string, unknown>, signal?: AbortSignal) => Promise<{ data: ReviewPage }>

/** 复用通知轮询。正在写评语或勾选记录时先保留现场，结束后合并刷新。 */
export function useReviewUpdates(refresh: () => Promise<unknown>, busy: () => boolean) {
  const deferred = ref(false)
  watch(workflowRevision, () => { deferred.value = true })
  watch(() => deferred.value && !busy(), ready => {
    if (!ready) return
    deferred.value = false
    void refresh().catch(() => { /* 请求层提示失败，不清空已显示的列表 */ })
  })
  return deferred
}

export function useReviewList(loader: ReviewLoader, busy: () => boolean, initialSize = 10) {
  const query = reactive({ keyword: '', status: '', dates: [] as string[] })
  const summary = shallowRef<ReviewSummary>()
  const counts = computed(() => {
    const data = summary.value
    const by = data?.by_status || {}
    return {
      all: data?.all ?? null,
      approved: data ? by.APPROVED || 0 : null,
      pending: data ? (by.SUBMITTED || 0) + (by.PENDING || 0) + (by.PENDING_FEEDBACK || 0) : null,
      rejected: data ? (by.REJECTED || 0) + (by.RESUBMIT_REQUIRED || 0) : null,
      resubmit: data ? by.RESUBMIT_REQUIRED || 0 : null,
    }
  })
  let applied: Record<string, unknown> = {}
  const list = usePagedList(loader, () => ({ ...applied, include_summary: true, pending_first: true }),
    initialSize, (data: ReviewPage) => { summary.value = data.summary })
  const deferred = useReviewUpdates(refresh, busy)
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
