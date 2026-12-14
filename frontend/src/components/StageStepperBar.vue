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
const emit = defineEmits<{ action: [action: WorkflowAction] }>()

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
      class="ribbon-item"
      :class="{
        active: s.key === props.activeKey,
        done: s.done,
        locked: s.locked && s.key !== props.activeKey,
      }"
      @click="router.push(s.route)"
    >
      <span class="r-num">{{ s.done ? '✓' : s.step_no }}</span>
      <span class="r-name">{{ s.short_label }}</span>
      <span v-if="s.status_cn" class="r-state">{{ s.status_cn }}</span>
    </button>
  </nav>
</template>

<style scoped>
.stage-ribbon {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 10px;
  margin-bottom: 16px;
  background: #ffffff;
  border: 1px solid #e6e6e1;
  border-radius: 10px;
  overflow-x: auto;
}

.ribbon-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 11px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: #52525b;
  font-size: 12.5px;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 0.14s ease, border-color 0.14s ease, color 0.14s ease;
}

.ribbon-item:hover {
  background: #f3f3ef;
  color: #18181b;
}

.ribbon-item.active {
  background: #18181b;
  color: #ffffff;
  font-weight: 600;
}

.ribbon-item.done:not(.active) {
  color: #1b5e4a;
}

.ribbon-item.locked {
  color: #a1a1aa;
}

.r-num {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  font-weight: 600;
  background: #f1f1ec;
  color: #52525b;
}

.ribbon-item.done:not(.active) .r-num {
  background: #edf5f1;
  color: #1b5e4a;
}

.ribbon-item.active .r-num {
  background: rgba(255, 255, 255, 0.2);
  color: #ffffff;
}

.r-state {
  font-size: 11px;
  opacity: 0.78;
}
</style>
