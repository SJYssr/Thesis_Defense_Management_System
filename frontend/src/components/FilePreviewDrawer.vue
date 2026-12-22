<script setup lang="ts">
import { ref } from 'vue'
import request from '@/api/request'
import { currentSessionGeneration } from '@/api/session'
import { downloadBlob } from '@/utils/download'
import FilePreviewContent from './FilePreviewContent.vue'

const props = defineProps<{ modelValue: boolean; fileId: number | null; filename: string; archive?: boolean }>()
const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void }>()
const downloading = ref(false)
async function onDownload() {
  const { fileId, filename, archive } = props
  if (!fileId || downloading.value) return
  const owner = currentSessionGeneration()
  downloading.value = true
  try {
    const prefix = archive ? '/archive-files/' : '/files/'
    const blob = await request.get<unknown, Blob>(prefix + fileId + '/download', { responseType: 'blob' })
    if (owner === currentSessionGeneration()) downloadBlob(blob, filename)
  } catch { /* 请求拦截器提示失败。 */ }
  finally { downloading.value = false }
}
</script>

<template>
  <el-drawer :model-value="modelValue" :title="filename || '文档在线预览'" size="min(980px, 96vw)"
    append-to-body destroy-on-close @update:model-value="emit('update:modelValue', $event)">
    <div v-if="modelValue && fileId" class="preview-shell">
      <div class="preview-bar">
        <el-button type="primary" size="small" :loading="downloading" @click="onDownload">下载原文件</el-button>
      </div>
      <FilePreviewContent :file-id="fileId" :filename="filename" :archive="archive" />
    </div>
  </el-drawer>
</template>

<style scoped>
.preview-shell { display: flex; flex-direction: column; height: 100%; gap: 12px; }
.preview-bar { display: flex; justify-content: flex-end; }
</style>
