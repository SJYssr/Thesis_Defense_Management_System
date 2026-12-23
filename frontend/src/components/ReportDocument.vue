<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Document, Upload } from '@element-plus/icons-vue'
import { uploadApi } from '@/api/common'
import { formatReportSize, validateReport } from '@/utils/reportFile'
import { formatDateTime } from '@/utils/datetime'
import type { ReportFile, UploadPolicy } from '@/types/api'
import FileDownload from './FileDownload.vue'
import FilePreviewContent from './FilePreviewContent.vue'

const props = defineProps<{
  label: string
  file?: ReportFile | null
  canUpload?: boolean
  busy?: boolean
  progress?: number | null
}>()
const emit = defineEmits<{ upload: [file: File] }>()
const policy = ref<UploadPolicy | null>(null)
const loading = ref(false)
const accept = computed(() => policy.value?.stage_report?.join(',') || '')
const rules = computed(() => {
  if (!accept.value || !policy.value) return ''
  const types = policy.value.stage_report.map(ext => ext.slice(1).toUpperCase()).join('、')
  return types + ' · 单个文件不超过 ' + policy.value.max_upload_size_mb + ' MB'
})
async function loadPolicy() {
  if (loading.value || policy.value) return
  loading.value = true
  try {
    const { data } = await uploadApi.policy()
    if (data.stage_report?.length) policy.value = data
  } catch { /* 显示重试入口，避免使用过期的格式或大小限制。 */ }
  finally { loading.value = false }
}
watch(() => props.canUpload, value => { if (value) void loadPolicy() }, { immediate: true })

function selectFile(file: File) {
  if (!props.busy && props.canUpload) {
    const problem = validateReport(file, policy.value)
    if (problem) ElMessage.warning(problem)
    else emit('upload', file)
  }
  return false
}
</script>

<template>
  <section class="report-document" :aria-label="label + '原件'">
    <div v-if="file" class="file-bar">
      <el-icon class="file-icon" :size="21" aria-hidden="true"><Document /></el-icon>
      <div class="file-name">
        <strong>{{ file.original_name }}</strong>
        <small>只读预览 · {{ formatReportSize(file.size) }} · {{ formatDateTime(file.uploaded_at) }}</small>
      </div>
      <FileDownload :key="file.file_id" :file-id="file.file_id" :filename="file.original_name">下载原件</FileDownload>
    </div>
    <template v-if="canUpload">
      <el-skeleton v-if="loading" :rows="1" aria-label="读取上传规则" />
      <div v-else-if="!policy" role="status">
        上传规则读取失败。<el-button type="primary" link @click="loadPolicy">重试</el-button>
      </div>
      <div v-else-if="progress != null" class="file-progress" role="status">
        <span>{{ progress < 100 ? '正在上传' : '正在读取原件' }}</span>
        <el-progress :percentage="progress" :stroke-width="6" />
      </div>
      <div v-else-if="file" class="replace-bar">
        <el-upload :accept="accept" :show-file-list="false" :disabled="busy" :before-upload="selectFile">
          <el-button plain :disabled="busy" size="small">替换文件</el-button>
        </el-upload>
        <small>{{ rules }}</small>
      </div>
      <el-upload v-else drag :accept="accept" :show-file-list="false" :disabled="busy"
        :before-upload="selectFile" class="report-upload">
        <el-icon :size="29" aria-hidden="true"><Upload /></el-icon>
        <strong>拖入{{ label }}，或<span>选择文件</span></strong>
        <small>{{ rules }}</small>
      </el-upload>
    </template>
    <FilePreviewContent v-if="file" :file-id="file.file_id" :filename="file.original_name" embedded />
  </section>
</template>

<style scoped>
.report-document { display: grid; grid-template-columns: minmax(0, 1fr); gap: 14px; min-width: 0; }
.file-bar, .replace-bar { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; min-width: 0; }
.file-bar { background: var(--gx-surface-subtle); padding: 14px; border-radius: 12px; }
.file-bar .file-icon { width: 38px; height: 42px; color: var(--gx-link); background: var(--gx-wash); border-radius: 8px; }
.file-name { display: grid; gap: 4px; flex: 1; min-width: min(165px,100%); }
.file-name strong { color: var(--gx-text-main); font-size: 14px; font-weight: 550; overflow-wrap: anywhere; }
small { font-size: 12px; line-height: 1.7; color: var(--gx-text-sub); overflow-wrap: anywhere; }
.file-progress { font-size: 13px; line-height: 2; color: var(--gx-link); padding: 20px 10px; }
.report-upload :deep(.el-upload-dragger) {
  display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px;
  min-height: 186px; padding: 28px 16px; border: 1.5px dashed var(--gx-primary-border);
  background: #f7f8ff; border-radius: 13px;
}
.report-upload :deep(.el-upload-dragger:hover), .report-upload :deep(.is-dragover) {
  border-color: var(--gx-primary); background: var(--gx-wash);
}
.report-upload .el-icon { color: var(--gx-primary); }
.report-upload strong { font-size: 15px; line-height: 1.6; color: var(--gx-text-body); font-weight: 500; }
.report-upload span { font-weight: 600; color: var(--gx-link); }
</style>
