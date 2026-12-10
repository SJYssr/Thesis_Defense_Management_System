<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { stageApi } from '@/api/business'
import { formatDateTime } from '@/utils/datetime'

const props = defineProps<{
  modelValue: boolean
  stage: string
  role: 'student' | 'teacher' | 'admin'
  reportId?: number | null
}>()
const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void }>()

const loading = ref(false)
const versions = ref<any[]>([])
const fromV = ref<number | null>(null)
const toV = ref<number | null>(null)
const onlyChanged = ref(true)
const diffData = ref<any>(null)

const visibleFields = computed(() => {
  const list = diffData.value?.fields || []
  return onlyChanged.value ? list.filter((f: any) => f.changed) : list
})

async function loadVersions() {
  loading.value = true
  diffData.value = null
  try {
    let res: any
    if (props.role === 'student') res = await stageApi.versions(props.stage)
    else if (props.role === 'admin' && props.reportId) res = await stageApi.adminVersions(props.stage, props.reportId)
    else if (props.reportId) res = await stageApi.teacherVersions(props.stage, props.reportId)
    versions.value = res?.data || []
    if (versions.value.length >= 2) {
      toV.value = versions.value[0].version_no
      fromV.value = versions.value[1].version_no
      await loadDiff()
    }
  } finally {
    loading.value = false
  }
}

async function loadDiff() {
  if (!fromV.value || !toV.value) return
  loading.value = true
  try {
    let res: any
    if (props.role === 'student') res = await stageApi.studentDiff(props.stage, fromV.value, toV.value)
    else if (props.role === 'admin' && props.reportId) res = await stageApi.adminDiff(props.stage, props.reportId, fromV.value, toV.value)
    else if (props.reportId) res = await stageApi.teacherDiff(props.stage, props.reportId, fromV.value, toV.value)
    diffData.value = res?.data || null
  } finally {
    loading.value = false
  }
}

watch(
  () => [props.modelValue, props.reportId, props.stage],
  ([open]) => {
    if (open) loadVersions()
  },
)
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    title="历史版本变更对比（Diff）"
    width="820px"
    append-to-body
    destroy-on-close
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div v-loading="loading" class="diff-shell">
      <div v-if="versions.length < 2" class="diff-empty">
        <el-empty description="当前提交版本少于 2 个，至少提交 2 次后可查看版本变更对比" />
      </div>
      <template v-else>
        <div class="diff-bar">
          <div class="diff-selects">
            <span class="lbl">对比基准</span>
            <el-select v-model="fromV" size="small" style="width: 120px" @change="loadDiff">
              <el-option v-for="v in versions" :key="v.version_no" :label="`v${v.version_no}`" :value="v.version_no" />
            </el-select>
            <span class="arrow">→</span>
            <span class="lbl">目标版本</span>
            <el-select v-model="toV" size="small" style="width: 120px" @change="loadDiff">
              <el-option v-for="v in versions" :key="v.version_no" :label="`v${v.version_no}`" :value="v.version_no" />
            </el-select>
          </div>
          <div class="diff-meta">
            <el-checkbox v-model="onlyChanged">仅看有变更字段（{{ diffData?.changed_fields_count ?? 0 }}）</el-checkbox>
          </div>
        </div>

        <div v-if="diffData" class="diff-time-row">
          <span>v{{ diffData.from_version }} 提交于 {{ formatDateTime(diffData.from_submitted_at) }}</span>
          <span>v{{ diffData.to_version }} 提交于 {{ formatDateTime(diffData.to_submitted_at) }}</span>
        </div>

        <el-empty v-if="diffData && !visibleFields.length" description="所选两个版本内容完全一致" />

        <div v-else class="diff-list">
          <section v-for="f in visibleFields" :key="f.field" class="diff-card">
            <header class="diff-card-head">
              <strong>{{ f.label }}</strong>
              <span class="diff-badge" :class="f.changed ? 'changed' : 'same'">{{ f.changed ? '有改动' : '无变化' }}</span>
            </header>
            <div class="diff-lines">
              <div
                v-for="(line, idx) in f.lines"
                :key="idx"
                class="diff-line"
                :class="`op-${line.op}`"
              >
                <span class="diff-mark">{{ line.op === 'add' ? '+' : line.op === 'remove' ? '-' : ' ' }}</span>
                <span class="diff-text">{{ line.text || ' ' }}</span>
              </div>
              <div v-if="!f.lines.length" class="diff-line op-equal">
                <span class="diff-mark"> </span>
                <span class="diff-text">（空）</span>
              </div>
            </div>
          </section>
        </div>
      </template>
    </div>
  </el-dialog>
</template>

<style scoped>
.diff-shell { min-height: 220px; }
.diff-bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; padding-bottom: 12px; border-bottom: 1px solid #efefe9; margin-bottom: 10px; }
.diff-selects { display: flex; align-items: center; gap: 8px; }
.lbl { font-size: 12.5px; color: #52525b; }
.arrow { color: #71717a; font-weight: 600; }
.diff-time-row { display: flex; justify-content: space-between; font-size: 12px; color: #71717a; margin-bottom: 12px; }
.diff-list { display: flex; flex-direction: column; gap: 12px; max-height: 60vh; overflow-y: auto; }
.diff-card { border: 1px solid #e6e6e1; border-radius: 8px; overflow: hidden; }
.diff-card-head { display: flex; align-items: center; justify-content: space-between; padding: 8px 14px; background: #fafaf8; border-bottom: 1px solid #efefe9; font-size: 13px; color: #18181b; }
.diff-badge { font-size: 11px; padding: 1px 8px; border-radius: 5px; font-weight: 500; }
.diff-badge.changed { color: #925b0a; background: #fdf6e7; }
.diff-badge.same { color: #71717a; background: #f4f4f5; }
.diff-lines { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12.5px; line-height: 1.65; }
.diff-line { display: flex; gap: 8px; padding: 2px 12px; white-space: pre-wrap; word-break: break-word; }
.diff-mark { width: 14px; flex-shrink: 0; font-weight: 700; user-select: none; }
.diff-text { flex: 1; min-width: 0; }
.op-add { background: #ecfdf5; color: #065f46; }
.op-remove { background: #fef2f2; color: #991b1b; text-decoration: line-through; }
.op-equal { background: #fff; color: #3f3f46; }
</style>
