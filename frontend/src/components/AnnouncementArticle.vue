<script setup lang="ts">
import type { AnnouncementItem } from '@/api/common'
defineProps<{ notice: AnnouncementItem }>()
</script>

<template>
  <article class="notice-article">
    <div class="meta">
      <el-tag size="small" :type="notice.priority === 'URGENT' ? 'danger' : notice.priority === 'IMPORTANT' ? 'warning' : 'info'">
        {{ notice.priority_cn }}
      </el-tag>
      <span>{{ notice.publisher_name || '发布人未登记' }}</span>
      <time v-if="notice.publish_time" :datetime="notice.publish_time">{{ notice.publish_time.replace('T', ' ').slice(0, 16) }}</time>
      <span v-if="notice.expire_time">有效期至 {{ notice.expire_time.slice(0, 10) }}</span>
    </div>
    <h2>{{ notice.title }}</h2>
    <div class="copy">{{ notice.content }}</div>
    <slot />
  </article>
</template>

<style scoped>
.notice-article { font-size: 15px; color: var(--gx-text-body); overflow-wrap: anywhere; }
.meta { display: flex; gap: 9px 15px; align-items: center; flex-wrap: wrap; font-size: 13px; color: var(--gx-text-sub); }
h2 { margin: 18px 0; padding-bottom: 20px; border-bottom: 1px solid var(--gx-border); font-size: 22px; line-height: 1.5; color: var(--gx-text-main); }
.copy { line-height: 2.1; white-space: pre-wrap; }
@media (max-width: 640px) {
  .meta { gap: 6px 10px; }
  h2 { font-size: 18px; margin: 14px 0; padding-bottom: 12px; }
}
</style>
