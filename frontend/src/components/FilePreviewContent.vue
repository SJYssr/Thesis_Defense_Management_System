<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import MarkdownIt from 'markdown-it'
import OfficePreview from './OfficePreview.vue'
import PdfPagePreview from './PdfPagePreview.vue'
import request from '@/api/request'
import { currentSessionGeneration } from '@/api/session'

interface Block {
  text?: string
  heading?: boolean
  cells?: string[]
}
interface Preview {
  mode: string
  content?: string
  blocks?: Block[]
  previewable: boolean
  truncated?: boolean
  message?: string
}
const props = defineProps<{ fileId: number; filename: string; archive?: boolean; embedded?: boolean }>()
const preview = ref<Preview>()
const loading = ref(false)
const blobUrl = ref('')
const original = shallowRef<Blob>()
const error = ref('')
const reload = ref(0)
const markdown = new MarkdownIt({ html: false, linkify: true, breaks: true })
// 在查看私人材料时不主动请求作者嵌入的站外图片。
markdown.disable('image')
const rendered = computed(() => markdown.render(preview.value?.content || ''))
const blocks = computed(() => {
  const result: (Block & { rows?: string[][] })[] = []
  for (const block of preview.value?.blocks || []) {
    const last = result.at(-1)
    if (!block.cells) result.push(block)
    else if (last?.rows) last.rows.push(block.cells)
    else result.push({ rows: [block.cells] })
  }
  return result
})

watch(() => [props.fileId, props.archive, reload.value] as const, async ([id, archive], _, cleanup) => {
  const owner = currentSessionGeneration()
  const controller = new AbortController()
  const { signal } = controller
  const active = () => !signal.aborted && owner === currentSessionGeneration()
  cleanup(() => {
    controller.abort()
    if (blobUrl.value) URL.revokeObjectURL(blobUrl.value)
    blobUrl.value = ''
    original.value = undefined
  })
  preview.value = undefined
  error.value = ''
  loading.value = true
  try {
    const prefix = archive ? '/archive-files/' : '/files/'
    const { data } = await request.get<unknown, { data: Preview }>(prefix + id + '/preview', { signal })
    if (!active()) return
    if (data.previewable && data.mode === 'pdf' && !navigator.pdfViewerEnabled) {
      preview.value = data
      return
    }
    if (data.previewable && ['pdf', 'image', 'doc', 'docx', 'pptx'].includes(data.mode)) {
      const blob = await request.get<unknown, Blob>(prefix + id + '/inline', { responseType: 'blob', signal })
      if (!active()) return
      if (data.mode === 'doc' || data.mode === 'docx' || data.mode === 'pptx') original.value = blob
      else blobUrl.value = URL.createObjectURL(blob)
    }
    preview.value = data
  } catch {
    if (active()) error.value = '预览加载失败，请重试或下载原件查看。'
  } finally {
    if (active()) loading.value = false
  }
}, { immediate: true })
</script>

<template>
  <div v-loading="loading" class="preview-body" :class="{ embedded }" :aria-busy="loading">
    <p v-if="error" class="preview-message" role="status">
      {{ error }} <el-button type="primary" link @click="reload++">重试</el-button>
    </p>
    <template v-else-if="preview">
      <p v-if="preview.truncated" class="preview-message">预览仅显示部分内容，完整内容请下载原文件查看。</p>
      <OfficePreview v-if="original && (preview.mode === 'doc' || preview.mode === 'docx' || preview.mode === 'pptx')"
        :key="fileId" :file="original" :format="preview.mode" :filename="filename" @retry="reload++" />
      <PdfPagePreview v-else-if="preview.mode === 'pdf' && preview.previewable && !blobUrl" :key="fileId"
        :file-id="fileId" :archive="archive" :filename="filename" />
      <iframe v-else-if="preview.mode === 'pdf' && blobUrl" :src="blobUrl + '#navpanes=0&view=FitH'" class="pdf-frame" :title="'PDF 预览 · ' + filename" />
      <div v-else-if="preview.mode === 'image' && blobUrl" class="img-wrap">
        <img :src="blobUrl" :alt="filename" />
      </div>
      <div v-else-if="preview.mode === 'markdown'" class="document markdown" v-html="rendered" />
      <div v-else-if="preview.blocks" class="document office">
        <p class="office-note">工作表数据预览 · 公式和样式请查看原件</p>
        <template v-for="(block, index) in blocks" :key="index">
          <div v-if="block.rows" class="sheet">
            <table><tbody><tr v-for="(row, r) in block.rows" :key="r">
              <td v-for="(cell, c) in row" :key="c">{{ cell }}</td>
            </tr></tbody></table>
          </div>
          <h4 v-else-if="block.heading">{{ block.text }}</h4>
          <p v-else>{{ block.text }}</p>
        </template>
        <p v-if="!blocks.length">原件中没有可直接显示的内容，请下载查看。</p>
      </div>
      <pre v-else-if="preview.previewable" class="document plain">{{ preview.content }}</pre>
      <el-empty v-else :description="preview.message || '暂不支持该格式，请下载原文件查看'" />
    </template>
  </div>
</template>

<style scoped>
.preview-body { display: flex; flex-direction: column; min-width: 0; min-height: 220px; flex: 1; overflow: auto; border: 1px solid var(--gx-border); border-radius: 8px; background: #fff; }
.preview-body.embedded { max-height: min(58vh, 720px); flex: none; }
.preview-message { color: var(--gx-warning); font-size: 13px; padding: 14px; margin: 0; background: var(--gx-warning-bg); }
.pdf-frame { border: none; width: 100%; flex: 1; min-height: 68vh; }
.embedded .pdf-frame { min-height: 50vh; }
.img-wrap { display: grid; place-items: center; flex: 1; padding: 12px; background: var(--gx-surface-subtle); }
.img-wrap img { display: block; max-width: 100%; max-height: 75vh; margin: 12px auto; }
.document { width: 100%; box-sizing: border-box; margin: 0 auto; max-width: 920px; padding: clamp(16px, 3vw, 38px); line-height: 1.8; font-size: 14px; color: var(--gx-text-main); white-space: pre-wrap; overflow-wrap: anywhere; }
.office p { margin: 0 0 12px; }
.office .office-note { color: var(--gx-text-sub); font-size: 12px; margin-bottom: 20px; }
.office h4 { font-size: 17px; line-height: 1.5; margin: 12px 0; color: var(--gx-text-main); }
.sheet { overflow-x: auto; margin-bottom: 16px; }
.sheet table { border-collapse: collapse; min-width: 100%; }
.sheet td { min-width: 68px; max-width: 42em; padding: 8px 10px; border: 1px solid var(--gx-border-strong); vertical-align: top; }
.sheet td:first-child { background: var(--gx-surface-subtle); }
.markdown { white-space: normal; }
.markdown :deep(pre) { padding: 12px; background: var(--gx-surface-subtle); overflow-x: auto; }
.markdown :deep(table) { display: block; overflow-x: auto; }
.plain { font-family: var(--gx-mono); font-size: 13px; }
</style>
