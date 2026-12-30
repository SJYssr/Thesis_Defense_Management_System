<script setup lang="ts">
import type { PracticeTurn } from '@/types/api'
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
      <p>{{ turn.ai_feedback || '本轮暂无文字反馈' }}</p>
      <template v-if="turn.total_score != null && turn.scores">
        <dl class="parts" aria-label="本轮练习分项">
          <div><dt>准确性</dt><dd>{{ turn.scores.accuracy ?? '—' }}/35</dd></div>
          <div><dt>逻辑</dt><dd>{{ turn.scores.logic ?? '—' }}/25</dd></div>
          <div><dt>表达</dt><dd>{{ turn.scores.clarity ?? '—' }}/20</dd></div>
          <div><dt>深度</dt><dd>{{ turn.scores.depth ?? '—' }}/20</dd></div>
        </dl>
        <small>{{ turn.assessment?.length ? '准确性按下方材料要点折算。其余三项为 AI 对本轮回答的练习评价。'
          : '分数来自本轮 AI 练习记录，暂无可复核的材料要点。' }}</small>
      </template>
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
.feedback { container-type: inline-size; background: var(--gx-lilac); }
.feedback strong { font-weight: 550; display: flex; align-items: center; color: var(--gx-purple); }
.feedback img { width: 18px; margin-right: 8px; }
.feedback p { margin: 6px 0; }
.feedback small { color: var(--gx-text-sub); line-height: 1.6; display: block; }
.parts { margin: 12px 0; display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
@container (max-width: 238px) {
  .parts { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.parts dt { font-size: 12px; color: var(--gx-text-sub); }
.parts dd { margin: 0; font-variant-numeric: tabular-nums; font-weight: 600; }
summary { cursor: pointer; color: var(--gx-link); font-size: 13px; }
@media (max-width: 600px) {
  .answer, .feedback { padding: 12px; }
}
</style>
