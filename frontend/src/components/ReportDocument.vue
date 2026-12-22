<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Document, UploadFilled } from '@element-plus/icons-vue'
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
        <el-icon :size="38" aria-hidden="true"><UploadFilled /></el-icon>
        <strong>拖入{{ label }}，或<span>选择文件</span></strong>
        <small>{{ rules }}</small>
      </el-upload>
    </template>
    <FilePreviewContent v-if="file" :file-id="file.file_id" :filename="file.original_name" embedded />
  </section>
</template>

<style scoped>
.report-document { display: grid; grid-template-columns: minmax(0, 1fr); gap: 12px; min-width: 0; }
.file-bar, .replace-bar { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; min-width: 0; }
.file-icon { width: 38px; height: 44px; color: #1b634b; background: #ecf6f1; border-radius: 7px; }
.file-name { display: grid; gap: 4px; flex: 1; min-width: min(165px,100%); }
.file-name strong { color: #20312b; font-size: 14px; font-weight: 600; overflow-wrap: anywhere; }
small { font-size: 12px; line-height: 1.6; color: #616b66; }
.file-progress { font-size: 13px; line-height: 2; color: #1b5e4a; padding: 20px 10px; }
.report-upload :deep(.el-upload-dragger) { display: flex; flex-direction: column; align-items: center; gap: 12px; padding: 44px 14px; border-color: #aac9bc; background: #f7fbf9; border-radius: 10px; }
.report-upload :deep(.el-upload-dragger:hover), .report-upload :deep(.is-dragover) { border-color: #1b5e4a; background: #eef7f2; }
.report-upload .el-icon { color: #33755e; }
.report-upload strong { font-size: 15px; line-height: 1.6; color: #20312b; font-weight: 500; }
.report-upload span { font-weight: 600; color: #1b5e4a; text-decoration: underline; text-underline-offset: 4px; }
</style>
