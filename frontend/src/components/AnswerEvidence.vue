<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { ArrowDown, CircleCheck, InfoFilled } from '@element-plus/icons-vue'
import MarkdownViewer from '@/components/MarkdownViewer.vue'
import type { ChatMessage } from '@/stores/aiTasks'
import { citationRuns, evidenceView } from '@/utils/answerEvidence'

const props = defineProps<{ message: ChatMessage }>()
const view = computed(() => evidenceView(props.message))
const runs = computed(() => citationRuns(view.value.parts))
const root = ref<HTMLElement>()
const expanded = ref<number[]>([])

async function openSource(index: number) {
  if (!expanded.value.includes(index)) expanded.value.push(index)
  await nextTick()
  const button = root.value?.querySelector<HTMLButtonElement>('[data-source="' + index + '"]')
  button?.focus({ preventScroll: true })
  button?.parentElement?.scrollIntoView({ block: 'nearest', behavior: 'instant' })
}

function toggleSource(index: number) {
  if (expanded.value.includes(index)) expanded.value = expanded.value.filter(n => n !== index)
  else void openSource(index)
}
</script>

<template>
  <div ref="root" class="answer-evidence">
    <!-- 核验过的数字、下划线和表格行按原文显示。只让系统登记的编号成为按钮。 -->
    <div v-if="message.citations?.faithfulness" class="answer-text">
      <template v-if="message.streaming">{{ message.content }}</template>
      <template v-for="(run, pos) in runs" v-else :key="pos">
        {{ run.lead }}<span v-if="run.refs.length" class="cite-tail">{{ run.tail }}<button
          v-for="(ref, j) in run.refs" :key="j" type="button" class="cite-anchor"
          :aria-label="'查看来源 ' + ref.index" @click="openSource(ref.index)">{{ ref.text }}</button>{{ run.end }}</span>
      </template>
    </div>
    <MarkdownViewer v-else-if="message.content" :content="message.content" />
    <section v-if="!message.streaming && view.label" class="evidence" aria-label="回答依据">
      <header :class="{ verified: view.verified }">
        <el-icon aria-hidden="true"><CircleCheck v-if="view.verified" /><InfoFilled v-else /></el-icon>
        <span>{{ view.label }}</span>
        <span v-if="view.rows.length" class="count">{{ view.rows.length }} 条来源</span>
      </header>
      <article v-for="row in view.rows" :key="row.index" class="source" :class="{ expanded: expanded.includes(row.index) }">
        <button type="button" class="source-title" :data-source="row.index"
          :aria-expanded="expanded.includes(row.index)" @click="toggleSource(row.index)">
          <span class="source-index">{{ row.index }}</span>
          <span class="source-name">
            <strong>{{ row.title }}</strong>
            <small>{{ [row.kind, row.location].filter(Boolean).join(' · ') }}</small>
            <small v-if="row.queried">{{ row.queried }}</small>
          </span>
          <el-icon class="caret" aria-hidden="true"><ArrowDown /></el-icon>
        </button>
        <div v-if="expanded.includes(row.index)" class="source-quotes">
          <blockquote v-for="(quote, i) in row.quotes" :key="i">{{ quote }}</blockquote>
          <span v-if="!row.quotes.length">此历史记录没有保留原文片段。</span>
        </div>
      </article>
    </section>
  </div>
</template>

<style scoped>
.answer-evidence { min-width: 0; color: var(--gx-text-body); overflow-wrap: anywhere; }
.answer-text { white-space: pre-wrap; line-height: 1.86; font-size: 15px; }
.cite-tail { display: inline-block; white-space: pre-wrap; max-width: 100%; }
.cite-anchor + .cite-anchor { margin-left: 3px; }
.cite-anchor, .source-title { font: inherit; color: inherit; border: 0; cursor: pointer; }
.cite-anchor {
  background: var(--gx-wash); color: var(--gx-link); padding: 0 5px; min-width: 26px; min-height: 24px;
  border-radius: 6px; font-size: 13px; font-weight: 650; vertical-align: 1px; line-height: 1.4;
}
.cite-anchor:hover, .cite-anchor:focus-visible { background: var(--gx-link); color: white; }
.evidence { margin-top: 14px; font-size: 13px; }
header { color: var(--gx-warning); display: flex; align-items: center; gap: 6px; font-weight: 550; line-height: 1.6; }
header.verified { color: var(--gx-success); }
header .el-icon { font-size: 16px; }
.count { color: var(--gx-text-sub); font-weight: 400; margin-left: 4px; }
.source { margin-top: 7px; background: var(--gx-surface-subtle); border-radius: 10px; border: 1px solid var(--gx-border); }
.source-title {
  background: transparent; display: flex; gap: 10px; width: 100%; text-align: left; padding: 10px 12px;
  align-items: center; border-radius: inherit;
}
.source-title:hover, .source-title:focus-visible { background: var(--gx-wash); }
.source-index {
  display: grid; place-items: center; flex: none; width: 26px; height: 26px; color: var(--gx-link);
  background: var(--gx-wash); border-radius: 7px; font-weight: 650; font-variant-numeric: tabular-nums;
}
.source-name { flex: 1; min-width: 0; display: grid; line-height: 1.6; }
.source-name strong { color: var(--gx-text-main); font-size: 14px; font-weight: 600; }
.source-name small { color: var(--gx-text-sub); font-size: 12px; }
.caret { flex: none; color: var(--gx-text-sub); }
.expanded .caret { transform: rotate(180deg); }
.source-quotes { display: grid; gap: 8px; padding: 2px 14px 12px; }
blockquote { margin: 0; border-left: 2px solid var(--gx-primary); padding-left: 10px; white-space: pre-wrap; line-height: 1.8; }
@media (max-width: 540px) {
  .source-title { padding: 9px; gap: 8px; align-items: flex-start; }
  .caret { margin-top: 6px; }
  .cite-anchor { min-width: 30px; min-height: 28px; }
}
</style>
