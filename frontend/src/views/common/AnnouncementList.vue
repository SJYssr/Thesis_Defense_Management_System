<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref } from 'vue'
import { ArrowLeft, ArrowRight, Search } from '@element-plus/icons-vue'
import { announcementApi, type AnnouncementItem } from '@/api/common'
import AnnouncementArticle from '@/components/AnnouncementArticle.vue'
import StatusFilters from '@/components/StatusFilters.vue'

const items = ref<AnnouncementItem[]>([])
const pageSize = 12
const total = ref(0)
const page = ref(1)
const loading = ref(false)
const error = ref(false)
const keyword = ref('')
const priority = ref('')
const selected = ref<number>()
const reading = ref(false)
const current = computed(() => items.value.find(n => n.id === selected.value))
let sequence = 0
let timer: ReturnType<typeof setTimeout>

async function load() {
  clearTimeout(timer)
  const request = ++sequence
  loading.value = true
  reading.value = false
  error.value = false
  try {
    const { data } = await announcementApi.list({
      page: page.value, page_size: pageSize, keyword: keyword.value.trim() || undefined, priority: priority.value || undefined,
    })
    if (request !== sequence) return
    items.value = data.items
    selected.value = items.value[0]?.id
    total.value = data.total
  } catch {
    if (request !== sequence) return
    items.value = []
    total.value = 0
    error.value = true
  } finally { if (request === sequence) loading.value = false }
}
function search() {
  page.value = 1
  load()
}
function queueSearch() {
  sequence++
  clearTimeout(timer)
  timer = setTimeout(search, 300)
}
function view(item: AnnouncementItem) {
  selected.value = item.id
  reading.value = true
}
onMounted(load)
onScopeDispose(() => { sequence++; clearTimeout(timer) })
</script>

<template>
  <div class="announcement-center">
    <header class="workspace-heading has-actions">
      <div>
        <h1>公告中心</h1>
        <p>查看教务部门发布的毕业设计通知。</p>
      </div>
      <div class="workspace-actions">
        <el-button :icon="ArrowLeft" @click="$router.push('/')">返回工作台</el-button>
      </div>
    </header>

    <div class="notices" :class="{ reading: reading && current }">
      <section class="table-card directory">
        <el-input v-model="keyword" aria-label="公告标题或正文" placeholder="搜索公告标题或正文" clearable :prefix-icon="Search"
                  @input="queueSearch" @keyup.enter="search" @clear="search" />
        <StatusFilters label="公告优先级" :value="priority" :options="[
          { label: '全部', value: '' }, { label: '重要', value: 'IMPORTANT' },
          { label: '紧急', value: 'URGENT' }, { label: '普通', value: 'NORMAL' },
        ]" @change="priority = $event; search()" />
        <div v-loading="loading" class="links">
          <button v-for="item in items" :key="item.id" class="notice-link" type="button" :aria-pressed="item.id === selected" @click="view(item)">
            <strong>{{ item.title }}</strong>
            <span>
              <time>{{ item.publish_time?.slice(0, 10) }}</time>
              <el-tag v-if="item.priority !== 'NORMAL'" size="small" :type="item.priority === 'URGENT' ? 'danger' : 'warning'">
                {{ item.priority_cn }}
              </el-tag>
            </span>
            <el-icon><ArrowRight /></el-icon>
          </button>
          <el-empty v-if="!items.length && !loading" :image-size="78" :description="error ? '公告加载失败' : '暂无符合条件的公告'">
            <el-button v-if="error" @click="load">重试</el-button>
          </el-empty>
        </div>
        <el-pagination v-if="total > pageSize" v-model:current-page="page" :total="total" :page-size="pageSize"
                       layout="prev, pager, next" :pager-count="5" @current-change="load" />
      </section>
      <section v-if="current" class="table-card article">
        <el-button class="back" link type="primary" :icon="ArrowLeft" @click="reading = false">返回公告列表</el-button>
        <AnnouncementArticle :notice="current" />
      </section>
    </div>
  </div>
</template>

<style scoped>
.notices { display: grid; grid-template-columns: minmax(300px, 34%) minmax(0, 1fr); gap: 20px; align-items: start; }
.notices .table-card { margin: 0; }
.notices .directory { padding: 18px; }
.directory:only-child { grid-column: 1 / -1; }
.directory :deep(.status-filters) { margin: 16px 0 12px; gap: 0 16px; }
.links { min-height: 100px; display: grid; gap: 4px; max-height: max(310px, calc(100dvh - 432px)); overflow-y: auto; scrollbar-width: thin; }
.notice-link {
  display: grid; position: relative; padding: 14px 30px 14px 14px; align-content: center; gap: 7px; text-align: left;
  font: 14px/1.6 var(--gx-font); color: var(--gx-text-main); border-radius: 11px; border: 1px solid transparent; background: none; cursor: pointer;
}
.notice-link strong { font-weight: 550; overflow-wrap: anywhere; }
.notice-link > span { display: flex; align-items: center; gap: 12px; color: var(--gx-text-sub); font: 12px var(--gx-mono); }
.notice-link .el-icon { position: absolute; right: 12px; top: calc(50% - 7px); color: var(--gx-text-sub); }
.notice-link:hover { background: var(--gx-page-bg); }
.notice-link[aria-pressed=true] { color: var(--gx-link); background: var(--gx-wash); border-color: var(--gx-cloud); }
.notices .article { padding: 32px; min-height: 420px; }
.back { display: none; }
@media (max-width: 960px) {
  .notices { display: block; }
  .notices .article { padding: 20px; min-height: 0; }
  .reading .directory, .notices:not(.reading) .article { display: none; }
  .back { display: inline-flex; margin: 0 0 20px; }
  .links { max-height: none; }
}
</style>
