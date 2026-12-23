<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{ stages: { label: string; start: string | null; end: string | null }[] }>()
function timestamp(value: string | null) {
  if (!value) return null
  const ms = Date.parse(value)
  return Number.isFinite(ms) ? ms : null
}

const timeline = computed(() => {
  const stages = props.stages.map(stage => ({ ...stage, from: timestamp(stage.start), to: timestamp(stage.end) }))
  const times = stages.flatMap(s => [s.from, s.to]).filter((ms): ms is number => ms !== null)
  if (!times.length) return null
  const start = new Date(Math.min(...times))
  const end = new Date(Math.max(...times))
  const month = (offset: number) => new Date(start.getFullYear(), start.getMonth() + offset, 1)
  const months = (end.getFullYear() - start.getFullYear()) * 12 + end.getMonth() - start.getMonth() + 1
  const step = Math.ceil(months / 9)
  const base = month(0).getTime()
  const span = month(months).getTime() - base
  const percent = (ms: number) => (ms - base) * 100 / span
  const ticks = Array.from({ length: Math.ceil(months / step) }, (_, i) => {
    const date = month(i * step)
    return {
      label: step === 1 ? date.getMonth() + 1 + ' 月' : date.getFullYear() + '.' + (date.getMonth() + 1),
      left: percent(date.getTime()) + '%',
    }
  })
  return {
    ticks,
    ranges: stages.map(({ from, to }) => from === null || to === null || to <= from ? undefined : {
      left: percent(from) + '%', width: (to - from) * 100 / span + '%',
    }),
  }
})
function format(value: string | null) { return value?.replace('T', ' ').slice(0, 16) || '不限' }
</script>

<template>
  <section aria-label="阶段时间表" class="calendar-view">
    <div v-if="timeline" class="axis" aria-hidden="true">
      <div>阶段</div>
      <div class="months">
        <span v-for="tick in timeline.ticks" :key="tick.left" :style="{ left: tick.left }">{{ tick.label }}</span>
      </div>
      <div>起止时间</div>
    </div>
    <div v-for="(stage, index) in stages" :key="stage.label" class="stage-window">
      <strong>{{ stage.label }}</strong>
      <div v-if="timeline" aria-hidden="true" class="track">
        <i v-for="tick in timeline.ticks" :key="tick.left" :style="{ left: tick.left }" />
        <span v-if="timeline.ranges[index]" :style="timeline.ranges[index]" />
      </div>
      <div class="range">
        <template v-if="stage.start || stage.end">
          <time>{{ format(stage.start) }}</time>
          <span>至</span>
          <time>{{ format(stage.end) }}</time>
        </template>
        <span v-else>未设置</span>
      </div>
    </div>
  </section>
</template>

<style scoped>
.calendar-view { container: calendar / inline-size; }
.axis, .stage-window { display: grid; grid-template-columns: 72px minmax(0, 1fr) 280px; gap: 18px; align-items: center; padding: 0 12px; }
.axis { height: 38px; border-radius: 9px; font-size: 12px; color: var(--gx-text-sub); background: var(--gx-surface-subtle); }
.months { position: relative; height: 18px; }
.months span { position: absolute; white-space: nowrap; line-height: 18px; }
.stage-window { font-size: 14px; min-height: 64px; }
.stage-window + .stage-window { border-top: 1px solid var(--gx-border); }
.stage-window strong { font-weight: 550; }
.track { position: relative; height: 22px; background: var(--gx-surface-subtle); border-radius: 6px; overflow: hidden; }
.track i { position: absolute; inset-block: 0; border-left: 1px solid var(--gx-border); }
.track span { position: absolute; border-radius: 6px; inset-block: 2px; min-width: 3px; background: var(--gx-iris); }
.stage-window:nth-of-type(3) .track span { background: var(--gx-purple); }
.stage-window:nth-of-type(4) .track span { background: var(--gx-apricot); }
.stage-window:nth-of-type(5) .track span { background: var(--gx-mint); }
.stage-window:nth-of-type(6) .track span { background: var(--gx-slate); }
.range { grid-column: 3; display: flex; gap: 8px; font: 13px/1.55 var(--gx-mono); color: var(--gx-text-body); }
.range span { font: 12px var(--gx-font); color: var(--gx-text-sub); }
@container calendar (max-width: 870px) {
  .axis, .stage-window { grid-template-columns: 64px minmax(0, 1fr); gap: 7px 14px; padding: 12px 0; }
  .axis { padding-inline: 6px; }
  .axis div:last-child { display: none; }
  .range { grid-column: 2; flex-wrap: wrap; }
  .months span { font-size: 11px; }
}
@container calendar (max-width: 530px) {
  .axis { display: none; }
  .stage-window { grid-template-columns: minmax(0, 1fr); gap: 9px; }
  .range { grid-column: 1; font-size: 12px; gap: 5px; }
  .track { height: 12px; grid-row: 3; }
}
</style>
