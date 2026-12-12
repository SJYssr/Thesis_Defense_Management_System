import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'
import { useUserStore } from './user'

/** 仅保存本浏览器、当前账号的表单提示偏好，独立于管理员的 AI 总开关。 */
export const useAiSuggestionsStore = defineStore('aiSuggestions', () => {
  const user = useUserStore()
  const key = computed(() => user.user?.id ? `ai-form-auto:${user.user.id}` : '')
  const enabled = ref(false)
  function read() {
    try {
      enabled.value = !!key.value && localStorage.getItem(key.value) !== 'off'
    } catch {
      enabled.value = false
    }
  }
  watch(key, read, { immediate: true, flush: 'sync' })
  window.addEventListener('storage', event => {
    if (event.key === key.value || event.key === null) read()
  })
  const automatic = computed({
    get: () => enabled.value,
    set(value: boolean) {
      if (!key.value) return
      enabled.value = value
      try {
        localStorage.setItem(key.value, value ? 'on' : 'off')
      } catch { /* 禁用存储时仅在当前页面生效 */ }
    },
  })
  return { automatic }
})
