<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowLeft, ArrowRight } from '@element-plus/icons-vue'

const props = defineProps<{
  dates: { date: string; count: number }[]
  selected: string
}>()
const emit = defineEmits<{ select: [day: string] }>()
const weekdays = ['一', '二', '三', '四', '五', '六', '日']
// 排期接口给出校历日期，按日历日做加减，避免时区和夏令时将周一移到周日。
const now = new Date()
const today = [now.getFullYear(), now.getMonth() + 1, now.getDate()].map(n => String(n).padStart(2, '0')).join('-')
const anchor = ref(today)
const counts = computed(() => new Map(props.dates.map(day => [day.date, day.count])))
const nearest = computed(() => props.dates.find(item => item.date >= today)?.date || props.dates[props.dates.length - 1]?.date || today)
function shift(date: string, days: number) {
  const base = new Date(date + 'T00:00:00Z')
  base.setUTCDate(base.getUTCDate() + days)
  return base.toISOString().slice(0, 10)
}
const week = computed(() => {
  const offset = (new Date(anchor.value + 'T00:00:00Z').getUTCDay() + 6) % 7
  return weekdays.map((label, i) => {
    const date = shift(anchor.value, i - offset)
    return { date, label, count: counts.value.get(date) ?? 0 }
  })
})
const monthLabel = computed(() => {
  const first = week.value[0]!.date
  const last = week.value[6]!.date
  if (last.slice(0, 4) !== first.slice(0, 4)) return `${first.slice(0, 4)}.12 – ${last.slice(0, 4)}.01`
  return `${first.slice(0, 4)} 年 ${Number(first.slice(5, 7))}${first.slice(5, 7) === last.slice(5, 7) ? '' : ' – ' + Number(last.slice(5, 7))} 月`
})
const inView = computed(() => week.value.some(item => item.count))
watch([() => props.selected, nearest], ([day, first]) => { anchor.value = day || first }, { immediate: true })

function changeWeek(delta: number) {
  anchor.value = shift(anchor.value, delta * 7)
  if (props.selected) emit('select', anchor.value)
}
function select(day?: string) {
  if (!day) anchor.value = nearest.value
  emit('select', day || '')
}
</script>

<template>
  <section class="schedule-calendar" aria-label="按开场日期筛选">
    <div class="date-controls">
      <div class="change-week">
        <el-button text :icon="ArrowLeft" aria-label="上一周" @click="changeWeek(-1)" />
        <b aria-live="polite">{{ monthLabel }}</b>
        <el-button text :icon="ArrowRight" aria-label="下一周" @click="changeWeek(1)" />
      </div>
      <div class="shortcuts">
        <el-button link type="primary" :aria-pressed="!selected" @click="select()">全部日期</el-button>
        <el-button v-if="!inView && dates.length" link @click="select(nearest)">最近场次</el-button>
        <el-button v-else link @click="select(today)">今天</el-button>
      </div>
    </div>
    <div class="week">
      <button v-for="d in week" :key="d.date" type="button" :data-date="d.date"
              :aria-label="`${d.date} 周${d.label}，${d.count} 场`" :aria-pressed="selected === d.date"
              :class="{ booked: d.count, current: d.date === today }" @click="select(selected === d.date ? '' : d.date)">
        <span>周{{ d.label }}<b>{{ d.date.slice(8) }}</b></span>
        <small>{{ d.count ? d.count + ' 场' : '—' }}</small>
      </button>
    </div>
  </section>
</template>

<style scoped>
.schedule-calendar, .change-week, .shortcuts { display: flex; align-items: center; }
.schedule-calendar { padding: 12px 16px; gap: 18px; border: 1px solid var(--gx-border); border-radius: 15px; background: #fff; margin-bottom: 20px; }
.date-controls { padding-right: 16px; border-right: 1px solid var(--gx-border); }
.change-week { gap: 4px; font-size: 15px; }
.change-week .el-button { margin: 0; padding: 6px; }
.shortcuts { justify-content: center; margin-top: 4px; }
.shortcuts .el-button { font-size: 12px; }
.week { flex: 1; display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 10px; }
.week button { min-width: 0; color: var(--gx-text-body); font: inherit; font-size: 13px; line-height: 1.5; padding: 10px 2px; border-radius: 11px; border: 1px solid transparent; background: var(--gx-surface-subtle); cursor: pointer; }
.week b { margin-left: 8px; font: 600 15px var(--gx-mono); }
.week small { display: block; margin-top: 4px; color: var(--gx-text-sub); font-size: 12px; }
.week .booked { color: var(--gx-link); background: var(--gx-wash); }
.week .booked small { color: inherit; font-weight: 600; }
.week .current { border-color: var(--gx-lavender); }
.week button:hover { border-color: var(--gx-primary); }
.week [aria-pressed="true"] { color: #fff; background: var(--gx-iris); }
.week [aria-pressed="true"] small { color: var(--gx-cloud); }
@media (max-width: 1130px) {
  .schedule-calendar { display: block; padding: 12px; }
  .date-controls { border: 0; padding: 0; display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; margin-bottom: 10px; }
  .shortcuts { margin: 0; }
}
@media (max-width: 630px) {
  .schedule-calendar { margin-bottom: 14px; padding: 9px; }
  .week { gap: 3px; }
  .week b { display: block; margin: 4px 0; }
  .week button { font-size: 11px; border-radius: 8px; padding: 7px 0; }
  .week small { font-size: 11px; }
}
</style>
