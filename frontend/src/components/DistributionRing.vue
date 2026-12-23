<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{
  stages: { name: string; value: number; color?: string }[]
  label: string
  unit?: string
  showShare?: boolean
  empty?: string
}>()
const palette = ['#ffb473', '#4556db', '#8794ff', '#50c2a6', '#7142bc', '#db717b', '#596987']
const visible = computed(() => props.stages.filter(stage => stage.value > 0))
const total = computed(() => visible.value.reduce((count, stage) => count + stage.value, 0))
const segments = computed(() => {
  let cursor = 0
  return visible.value.map((stage, index) => {
    const portion = stage.value / total.value * 100
    const start = cursor
    cursor += portion
    // 少量留白分隔相邻阶段，人数很少的阶段也保留可见弧段。
    const gap = visible.value.length === 1 ? 0 : Math.min(.7, portion / 4)
    return { ...stage, color: stage.color || palette[index % palette.length], start, size: portion - gap }
  })
})
</script>

<template>
  <div v-if="segments.length" class="stage-chart">
    <div class="donut">
      <svg aria-hidden="true" viewBox="0 0 100 100">
        <circle v-for="item in segments" :key="item.name" cx="50" cy="50" r="44" pathLength="100" fill="none"
          stroke-width="12" :stroke="item.color" :stroke-dasharray="`${item.size} 100`" :stroke-dashoffset="-item.start" />
      </svg>
      <strong>{{ total.toLocaleString('zh-CN') }}</strong>
      <span>{{ label }}</span>
    </div>
    <ul>
      <li v-for="item in segments" :key="item.name">
        <i :style="{ background: item.color }" />{{ item.name }}<b>{{ item.value }} {{ unit ?? '人' }}<small v-if="showShare"> · {{ Math.round(item.value / total * 100) }}%</small></b>
      </li>
    </ul>
  </div>
  <p v-else class="ring-empty">{{ empty || '暂无学生阶段数据' }}</p>
</template>

<style scoped>
.stage-chart { display: flex; gap: 24px; align-items: center; padding-block: 20px 10px; }
.donut { width: min(42%, 144px); flex: none; aspect-ratio: 1; position: relative; display: grid; align-content: center; justify-items: center; }
.donut svg { width: 100%; position: absolute; inset: 0; transform: rotate(-90deg); }
.donut strong { font-size: clamp(20px, 2.1vw, 30px); line-height: 1.35; }
.donut span { font-size: 13px; color: var(--gx-text-sub); }
ul { margin: 0; padding: 0; display: grid; gap: 12px; flex: 1; min-width: 0; overflow-wrap: anywhere; font-size: 13px; color: var(--gx-text-body); }
li { display: flex; gap: 10px; align-items: center; }
i { width: 9px; height: 9px; border-radius: 50%; flex: none; }
b { margin-left: auto; white-space: nowrap; font-weight: 550; color: var(--gx-text-main); }
@media (max-width: 1160px) {
  .stage-chart { gap: 14px; }
  li { gap: 6px; }
  ul, .donut span { font-size: 12px; }
}
.ring-empty { color: var(--gx-text-sub); text-align: center; font-size: 13px; padding-block: 40px; }
small { font-size: 12px; color: var(--gx-text-sub); }
@media (max-width: 470px) {
  .donut { width: 38%; }
  .stage-chart { gap: 12px; }
  li { flex-wrap: wrap; gap: 4px; }
}
</style>
