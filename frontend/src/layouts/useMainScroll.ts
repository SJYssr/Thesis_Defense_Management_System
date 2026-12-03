import { nextTick, onScopeDispose, useTemplateRef } from 'vue'
import { useRouter } from 'vue-router'

/** 主内容在独立容器内滚动，浏览器对 window 的位置恢复不适用于该容器。 */
export function useMainScroll() {
  const mainContent = useTemplateRef<HTMLElement>('mainContent')
  const router = useRouter()
  const history = router.options.history
  const positions = new Map<number, { path: string; top: number; left: number }>()
  let entry = Number(history.state.position)
  let poppedPath: string | undefined
  let stopRestore: (() => void) | undefined
  let navigation = 0

  const stopHistory = history.listen(path => { poppedPath = path })
  const stopNavigation = router.afterEach(async (to, from, failure) => {
    if (failure) return
    const content = mainContent.value
    const container = content?.parentElement
    if (!content || !container) return

    const nextEntry = Number(history.state.position)
    const saved = poppedPath === to.fullPath ? positions.get(nextEntry) : undefined
    poppedPath = undefined
    stopRestore?.()
    const previous = { path: from.fullPath, top: container.scrollTop, left: container.scrollLeft }
    positions.set(entry, previous)
    entry = nextEntry
    const current = ++navigation
    // 在当前页面选标签或会话时保留阅读位置；沿浏览器历史返回则使用该次访问的位置。
    const target = saved?.path === to.fullPath ? saved : to.path === from.path ? previous : undefined
    await nextTick()
    if (navigation !== current || !container.isConnected) return

    const top = target?.top ?? 0
    const left = target?.left ?? 0
    const restore = () => {
      container.scrollTo({ top, left, behavior: 'instant' })
      return Math.abs(container.scrollTop - top) < 1 && Math.abs(container.scrollLeft - left) < 1
    }
    if (restore()) return

    // 异步列表可能尚未撑开页面。内容变高时再尝试，用户自己开始操作即放弃恢复。
    const observer = new ResizeObserver(() => { if (restore()) stopRestore?.() })
    const events = new AbortController()
    stopRestore = () => {
      observer.disconnect()
      events.abort()
      stopRestore = undefined
    }
    observer.observe(content)
    for (const event of ['wheel', 'touchstart', 'pointerdown']) {
      container.addEventListener(event, stopRestore, { passive: true, capture: true, signal: events.signal })
    }
    window.addEventListener('keydown', stopRestore, { capture: true, signal: events.signal })
  })
  onScopeDispose(() => {
    navigation++
    stopRestore?.()
    stopNavigation()
    stopHistory()
  })
}
