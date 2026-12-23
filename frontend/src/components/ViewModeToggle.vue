<script setup lang="ts">
/**
 * 统一视图切换器（列表 / 卡片）。
 * 视图默认值由页面决定，可按 storageKey 记忆用户选择。
 */
const props = withDefaults(defineProps<{
  modelValue: 'table' | 'card'
  storageKey?: string
}>(), {
  storageKey: '',
})

const emit = defineEmits<{
  'update:modelValue': [value: 'table' | 'card']
}>()

function pick(mode: 'table' | 'card') {
  if (props.modelValue === mode) return
  if (props.storageKey) {
    try { localStorage.setItem(props.storageKey, mode) } catch { /* 忽略存储受限 */ }
  }
  emit('update:modelValue', mode)
}
</script>

<template>
  <div class="view-toggle" role="group" aria-label="切换展示方式">
    <button
      type="button"
      class="vt-btn"
      :class="{ active: modelValue === 'table' }"
      :aria-pressed="modelValue === 'table'" title="列表视图"
      @click="pick('table')"
    >
      <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round">
        <path d="M2.5 4h11M2.5 8h11M2.5 12h11" />
      </svg>
      <span>列表</span>
    </button>
    <button
      type="button"
      class="vt-btn"
      :class="{ active: modelValue === 'card' }"
      :aria-pressed="modelValue === 'card'" title="卡片视图"
      @click="pick('card')"
    >
      <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round">
        <rect x="2" y="2.2" width="5" height="5" rx="1" />
        <rect x="9" y="2.2" width="5" height="5" rx="1" />
        <rect x="2" y="9" width="5" height="5" rx="1" />
        <rect x="9" y="9" width="5" height="5" rx="1" />
      </svg>
      <span>卡片</span>
    </button>
  </div>
</template>

<style scoped>
.view-toggle {
  display: inline-flex;
  align-items: center;
  padding: 2px;
  border-radius: 7px;
  background: var(--gx-cloud);
  border: 1px solid var(--gx-border);
  gap: 2px;
}

.vt-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 28px;
  padding: 0 10px;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: var(--gx-text-sub);
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color 0.16s cubic-bezier(0.22, 1, 0.36, 1),
              color 0.16s cubic-bezier(0.22, 1, 0.36, 1),
              box-shadow 0.16s ease;
}

.vt-btn svg {
  width: 13px;
  height: 13px;
  flex-shrink: 0;
}

.vt-btn:hover {
  color: var(--gx-text-main);
}

.vt-btn.active {
  background: #ffffff;
  color: var(--gx-link);
  box-shadow: 0 1px 2px rgb(24 41 88 / 8%);
}
</style>
