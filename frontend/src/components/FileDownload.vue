<script setup lang="ts">
import { computed, ref } from 'vue'
import request from '@/api/request'
import { downloadBlob } from '@/utils/download'
import FilePreviewDrawer from './FilePreviewDrawer.vue'

const PREVIEW_EXTS = new Set([
  'pdf', 'md', 'markdown', 'txt', 'doc', 'docx', 'xlsx', 'pptx', 'png', 'jpg', 'jpeg', 'gif', 'webp',
  'csv', 'json', 'yaml', 'yml', 'xml', 'sql', 'py', 'ts', 'tsx', 'js', 'jsx',
  'vue', 'java', 'c', 'cpp', 'h', 'go', 'rs', 'html', 'css', 'sh',
])

const props = defineProps<{ fileId: number; filename: string; archive?: boolean; disabled?: boolean }>()
const loading = ref(false)
const previewOpen = ref(false)

const canPreview = computed(() => {
  const name = (props.filename || '').toLowerCase()
  const ext = name.includes('.') ? name.split('.').pop() || '' : ''
  return PREVIEW_EXTS.has(ext)
})

async function download() {
  if (props.disabled || loading.value) return
  loading.value = true
  try {
    const path = props.archive ? '/archive-files/' : '/files/'
    const blob = await request.get<unknown, Blob>(path + props.fileId + '/download', { responseType: 'blob' })
    downloadBlob(blob, props.filename)
  } catch {
    // 请求拦截器统一提示下载失败。
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <span class="file-dl-group">
    <el-button v-if="canPreview" type="primary" link :disabled="disabled" @click="previewOpen = true">预览</el-button>
    <el-button type="primary" link :disabled="disabled" :loading="loading" @click="download"><slot>下载</slot></el-button>
    <FilePreviewDrawer
      v-if="canPreview && !disabled"
      v-model="previewOpen"
      :file-id="fileId"
      :filename="filename"
      :archive="archive"
    />
  </span>
</template>

<style scoped>
.file-dl-group { display: inline-flex; align-items: center; gap: 6px; }
</style>
