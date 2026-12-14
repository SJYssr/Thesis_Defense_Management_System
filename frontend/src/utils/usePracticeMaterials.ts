import { computed, onMounted, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { listKnowledgeMaterials } from '@/api/common'
import { currentSessionGeneration, isCurrentSession } from '@/api/session'
import type { AiDocument } from '@/types/api'

/** 只读跟踪后台索引。练习区只跟踪服务端确认的本期来源，知识准备页还展示其他私人文档。 */
export function usePracticeMaterials(scope: 'lobby' | 'knowledge', paused: () => boolean = () => false) {
  const documents = shallowRef<AiDocument[] | null>(null)
  const problem = ref(false)
  const status = computed(() => documents.value ? 'ready' : problem.value ? 'error' : 'loading')
  const ready = computed(() => documents.value?.filter(d => d.practice_eligible) ?? [])
  const pending = computed(() => documents.value?.filter(d => d.practice_state === 'PENDING').length ?? 0)
  const failed = computed(() => documents.value?.filter(d => d.practice_state === 'FAILED').length ?? 0)
  const owner = currentSessionGeneration()
  let timer: ReturnType<typeof setTimeout> | undefined
  let active: AbortController | undefined
  let disposed = false
  let attempt = 0

  function stop() {
    clearTimeout(timer)
    active?.abort()
    active = undefined
  }

  function available() {
    return !disposed && !document.hidden && !paused() && isCurrentSession(owner)
  }

  async function read() {
    if (!available() || active) return
    clearTimeout(timer)
    const request = new AbortController()
    active = request
    try {
      const items = await listKnowledgeMaterials(request.signal)
      if (request.signal.aborted || !available()) return
      documents.value = items
      problem.value = false
      const tracking = scope === 'lobby' ? pending.value > 0 : items.some(
        d => ['WAITING', 'PROCESSING', 'PARTIAL'].includes(d.index_status) || d.index_retry_at,
      )
      if (tracking) {
        // 初次上传尽快显示结果，长时间的后台补建逐步放缓到每半分钟一次。
        const delay = Math.min(30000, 2000 * 2 ** Math.min(attempt++, 4))
        timer = setTimeout(read, delay)
      } else attempt = 0
    } catch {
      if (!request.signal.aborted && available()) problem.value = true
    } finally {
      if (active === request) active = undefined
    }
  }

  function load() {
    stop()
    attempt = 0
    problem.value = false
    return read()
  }

  function resume() {
    if (!available()) return stop()
    if (!active) void load()
  }

  watch(paused, resume, { flush: 'sync' })
  onMounted(() => {
    document.addEventListener('visibilitychange', resume)
    window.addEventListener('focus', resume)
    void load()
  })
  onScopeDispose(() => {
    disposed = true
    stop()
    document.removeEventListener('visibilitychange', resume)
    window.removeEventListener('focus', resume)
  })
  return { documents, status, problem, ready, pending, failed, load }
}
