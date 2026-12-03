import { onScopeDispose, ref, shallowRef, watch } from 'vue'

/** 弹窗只呈现本次打开的记录，离开弹窗即取消在途读取。 */
export function useReviewDetail<T>(fetchDetail: (id: number, signal: AbortSignal) => Promise<T>) {
  const visible = ref(false)
  const detail = shallowRef<T | null>(null)
  const failed = ref(false)
  let active: AbortController | undefined
  let recordId: number

  function cancel() {
    active?.abort()
    active = undefined
  }
  watch(visible, open => { if (!open) cancel() }, { flush: 'sync' })
  onScopeDispose(cancel)

  async function open(id: number) {
    cancel()
    const controller = new AbortController()
    active = controller
    recordId = id
    detail.value = null
    failed.value = false
    visible.value = true
    try {
      const data = await fetchDetail(id, controller.signal)
      if (!controller.signal.aborted) detail.value = data
    } catch {
      if (!controller.signal.aborted) failed.value = true
    } finally {
      if (active === controller) active = undefined
    }
  }

  return { visible, detail, failed, open, retry: () => open(recordId) }
}
