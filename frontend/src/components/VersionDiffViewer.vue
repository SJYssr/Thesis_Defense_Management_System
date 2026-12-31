<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { Right } from '@element-plus/icons-vue'
import { materialApi, stageApi } from '@/api/business'
import { currentSessionGeneration } from '@/api/session'
import { formatDateMinute } from '@/utils/datetime'
import type { ReportFile } from '@/types/api'
import type { DocumentGroup, Version, VersionDiff } from '@/utils/documentDiff'
import DocumentDiff from './DocumentDiff.vue'
import FileDownload from './FileDownload.vue'

const props = defineProps<{
  modelValue: boolean
  stage: string
  role: 'student' | 'teacher' | 'admin'
  reportId?: number | null
  draftFile?: ReportFile
  previousDraft?: ReportFile | null
  draftKey?: string
  materialGroup?: DocumentGroup
}>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean] }>()
const loading = ref(false)
const error = ref(false)
const versions = shallowRef<Version[]>([])
const selected = ref<number[]>([])
const diff = shallowRef<VersionDiff>()
const pair = computed(() => selected.value.map(id => versions.value.find(v => v.version_no === id)!))
function label(item: Version) {
  if (item.version_no === -1) return '上次草稿'
  if (item.version_no === 0) return '当前草稿'
  return `第 ${item.version_no} 版${item.draft ? ' · 草稿' : ''}`
}
const owner = currentSessionGeneration()
let active: AbortController | undefined

function begin() {
  active?.abort()
  const request = new AbortController()
  active = request
  error.value = false
  loading.value = true
  diff.value = undefined
  return request.signal
}

function current(signal: AbortSignal) {
  return !signal.aborted && owner === currentSessionGeneration()
}

async function loadVersions() {
  const signal = begin()
  selected.value = []
  versions.value = []
  try {
    const { role, stage, reportId, draftFile, materialGroup } = props
    if (role !== 'student' && !reportId) return
    let items: Version[]
    if (materialGroup) {
      items = [...materialGroup.versions]
    } else if (role === 'student' && draftFile && props.previousDraft) {
      items = [{ version_no: -1, file: props.previousDraft, draft: true }]
    } else {
      const res = role === 'student' ? await stageApi.versions(stage, signal)
        : role === 'admin' ? await stageApi.adminVersions(stage, reportId!, signal)
        : await stageApi.teacherVersions(stage, reportId!, signal)
      if (!current(signal)) return
      items = [...res.data]
    }
    if (role === 'student' && draftFile && items[0]?.file?.file_id !== draftFile.file_id) {
      items.unshift({ version_no: 0, file: draftFile, draft: true })
    }
    versions.value = items
    selected.value = items.slice(0, 2).reverse().map(v => v.version_no)
    if (selected.value.length === 2) await loadDiff()
  } catch {
    if (current(signal)) error.value = true
  } finally {
    if (current(signal)) loading.value = false
  }
}

async function loadDiff() {
  const [from, to] = selected.value
  const { role, stage, reportId } = props
  if (from == null || to == null || from === to || (role !== 'student' && !reportId)) return
  const signal = begin()
  try {
    let result: VersionDiff
    if (role === 'student' && from === -1 && props.draftKey) {
      result = (await stageApi.draftDiff(stage, props.draftKey, signal)).data
    } else if (props.materialGroup) {
      const [left, right] = pair.value
      if (!left?.file || !right?.file || role === 'admin') throw new Error('所选材料不可用')
      const a = left.file.file_id, b = right.file.file_id
      const res = role === 'student' ? await materialApi.studentDiff(a, b, signal)
        : await materialApi.teacherDiff(reportId!, a, b, signal)
      result = res.data
    } else {
      const res = role === 'student' ? await stageApi.studentDiff(stage, from, to, props.draftKey, signal)
        : role === 'admin' ? await stageApi.adminDiff(stage, reportId!, from, to, signal)
        : await stageApi.teacherDiff(stage, reportId!, from, to, signal)
      result = res.data
    }
    if (current(signal)) diff.value = result
  } catch {
    if (current(signal)) error.value = true
  } finally {
    if (current(signal)) loading.value = false
  }
}

function choose(side: number, version: number) {
  // 右侧始终是较新版，新增和删除的方向不随选择顺序颠倒。
  const pick = [selected.value[1 - side], version]
  selected.value = versions.value.filter(v => pick.includes(v.version_no)).reverse().map(v => v.version_no)
  void loadDiff()
}

// 页面后台刷新时可能返回同一组新对象。只有实际版本变化才重读，避免打断阅读。
const fileListKey = computed(() => props.materialGroup?.versions.map(v => [v.file.file_id, v.draft].join('-')).join(','))
watch([() => props.modelValue, () => props.reportId, () => props.stage, () => props.role,
  () => props.draftKey, () => props.previousDraft?.file_id, fileListKey], () => {
  if (props.modelValue) void loadVersions()
  else {
    active?.abort()
    selected.value = []
    versions.value = []
    diff.value = undefined
  }
}, { immediate: true })
onBeforeUnmount(() => active?.abort())
</script>

<template>
  <el-dialog :model-value="modelValue" :title="versions.length === 1 ? '提交记录' : (materialGroup?.label || '') + '全文版本对比'"
    class="version-dialog" width="min(1320px, 96vw)" top="4vh" append-to-body destroy-on-close
    @update:model-value="emit('update:modelValue', $event)">
    <div class="diff-shell" :aria-busy="loading">
      <div class="pair" :class="{ single: pair.length === 1 }">
        <section v-for="(version, side) in pair" :key="side" class="version">
          <div class="title">
            <template v-if="versions.length > 2">
              <span>{{ side === 0 ? '原版本' : '新版本' }}</span>
              <el-select :model-value="version.version_no" :class="{ wide: materialGroup && version.draft }" :aria-label="side === 0 ? '对比基准' : '目标版本'"
                @change="choose(side, $event)">
                <el-option v-for="v in versions" :key="v.version_no" :label="label(v)" :value="v.version_no"
                  :disabled="v.version_no === selected[1 - side]">
                  {{ label(v) }}　{{ formatDateMinute(v.submitted_at || v.file?.uploaded_at) }}
                  <span v-if="materialGroup" class="option-file" :title="v.file?.original_name">{{ v.file?.original_name }}</span>
                </el-option>
              </el-select>
            </template>
            <strong v-else>{{ label(version) }}</strong>
            <time>{{ formatDateMinute(version.submitted_at || version.file?.uploaded_at) }}</time>
          </div>
          <div v-if="version.file" class="original">
            <span :title="version.file.original_name">{{ version.file.original_name }}</span>
            <FileDownload :key="version.file.file_id" :file-id="version.file.file_id" :filename="version.file.original_name" />
          </div>
          <div v-else class="original">在线填写的报告</div>
        </section>
        <el-icon v-if="pair.length === 2" class="arrow"><Right /></el-icon>
      </div>
      <div v-if="error" class="empty" role="status">
        {{ versions.length ? '对比失败，请核对版本后重试。' : '提交记录读取失败。' }}
        <el-button type="primary" link @click="versions.length ? loadDiff() : loadVersions()">重试</el-button>
      </div>
      <el-skeleton v-else-if="loading" :rows="3" class="empty" aria-label="正在读取版本" />
      <p v-else-if="!versions.length" class="empty">暂无提交记录。</p>
      <p v-else-if="versions.length === 1" class="empty">目前只有一版，提交下一版后可以对比。</p>
      <DocumentDiff v-else-if="diff" :diff="diff" :labels="pair.map(label)" :versions="pair" />
    </div>
  </el-dialog>
</template>

<style scoped>
.diff-shell { display: flex; flex-direction: column; max-height: calc(92dvh - 112px); color: var(--gx-text-body); font-size: 14px; }
.pair { flex-shrink: 0; display: grid; grid-template-columns: minmax(0, 1fr) 58px minmax(0, 1fr); align-items: center; }
.pair.single { grid-template-columns: 1fr; }
.version { display: grid; gap: 8px; min-width: 0; }
.title, .original { display: flex; gap: 10px; align-items: center; min-width: 0; }
.title { flex-wrap: wrap; color: var(--gx-text-main); font-weight: 550; }
.title .el-select { width: 124px; }
.title time { font-size: 13px; color: var(--gx-text-sub); font-variant-numeric: tabular-nums; font-weight: 400; }
.original { font-size: 13px; justify-content: space-between; }
.original > span:first-child { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.original > span:last-child { flex: none; }
.arrow { grid-column: 2; grid-row: 1; justify-self: center; color: var(--gx-text-sub); font-size: 19px; }
.empty { padding: 24px 0 12px; margin: 0; text-align: center; }
@media (max-width: 700px) {
  .diff-shell { max-height: calc(90dvh - 88px); }
  .pair { grid-template-columns: minmax(0, 1fr); gap: 10px; }
  .arrow { display: none; }
  .version + .version { padding-top: 10px; border-top: 1px solid var(--gx-border); }
  .title .el-select { width: 110px; }
  .title time { font-size: 12px; }
  .version { gap: 4px; }
  .title { gap: 6px; }
}
@media (max-height: 620px) {
  .diff-shell { max-height: none; }
  .diff-shell :deep(.panes) { max-height: 65dvh; }
}
.title .el-select.wide { width: 142px; }
.option-file { display: inline-block; vertical-align: bottom; max-width: min(200px, 25vw); margin-left: 12px;
  overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
@media (max-width: 700px) { .option-file { display: none; } }
</style>
