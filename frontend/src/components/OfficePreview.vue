<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import { ArrowLeft, ArrowRight, FullScreen, Minus, Plus } from '@element-plus/icons-vue'
import { shell, type Viewer } from './office/viewer'

const props = defineProps<{ file: Blob; format: 'doc' | 'docx' | 'pptx'; filename: string }>()
defineEmits<{ retry: [] }>()
const container = ref<HTMLElement>()
const page = ref(1)
const total = ref(0)
const zoom = ref(100)
const failed = ref(false)
const canExpand = ref(document.fullscreenEnabled)
const controller = new AbortController()
const { signal } = controller
let viewer: Viewer | undefined

async function open(event: Event) {
  const doc = (event.target as HTMLIFrameElement).contentDocument
  const root = doc?.getElementById('pages')
  if (!root || signal.aborted) return
  try {
    const loaders = {
      doc: () => import('./office/legacyWord'),
      docx: () => import('./office/word'),
      pptx: () => import('./office/slides'),
    }
    const { openViewer } = await loaders[props.format]()
    if (signal.aborted) return
    viewer = await openViewer(root, props.file, signal, current => { page.value = current })
    if (!signal.aborted) total.value = viewer.count
  } catch {
    if (!signal.aborted) failed.value = true
    controller.abort()
  }
}
async function changeZoom(value: number) {
  if (!viewer) return
  zoom.value = value
  try { await viewer.zoom(value) } catch {
    if (!signal.aborted) failed.value = true
    controller.abort()
  }
}
async function expand() {
  try {
    if (document.fullscreenElement === container.value) await document.exitFullscreen()
    else await container.value?.requestFullscreen()
  } catch { canExpand.value = false }
}
onBeforeUnmount(() => controller.abort())
</script>

<template>
  <div ref="container" class="office-viewer" :aria-busy="!total && !failed">
    <p v-if="failed" class="preview-status" role="alert">
      暂时无法显示{{ format !== 'pptx' ? ' Word 文档' : '演示文稿' }}，可下载原件查看。
      <el-button link type="primary" @click="$emit('retry')">重试</el-button>
    </p>
    <template v-else>
      <div v-if="total" class="office-tools" role="group" aria-label="预览工具">
        <span v-if="format === 'doc'">连续阅读</span>
        <div v-else>
          <el-button :icon="ArrowLeft" text size="small" :disabled="page <= 1" aria-label="上一页"
            @click="viewer?.goTo(page - 1)" />
          <span aria-live="polite">{{ page }} / {{ total }}</span>
          <el-button :icon="ArrowRight" text size="small" :disabled="page >= total" aria-label="下一页"
            @click="viewer?.goTo(page + 1)" />
        </div>
        <div>
          <el-button :icon="Minus" text size="small" :disabled="zoom <= 50" aria-label="缩小" @click="changeZoom(zoom - 25)" />
          <el-button text size="small" title="恢复适应宽度" aria-label="恢复适应宽度" @click="changeZoom(100)">
            {{ zoom }}%
          </el-button>
          <el-button :icon="Plus" text size="small" :disabled="zoom >= 300" aria-label="放大" @click="changeZoom(zoom + 25)" />
        </div>
        <el-button v-if="canExpand" :icon="FullScreen" text size="small" aria-label="切换全屏" @click="expand" />
      </div>
      <p v-else role="status" class="preview-status">正在打开{{ format !== 'pptx' ? ' Word 文档' : '演示文稿' }}…</p>
      <iframe class="office-frame" :class="{ pending: !total }" sandbox="allow-same-origin"
        referrerpolicy="no-referrer" :srcdoc="shell" :title="'原件预览 · ' + filename" @load="open" />
    </template>
  </div>
</template>

<style scoped>
.office-viewer { display: flex; flex-direction: column; min-height: 0; flex: 1; background: #fff; }
.office-tools { display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 4px 12px; padding: 6px; border-bottom: 1px solid #e3e7e4; }
.office-tools > div { display: flex; align-items: center; }
.office-tools span { font-size: 12px; font-variant-numeric: tabular-nums; text-align: center; min-width: 48px; }
.office-tools .el-button { margin: 0; padding: 5px 8px; height: 28px; }
.office-tools :deep(.el-icon) { font-size: 15px; }
.preview-status { text-align: center; font-size: 13px; color: #53635c; padding: 14px; margin: 0; }
.office-frame { width: 100%; min-height: 0; height: 50vh; flex: 1 1 auto; border: 0; }
.pending { visibility: hidden; }
</style>
