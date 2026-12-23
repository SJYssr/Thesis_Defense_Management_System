<script setup lang="ts" generic="T extends object">
import { watch } from 'vue'

const props = defineProps<{ rows: T[]; label?: string; disabled?: boolean }>()
const selection = defineModel<T[]>({ required: true })

// 一次批量操作仅限当前页展示的版本。列表刷新后不能沿用旧对象。
watch(() => props.rows, () => { selection.value = [] }, { flush: 'sync' })
</script>

<template>
  <label v-if="rows.length" class="page-selection">
    <input type="checkbox" :disabled="disabled" :checked="selection.length === rows.length"
      :indeterminate="selection.length > 0 && selection.length < rows.length"
      @change="selection = selection.length === rows.length ? [] : rows.slice()" />
    {{ label || '全选本页' }} · {{ selection.length }} / {{ rows.length }}
  </label>
</template>

<style scoped>
.page-selection { display: inline-flex; align-items: center; gap: 8px; color: var(--gx-text-body); font-size: 13px; cursor: pointer; }
input { accent-color: var(--gx-primary); width: 16px; height: 16px; margin: 0; cursor: pointer; }
</style>
