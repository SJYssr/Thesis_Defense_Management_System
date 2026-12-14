<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { currentSessionGeneration } from '@/api/session'

interface SubmissionBlock {
  kind: 'NOT_OPEN' | 'LATE_DENIED' | 'CLOSED'
  message: string
  retry_after_seconds?: number
}
const props = defineProps<{
  block: SubmissionBlock
  busy: boolean
  read: () => Promise<{ data: { submission_block?: SubmissionBlock | null; can_edit: boolean; id?: number; cycle_id?: number } }>
  recordId?: number
  cycleId?: number
}>()
const emit = defineEmits<{ checked: [block: SubmissionBlock | null] }>()
const loading = ref(false)
const issue = ref('')
const generation = currentSessionGeneration()
let timer: ReturnType<typeof setTimeout> | undefined
let request = 0

function schedule() {
  clearTimeout(timer)
  issue.value = ''
  loading.value = false
  ++request
  const seconds = props.block.retry_after_seconds
  if (seconds && !props.busy && !document.hidden) {
    timer = setTimeout(check, Math.min(seconds * 1000, 2_147_000_000))
  }
}

async function check() {
  if (loading.value || props.busy || document.hidden || generation !== currentSessionGeneration()) return
  const id = ++request
  clearTimeout(timer)
  loading.value = true
  issue.value = ''
  try {
    const { data } = await props.read()
    if (id !== request || generation !== currentSessionGeneration()) return
    if (!data.can_edit || props.recordId !== data.id || props.cycleId !== data.cycle_id) {
      issue.value = '材料或学年已变化，请保留当前输入，重新打开页面核对。'
      return
    }
    // 只刷新时间窗，不用服务器上的旧稿替换本地输入。
    emit('checked', data.submission_block ?? null)
  } catch {
    if (id === request) issue.value = '暂时无法核对开放时间，当前输入已保留。'
  } finally {
    if (id === request) loading.value = false
  }
}

watch(() => [props.block, props.busy, props.recordId, props.cycleId], schedule)
onMounted(() => {
  schedule()
  document.addEventListener('visibilitychange', check)
})
onBeforeUnmount(() => {
  ++request
  clearTimeout(timer)
  document.removeEventListener('visibilitychange', check)
})
</script>

<template>
  <div class="window-note" role="status">
    <div>
      <strong>{{ block.message }}</strong>
      <div>{{ issue || (block.kind === 'NOT_OPEN' ? '可先准备材料，到开放时间会自动重新检查。' : '仍可准备材料，正式提交前请联系教师。') }}</div>
    </div>
    <el-button size="small" :loading="loading" :disabled="busy" @click="check">重新检查</el-button>
  </div>
</template>

<style scoped>
.window-note {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 16px;
  margin: 12px 0 18px;
  padding: 12px 14px;
  border-left: 3px solid var(--el-color-warning);
  background: var(--el-color-warning-light-9);
  font-size: 13px;
  line-height: 1.65;
  overflow-wrap: anywhere;
}
</style>
