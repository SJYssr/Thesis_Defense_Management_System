import { onScopeDispose, ref, watch } from 'vue'
import { workflowRevision } from '@/stores/app'

/** 复用通知列表。暂停时合并更新，不打断编辑，也不重发业务写请求。 */
export function useWorkflowRefresh(refresh: () => Promise<unknown>, busy: () => boolean = () => false) {
  const deferred = ref(false)
  const updating = ref(false)
  let disposed = false
  onScopeDispose(() => { disposed = true })
  watch(workflowRevision, () => { deferred.value = true })
  watch(() => deferred.value && !updating.value && !busy(), async ready => {
    if (!ready || disposed) return
    deferred.value = false
    updating.value = true
    try {
      await refresh()
    } catch {
      /* 请求层提示失败，不自动重试，不清空已显示的内容。 */
    } finally { updating.value = false }
  })
  return deferred
}
