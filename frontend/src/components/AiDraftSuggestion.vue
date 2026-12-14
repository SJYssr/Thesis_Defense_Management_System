<script setup lang="ts">
import { ref, watch } from 'vue'
import AiSuggestion from './AiSuggestion.vue'

defineProps<{
  scene: 'guidance_polish' | 'guidance_feedback' | 'defense_minutes_polish'
  title: string
  payload: Record<string, unknown> | null
  auto: boolean
  hint?: string
  limit: number
}>()
const emit = defineEmits<{ stale: [] }>()
const text = defineModel<string>({ required: true })
const field = {
  guidance_polish: 'polished_summary',
  guidance_feedback: 'feedback',
  defense_minutes_polish: 'polished_minutes',
} as const
const undo = ref<{ before: string; after: string } | null>(null)
function adopt(draft: string) {
  undo.value = { before: text.value, after: draft }
  text.value = draft
}
watch(text, value => {
  if (value !== undo.value?.after) undo.value = null
})
</script>

<template>
  <AiSuggestion
    :scene="scene" :title="title" @stale="emit('stale')" :payload="payload" :auto="auto" :hint="hint"
    :delay="scene === 'guidance_feedback' ? 750 : 2000"
    v-slot="{ result, apply }"
  >
    <p class="suggestion-text">{{ result[field[scene]] }}</p>
    <span v-if="result[field[scene]]?.length > limit">建议超过 {{ limit }} 字，请按需摘取。</span>
    <el-button v-else-if="result[field[scene]] !== text" size="small" plain type="primary"
               @click="apply(() => adopt(result[field[scene]]))">
      {{ text.trim() ? '用建议替换原文' : '填入建议' }}
    </el-button>
    <span v-else>建议与原文一致</span>
  </AiSuggestion>
  <el-button v-if="undo" link type="primary" size="small" @click="text = undo.before; undo = null">撤销替换</el-button>
</template>
