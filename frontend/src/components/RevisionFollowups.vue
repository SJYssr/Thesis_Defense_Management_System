<script setup lang="ts">
import { computed } from 'vue'

interface Followup {
  field: string
  request: string
  evidence: string
  tip: string
  state: 'unchanged' | 'changed' | 'cleared' | 'unknown'
}
const props = defineProps<{ items?: Followup[]; fields: { key: string; label: string }[] }>()
defineEmits<{ locate: [key: string] }>()
const labels = computed(() => Object.fromEntries(props.fields.map(f => [f.key, f.label])))
const stateText = { unchanged: '未改动', changed: '已改动，待核对', cleared: '已清空', unknown: '待核对' }
</script>

<template>
  <section v-if="items?.length" class="revision-checks">
    <strong>逐条核对导师意见</strong>
    <article v-for="item in items" :key="item.field + item.request">
      <button type="button" @click="$emit('locate', item.field)">{{ labels[item.field] }} ↗</button>
      <span>{{ stateText[item.state] }}</span>
      <p>“{{ item.request }}”</p>
      <blockquote v-if="item.evidence">本版原文 · {{ item.evidence }}</blockquote>
      <p v-if="item.tip">{{ item.tip }}</p>
    </article>
  </section>
</template>

<style scoped>
.revision-checks { margin: 10px 0; font-size: 13px; line-height: 1.65; overflow-wrap: anywhere; }
article { padding: 8px 0; border-bottom: 1px solid #dde8e2; }
button { border: 0; background: none; padding: 0; font: inherit; text-align: left; color: #14654d; font-weight: 600; cursor: pointer; }
span { margin-left: 8px; color: #66563e; font-size: 12px; }
p { margin: 3px 0; }
blockquote { margin: 6px 0; padding: 4px 9px; border-left: 2px solid #6f9889; color: #355848; background: #fff; }
</style>
