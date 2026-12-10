<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import MarkdownIt from 'markdown-it'
import request from '@/api/request'
import { downloadBlob } from '@/utils/download'

const props = defineProps<{
  modelValue: boolean
  fileId: number | null
  filename: string
  archive?: boolean
}>()
const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void }>()

const md = new MarkdownIt({ html: false, linkify: true, breaks: true })
const loading = ref(false)
const downloading = ref(false)
const preview = ref<any>(null)
const blobUrl = ref<string | null>(null)
const errorMsg = ref('')

const renderedMd = computed(() => (preview.value?.mode === 'markdown' ? md.render(preview.value.content || '') : ''))

function cleanupBlob() {
  if (blobUrl.value) {
    URL.revokeObjectURL(blobUrl.value)
    blobUrl.value = null
  }
}

async function loadPreview() {
  cleanupBlob()
  preview.value = null
  errorMsg.value = ''
  if (!props.fileId) return
  loading.value = true
  try {
    const res: any = props.archive
      ? await request.get(`/archive-files/${props.fileId}/preview`)
      : await request.get(`/files/${props.fileId}/preview`)
    const data = res.data
    preview.value = data
    if (data?.previewable && (data.mode === 'pdf' || data.mode === 'image')) {
      const blob = props.archive
        ? await request.get<unknown, Blob>(`/archive-files/${props.fileId}/inline`, { responseType: 'blob' })
        : await request.get<unknown, Blob>(`/files/${props.fileId}/inline`, { responseType: 'blob' })
      blobUrl.value = URL.createObjectURL(blob)
    }
  } catch (err: any) {
    errorMsg.value = err?.message || '预览加载失败，请尝试直接下载原文件'
  } finally {
    loading.value = false
  }
}

async function onDownload() {
  if (!props.fileId || downloading.value) return
  downloading.value = true
  try {
    const blob = props.archive
      ? await request.get<unknown, Blob>(`/archive-files/${props.fileId}/download`, { responseType: 'blob' })
      : await request.get<unknown, Blob>(`/files/${props.fileId}/download`, { responseType: 'blob' })
    downloadBlob(blob, preview.value?.original_name || props.filename)
  } finally {
    downloading.value = false
  }
}

watch(
  () => [props.modelValue, props.fileId],
  ([open]) => {
    if (open) loadPreview()
    else cleanupBlob()
  },
)
onBeforeUnmount(cleanupBlob)
</script>

<template>
  <el-drawer
    :model-value="modelValue"
    :title="preview?.original_name || filename || '文档在线预览'"
    size="78%"
    append-to-body
    destroy-on-close
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div v-loading="loading" class="preview-shell">
      <div class="preview-bar">
        <span class="preview-meta">
          {{ preview?.extension ? preview.extension.toUpperCase() : 'FILE' }}
          <template v-if="preview?.size"> · {{ (preview.size / 1024).toFixed(1) }} KB</template>
          <template v-if="preview?.truncated"> · 仅展示前 512 KB 内容</template>
        </span>
        <el-button type="primary" size="small" :loading="downloading" @click="onDownload">下载原文件</el-button>
      </div>

      <el-alert v-if="errorMsg" type="error" :title="errorMsg" :closable="false" show-icon />

      <iframe
        v-else-if="preview?.mode === 'pdf' && blobUrl"
        :src="blobUrl"
        class="pdf-frame"
        title="PDF 在线预览"
      />

      <div v-else-if="preview?.mode === 'image' && blobUrl" class="img-wrap">
        <img :src="blobUrl" :alt="preview.original_name" class="preview-img" />
      </div>

      <div v-else-if="preview?.mode === 'markdown'" class="md-box" v-html="renderedMd" />

      <div v-else-if="preview?.mode === 'docx'" class="docx-box">{{ preview.content || '（文档正文为空）' }}</div>

      <pre v-else-if="preview?.mode === 'text'" class="code-box">{{ preview.content }}</pre>

      <el-empty v-else-if="preview && !preview.previewable" :description="preview.message || '当前格式暂不支持在线预览'">
        <el-button type="primary" :loading="downloading" @click="onDownload">下载到本地查看</el-button>
      </el-empty>
    </div>
  </el-drawer>
</template>

<style scoped>
.preview-shell { display: flex; flex-direction: column; height: 100%; min-height: 480px; gap: 12px; }
.preview-bar { display: flex; align-items: center; justify-content: space-between; padding-bottom: 10px; border-bottom: 1px solid #efefe9; }
.preview-meta { font-size: 12.5px; color: #71717a; font-variant-numeric: tabular-nums; }
.pdf-frame { width: 100%; flex: 1; min-height: 74vh; border: 1px solid #e6e6e1; border-radius: 8px; background: #fff; }
.img-wrap { flex: 1; display: grid; place-items: center; overflow: auto; background: #fafaf8; border-radius: 8px; padding: 16px; }
.preview-img { max-width: 100%; max-height: 74vh; object-fit: contain; border-radius: 6px; }
.md-box { flex: 1; overflow: auto; background: #fff; border: 1px solid #e6e6e1; border-radius: 8px; padding: 20px 24px; line-height: 1.75; color: #27272a; font-size: 14px; }
.md-box :deep(pre) { background: #f4f4f1; padding: 12px 14px; border-radius: 6px; overflow-x: auto; }
.docx-box { flex: 1; overflow: auto; white-space: pre-wrap; line-height: 1.8; font-size: 14px; color: #27272a; background: #fafaf8; border: 1px solid #e6e6e1; border-radius: 8px; padding: 20px 24px; }
.code-box { flex: 1; overflow: auto; margin: 0; background: #fafaf8; border: 1px solid #e6e6e1; border-radius: 8px; padding: 16px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12.5px; line-height: 1.65; color: #18181b; }
</style>
