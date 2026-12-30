<template>
  <div class="analysis-summary" role="status">
    <div v-if="analysis.degraded" class="notice">{{ analysis.notice }}</div>
    <p class="ai-text">{{ analysis.summary }}</p>
    <blockquote v-for="(item, i) in analysis.evidence" :key="i">
      <span>{{ item.source }}</span>“{{ item.quote }}”
    </blockquote>
    <SourceNotes :notes="analysis.source_notes" />
    <router-link v-if="link && analysis.teacher_action?.route" :to="analysis.teacher_action.route">
      {{ analysis.teacher_action.cta }} →
    </router-link>
  </div>
</template>
<script setup lang="ts">
import SourceNotes from '@/components/SourceNotes.vue'

defineProps<{ analysis: any; link?: boolean }>()
</script>
<style scoped>
.analysis-summary { overflow-wrap: anywhere; font-size: 13px; line-height: 1.65; }
.ai-text { margin: 0; white-space: pre-wrap; color: var(--gx-text-main); }
.notice { color: var(--gx-warning); margin-bottom: 6px; }
blockquote { margin: 8px 0; padding: 3px 0 3px 10px; border-left: 2px solid var(--gx-primary-border); color: var(--gx-text-body); }
blockquote span { display: block; color: var(--gx-link); font-weight: 600; font-size: 12px; }
a { display: inline-block; padding-top: 6px; font-weight: 600; color: var(--gx-link); text-underline-offset: 3px; }
</style>
