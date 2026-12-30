<script setup lang="ts">
import { computed, onScopeDispose, ref } from 'vue'
import { Loading } from '@element-plus/icons-vue'
import { aiApi } from '@/api/common'
import SourceNotes from '@/components/SourceNotes.vue'
import { currentSessionGeneration, isCurrentSession } from '@/api/session'
import { aiEnabled, publicConfigLoaded } from '@/stores/app'
import { useAiSuggestionsStore } from '@/stores/aiSuggestions'
import { useUserStore } from '@/stores/user'
import { streamWorkflowAssist, type WorkflowAssistScene } from '@/utils/aiWorkflow'
import { useAutoSuggestion } from '@/utils/useAutoSuggestion'

const props = withDefaults(defineProps<{
  scene: WorkflowAssistScene | 'stage_precheck'
  title: string
  payload: Record<string, unknown> | null
  auto?: boolean
  delay?: number
  hint?: string
}>(), { auto: true, delay: 750 })

const emit = defineEmits<{ stale: [] }>()
const user = useUserStore()
const preferences = useAiSuggestionsStore()
const generation = currentSessionGeneration()
const visible = ref(!document.hidden)
function visibilityChanged() {
  visible.value = !document.hidden
}
document.addEventListener('visibilitychange', visibilityChanged)
onScopeDispose(() => document.removeEventListener('visibilitychange', visibilityChanged))
const enabled = computed(() => aiEnabled.value && !!user.user?.id)
const key = computed(() => enabled.value && props.payload
  ? JSON.stringify([user.user?.id, user.role, props.scene, props.payload])
  : null)

const { state, result, meta, run, apply } = useAutoSuggestion({
  context: () => key.value,
  automatic: () => preferences.automatic && props.auto && publicConfigLoaded.value,
  visible: () => visible.value,
  delay: props.delay,
  stale: () => { if (isCurrentSession(generation)) emit('stale') },
  cooldown: props.scene === 'stage_precheck' ? 20000 : 10000,
  async request(signal, onMeta) {
    if (!props.payload || !isCurrentSession(generation)) return null
    const data = props.scene === 'stage_precheck'
      ? (await aiApi.precheck(props.payload as Parameters<typeof aiApi.precheck>[0], signal)).data
      : await streamWorkflowAssist(props.scene, props.payload, {
          signal,
          onMeta(value) { if (isCurrentSession(generation)) onMeta(value) },
        })
    return isCurrentSession(generation) ? data : null
  },
})
</script>

<template>
  <section v-if="enabled" class="ai-suggestion" :data-scene="scene" :data-state="state">
    <div class="ai-head">
      <strong>AI · {{ title }}</strong>
      <span class="ai-controls">
        <el-switch v-model="preferences.automatic" size="small" active-text="自动提示"
                   aria-label="所有表单的 AI 自动提示" title="对本账号在此浏览器的所有表单生效" />
        <el-button v-if="key && state !== 'stale'" link type="primary" size="small" :disabled="state === 'loading'" @click="run">
          {{ state === 'failed' ? '重试' : result || state === 'applied' ? '重新分析' : '立即分析' }}
        </el-button>
      </span>
    </div>
    <div class="ai-state" role="status" aria-live="polite">
      <span v-if="state === 'loading'"><el-icon class="is-loading"><Loading /></el-icon> 正在分析，可继续操作</span>
      <span v-else-if="state === 'stale'">记录已变化，已停止生成。请重新打开记录，核对最新内容。</span>
      <span v-else-if="state === 'failed'">暂时未能生成建议，可继续操作或稍后重试。</span>
      <span v-else-if="state === 'applied'">已采用，请核对后再提交。</span>
      <span v-else-if="result">{{ result.degraded ? '本地规则检查' : result.demo ? '测试模式 · 模拟建议' : '建议仅供参考' }}</span>
      <span v-else-if="!preferences.automatic">表单自动提示已暂停</span>
      <span v-else-if="state === 'waiting'">即将分析当前内容</span>
      <span v-else>{{ hint || '内容足够后将自动分析' }}</span>
    </div>
    <slot v-if="meta" name="context" :meta="meta" />
    <div v-if="result" class="ai-preview">
      <slot :result="result" :apply="apply" />
      <SourceNotes :notes="result.source_notes" />
    </div>
  </section>
</template>

<style scoped>
.ai-suggestion {
  margin: 12px 0;
  padding: 12px 14px;
  background: #f5f6ff;
  border: 1px solid var(--gx-cloud);
  border-radius: 8px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--gx-text-body);
  overflow-wrap: anywhere;
}
.ai-head, .ai-controls { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.ai-head { justify-content: space-between; row-gap: 2px; color: var(--gx-primary); }
.ai-controls :deep(.el-switch__label *) { font-size: 12px; }
.ai-state { color: var(--gx-text-sub); font-size: 12px; }
.ai-preview { margin-top: 7px; }
.ai-preview :deep(.suggestion-text) { margin: 0 0 8px; white-space: pre-wrap; max-height: 12em; overflow: auto; }
</style>
