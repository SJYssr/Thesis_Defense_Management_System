<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { announcementApi } from '@/api/common'

const items = ref<any[]>([])
const total = ref(0)
const page = ref(1)
const loading = ref(false)
const detailVisible = ref(false)
const current = ref<any>(null)
const filter = reactive({ keyword: '', priority: '' })

const filteredItems = computed(() => {
  const kw = filter.keyword.trim().toLowerCase()
  return items.value.filter(a => {
    if (filter.priority && a.priority !== filter.priority) return false
    if (kw && !String(a.title || '').toLowerCase().includes(kw) && !String(a.content || '').toLowerCase().includes(kw)) {
      return false
    }
    return true
  })
})

async function load() {
  loading.value = true
  try {
    const res = await announcementApi.list({ page: page.value, page_size: 15 })
    items.value = res.data.items
    total.value = res.data.total
  } finally {
    loading.value = false
  }
}

function view(a: any) {
  current.value = a
  detailVisible.value = true
}

function resetFilter() {
  filter.keyword = ''
  filter.priority = ''
}

function priorityClass(p: string) {
  if (p === 'URGENT') return 'p-urgent'
  if (p === 'IMPORTANT') return 'p-important'
  return 'p-normal'
}

onMounted(load)
</script>

<template>
  <div class="ann-list-page">
    <header class="page-heading">
      <div>
        <h1>系统公告</h1>
        <p>查看学院及教务处发布的毕业设计重要通知与安排</p>
      </div>
    </header>

    <div class="filter-card">
      <div class="filter-item">
        <span class="filter-label">关键词</span>
        <el-input v-model="filter.keyword" placeholder="搜索公告标题或正文" clearable class="filter-input" />
      </div>
      <div class="filter-item">
        <span class="filter-label">重要程度</span>
        <el-select v-model="filter.priority" placeholder="全部级别" clearable class="filter-select">
          <el-option label="紧急" value="URGENT" />
          <el-option label="重要" value="IMPORTANT" />
          <el-option label="普通" value="NORMAL" />
        </el-select>
      </div>
      <div class="filter-actions">
        <el-button @click="resetFilter">重置</el-button>
      </div>
    </div>

    <div class="table-card">
      <el-table v-loading="loading" :data="filteredItems" class="ann-table" empty-text="暂无系统公告" @row-click="view">
        <el-table-column type="index" label="序号" width="56" align="center" :index="(i: number) => (page - 1) * 15 + i + 1" />
        <el-table-column prop="title" label="公告标题" min-width="280">
          <template #default="{ row }">
            <span class="ann-title">{{ row.title }}</span>
          </template>
        </el-table-column>
        <el-table-column label="优先级" width="96" align="center">
          <template #default="{ row }">
            <span class="status-tag" :class="priorityClass(row.priority)">{{ row.priority_cn || '普通' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="发布时间" width="160" align="center">
          <template #default="{ row }">
            <span class="ann-time">{{ (row.publish_time || '—').replace('T', ' ').slice(0, 16) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="84" align="center">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click.stop="view(row)">阅读</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pagination-bar">
        <span class="page-total">共 {{ total }} 条公告</span>
        <el-pagination
          v-model:current-page="page" :page-size="15" :total="total"
          background layout="prev, pager, next" @current-change="load"
        />
      </div>
    </div>

    <el-drawer v-model="detailVisible" :title="current?.title" size="min(560px, 100vw)" append-to-body>
      <div v-if="current" class="ann-drawer-body">
        <div class="ann-drawer-meta">
          <span class="status-tag" :class="priorityClass(current.priority)">{{ current.priority_cn || '普通' }}</span>
          <span>发布于 {{ (current.publish_time || '').replace('T', ' ').slice(0, 16) }}</span>
        </div>
        <div class="ann-drawer-content">{{ current.content }}</div>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.page-heading { margin-bottom: 16px; }
.page-heading h1 { font-size: 22px; font-weight: 600; color: #18181b; letter-spacing: -0.02em; margin: 0 0 4px; }
.page-heading p { font-size: 13px; color: #71717a; margin: 0; }

.filter-card {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
  padding: 14px 18px;
  margin-bottom: 14px;
}
.filter-item { display: flex; align-items: center; gap: 8px; }
.filter-label { font-size: 13px; color: #52525b; white-space: nowrap; }
.filter-input { width: 240px; }
.filter-select { width: 140px; }
.filter-actions { margin-left: auto; }

.ann-table :deep(.el-table__row) { cursor: pointer; }
.ann-title { color: #18181b; font-weight: 500; }
.ann-time { font-size: 12.5px; color: #71717a; font-variant-numeric: tabular-nums; }

.status-tag {
  display: inline-block;
  padding: 2px 9px;
  border-radius: 5px;
  font-size: 11.5px;
  line-height: 18px;
  font-weight: 500;
}
.p-normal { color: #52525b; background: #f3f3ef; }
.p-important { color: #925b0a; background: #fdf6e7; }
.p-urgent { color: #9f2831; background: #fceef0; }

.pagination-bar { display: flex; align-items: center; justify-content: space-between; padding-top: 14px; }
.page-total { font-size: 12.5px; color: #71717a; }

.ann-drawer-body { display: flex; flex-direction: column; gap: 16px; }
.ann-drawer-meta { display: flex; align-items: center; gap: 10px; font-size: 12.5px; color: #71717a; }
.ann-drawer-content {
  white-space: pre-wrap;
  line-height: 1.85;
  font-size: 14px;
  color: #27272a;
  background: #fafaf8;
  border: 1px solid #efefe9;
  border-radius: 8px;
  padding: 16px 18px;
}
</style>
