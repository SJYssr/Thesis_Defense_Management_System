<script setup lang="ts">
import FileDownload from './FileDownload.vue'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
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

let request = 0
const error = ref(false)
const selectedFiles = computed(() => versions.value.filter(v => v.file &&
  (versions.value.length === 1 || v.version_no === fromV.value || v.version_no === toV.value)))
const visibleFields = computed(() => {
  const list = diffData.value?.fields || []
  return onlyChanged.value ? list.filter((f: any) => f.changed) : list
})

async function loadVersions() {
  const ticket = ++request
  versions.value = []
  error.value = false
  loading.value = true
  diffData.value = null
  try {
    let res: any
    if (props.role === 'student') res = await stageApi.versions(props.stage)
    else if (props.role === 'admin' && props.reportId) res = await stageApi.adminVersions(props.stage, props.reportId)
    else if (props.reportId) res = await stageApi.teacherVersions(props.stage, props.reportId)
    if (ticket !== request) return
    versions.value = res?.data || []
    if (versions.value.length >= 2) {
      toV.value = versions.value[0].version_no
      fromV.value = versions.value[1].version_no
      await loadDiff()
    }
  } catch {
    if (ticket === request) error.value = true
  } finally {
    if (ticket === request) loading.value = false
  }
}

async function loadDiff() {
  if (!fromV.value || !toV.value) return
  const ticket = ++request
  error.value = false
  diffData.value = null
  loading.value = true
  try {
    let res: any
    if (props.role === 'student') res = await stageApi.studentDiff(props.stage, fromV.value, toV.value)
    else if (props.role === 'admin' && props.reportId) res = await stageApi.adminDiff(props.stage, props.reportId, fromV.value, toV.value)
    else if (props.reportId) res = await stageApi.teacherDiff(props.stage, props.reportId, fromV.value, toV.value)
    if (ticket === request) diffData.value = res?.data || null
  } catch {
    if (ticket === request) error.value = true
  } finally {
    if (ticket === request) loading.value = false
  }
}

watch(
  () => [props.modelValue, props.reportId, props.stage],
  ([open]) => {
    if (open) void loadVersions()
    else { ++request; versions.value = []; diffData.value = null }
  },
)
onBeforeUnmount(() => { ++request })
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    title="提交记录与版本对比"
    width="min(820px, 96vw)"
    append-to-body
    destroy-on-close
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div v-loading="loading" class="diff-shell">
      <div v-if="error" role="status">记录读取失败。<el-button type="primary" link @click="loadVersions">重试</el-button></div>
      <div v-for="v in selectedFiles" :key="v.id" class="version-original">
        <strong>第 {{ v.version_no }} 版</strong>
        <span>{{ v.file.original_name }} · {{ formatDateTime(v.submitted_at) }}</span>
        <FileDownload :file-id="v.file.file_id" :filename="v.file.original_name" />
      </div>
      <div v-if="versions.length < 2 && !loading && !selectedFiles.length && !error" class="diff-empty">
        <el-empty description="暂无可对比的版本" />
      </div>
      <template v-if="versions.length >= 2">
        <div class="diff-bar">
          <div class="diff-selects">
            <span class="lbl">对比基准</span>
            <el-select v-model="fromV" aria-label="对比基准" size="small" style="width: 120px" @change="loadDiff">
              <el-option v-for="v in versions" :key="v.version_no" :label="`v${v.version_no}`" :value="v.version_no" />
            </el-select>
            <span class="arrow">→</span>
            <span class="lbl">目标版本</span>
            <el-select v-model="toV" aria-label="目标版本" size="small" style="width: 120px" @change="loadDiff">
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

        <p v-if="selectedFiles.length" class="diff-note">只比较提取到的文字与文件名。图表和排版请打开原件核对。</p>
        <el-empty v-if="diffData && !visibleFields.length"
          :description="selectedFiles.length ? '可提取的文字与文件名一致' : '所选两个版本内容完全一致'" />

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
.version-original { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; font-size: 13px; padding: 10px; background: var(--gx-surface-subtle); margin-bottom: 12px; border-radius: 6px; }
.version-original > span:first-of-type { flex: 1; overflow-wrap: anywhere; }
.diff-note { font-size: 13px; color: var(--gx-text-body); }
.diff-shell { min-height: 220px; }
.diff-bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; padding-bottom: 12px; border-bottom: 1px solid var(--gx-border); margin-bottom: 10px; }
.diff-selects { display: flex; align-items: center; gap: 8px; }
@media (max-width: 540px) {
  .diff-selects { display: grid; grid-template-columns: auto minmax(0, 1fr); width: 100%; }
  .diff-selects .arrow { display: none; }
  .diff-selects :deep(.el-select) { width: 100% !important; }
  .diff-time-row { flex-direction: column; gap: 6px; }
  .version-original > span:first-of-type { flex-basis: 100%; }
}
.lbl { font-size: 12.5px; color: var(--gx-text-body); }
.arrow { color: var(--gx-text-sub); font-weight: 600; }
.diff-time-row { display: flex; justify-content: space-between; font-size: 12px; color: var(--gx-text-sub); margin-bottom: 12px; }
.diff-list { display: flex; flex-direction: column; gap: 12px; max-height: 60vh; overflow-y: auto; }
.diff-card { flex: none; border: 1px solid var(--gx-border); border-radius: 8px; overflow: hidden; }
.diff-card-head { display: flex; align-items: center; justify-content: space-between; padding: 8px 14px; background: var(--gx-surface-subtle); border-bottom: 1px solid var(--gx-border); font-size: 13px; color: var(--gx-text-main); }
.diff-badge { font-size: 11px; padding: 1px 8px; border-radius: 5px; font-weight: 500; }
.diff-badge.changed { color: var(--gx-warning); background: var(--gx-warning-bg); }
.diff-badge.same { color: var(--gx-text-sub); background: var(--gx-surface-subtle); }
.diff-lines { font-family: var(--gx-mono); font-size: 12.5px; line-height: 1.65; }
.diff-line { display: flex; gap: 8px; padding: 2px 12px; white-space: pre-wrap; word-break: break-word; }
.diff-mark { width: 14px; flex-shrink: 0; font-weight: 700; user-select: none; }
.diff-text { flex: 1; min-width: 0; }
.op-add { background: #ecfdf5; color: #065f46; }
.op-remove { background: var(--gx-danger-bg); color: #991b1b; text-decoration: line-through; }
.op-equal { background: #fff; color: var(--gx-text-body); }
</style>
