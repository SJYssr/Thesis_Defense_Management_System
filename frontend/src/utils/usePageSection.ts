import { onMounted, onScopeDispose, shallowReactive } from 'vue'

export function usePageSection<T>(request: () => Promise<T>) {
  let revision = 0
  const section = shallowReactive({
    data: null as T | null,
    status: 'loading' as 'loading' | 'ready' | 'error',
    load: () => run(false),
    refresh: () => run(true),
  })
  async function run(background: boolean) {
    const current = ++revision
    const keep = background && section.status === 'ready'
    if (!keep) section.status = 'loading'
    try {
      const data = await request()
      if (current !== revision) return
      section.data = data
      section.status = 'ready'
    } catch {
      if (current === revision && !keep) section.status = 'error'
    }
  }
  onScopeDispose(() => { ++revision })
  onMounted(section.load)
  return section
}
