<script setup lang="ts">
import type { Component } from 'vue'

export interface Metric {
  /** 有 key 的指标是入口或筛选按钮，无 key 的仅展示数字。 */
  key?: string
  label: string
  value?: number | string | null
  unit?: string
  icon: Component
  tone?: string
  caption?: string
  ratio?: number
}
defineProps<{ items: Metric[]; active?: string }>()
defineEmits<{ select: [key: string] }>()
</script>

<template>
  <div class="metrics" role="group" aria-label="工作概览" :data-size="items.length">
    <component
      :is="item.key === undefined ? 'div' : 'button'"
      v-for="item in items" :key="item.key ?? item.label"
      :type="item.key === undefined ? undefined : 'button'"
      class="metric" :class="item.tone"
      :aria-pressed="active === undefined ? undefined : active === item.key"
      @click="item.key !== undefined && $emit('select', item.key)"
    >
      <span class="metric-icon" aria-hidden="true"><component :is="item.icon" /></span>
      <span class="metric-body">
        <span>{{ item.label }}</span>
        <span class="metric-value">
          <b>{{ item.value?.toLocaleString('zh-CN') ?? '—' }}</b>
          <small v-if="item.value != null && item.unit">{{ item.unit }}</small>
          <small v-if="item.ratio != null" class="metric-ratio">{{ item.ratio }}%</small>
        </span>
        <small v-if="item.caption" class="metric-caption">{{ item.caption }}</small>
      </span>
    </component>
  </div>
</template>

<style scoped>
.metrics {
  background: var(--gx-surface); border: 1px solid var(--gx-border); border-radius: var(--gx-radius-lg);
  display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); padding-block: 20px; margin-bottom: 18px;
}
.dashboard .metrics { margin: 0; }
.metric {
  --tint: var(--gx-wash); --ink: var(--gx-link);
  padding: 0 12px 0 24px; margin: 0; background: none; border: none; min-width: 0;
  display: flex; align-items: center; gap: 14px; color: var(--gx-text-sub);
  text-align: left; font: inherit; font-size: 13px; font-variant-numeric: tabular-nums;
}
.metric + .metric { border-left: 1px solid var(--gx-border); }
.metric.ok { --tint: var(--gx-success-bg); --ink: var(--gx-success); }
.metric.warn { --tint: var(--gx-warning-bg); --ink: var(--gx-warning); }
.metric.alert { --tint: var(--gx-danger-bg); --ink: var(--gx-danger); }
.metric.violet { --tint: var(--gx-lilac); --ink: var(--gx-purple); }
button.metric { cursor: pointer; outline-offset: -2px; }
button.metric:is(:hover, [aria-pressed=true]) :is(b, .metric-body) { color: var(--ink); }
button.metric[aria-pressed=true] .metric-icon { color: white; background: var(--ink); }
.metric-icon {
  display: grid; place-items: center; flex: none; width: 44px; height: 44px; border-radius: 12px;
  font-size: 22px; background: var(--tint); color: var(--ink);
}
.metric-icon svg { width: 1em; height: 1em; }
.metric-body { display: grid; gap: 3px; min-width: 0; overflow-wrap: anywhere; }
.metric-value { display: flex; align-items: center; gap: 4px 9px; flex-wrap: wrap; }
.metric-value b { font-size: 30px; color: var(--gx-text-main); line-height: 1.28; }
.metric-value small { font-size: 12px; }
.metric-ratio { background: var(--tint); color: var(--ink); padding: 1px 6px; border-radius: 6px; }
.metric-caption { font-size: 12px; line-height: 1.4; }
.metrics:is([data-size="5"], [data-size="6"]) .metric { padding-inline: 16px; gap: 11px; }
.metrics[data-size="6"] .metric-icon { width: 34px; height: 34px; font-size: 18px; }
.metrics[data-size="6"] .metric-value b { font-size: 26px; }

@media (max-width: 1250px) {
  .metric { padding-inline: 14px; gap: 10px; }
  .metric-icon { width: 34px; height: 34px; font-size: 18px; }
  .metric-value b { font-size: 25px; }
  .metrics[data-size="6"] { grid-auto-flow: row; grid-template-columns: repeat(3, minmax(0, 1fr)); row-gap: 20px; }
  .metrics[data-size="6"] .metric:nth-child(4) { border: 0; }
}
@media (max-width: 1090px) {
  .metrics[data-size="5"] .metric-icon { display: none; }
}
@media (max-width: 1040px) and (min-width: 901px), (max-width: 760px) {
  .metrics[data-size="4"], .metrics[data-size="6"] {
    grid-auto-flow: row; grid-template-columns: 1fr 1fr; padding-block: 14px; row-gap: 18px;
  }
  .metrics[data-size="6"] .metric:nth-child(4) { border-left: 1px solid var(--gx-border); }
  .metrics:is([data-size="4"], [data-size="6"]) .metric:nth-child(odd) { border: none; }
  .metric-value { gap: 5px; }
}
@media (max-width: 670px) {
  .metrics[data-size="5"] { grid-auto-flow: row; grid-template-columns: 1fr 1fr; row-gap: 16px; }
  .metrics[data-size="5"] .metric:first-child { grid-column: 1/-1; border-bottom: 1px solid var(--gx-border); padding-bottom: 12px; }
  .metrics[data-size="5"] .metric:first-child .metric-body { display: flex; align-items: center; gap: 12px; }
  .metrics[data-size="5"] .metric:nth-child(even) { border: none; }
  .metrics[data-size="5"] .metric-icon { display: grid; }
  .metrics[data-size="3"] .metric-icon { display: none; }
}
@media (max-width: 510px) {
  .metrics { margin-bottom: 14px; padding-block: 14px; }
  .metrics[data-size] .metric { padding-inline: 12px; font-size: 12px; gap: 8px; }
  .metrics[data-size] .metric-value b { font-size: 22px; }
  .metric-caption { font-size: 11px; }
  .metrics[data-size="6"] .metric-icon { display: none; }
}
@media (max-width: 390px) {
  .metrics[data-size] .metric-icon { display: none; }
}
</style>
