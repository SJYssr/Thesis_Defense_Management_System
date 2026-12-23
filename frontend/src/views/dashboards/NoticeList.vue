<script setup lang="ts">
import { ref } from 'vue'
import { announcementApi } from '@/api/common'
import { usePageSection } from '@/utils/usePageSection'
import SectionContent from '@/components/SectionContent.vue'

interface Notice {
  id: number
  title: string
  priority: string
  publish_time: string | null
  content: string
}
defineProps<{ admin?: boolean }>()
const notices = usePageSection<Notice[]>(async () =>
  (await announcementApi.list({ page: 1, page_size: 5 })).data.items,
)
const selected = ref<Notice>()
const visible = ref(false)
function openNotice(item: Notice) {
  selected.value = item
  visible.value = true
}
</script>

<template>
  <section class="dash-panel notice-panel">
    <header class="panel-head">
      <h2>{{ admin ? '教务公告' : '系统公告' }}</h2>
      <RouterLink class="dash-link" :to="admin ? '/admin/announcements' : '/announcements'">
        {{ admin ? '公告管理' : '全部公告' }} <el-icon><ArrowRight /></el-icon>
      </RouterLink>
    </header>
    <SectionContent :status="notices.status" label="公告" @retry="notices.load">
      <p v-if="!notices.data?.length" class="dash-empty">暂无系统公告</p>
      <ul v-else class="notices">
        <li v-for="item in notices.data" :key="item.id">
          <button type="button" :class="['notice', item.priority]" :title="item.title" @click="openNotice(item)">
            <span>{{ item.title }}</span>
            <time v-if="item.publish_time" :datetime="item.publish_time">{{ item.publish_time.slice(5, 10).replace('-', ' / ') }}</time>
          </button>
        </li>
      </ul>
    </SectionContent>
    <el-drawer v-model="visible" :title="selected?.title" size="min(560px, 100vw)" append-to-body>
      <span class="dash-muted">{{ selected?.publish_time?.slice(0, 16).replace('T', ' ') }}</span>
      <p class="content">{{ selected?.content }}</p>
    </el-drawer>
  </section>
</template>

<style scoped>
.notices { list-style: none; padding: 0; margin: 6px 0 0; }
.notice {
  display: flex; gap: 10px; align-items: center; min-height: 36px; width: 100%;
  font: inherit; color: var(--gx-text-body); background: transparent; border: none;
  padding: 4px 0; text-align: left; cursor: pointer; text-decoration: none;
}
.notice::before { content: ''; flex: none; width: 6px; height: 6px; border-radius: 50%; background: #8794ff; }
.notice.URGENT::before { background: var(--gx-danger); }
.notice.IMPORTANT::before { background: var(--gx-apricot); }
.notice span { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; flex: 1; }
.notice:hover span { color: var(--gx-primary); }
.notice time { font: 12px var(--gx-mono); color: var(--gx-text-sub); }
.content { white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.9; }
</style>
