import { onMounted, shallowReactive } from 'vue'

export function usePageSection<T>(request: () => Promise<T>) {
  const section = shallowReactive({
    data: null as T | null,
    status: 'loading' as 'loading' | 'ready' | 'error',
    async load() {
      section.status = 'loading'
      try {
        section.data = await request()
        section.status = 'ready'
      } catch {
        section.status = 'error'
      }
    },
  })
  onMounted(section.load)
  return section
}
