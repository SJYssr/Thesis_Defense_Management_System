<script setup lang="ts">
import { ref, watch } from 'vue'
import type { DocumentGroup } from '@/utils/documentDiff'
import VersionDiffViewer from './VersionDiffViewer.vue'

const props = defineProps<{
  group?: DocumentGroup
  role: 'student' | 'teacher'
  materialId?: number
  disabled?: boolean
}>()
const open = ref(false)
watch([() => props.materialId, () => props.group?.material_type, () => (props.group?.versions.length ?? 0) < 2],
  () => { open.value = false })
</script>

<template>
  <template v-if="group && group.versions.length >= 2">
    <el-button link type="primary" :disabled="disabled" @click="open = true">
      对比{{ group.label }}全文（{{ group.versions.length }} 版）
    </el-button>
    <VersionDiffViewer v-model="open" stage="material" :role="role"
      :report-id="materialId" :material-group="group" />
  </template>
</template>
