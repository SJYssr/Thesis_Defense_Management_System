<script setup lang="ts">
type Note = { label: string; source: string; detail?: string }
defineProps<{ notes?: Note[]; title?: string }>()
</script>

<template>
  <details v-if="Array.isArray(notes) && notes.length" class="source-notes">
    <summary>{{ title || '查看依据' }}<span v-if="notes.length === 1"> · {{ notes[0]?.source }}</span><span v-else>（{{ notes.length }}）</span></summary>
    <dl>
      <div v-for="(row, index) in notes" :key="index">
        <dt>{{ row.label }} · {{ row.source }}</dt>
        <dd v-if="row.detail">{{ row.detail }}</dd>
      </div>
    </dl>
  </details>
</template>

<style scoped>
.source-notes { margin: 8px 0 0; font-size: 13px; line-height: 1.7; color: var(--gx-text-body); overflow-wrap: anywhere; }
summary { padding-block: 4px; color: var(--gx-link); cursor: pointer; }
summary:hover { text-decoration: underline; }
dl { margin: 6px 0; display: grid; gap: 8px; }
dl > div { border-left: 2px solid var(--gx-border-strong); padding-left: 10px; }
dt { font-weight: 600; }
dd { margin: 0; color: var(--gx-text-sub); white-space: pre-wrap; }
</style>
