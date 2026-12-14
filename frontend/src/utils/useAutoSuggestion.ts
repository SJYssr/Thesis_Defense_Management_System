import { nextTick, onScopeDispose, ref, shallowRef, watch } from 'vue'

/** 一次只展示当前材料的建议。输入与生成结果仅保留在组件内，不写浏览器存储。 */
export function useAutoSuggestion<T, M = Record<string, any>>(options: {
  context: () => string | null
  automatic: () => boolean
  visible: () => boolean
  stale?: () => void
  delay: number
  cooldown: number
  request: (signal: AbortSignal, onMeta: (meta: M) => void) => Promise<T | null>
}) {
  const result = shallowRef<T | null>(null)
  const meta = shallowRef<M | null>(null)
  const state = ref<'idle' | 'waiting' | 'loading' | 'ready' | 'failed' | 'stale' | 'applied'>('idle')
  let pending: ReturnType<typeof setTimeout> | undefined
  let current: AbortController | undefined
  let nextAllowed = 0
  let applying = false

  function cancel() {
    clearTimeout(pending)
    current?.abort()
    current = undefined
    result.value = null
    meta.value = null
    state.value = 'idle'
  }

  async function run() {
    const key = options.context()
    if (!key || current || state.value === 'stale') return
    cancel()
    const controller = new AbortController()
    current = controller
    state.value = 'loading'
    nextAllowed = Date.now() + options.cooldown
    try {
      const data = await options.request(controller.signal, value => {
        if (controller === current && key === options.context()) meta.value = value
      })
      if (controller !== current || key !== options.context()) return
      result.value = data
      state.value = data ? 'ready' : 'failed'
    } catch (error: unknown) {
      if (controller !== current || key !== options.context()) return
      if ((error as { code?: string })?.code === 'STALE_CONTEXT') {
        meta.value = null
        state.value = 'stale'
        options.stale?.()
      } else state.value = 'failed'
    } finally {
      if (controller === current) current = undefined
    }
  }

  function schedule() {
    clearTimeout(pending)
    if (options.visible()) {
      pending = setTimeout(run, Math.max(options.delay, nextAllowed - Date.now()))
    }
  }

  // 切回页面时仅恢复等待中的任务，不重复生成已经显示或采用的建议。
  watch(options.visible, () => {
    if (state.value === 'waiting') schedule()
  }, { flush: 'sync' })

  watch([options.context, options.automatic], ([key, auto]) => {
    cancel()
    if (applying) {
      state.value = 'applied'
    } else if (key && auto) {
      state.value = 'waiting'
      schedule()
    }
  }, { immediate: true, flush: 'sync' })

  // 父组件回填会在下一次渲染中更新 props；这一轮不把生成结果再次交给模型。
  function apply(mutate: () => void) {
    if (!result.value) return
    applying = true
    try {
      mutate()
      result.value = null
      meta.value = null
      state.value = 'applied'
    } finally {
      void nextTick(() => { applying = false })
    }
  }

  onScopeDispose(cancel)
  return { result, meta, state, run, apply }
}
