<script setup lang="ts">
import { ref } from 'vue'
import request from '@/api/request'
import { downloadBlob } from '@/utils/download'

const props = defineProps<{ fileId: number; filename: string; archive?: boolean }>()
const loading = ref(false)

async function download() {
  if (loading.value) return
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
  <el-button type="primary" link :loading="loading" @click="download"><slot>下载</slot></el-button>
</template>
