<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{ admin?: boolean }>()
const prefix = computed(() => props.admin ? '/admin/' : '/teacher/')
const stages = [
  { path: 'opening', label: '开题报告' }, { path: 'midterm', label: '中期检查' },
  { path: 'final', label: '终期材料' }, { path: 'materials', label: '毕业材料' },
]
</script>

<template>
  <nav aria-label="阶段审核" class="review-stages">
    <RouterLink v-for="item in stages" :key="item.path" :to="prefix + item.path" active-class="active">
      {{ item.label }}
    </RouterLink>
  </nav>
</template>

<style scoped>
.review-stages { display: flex; flex-wrap: wrap; gap: 4px; }
.review-stages a {
  color: var(--gx-text-body); font-size: 14px; font-weight: 500;
  padding: 8px 14px; border-radius: 9px; text-decoration: none; white-space: nowrap;
}
.review-stages a:hover { color: var(--gx-link); }
.review-stages a.active { background: var(--gx-cloud); color: var(--gx-link); }
@media (max-width: 640px) {
  .review-stages { width: 100%; justify-content: space-between; }
  .review-stages a { padding-inline: 6px; font-size: 13px; }
}
</style>
