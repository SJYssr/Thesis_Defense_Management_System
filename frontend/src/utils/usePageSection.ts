import { onMounted, shallowReactive } from 'vue'

export function usePageSection<T>(request: () => Promise<T>) {
  let revision = 0
  const section = shallowReactive({
    data: null as T | null,
    status: 'loading' as 'loading' | 'ready' | 'error',
    async load() {
      const current = ++revision
      section.status = 'loading'
      try {
        const data = await request()
        if (current !== revision) return
        section.data = data
        section.status = 'ready'
      } catch {
        if (current === revision) section.status = 'error'
      }
    },
  })
  onMounted(section.load)
  return section
}
