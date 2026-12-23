<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import type { WorkflowAction } from '@/types/api'
import { useRouter } from 'vue-router'
import { progressApi } from '@/api/business'
import { workflowRevision } from '@/stores/app'

const props = defineProps<{
  status?: string
  activeKey: 'SELECTION' | 'OPENING' | 'MIDTERM' | 'FINAL' | 'MATERIAL' | 'DEFENSE' | 'ARCHIVE'
}>()

const router = useRouter()
const emit = defineEmits<{ action: [action: WorkflowAction]; teacher: [name: string] }>()

interface StepItem {
  key: string
  step_no: number
  short_label: string
  status: string
  status_cn: string
  done: boolean
  current?: boolean
  locked?: boolean
  route: string
}

const DEFAULT_STEPS: StepItem[] = [
  { key: 'SELECTION', step_no: 1, short_label: '选题', status: 'NOT_SUBMITTED', status_cn: '', done: false, route: '/student/selection' },
  { key: 'OPENING', step_no: 2, short_label: '开题', status: 'NOT_SUBMITTED', status_cn: '', done: false, route: '/student/opening' },
  { key: 'MIDTERM', step_no: 3, short_label: '中期', status: 'NOT_SUBMITTED', status_cn: '', done: false, route: '/student/midterm' },
  { key: 'FINAL', step_no: 4, short_label: '终期', status: 'NOT_SUBMITTED', status_cn: '', done: false, route: '/student/final' },
  { key: 'MATERIAL', step_no: 5, short_label: '毕业材料', status: 'NOT_SUBMITTED', status_cn: '', done: false, route: '/student/material' },
  { key: 'DEFENSE', step_no: 6, short_label: '正式答辩', status: 'NOT_SCHEDULED', status_cn: '', done: false, route: '/student/my-defense' },
  { key: 'ARCHIVE', step_no: 7, short_label: '成果归档', status: 'NOT_SUBMITTED', status_cn: '', done: false, route: '/student/my-archive' },
]

const steps = ref<StepItem[]>(DEFAULT_STEPS)

let request = 0
watch(() => [props.activeKey, props.status, props.status ? 0 : workflowRevision.value], async () => {
  if (props.status === 'loading') return
  const current = ++request
  try {
    const res = await progressApi.mine()
    if (current !== request) return
    emit('teacher', res.data?.teacher_name || '')
    if (res.data?.next_action) emit('action', res.data.next_action)
    if (Array.isArray(res.data?.full_lifecycle) && res.data.full_lifecycle.length) {
      steps.value = res.data.full_lifecycle
    }
  } catch {
    /* 保留静态兜底导航，不阻塞主表单 */
  }
}, { immediate: true })
onBeforeUnmount(() => { ++request })
</script>

<template>
  <nav class="stage-ribbon" aria-label="毕业设计全流程导航">
    <button
      v-for="s in steps"
      :key="s.key"
      type="button"
      :aria-current="s.key === props.activeKey ? 'step' : undefined"
      :title="[s.short_label, s.status_cn].filter(Boolean).join(' · ')"
      class="ribbon-item"
      :class="{
        active: s.key === props.activeKey,
        done: s.done,
        locked: s.locked && s.key !== props.activeKey,
      }"
      @click="router.push(s.route)"
    >
      <span class="r-num"><el-icon v-if="s.done"><Check /></el-icon><template v-else>{{ s.step_no }}</template></span>
      <span class="r-name">{{ s.short_label }}</span>
      <span v-if="s.status_cn" class="r-state">{{ s.status_cn }}</span>
    </button>
  </nav>
</template>

<style scoped>
.stage-ribbon {
  display: flex; align-items: center; justify-content: space-between; gap: 4px;
  margin: 0 0 18px; padding: 6px; background: white;
  border: 1px solid var(--gx-border); border-radius: 14px;
}
.ribbon-item {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px; flex: 1 1 auto;
  color: var(--gx-text-body); padding: 8px 4px; font-size: 13px; white-space: nowrap; cursor: pointer;
  border: 0; border-radius: 9px; background: transparent; min-height: 38px; font-weight: 500;
}
.r-num {
  background: var(--gx-page-bg); display: inline-grid; place-items: center;
  width: 21px; height: 21px; font-size: 12px; line-height: 1; border-radius: 50%;
}
.r-state { color: var(--gx-text-sub); font-size: 12px; font-weight: 400; }
.done .r-num { color: var(--gx-success); background: var(--gx-success-bg); }
.locked { color: var(--gx-text-sub); }
.ribbon-item:hover { background: var(--gx-surface-subtle); color: var(--gx-link); }
.active, .active:hover { color: var(--gx-link); background: var(--gx-wash); }
.active .r-num { color: white; background: var(--gx-iris); }
.active .r-state { color: var(--gx-link); }
@media (max-width: 1320px) {
  .r-state { display: none; }
}
@media (max-width: 700px) {
  .stage-ribbon { gap: 0; margin-bottom: 14px; padding: 4px; }
  .ribbon-item { font-size: 11px; flex-direction: column; padding: 6px 2px; gap: 5px; }
  .r-num { width: 19px; height: 19px; font-size: 11px; }
}
@media (max-width: 350px) {
  .ribbon-item { padding-inline: 1px; font-size: 10px; }
}
</style>
