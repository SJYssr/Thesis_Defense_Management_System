<script setup lang="ts">
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Download } from '@element-plus/icons-vue'
import { guidanceApi, stageApi } from '@/api/business'
import { currentSessionGeneration, isCurrentSession } from '@/api/session'
import { downloadBlob } from '@/utils/download'

const templates = {
  opening: { label: '下载开题模板', filename: '开题报告模板.docx', fetch: stageApi.openingTemplate },
  weekly: { label: '下载周报模板', filename: '周报模板.docx', fetch: guidanceApi.weeklyTemplate },
}
const props = defineProps<{ kind: keyof typeof templates }>()
const loading = ref(false)
async function download() {
  if (loading.value) return
  const template = templates[props.kind]
  const generation = currentSessionGeneration()
  loading.value = true
  try {
    const blob = await template.fetch()
    if (!isCurrentSession(generation)) return
    if (!(blob instanceof Blob) || !blob.size || blob.type.includes('text/html')) {
      ElMessage.error(`暂时无法${template.label}，请稍后重试`)
      return
    }
    downloadBlob(blob, template.filename)
  } catch { /* 请求拦截器统一提示下载错误。 */ }
  finally { loading.value = false }
}
</script>

<template>
  <el-button :icon="Download" :loading="loading" plain @click="download">{{ templates[kind].label }}</el-button>
</template>
