<script setup lang="ts">
withDefaults(defineProps<{
  status: 'loading' | 'error' | 'ready'
  label: string
  rows?: number
}>(), { rows: 3 })
defineEmits<{ retry: [] }>()
</script>

<template>
  <el-skeleton v-if="status === 'loading'" :rows="rows" :aria-label="`正在加载${label}`" aria-busy="true" />
  <div v-else-if="status === 'error'" class="section-error" role="status">
    {{ label }}读取失败。<el-button link type="primary" @click="$emit('retry')">重试</el-button>
  </div>
  <slot v-else />
</template>

<style scoped>
.section-error { padding: 16px 0; color: var(--el-text-color-secondary); font-size: 14px; }
</style>
