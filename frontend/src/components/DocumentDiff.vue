<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowUp, ArrowDown } from '@element-plus/icons-vue'
import { collectRows, documentColumns, type Change, type VersionDiff, type Version } from '@/utils/documentDiff'
import FilePreviewContent from './FilePreviewContent.vue'

const props = defineProps<{ diff: VersionDiff; labels: string[]; versions: Version[] }>()
const categories: Change[] = ['add', 'remove', 'modify']
const names = { add: '新增', remove: '删除', modify: '修改', equal: '未变' }
const signs = { add: '+', remove: '−', modify: '±' }
const data = computed(() => collectRows(props.diff))
const hasOriginals = computed(() => props.versions.length === 2 && props.versions.every(v => v.file))
const hasBody = computed(() => data.value.rows.some(row => row.field !== 'file_name'))
const showOriginal = ref(hasOriginals.value && (!hasBody.value || !!props.diff.truncated))
const category = ref<Change>()
const synced = ref(true)
const panes = ref<HTMLElement>()
const cursor = ref(-1)
const total = computed(() => categories.reduce((sum, key) => sum + data.value.counts[key], 0))
// 颜色按钮仅定位改动，两栏始终保留完整的原文。
const rows = computed(() => data.value.rows)
const columns = computed(() => documentColumns(rows.value))
const changes = computed(() => rows.value.flatMap(({ line }, i) =>
  line.op !== 'equal' && (!category.value || category.value === line.op) ? [i] : []))
const target = computed(() => changes.value[cursor.value])
const pane = (side: number) => panes.value?.children[side] as HTMLElement | undefined

// 只忽略由联动滚动产生的事件。任一栏都可以随时主动滚动，避免两个 scroll 事件互相触发。
const applied = new WeakMap<HTMLElement, number>()
function move(el: HTMLElement, top: number) {
  el.scrollTop = top
  applied.set(el, el.scrollTop)
}

function sync(side: number) {
  const src = pane(side), dest = pane(1 - side)
  if (!src || !dest || !synced.value || src.scrollTop === applied.get(src)) return
  applied.delete(src)
  const extent = src.scrollHeight - src.clientHeight
  if (extent <= 0) return
  const ratio = src.scrollTop / extent
  let top = ratio * (dest.scrollHeight - dest.clientHeight)
  // 优先对齐视野中的对应段落。单边独有的段落或文首文末按阅读进度联动。
  if (src.scrollTop > 1 && extent - src.scrollTop > 1) {
    const rect = src.getBoundingClientRect()
    const el = document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 3)
    const a = el?.closest<HTMLElement>('[data-row]')
    const b = a && src.contains(a) && dest.querySelector<HTMLElement>(`[data-row="${a.dataset.row}"]`)
    if (a && b) {
      const y = a.getBoundingClientRect().top - rect.top
      top = dest.scrollTop + b.getBoundingClientRect().top - dest.getBoundingClientRect().top - y
    }
  }
  move(dest, top)
}

function jump(step: 1 | -1) {
  const count = changes.value.length
  if (!count) return
  cursor.value = cursor.value < 0 ? (step === 1 ? 0 : count - 1) : (cursor.value + step + count) % count
  columns.value.forEach((column, side) => {
    const el = pane(side)
    if (!el || !column.length) return
    // 一侧没有该段时，定位到它的下一段，保留两边上下文。
    const row = column.find(item => item.index >= target.value!) || column.at(-1)!
    const p = el.querySelector<HTMLElement>(`[data-row="${row.index}"]`)
    if (!p) return
    const focus = p.querySelector('mark') || p
    const rect = focus.getBoundingClientRect()
    move(el, el.scrollTop + rect.top - el.getBoundingClientRect().top - Math.max(0, (el.clientHeight - rect.height) / 2))
  })
}

function locate(kind: Change) {
  category.value = category.value === kind ? undefined : kind
  cursor.value = -1
  if (category.value) jump(1)
}

watch(showOriginal, () => {
  category.value = undefined
  cursor.value = -1
  for (const side of [0, 1]) {
    const el = pane(side)
    if (el) move(el, 0)
  }
}, { flush: 'post' })
</script>

<template>
  <p v-if="diff.warning" role="status" class="warning">{{ diff.warning }}</p>
  <div class="diff-tools">
    <div class="mode" role="group" aria-label="显示范围">
      <button v-if="hasBody" type="button" :aria-pressed="!showOriginal" @click="showOriginal = false">{{ diff.truncated ? '已提取文字' : '全文对比' }}</button>
      <button v-if="hasOriginals" type="button" :aria-pressed="showOriginal" @click="showOriginal = true">原件并排</button>
    </div>
    <template v-if="!showOriginal">
      <div v-if="total" class="summary" role="group" aria-label="按类型定位改动">
        <button v-for="kind in categories" :key="kind" type="button" :class="kind"
          :disabled="!data.counts[kind]" :aria-pressed="category === kind"
          :title="category === kind ? '恢复定位所有改动' : '定位' + names[kind] + '内容'" @click="locate(kind)">
          <span aria-hidden="true">{{ signs[kind] }}</span>{{ names[kind] }} {{ data.counts[kind] }}
        </button>
      </div>
      <span v-else-if="!diff.warning" role="status" class="unchanged">两版可对比的内容一致</span>
      <el-checkbox v-if="hasBody" v-model="synced">同步滚动</el-checkbox>
      <div v-if="total" class="nav" role="group" aria-label="跳转到改动">
        <button type="button" aria-label="上一处" @click="jump(-1)"><el-icon><ArrowUp /></el-icon><span>上一处</span></button>
        <span aria-live="polite">{{ cursor < 0 ? '共 ' + changes.length + ' 处' : (cursor + 1) + ' / ' + changes.length }}</span>
        <button type="button" aria-label="下一处" @click="jump(1)"><span>下一处</span><el-icon><ArrowDown /></el-icon></button>
      </div>
    </template>
  </div>
  <div v-if="showOriginal" class="panes originals">
    <section v-for="(version, side) in versions" :key="version.file?.file_id" class="original" :aria-label="labels[side] + '原件'">
      <strong class="mobile-label">{{ labels[side] }}原件</strong>
      <FilePreviewContent v-if="version.file" :file-id="version.file.file_id" :filename="version.file.original_name" />
    </section>
  </div>
  <div v-else-if="rows.length" ref="panes" class="panes">
    <article v-for="(column, side) in columns" :key="side" tabindex="0" class="paper"
      :class="{ long: column.length > 250 }" :aria-label="labels[side] + '全文'"
      @scroll.passive="sync(side)">
      <strong class="mobile-label">{{ labels[side] }}全文</strong>
      <div v-for="(row, index) in column" :key="row.index" v-memo="[row, target === row.index]" class="paragraph">
        <h4 v-if="row.field !== 'file_text' && column[index - 1]?.field !== row.field">{{ row.label }}</h4>
        <p :data-row="row.index" class="line" :class="[row.op, { current: target === row.index }]">
          <span class="op" aria-hidden="true">{{ row.op === 'equal' ? row.number : names[row.op] }}</span>
          <span class="text"><template v-for="(part, n) in row.parts" :key="n"><mark v-if="part.kind" :class="part.kind">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></span>
        </p>
      </div>
    </article>
  </div>
  <p v-if="showOriginal" class="note">两份原件可分别翻页和缩放。{{ hasBody ? '切换到正文可查看文字标记。' : '' }}</p>
  <p v-else-if="hasBody" class="note">点击新增、删除或修改可跳到对应段落，再点一次可恢复全部定位。{{ hasOriginals ? '图片和排版请在原件并排中查看。' : '' }}</p>
</template>

<style scoped>
.diff-tools, .summary, .mode, .nav, .nav button { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.diff-tools { margin: 14px 0 12px; gap: 10px 18px; flex-shrink: 0; }
button { background: none; cursor: pointer; color: var(--gx-text-body); font: 500 13px/1.5 var(--gx-font); border: none; }
.mode { padding: 3px; border-radius: 8px; background: var(--gx-page-bg); gap: 1px; }
.mode button { border-radius: 6px; padding: 5px 12px; }
.mode button[aria-pressed=true] { color: var(--gx-link); background: var(--gx-surface); box-shadow: 0 1px 4px #142e5521; font-weight: 600; }
.nav { margin-left: auto; font-size: 13px; color: var(--gx-text-sub); font-variant-numeric: tabular-nums; }
.nav button { padding: 6px; gap: 5px; color: var(--gx-link); border-radius: 6px; }
.nav button:hover, .mode button:not([aria-pressed=true]):hover { background: var(--gx-wash); }
.summary button {
  display: inline-flex; align-items: center; gap: 6px; padding: 5px 10px; border-radius: 6px;
  font-weight: 550; font-variant-numeric: tabular-nums; border: 1px solid transparent;
  background: var(--tint); color: var(--ink); transition: border-color .18s, background .18s;
}
.summary button span { font: bold 16px/1 var(--gx-mono); }
.summary button:not(:disabled):hover, .summary button[aria-pressed=true] { border-color: currentColor; background: var(--strong); }
.summary button:disabled { background: var(--gx-surface-subtle); color: var(--gx-text-sub); cursor: default; }
button:focus-visible, .paper:focus-visible { outline: 2px solid var(--gx-link); outline-offset: 2px; }
.add { --ink: #096349; --tint: #e7f7ef; --strong: #baf0d5; }
.remove { --ink: #a3293b; --tint: #fff0f2; --strong: #ffd1da; }
.modify { --ink: #194f9f; --tint: #edf4ff; --strong: #c2ddff; }
.panes { flex: 1 1 auto; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px;
  min-height: min(260px, 30dvh); grid-template-rows: minmax(0, 1fr); }
.panes.originals { height: 65dvh; }
.original { min-width: 0; display: flex; flex-direction: column; }
.original :deep(.preview-body) { min-height: 0; }
.original :deep(.pdf-frame) { min-height: 100%; }
.paper { position: relative; min-width: 0; padding: 18px 16px 18px 0; overflow: auto; overscroll-behavior: contain;
  border: 1px solid var(--gx-border); border-radius: var(--gx-radius-md); background: var(--gx-surface); }
.long .paragraph { content-visibility: auto; contain-intrinsic-block-size: auto 42px; }
h4 { margin: 4px 0 6px 48px; color: var(--gx-text-main); font-size: 16px; }
.line { display: flex; align-items: flex-start; padding-block: 4px; margin: 0; color: var(--gx-text-main); font: 15px/2 var(--gx-font); }
.op { flex: none; width: 46px; font: 12px/30px var(--gx-mono); color: var(--gx-text-sub); text-align: center; user-select: none; }
.text { flex: 1; white-space: pre-wrap; overflow-wrap: anywhere; min-width: 0; padding-inline: 7px; }
.line:not(.equal) .op { color: var(--ink); font-family: var(--gx-font); font-weight: 600; }
.line:not(.equal) .text { border-radius: 4px; background: var(--tint); }
.line.add .text, .line.remove .text { color: var(--ink); }
.current .text { outline: 2px solid var(--ink); outline-offset: 1px; }
.remove .text, mark.remove { text-decoration: line-through; text-decoration-thickness: 1px; }
mark { background: var(--strong); color: var(--ink); border-radius: 3px; font-weight: 600; padding-block: 1px; }
mark.add { text-decoration: underline; text-underline-offset: 3px; }
.warning { margin: 12px 0 0; padding: 8px 14px; line-height: 1.6; border-radius: 8px; color: var(--gx-warning); background: var(--gx-warning-bg); }
.note, .unchanged { margin: 0; color: var(--gx-text-sub); font-size: 13px; line-height: 1.55; }
.note { margin-top: 8px; }
.mobile-label { display: none; }
@media (max-width: 1080px) {
  .nav button span { display: none; }
  .nav button { border: 1px solid var(--gx-border); padding: 8px; }
  .diff-tools { gap: 7px; }
  .mode button { padding-inline: 8px; }
}
@media (max-width: 700px) {
  .panes { grid-template-columns: minmax(0, 1fr); grid-template-rows: repeat(2, minmax(0, 1fr)); gap: 10px; height: 56dvh; min-height: 330px; }
  .paper { padding: 0 8px 8px 0; }
  .mobile-label { display: block; position: sticky; top: 0; padding: 5px 12px; font-size: 13px;
    background: var(--gx-surface-subtle); color: var(--gx-text-body); z-index: 1; }
  .op { width: 36px; }
  .mode { margin-right: auto; }
  .summary { gap: 4px; order: 3; }
  .summary button { padding: 4px; gap: 2px; font-size: 12px; }
  .nav { order: 4; gap: 4px; font-size: 12px; }
  .nav button { padding: 6px; }
  .diff-tools { justify-content: space-between; margin: 9px 0; gap: 6px 2px; }
  .diff-tools :deep(.el-checkbox__label) { font-size: 12px; padding-left: 4px; }
  .note { font-size: 12px; }
}
</style>
