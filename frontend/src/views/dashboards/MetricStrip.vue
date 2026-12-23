<script setup lang="ts">
import type { Component } from 'vue'

export interface Metric {
  key: string
  label: string
  value?: number | null
  unit: string
  icon: Component
  tone?: string
  caption?: string
}
defineProps<{ items: Metric[] }>()
defineEmits<{ select: [key: string] }>()
</script>

<template>
  <div class="dash-panel metrics" role="group" aria-label="工作概览">
    <button v-for="item in items" :key="item.key" type="button" class="metric" @click="$emit('select', item.key)">
      <span class="dash-icon" :class="item.tone"><component :is="item.icon" /></span>
      <span class="metric-body">
        <span>{{ item.label }}</span>
        <span class="metric-value">
          <b>{{ item.value?.toLocaleString('zh-CN') ?? '—' }}</b>
          <small v-if="item.value != null">{{ item.unit }}</small>
        </span>
        <small v-if="item.caption" class="metric-caption">{{ item.caption }}</small>
      </span>
    </button>
  </div>
</template>

<style scoped>
.metrics { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); padding: 20px 0; min-height: 116px; }
.metric {
  padding: 0 12px 0 24px; margin: 0; background: none; border: none; min-width: 0;
  display: flex; align-items: center; gap: 14px; color: var(--gx-text-sub); cursor: pointer;
  text-align: left; font: inherit; font-size: 13px;
}
.metric + .metric { border-left: 1px solid var(--gx-border); }
.metric:focus-visible { outline-offset: -2px; }
.metric .dash-icon { width: 44px; height: 44px; font-size: 22px; }
.metric-body { display: grid; gap: 3px; }
.metric-value { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.metric-value b { font-size: 30px; color: var(--gx-text-main); line-height: 1.28; }
.metric-value small { color: var(--gx-text-body); font-size: 12px; }
.metric-caption { font-size: 12px; line-height: 1.4; }
.metric:hover b, .metric:hover .metric-body { color: var(--gx-link); }
@media (max-width: 1160px) {
  .metric { padding-inline: 14px; gap: 10px; }
  .metric .dash-icon { width: 34px; height: 34px; font-size: 18px; }
  .metric-value b { font-size: 25px; }
}
@media (max-width: 1040px) and (min-width: 901px), (max-width: 760px) {
  .metrics { grid-template-columns: 1fr 1fr; padding-block: 14px; row-gap: 20px; }
  .metric:nth-child(odd) { border: none; }
  .metric-value { gap: 6px; }
}
@media (max-width: 480px) {
  .metric { padding-inline: 12px; font-size: 12px; }
  .metric-value b { font-size: 22px; }
  .metric-caption { font-size: 11px; }
}
@media (max-width: 370px) {
  .metric .dash-icon { display: none; }
}
</style>
