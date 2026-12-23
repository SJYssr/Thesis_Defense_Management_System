<script setup lang="ts">
import { Search } from '@element-plus/icons-vue'
import ResponsiveDateRangePicker from '@/components/ResponsiveDateRangePicker.vue'

defineProps<{ placeholder: string; categoryName: string; categories: Record<string, string> }>()
defineEmits<{ search: []; reset: [] }>()
const keyword = defineModel<string>('keyword', { required: true })
const category = defineModel<string>('category', { required: true })
const dates = defineModel<string[] | null>('dates', { required: true })
</script>

<template>
  <form class="record-tools log-filters" role="search" @submit.prevent="$emit('search')">
    <el-input v-model="keyword" :placeholder="placeholder" :aria-label="placeholder" :prefix-icon="Search"
      clearable @clear="$emit('search')" />
    <el-select v-model="category" :placeholder="'全部' + categoryName" :aria-label="categoryName" clearable
      @change="$emit('search')">
      <el-option v-for="(label, code) in categories" :key="code" :label="label" :value="code" />
    </el-select>
    <slot />
    <ResponsiveDateRangePicker v-model="dates" type="daterange" value-format="YYYY-MM-DD"
      start-placeholder="开始日期" end-placeholder="结束日期" range-separator="至" @change="$emit('search')" />
    <el-button native-type="submit" type="primary">查询</el-button>
    <el-button link @click="$emit('reset')">重置</el-button>
  </form>
</template>

<style scoped>
.log-filters :deep(.el-select) { width: 148px; }
.log-filters :deep(.el-date-editor) { flex: 1 1 275px; max-width: 330px; min-width: 0; }
.log-filters :deep(.el-range-input) { min-width: 0; }
@media (max-width: 700px) {
  .log-filters > .el-input { flex-basis: 100%; }
  .log-filters :deep(.el-date-editor) { flex-basis: 100%; max-width: none; }
}
</style>
