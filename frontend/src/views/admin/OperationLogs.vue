<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { Cpu } from '@element-plus/icons-vue'
import { operationLogApi } from '@/api/common'
import LogFilters from '@/components/LogFilters.vue'
import RecordTable from '@/components/RecordTable.vue'
import { usePagedList } from '@/utils/usePagedList'
import { formatDateTime } from '@/utils/datetime'

interface LogRow {
  id: number
  user_id: number | null
  username: string | null
  real_name: string | null
  current_role: string | null
  module: string | null
  module_label?: string | null
  action: string | null
  action_label?: string | null
  detail: string | null
  result: string | null
  created_at: string | null
}

const roles: Record<string, string> = { ADMIN: '管理员', STUDENT: '学生', TEACHER: '教师' }
const results: Record<string, string> = { SUCCESS: '成功', FAIL: '失败', UNKNOWN: '未知' }
const result = ref('')

const keyword = ref('')
const module = ref('')
const dates = ref<string[] | null>(null)
const categories = ref<Record<string, string>>({})
const { rows, page, pageSize, total, loading, load, search } = usePagedList<LogRow>(
  operationLogApi.list,
  () => ({
    module: module.value || undefined,
    result: result.value || undefined,
    keyword: keyword.value.trim() || undefined,
    from_date: dates.value?.[0], to_date: dates.value?.[1],
  }),
  20,
  data => {
    categories.value = (data as typeof data & { module_labels: Record<string, string> }).module_labels
  },
)

function reset() {
  module.value = result.value = keyword.value = ''
  dates.value = null
  return search()
}

onMounted(load)
</script>

<template>
  <div>
    <header class="workspace-heading has-actions">
      <div>
        <h1>操作日志</h1>
        <p>按操作人、模块、结果和时间追溯业务操作。身份显示账号的当前角色。</p>
      </div>
      <div class="workspace-actions">
        <el-button :icon="Cpu" @click="$router.push('/admin/ai-logs')">AI 调用日志</el-button>
      </div>
    </header>

    <div class="table-card">
      <LogFilters v-model:keyword="keyword" v-model:category="module" v-model:dates="dates"
        placeholder="搜索操作人或操作内容" category-name="模块" :categories="categories"
        @search="search" @reset="reset">
        <el-select v-model="result" placeholder="全部结果" aria-label="操作结果" clearable @change="search">
          <el-option v-for="(text, code) in results" :key="code" :label="text" :value="code" />
        </el-select>
      </LogFilters>
      <RecordTable label="操作日志" :rows="rows" row-key="id" :loading="loading" empty="暂无符合条件的操作记录"
        :columns="[
          { field: 'time', label: '操作时间', width: '17%' },
          { field: 'user', label: '操作人', width: '14%' },
          { field: 'current_role', label: '当前身份', width: '10%' },
          { field: 'module', label: '模块', width: '12%' },
          { field: 'action', label: '操作内容', placement: 'title' },
          { field: 'result', label: '结果', width: '10%', placement: 'status' },
        ]">
        <template #time="{ row }">
          <span class="time-text">{{ formatDateTime(row.created_at, '未记录') }}</span>
        </template>
        <template #user="{ row }">
          {{ row.real_name || row.username || (row.user_id ? '用户 #' + row.user_id : '未记录') }}
          <small v-if="row.username && row.real_name">{{ row.username }}</small>
        </template>
        <template #current_role="{ row }">
          {{ row.current_role ? roles[row.current_role] || row.current_role : '—' }}
        </template>
        <template #module="{ row }">
          <el-tag size="small" type="info">{{ row.module_label || row.module || '其他模块' }}</el-tag>
        </template>
        <template #action="{ row }">
          {{ row.action_label || row.action || '—' }}
          <small v-if="row.detail">{{ row.detail }}</small>
        </template>
        <template #result="{ row }">
          <el-tag size="small" :type="row.result === 'SUCCESS' ? 'success' : row.result === 'FAIL' ? 'danger' : 'info'">
            {{ results[row.result || ''] || '未知' }}
          </el-tag>
        </template>
      </RecordTable>
      <el-pagination v-model:current-page="page" v-model:page-size="pageSize" class="pagination-bar"
        :total="total" :page-sizes="[20, 50, 100]" layout="total, sizes, prev, pager, next" :pager-count="5"
        @current-change="load" @size-change="search" />
    </div>
  </div>
</template>

<style scoped>
.time-text { font-variant-numeric: tabular-nums; }
small { display: block; color: var(--gx-text-sub); font-size: 12px; }
</style>
