<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Loading } from '@element-plus/icons-vue'
import { aiApi } from '@/api/common'
import { useUserStore } from '@/stores/user'
import { useAiTasksStore } from '@/stores/aiTasks'
import { downloadBlob } from '@/utils/download'

const user = useUserStore()
const aiTasks = useAiTasksStore()

onMounted(() => {
  aiTasks.hydratePpt(user.user?.id)
})

const outline = computed(() => aiTasks.ppt.outline)
const selected = computed({
  get: () => aiTasks.ppt.selectedPage,
  set: (val: number) => { aiTasks.ppt.selectedPage = val },
})
const busy = computed(() => aiTasks.ppt.streaming)
const stageText = computed(() => aiTasks.ppt.stageText)
const streamPreview = computed(() => aiTasks.ppt.streamPreview)
const streamError = computed(() => aiTasks.ppt.error)
const page = computed(() => outline.value?.pages?.[selected.value])
const isCore = computed(() => /架构|RAG|AI|核心|实现/.test(page.value?.title || ''))

function generate() {
  aiTasks.startPptStream(user.user?.id)
}

function stopGenerate() {
  aiTasks.stopPptStream()
}

function download() {
  if (!outline.value) return
  const text =
    `# ${outline.value.title}\n\n` +
    outline.value.pages
      .map(
        (p: any) =>
          `## ${p.page}. ${p.title}\n\n页面目标：${p.goal || p.title}\n\n${p.key_points.map((k: string) => '- ' + k).join('\n')}\n\n讲解提示：${p.speaker_notes}\n\n建议图表：${p.recommended_visual}`,
      )
      .join('\n\n')
  downloadBlob(new Blob([text], { type: 'text/markdown;charset=utf-8' }), '答辩PPT大纲.md')
}

const exporting = ref(false)
async function downloadPptx() {
  if (!outline.value) return
  exporting.value = true
  try {
    const blob = (await aiApi.exportPptx(outline.value)) as unknown as Blob
    downloadBlob(blob, '答辩PPT大纲.pptx')
  } finally {
    exporting.value = false
  }
}
</script>

<template>
  <header class="student-heading">
    <h1>AI 答辩 PPT 大纲</h1>
    <p>根据论文文档、阶段材料和模拟答辩结果流式生成演示结构（切换页面后仍在后台异步生成）</p>
  </header>

  <div v-if="busy" class="page-card stream-banner">
    <div class="stream-banner-head">
      <span class="stream-status">
        <el-icon class="is-loading"><Loading /></el-icon>
        <strong>{{ stageText || '正在流式生成答辩 PPT 大纲…' }}</strong>
        <small>可自由切换其他页面，后台生成完成后将自动提醒</small>
      </span>
      <el-button type="danger" plain size="small" @click="stopGenerate">停止生成</el-button>
    </div>
    <pre v-if="streamPreview" class="stream-preview">{{ streamPreview }}▍</pre>
  </div>

  <el-alert
    v-if="streamError"
    type="error"
    :title="streamError"
    show-icon
    closable
    style="margin-bottom: 14px"
    @close="aiTasks.ppt.error = ''"
  />

  <div class="ppt-layout">
    <aside class="page-card">
      <h3 class="block-title">页面结构</h3>
      <button
        v-for="(p, i) in outline?.pages || []"
        :key="p.page"
        class="ppt-nav"
        :class="{ active: selected === i }"
        @click="selected = Number(i)"
      >
        {{ String(p.page).padStart(2, '0') }} {{ p.title }}
      </button>
      <div class="ppt-actions">
        <el-button type="primary" :loading="busy" @click="generate">{{ outline ? '重新流式生成' : '流式生成大纲' }}</el-button>
        <el-button v-if="busy" type="danger" plain @click="stopGenerate">停止</el-button>
      </div>
    </aside>
    <section class="page-card ppt-content" v-if="page">
      <div class="ppt-title-row">
        <h2>第 {{ String(page.page).padStart(2, '0') }} 页 · {{ page.title }}</h2>
        <el-tag v-if="isCore" size="small" type="warning">核心页</el-tag>
      </div>
      <h4>页面目标</h4>
      <p>{{ page.goal || page.title }}</p>
      <h4>核心要点</h4>
      <div v-for="(point, i) in page.key_points" :key="i" class="muted-row">· {{ point }}</div>
      <h4>推荐视觉</h4>
      <div class="ppt-hints">
        <div><strong>建议图表</strong><p>{{ page.recommended_visual }}</p></div>
        <div><strong>讲解提示</strong><p>{{ page.speaker_notes }}</p></div>
      </div>
      <div class="ppt-footer">
        <el-button @click="download">导出大纲</el-button>
        <el-button type="primary" :loading="exporting" @click="downloadPptx">导出 PPTX</el-button>
      </div>
    </section>
    <section class="page-card" v-else>
      <el-empty description="上传论文并完成索引后，可流式生成答辩 PPT 大纲">
        <el-button type="primary" :loading="busy" @click="generate">流式生成大纲</el-button>
      </el-empty>
    </section>
  </div>
</template>

<style scoped>
.stream-banner { margin-bottom: 16px; border: 1px solid #bfdbfe; background: #f8fbff; }
.stream-banner-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.stream-status { display: inline-flex; align-items: center; gap: 8px; flex-wrap: wrap; color: #1d4ed8; font-size: 13px; }
.stream-status small { color: #64748b; font-weight: 400; }
.stream-preview {
  margin: 12px 0 0;
  padding: 12px;
  max-height: 200px;
  overflow-y: auto;
  background: #0f172a;
  color: #e2e8f0;
  border-radius: 6px;
  font-family: ui-monospace, Menlo, monospace;
  font-size: 12px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
}
.ppt-layout { display: grid; grid-template-columns: 270px minmax(0, 1fr); gap: 22px; }
.ppt-layout > .page-card { min-height: 650px; }
.ppt-nav { display: block; width: 100%; padding: 13px; text-align: left; border: 1px solid #eef0f5; background: #f8f9fc; border-radius: 5px; margin-bottom: 10px; color: #586478; font-size: 12px; cursor: pointer; }
.ppt-nav.active { color: #1878fd; background: #edf4ff; border-color: #81b8ff; }
.ppt-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.ppt-title-row { display: flex; align-items: center; gap: 12px; }
.ppt-content h2 { font-size: 21px; margin: 0 0 18px; }
.ppt-content h4 { margin: 26px 0 14px; font-size: 14px; }
.ppt-content > p { font-size: 13px; color: #9aa2af; }
.ppt-hints { display: grid; grid-template-columns: 1.3fr 1fr; gap: 16px; }
.ppt-hints > div { background: #edf4ff; padding: 18px; border-radius: 6px; }
.ppt-hints > div + div { background: #f1edff; }
.ppt-hints strong { color: #488cef; font-size: 13px; }
.ppt-hints p { color: #8a96a8; font-size: 12px; line-height: 1.8; }
.ppt-footer { display: flex; justify-content: flex-end; gap: 10px; margin-top: 24px; }
@media (max-width: 800px) { .ppt-layout { grid-template-columns: 1fr; } .ppt-layout > .page-card { min-height: 0; } .ppt-hints { grid-template-columns: 1fr; } }
</style>
