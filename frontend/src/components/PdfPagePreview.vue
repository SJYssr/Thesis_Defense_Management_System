<script setup lang="ts">
import { ref, watch } from 'vue'
import { ArrowLeft, ArrowRight, Minus, Plus } from '@element-plus/icons-vue'
import request from '@/api/request'
import { currentSessionGeneration } from '@/api/session'

const props = defineProps<{ fileId: number; filename: string; archive?: boolean }>()
const page = ref(1)
const count = ref(0)
const zoom = ref(100)
const image = ref('')
const failed = ref(false)
const reload = ref(0)
const owner = currentSessionGeneration()

watch([page, reload], async ([number], _, cleanup) => {
  const requestController = new AbortController()
  const { signal } = requestController
  cleanup(() => requestController.abort())
  const active = () => !signal.aborted && owner === currentSessionGeneration()
  image.value = ''
  failed.value = false
  try {
    const prefix = props.archive ? '/archive-files/' : '/files/'
    const { data } = await request.get(prefix + props.fileId + '/preview', { params: { pdf_page: number }, signal })
    if (!active()) return
    if (number !== data.page || !data.jpeg) throw new Error('无法读取当前页')
    count.value = data.count
    image.value = 'data:image/jpeg;base64,' + data.jpeg
  } catch {
    if (active()) failed.value = true
  }
}, { immediate: true })
</script>

<template>
  <section class="pdf-reader" :aria-label="'PDF 预览 · ' + filename">
    <div v-if="count" class="tools">
      <el-button text size="small" :icon="ArrowLeft" aria-label="上一页" :disabled="page <= 1" @click="page--" />
      <span aria-live="polite">{{ page }} / {{ count }}</span>
      <el-button text size="small" :icon="ArrowRight" aria-label="下一页" :disabled="page >= count" @click="page++" />
      <el-button text size="small" :icon="Minus" aria-label="缩小" :disabled="zoom <= 50" @click="zoom -= 25" />
      <el-button text size="small" aria-label="恢复适应宽度" @click="zoom = 100">{{ zoom }}%</el-button>
      <el-button text size="small" :icon="Plus" aria-label="放大" :disabled="zoom >= 250" @click="zoom += 25" />
    </div>
    <div v-if="image" class="page">
      <img :src="image" :alt="filename + ' 第 ' + page + ' 页'" :style="{ width: zoom + '%' }" />
    </div>
    <p v-else-if="failed" role="alert">
      此页无法显示，请重试或下载原件。
      <el-button link type="primary" @click="reload++">重试</el-button>
    </p>
    <p v-else role="status">正在读取第 {{ page }} 页…</p>
  </section>
</template>

<style scoped>
.pdf-reader { display: flex; flex-direction: column; min-width: 0; min-height: 0; height: 100%; flex: 1; }
.tools { display: flex; flex-wrap: wrap; justify-content: center; align-items: center; gap: 4px; padding: 5px; }
.tools .el-button { margin: 0; height: 28px; padding-inline: 7px; }
.tools span { font-size: 12px; font-variant-numeric: tabular-nums; }
.page { overflow: auto; background: var(--gx-page-bg); padding: 8px; }
img { display: block; height: auto; max-width: none; margin: auto; box-shadow: 0 1px 5px #1b28561a; }
p { padding: 12px; font-size: 13px; color: var(--gx-text-body); }
</style>
