<script setup lang="ts">
import type { PracticeTurn } from '@/types/api'
import MarkdownViewer from '@/components/MarkdownViewer.vue'
import PracticeAssessment from '@/components/PracticeAssessment.vue'
import PracticeSources from '@/components/PracticeSources.vue'

defineProps<{ turn: PracticeTurn }>()
</script>

<template>
  <div class="turn">
    <div class="answer">
      <strong>我的回答</strong>
      <p>{{ turn.student_answer || '本轮没有保存转写内容' }}</p>
    </div>
    <div class="feedback">
      <strong>
        <img src="/art/spark.svg" alt="" />
        反馈<span v-if="turn.total_score != null"> · {{ turn.total_score }} 分</span>
      </strong>
      <MarkdownViewer :content="turn.ai_feedback || '本轮暂无文字反馈'" />
    </div>
    <details v-if="turn.assessment?.length">
      <summary>核对评分依据（{{ turn.assessment.length }} 个要点）</summary>
      <PracticeAssessment :assessment="turn.assessment" :sources="turn.sources" />
    </details>
    <PracticeSources :sources="turn.sources" />
  </div>
</template>

<style scoped>
.turn { font-size: 14px; line-height: 1.8; color: var(--gx-text-body); overflow-wrap: anywhere; }
.answer, .feedback { margin: 14px 0; border-radius: 12px; padding: 14px 18px; }
.answer { background: var(--gx-surface-subtle); }
.answer strong { color: var(--gx-text-sub); }
.answer p { white-space: pre-wrap; margin: 4px 0 0; }
.feedback { background: var(--gx-lilac); }
.feedback strong { font-weight: 550; display: flex; align-items: center; color: var(--gx-purple); }
.feedback img { width: 18px; margin-right: 8px; }
.feedback :deep(.markdown-body) { margin-top: 5px; font-size: inherit; color: inherit; }
.feedback :deep(.markdown-body > :last-child) { margin-bottom: 0; }
summary { cursor: pointer; color: var(--gx-link); font-size: 13px; }
@media (max-width: 600px) {
  .answer, .feedback { padding: 12px; }
}
</style>
