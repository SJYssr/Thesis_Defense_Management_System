import { onScopeDispose, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { currentSessionGeneration } from '@/api/session'

export function reviewRecordId(raw: unknown): number | null {
  if (typeof raw !== 'string' || !/^[1-9]\d{0,15}$/.test(raw)) return null
  const id = Number(raw)
  return Number.isSafeInteger(id) ? id : null
}

/** 只接受流程服务生成的站内路径。共用展馆的提名入口只对导师开放。 */
export function isWorkflowNoticePath(role: string, path: unknown): path is string {
  if (typeof path !== 'string' || !['STUDENT', 'TEACHER', 'ADMIN'].includes(role)) return false
  const match = /^\/(student\/[a-z0-9-]+|teacher\/[a-z0-9-]+|admin\/[a-z0-9-]+|excellence-showcase)(?:\?(review|candidate)=(\d+))?$/.exec(path)
  if (!match || (match[2] && !reviewRecordId(match[3]))) return false
  if (match[1] !== 'excellence-showcase') return match[1].startsWith(role.toLowerCase() + '/')
  return role === 'TEACHER' || (role === 'STUDENT' && match[2] !== 'candidate')
}

type PageReader = (query: Record<string, unknown>, signal: AbortSignal) =>
  Promise<{ data: { items: { id: number }[] } }>

/** 通知和待办直达。仅消费本页面的数字 ID，后端按当前登录身份重新校验归属。 */
export function useReviewTarget(
  busy: () => boolean,
  open: (row: { id: number }) => void,
  readPage?: PageReader,
  key: 'review' | 'candidate' = 'review',
) {
  const route = useRoute()
  const router = useRouter()
  const path = route.path
  let active: AbortController | null = null
  function cancel() {
    active?.abort()
    active = null
  }

  // 等待定向查询时，用户手动点开别的记录也必须立即废弃旧结果。
  watch(busy, value => { if (value) cancel() }, { flush: 'sync' })
  watch(() => route.fullPath, async fullPath => {
    cancel()
    if (route.path !== path || !(key in route.query)) return
    const id = reviewRecordId(route.query[key])
    const query = { ...route.query }
    delete query[key]
    const consume = () => {
      if (route.fullPath === fullPath) void router.replace({ path, query, hash: route.hash })
    }
    if (!id) { consume(); return }
    if (busy()) {
      ElMessage.info('请先完成当前操作，再打开其他待办。')
      consume()
      return
    }
    if (!readPage) {
      // 现有详情接口含取消机制，打开弹窗后会加载最新状态。
      open({ id })
      consume()
      return
    }
    const controller = new AbortController()
    const owner = currentSessionGeneration()
    active = controller
    try {
      const { data } = await readPage({ record_id: id, page: 1, page_size: 1 }, controller.signal)
      if (controller.signal.aborted || owner !== currentSessionGeneration() || busy()) return
      const target = data.items.find(row => row.id === id)
      if (target) open(target)
      else ElMessage.info('该记录已移除或不在当前账号的处理范围内。')
    } catch {
      // 请求层已提示详情读取错误。
    } finally {
      if (active === controller) active = null
      if (owner === currentSessionGeneration()) consume()
    }
  }, { immediate: true })
  onScopeDispose(cancel)
}
