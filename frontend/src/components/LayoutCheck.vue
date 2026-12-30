<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import StatusFilters from './StatusFilters.vue'
import { layoutApi, type LayoutRequest, type LayoutResult, type Measurement } from '@/api/layout'

const props = defineProps<{ input: LayoutRequest; disabled?: boolean }>()
const visible = ref(false)
const report = ref<LayoutResult>()
const loading = ref(false)
const failed = ref(false)
let active: AbortController | undefined

const labels = { mismatch: '需调整', unknown: '人工核对', match: '符合', measured: '实测' }
const priority = { mismatch: 0, unknown: 1, match: 2, measured: 3 }
const rows = computed(() => [...(report.value?.measurements || [])].sort((a, b) => priority[a.status] - priority[b.status]))
const view = ref('all')
function category(m: Measurement) {
  if (!report.value?.standard) return m.target
  return m.status === 'mismatch' || m.status === 'unknown' ? '待处理' : m.status === 'match' ? '符合' : '仅实测'
}
const choices = computed(() => {
  const options = new Set(rows.value.map(category))
  if (options.size < 2 || rows.value.length < 7) return []
  return [{ value: 'all', label: '全部', count: rows.value.length },
    ...Array.from(options, value => ({ value, label: value, count: rows.value.filter(r => category(r) === value).length }))]
})
const shown = computed(() => rows.value.filter(row => view.value === 'all' || category(row) === view.value))
const summary = computed(() => {
  if (!report.value?.standard) return '原件排版与结构'
  const total = (s: Measurement['status']) => rows.value.filter(r => r.status === s).length
  return [`${total('mismatch')} 项需调整`, `${total('unknown')} 项需人工核对`, `${total('match')} 项符合`].join(' · ')
})

function cancel() {
  active?.abort()
  active = undefined
}
async function inspect() {
  cancel()
  const request = active = new AbortController()
  view.value = 'all'
  visible.value = true
  loading.value = true
  failed.value = false
  report.value = undefined
  try {
    const { data } = await layoutApi.check(props.input, request.signal)
    if (active === request && data.file_id === props.input.file_id) report.value = data
  } catch {
    if (active === request) failed.value = true
  } finally {
    if (active === request) loading.value = false
  }
}
watch(() => [props.input.file_id, props.input.document_id, props.input.source] as const, (now, old) => {
  if (now.some((v, i) => v !== old[i])) { cancel(); visible.value = false }
})
onBeforeUnmount(cancel)
</script>

<template>
  <el-button link type="primary" :disabled="disabled" @click="inspect">检查排版</el-button>
  <el-drawer v-model="visible" title="排版检查" size="min(660px, 100vw)" append-to-body destroy-on-close @close="cancel">
    <div v-if="loading" role="status" class="layout-loading">
      <p>正在读取原件的章节、表格和版式…</p>
      <el-skeleton :rows="5" animated />
    </div>
    <p v-else-if="failed" role="alert">原件或规范暂时无法读取。<el-button link type="primary" @click="inspect">重新检查</el-button></p>
    <article v-else-if="report" class="layout-report">
      <p class="origin">{{ report.scope }} · {{ report.file_name }}</p>
      <h3>{{ summary }}</h3>
      <p v-if="report.standard" class="standard">核对依据　{{ report.standard.source }} · {{ report.standard.version }}</p>
      <p v-else class="standard">学校尚未启用这类材料的排版规范。下方仅展示原件实测值。</p>
      <dl>
        <div v-for="(count, label) in report.structure" :key="label"><dt>{{ label }}</dt><dd>{{ count }}</dd></div>
      </dl>
      <details v-if="report.outline.length" class="outline">
        <summary>查看识别到的标题</summary>
        <ol>
          <li v-for="(item, i) in report.outline" :key="i" :style="{ paddingLeft: Math.min(4, (item.level || 1) - 1) * 14 + 'px' }">
            <span>{{ item.title }}</span><small>{{ item.location }}</small>
          </li>
        </ol>
      </details>
      <section v-if="rows.length" aria-label="格式明细">
        <StatusFilters v-if="choices.length" label="筛选格式明细" :options="choices" :value="view" @change="view = $event" />
        <details v-for="m in shown" :key="m.target + m.field" :open="m.status === 'mismatch'" class="metric">
          <summary>
            <span class="metric-row"><strong>{{ m.target }} · {{ m.field }}</strong><span :class="m.status">{{ labels[m.status] }}</span></span>
            <span class="values">{{ m.observed[0]?.value || '无法读取' }}{{ m.observed.length > 1 ? ' 等' : '' }}
              <span v-if="m.expected">　要求 {{ m.expected }}</span>
            </span>
          </summary>
          <p v-if="m.clause" class="origin">规范出处　{{ report.standard?.source }} · {{ m.clause }}</p>
          <p v-if="m.status === 'unknown'">实测值缺失或单位无法可靠换算，请对照原件与条款核实。</p>
          <p v-for="(obs, i) in m.observed" :key="i" class="sample">
            <b :class="{ mismatch: obs.matches === false }">{{ obs.value }}</b> · {{ obs.count }} 处
            <small>{{ obs.locations.join('、') }}{{ obs.locations.length < obs.count ? ' 等' : '' }}</small>
          </p>
          <small v-if="m.more_values">另有 {{ m.more_values }} 种格式未展开，请核对原件。</small>
        </details>
      </section>
      <footer><p v-for="note in report.notes" :key="note">{{ note }}</p><p>排版检查仅供修改参考，不影响提交和审核。</p></footer>
    </article>
  </el-drawer>
</template>

<style scoped>
.layout-report { color: var(--gx-text-main); overflow-wrap: anywhere; font-size: 14px; line-height: 1.6; }
.layout-report p { margin: 0; }
.origin, footer, small, .measured, .values { color: var(--gx-text-sub); font-size: 13px; }
.layout-report h3 { font-size: 18px; margin: 6px 0 12px; }
.standard { border-left: 3px solid var(--gx-primary); padding: 9px 12px; background: var(--gx-surface-subtle); }
dl { display: flex; gap: 16px 28px; flex-wrap: wrap; margin: 18px 0; }
dt { color: var(--gx-text-sub); font-size: 13px; }
dd { margin: 0; font-size: 21px; font-weight: 600; font-variant-numeric: tabular-nums; }
summary { cursor: pointer; padding: 10px 0; }
summary::marker { color: var(--gx-text-sub); }
.outline { color: var(--gx-link); margin-bottom: 10px; }
ol { color: var(--gx-text-main); margin: 0 0 10px; padding: 0; list-style: none; }
li, .metric-row { display: flex; justify-content: space-between; gap: 8px; }
li small { flex-shrink: 0; }
.status-filters { margin: 12px 0 0; gap: 0 14px; }
.status-filters + .metric { border: none; }
.metric { border-top: 1px solid var(--gx-border); }
.metric-row { display: inline-flex; width: calc(100% - 22px); }
.values { display: block; padding-left: 18px; }
.metric[open] { padding-bottom: 10px; }
.metric p { font-size: 13px; margin: 4px 0 4px 18px; }
.sample small { display: block; }
.match { color: var(--gx-success); }
.mismatch { color: var(--gx-danger); }
.unknown { color: var(--gx-warning); }
footer { border-top: 1px solid var(--gx-border); padding-top: 16px; }
footer p + p { margin-top: 6px; }
</style>
