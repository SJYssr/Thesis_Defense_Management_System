<script setup lang="ts">
defineProps<{ tb: {
  main_tasks?: string
  basic_requirements?: string
  schedule_items?: { seq: number; date_range: string; tasks: string }[]
  schedule_arrangement?: string
  reference_materials?: string
} }>()
</script>

<template>
  <section class="doc-sec">
    <h3>一、研究（设计）目的与任务</h3>
    <div class="doc-text">{{ tb.main_tasks || '暂无' }}</div>
  </section>
  <section class="doc-sec">
    <h3>二、基本要求</h3>
    <div class="doc-text">{{ tb.basic_requirements || '暂无' }}</div>
  </section>
  <section class="doc-sec">
    <h3>三、进度安排</h3>
    <el-table v-if="tb.schedule_items?.length" :data="tb.schedule_items" size="small" border>
      <el-table-column prop="seq" label="序号" width="60" align="center" />
      <el-table-column prop="date_range" label="起止日期" width="180" />
      <el-table-column label="主要任务" min-width="260">
        <template #default="{ row }"><div style="white-space: pre-wrap; line-height: 1.6">{{ row.tasks }}</div></template>
      </el-table-column>
    </el-table>
    <div v-else class="doc-text">{{ tb.schedule_arrangement || '暂无' }}</div>
  </section>
  <section v-if="tb.reference_materials" class="doc-sec">
    <h3>四、主要参考资料</h3>
    <div class="doc-text">{{ tb.reference_materials }}</div>
  </section>
</template>

<style scoped>
.doc-sec { margin-bottom: 18px; }
.doc-sec h3 { margin: 0 0 8px; font-size: 14.5px; color: var(--gx-text-main); font-weight: 600; }
.doc-text { white-space: pre-wrap; line-height: 1.75; font-size: 13.5px; color: var(--gx-text-body); background: var(--gx-surface-subtle); border: 1px solid var(--gx-border); border-radius: 8px; padding: 14px 16px; }
</style>
