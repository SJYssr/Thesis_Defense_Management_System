<script setup lang="ts">
defineProps<{ draft: string | null; canRestore: boolean }>()
defineEmits<{ restore: [] }>()
</script>

<template>
  <el-alert v-if="draft !== null" type="warning" :closable="false" show-icon
    title="毕业材料已更新，刚才的审核未生效。请核对最新附件和状态。">
    <template v-if="draft">
      <p class="old-draft">旧评语草稿 · {{ draft }}</p>
      <el-button v-if="canRestore" size="small" @click="$emit('restore')">沿用旧评语草稿</el-button>
    </template>
  </el-alert>
</template>

<style scoped>
.old-draft { margin: 4px 0; white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
