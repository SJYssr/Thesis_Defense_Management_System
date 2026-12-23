<script setup lang="ts">
defineProps<{
  stackCounts?: boolean
  label: string
  value: string
  options: { value: string; label: string; count?: number | null }[]
}>()
defineEmits<{ change: [value: string] }>()
</script>

<template>
  <div class="status-filters" :class="{ 'stack-counts': stackCounts }" role="group" :aria-label="label">
    <button v-for="entry in options" :key="entry.value" type="button"
      :aria-pressed="entry.value === value" @click="$emit('change', entry.value)">
      {{ entry.label }}<span v-if="entry.count != null || stackCounts">{{ entry.count ?? '—' }}</span>
    </button>
    <slot />
  </div>
</template>

<style scoped>
.status-filters {
  display: flex; gap: 4px 22px; flex-wrap: wrap; border-bottom: 1px solid var(--gx-border);
  font-size: 14px; margin-bottom: 18px;
}
button {
  display: inline-flex; min-height: 42px; padding: 0 1px 10px; gap: 7px; align-items: center; white-space: nowrap;
  border: none; border-bottom: 3px solid transparent; margin-bottom: -1px;
  color: var(--gx-text-body); background: none; font: inherit; cursor: pointer;
}
span { font-size: 12px; padding: 0 6px; border-radius: 6px; background: var(--gx-page-bg); }
button:hover, [aria-pressed=true] { color: var(--gx-link); }
[aria-pressed=true] { font-weight: 600; border-color: var(--gx-primary); }
[aria-pressed=true] span { background: var(--gx-wash); }
@media (max-width: 700px) {
  .status-filters { gap: 4px 13px; font-size: 13px; margin-bottom: 14px; }
  button { gap: 5px; padding-bottom: 4px; }
}
@media (max-width: 540px) {
  .stack-counts { gap: 8px 0; }
  .stack-counts button {
    flex: 1 1 3.5em;
    min-width: 0;
    flex-direction: column;
    padding: 6px 0 9px;
    font-size: 12px;
    gap: 5px;
  }
  .stack-counts span { max-width: 100%; padding: 1px 5px; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; white-space: normal; }
}
</style>
