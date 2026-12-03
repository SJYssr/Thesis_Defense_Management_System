<script setup lang="ts">
import { onMounted, onBeforeUnmount, ref } from 'vue'

withDefaults(defineProps<{ type?: 'daterange' | 'datetimerange' }>(), { type: 'daterange' })

const viewport = window.matchMedia('(max-width: 680px)')
const singlePanel = ref(viewport.matches)
const popperOptions = {
  modifiers: [{ name: 'preventOverflow', options: { altAxis: true, tether: false, padding: 8 } }],
}
function syncPanel() { singlePanel.value = viewport.matches }

onMounted(() => viewport.addEventListener('change', syncPanel))
onBeforeUnmount(() => viewport.removeEventListener('change', syncPanel))
</script>

<template>
  <el-date-picker :type="type" :single-panel="singlePanel" :popper-options="popperOptions" popper-class="range-calendar" />
</template>

<style>
.range-calendar .el-date-range-picker { max-height: calc(100dvh - 20px); overflow-y: auto; }
.range-calendar .el-date-range-picker.single-panel { width: min(322px, calc(100vw - 18px)); }
.range-calendar .el-date-range-picker.single-panel .el-picker-panel__body { min-width: 0; }
.range-calendar .el-date-range-picker.single-panel .el-picker-panel__content { width: auto; }
.range-calendar .single-panel .el-date-range-picker__time-header {
  display: grid;
  grid-template-columns: 1fr;
  gap: 4px;
}
.range-calendar .single-panel .el-date-range-picker__time-header > span:not(.el-date-range-picker__editors-wrap) { display: none; }
.range-calendar .single-panel .el-date-range-picker__editors-wrap {
  display: grid;
  grid-template-columns: 1fr 1fr;
}
</style>
