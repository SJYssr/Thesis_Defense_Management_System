import { onScopeDispose, ref, shallowRef } from 'vue'
import type { PageResult } from '@/types/api'

type PageLoader<T> = (params: Record<string, unknown>, signal: AbortSignal) => Promise<{ data: PageResult<T> }>

export function usePagedList<T>(
  fetchPage: PageLoader<T>, filters: () => Record<string, unknown>, initialSize: number,
  acceptPage?: (data: PageResult<T>) => void,
) {
  const page = ref(1)
  const pageSize = ref(initialSize)
  const rows = shallowRef<T[]>([])
  const total = ref(0)
  const rowOffset = ref(0)
  const loading = ref(false)
  let active: { key: string; controller: AbortController; done: Promise<void> } | undefined
  let disposed = false

  function requestPage(force: boolean) {
    if (disposed) return Promise.resolve()
    const params = { ...filters(), page: page.value, page_size: pageSize.value }
    const key = JSON.stringify(params)
    if (!force && active?.key === key) return active.done
    active?.controller.abort()
    const controller = new AbortController()
    loading.value = true
    const done = fetchPage(params, controller.signal).then(({ data }) => {
      if (controller.signal.aborted) return
      acceptPage?.(data)
      rows.value = data.items
      total.value = data.total
      rowOffset.value = (params.page - 1) * params.page_size
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) throw error
    }).finally(() => {
      if (active?.controller === controller) {
        loading.value = false
        active = undefined
      }
    })
    active = { key, controller, done }
    return done
  }

  function search() {
    page.value = 1
    return requestPage(false)
  }

  onScopeDispose(() => {
    disposed = true
    active?.controller.abort()
  })
  return { page, pageSize, rows, total, rowOffset, loading, search,
    load: () => requestPage(false), reload: () => requestPage(true) }
}
