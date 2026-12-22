<script setup lang="ts">
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Download } from '@element-plus/icons-vue'
import { stageApi } from '@/api/business'
import { currentSessionGeneration, isCurrentSession } from '@/api/session'
import { downloadBlob } from '@/utils/download'

const loading = ref(false)
async function download() {
  if (loading.value) return
  const generation = currentSessionGeneration()
  loading.value = true
  try {
    const blob = await stageApi.openingTemplate()
    if (!isCurrentSession(generation)) return
    if (!(blob instanceof Blob) || !blob.size || blob.type.includes('text/html')) {
      ElMessage.error('暂时无法下载开题模板，请稍后重试')
      return
    }
    downloadBlob(blob, '开题报告模板.docx')
  } catch { /* 请求拦截器统一提示下载错误。 */ }
  finally { loading.value = false }
}
</script>

<template>
  <el-button :icon="Download" :loading="loading" plain @click="download">下载开题模板</el-button>
</template>
