<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import AiSuggestion from '@/components/AiSuggestion.vue'

const props = defineProps<{ title: string; topicId?: number; limit: number }>()
const description = defineModel<string>('description', { required: true })
const requirements = defineModel<string>('requirements', { required: true })

const titleLength = computed(() => Array.from(props.title.replace(/\s/g, '')).length)
const payload = computed(() => titleLength.value < 4 ? null : {
  topic_id: props.topicId,
  title: props.title.trim(),
  description: description.value.trim(),
  requirements: requirements.value.trim(),
})

interface Polish { polished_description?: string; polished_requirements?: string }
function changed(text: string | undefined, current: string): text is string {
  return typeof text === 'string' && !!text.trim() && text.trim() !== current.trim()
}
function tooLong(result: Polish) {
  return (result.polished_description?.length || 0) > props.limit
    || (result.polished_requirements?.length || 0) > props.limit
}

interface TextFields { description: string; requirements: string }
const undo = ref<{ before: TextFields; after: TextFields } | null>(null)
function replaceText(fields: TextFields) {
  description.value = fields.description
  requirements.value = fields.requirements
}
function applyPolish(result: Polish) {
  const before = { description: description.value, requirements: requirements.value }
  const after = {
    description: changed(result.polished_description, before.description) ? result.polished_description : before.description,
    requirements: changed(result.polished_requirements, before.requirements) ? result.polished_requirements : before.requirements,
  }
  undo.value = { before, after }
  replaceText(after)
}
function undoPolish() {
  if (undo.value) replaceText(undo.value.before)
  undo.value = null
}
// 用户又动过正文时，不让撤销覆盖新的手写内容。
watch([description, requirements], ([desc, req]) => {
  const after = undo.value?.after
  if (after && (after.description !== desc || after.requirements !== req)) undo.value = null
})
</script>

<template>
  <AiSuggestion
    scene="topic_audit" title="选题体检"
    :payload="payload" :auto="titleLength >= 8" :delay="1800"
    hint="题目满 8 字后，停笔时自动检查相似题目和研究范围。"
  >
    <template #context="{ meta }">
      <div class="local-check" role="status">
        <span v-if="!meta.compared_count">暂无可比对的已发布题目。</span>
        <span v-else>已比对 {{ meta.compared_count }} 个已发布题目{{ meta.similar_topics.length ? '，以下仅按题名匹配。' : '，暂无相近题名。' }}</span>
        <div v-for="item in meta.similar_topics" :key="item.topic_id" class="similar">
          <strong>题名相似度 {{ item.similarity }}%</strong>
          <span>{{ item.title }}</span>
        </div>
      </div>
    </template>
    <template #default="{ result, apply }">
      <div class="audit-result">
        <div>
          <el-tag v-if="result.score != null" size="small" :type="result.score >= 80 ? 'success' : 'warning'">
            {{ result.score }} 分
          </el-tag>
          {{ result.verdict }}
        </div>
        <ul v-if="result.risks?.length">
          <li v-for="(risk, i) in result.risks" :key="i">{{ risk }}</li>
        </ul>
        <details v-if="changed(result.polished_description, description) || changed(result.polished_requirements, requirements)">
          <summary>预览润色建议</summary>
          <p v-if="changed(result.polished_description, description)"><strong>研究内容</strong>{{ result.polished_description }}</p>
          <p v-if="changed(result.polished_requirements, requirements)"><strong>研究要求与技术路线</strong>{{ result.polished_requirements }}</p>
          <span v-if="tooLong(result)">建议超出每栏 {{ limit }} 字的限制，请按需摘取。</span>
          <el-button v-else size="small" type="primary" plain @click="apply(() => applyPolish(result))">采用以上润色</el-button>
        </details>
      </div>
    </template>
  </AiSuggestion>
  <div v-if="undo" class="audit-undo">
    已填入润色内容
    <el-button link type="primary" size="small" @click="undoPolish">撤销</el-button>
  </div>
</template>

<style scoped>
.audit-result { display: grid; gap: 6px; line-height: 1.6; overflow-wrap: anywhere; }
.audit-result ul { margin: 0; padding-left: 18px; }
.local-check { color: var(--gx-text-sub); font-size: 12px; margin-top: 4px; }
.similar { display: flex; gap: 8px; color: var(--gx-warning); }
.similar strong { flex: none; font-variant-numeric: tabular-nums; }
.audit-result summary { color: var(--gx-primary); cursor: pointer; font-weight: 600; }
.audit-result p { white-space: pre-wrap; max-height: 9em; overflow: auto; margin: 8px 0; }
.audit-result p strong { display: block; }
.audit-undo { display: flex; gap: 8px; margin-bottom: 10px; font-size: 13px; color: var(--gx-text-body); }
</style>
