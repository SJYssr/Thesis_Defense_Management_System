<script setup lang="ts">
import { computed, ref } from 'vue'

type Change = 'unknown' | 'changed' | 'unchanged' | 'cleared'
interface Revision {
  version?: number
  has_snapshot: boolean
  comment: string
  fields: { field: string; state: Change }[]
}
const props = defineProps<{
  revision: Revision
  fields: { key: string; label: string }[]
  draft?: Record<string, string>
  versions?: { version_no: number; content: Record<string, string> }[]
}>()
defineEmits<{ locate: [key: string] }>()
const expanded = ref(false)
const baseline = computed(() => props.versions?.find(v => v.version_no === props.revision.version)?.content)
const labels: Record<Change, string> = { unknown: '待对照', changed: '已改动', unchanged: '未改动', cleared: '已清空' }
function clean(value?: string) { return (value ?? '').trim().replace(/\s+/g, ' ') }

const columns = computed(() => props.fields.flatMap(({ key, label }) => {
  const original = props.revision.fields.find(row => row.field === key)
  let state = original?.state
  if (props.draft && baseline.value) {
    const before = clean(baseline.value[key])
    const now = clean(props.draft[key])
    if (!before && !now) return []
    state = before === now ? 'unchanged' : now ? 'changed' : 'cleared'
  } else if (props.draft && original) {
    // 版本读取失败时不把上一次保存的差异当作尚未保存的实时改动。
    state = 'unknown'
  }
  if (!state) return []
  const short = label.replace(/^[一二三四五六七八]、/, '')
  const mentioned = props.revision.comment.includes(short.split('（')[0] || short)
  return [{ key, label: short, state, mentioned }]
}))
const changed = computed(() => columns.value.filter(row => ['changed', 'cleared'].includes(row.state)))
const primary = computed(() => columns.value.filter(row => row.mentioned || ['changed', 'cleared'].includes(row.state)))
const visible = computed(() => expanded.value || !primary.value.length ? columns.value : primary.value)
</script>

<template>
  <section class="revision-panel" aria-label="上次退回意见与修改记录">
    <header>
      <strong>{{ draft ? '对照退回意见修改' : '复审核对' }}</strong>
      <span v-if="revision.has_snapshot && (!draft || baseline)">与第 {{ revision.version }} 版相比，{{ changed.length }} 栏有改动</span>
      <span v-else>暂无可对比的版本，请对照意见核实</span>
    </header>
    <p>{{ revision.comment }}</p>
    <div v-if="columns.length" class="columns">
      <button v-for="row in visible" :key="row.key" type="button" :class="row.state" @click="$emit('locate', row.key)">
        {{ row.label }} <span>{{ labels[row.state] }}</span>
      </button>
      <el-button v-if="primary.length && primary.length < columns.length" size="small" link type="primary"
        @click="expanded = !expanded">{{ expanded ? '收起' : '全部栏目' }}</el-button>
    </div>
    <small v-if="!draft">改动标记只反映文字差异，请核对是否回应了上次意见。</small>
  </section>
</template>

<style scoped>
.revision-panel { margin: 0 0 18px; padding: 14px 16px; border: 1px solid var(--gx-primary-border); background: var(--gx-primary-light); border-radius: 8px; color: var(--gx-text-main); overflow-wrap: anywhere; }
header, .columns { display: flex; align-items: center; flex-wrap: wrap; gap: 7px; }
header { justify-content: space-between; font-size: 14px; }
header span, small { font-size: 12px; color: var(--gx-text-sub); }
small { display: block; margin-top: 10px; }
p { font-size: 14px; margin: 9px 0 12px; white-space: pre-wrap; line-height: 1.65; }
.columns button:not(.el-button) { background: #fff; border: 1px solid var(--gx-border); padding: 6px 9px; font-size: 12px; color: var(--gx-text-body); border-radius: 5px; cursor: pointer; text-align: left; }
.columns button span { color: var(--gx-text-sub); margin-left: 4px; }
.columns .changed span { color: var(--gx-success); font-weight: 600; }
.columns .cleared span { color: var(--gx-danger); font-weight: 600; }
.columns button:not(.el-button):hover, .columns button:focus-visible { border-color: var(--gx-primary); }
</style>
