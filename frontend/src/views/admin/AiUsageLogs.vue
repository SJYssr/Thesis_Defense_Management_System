<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { Calendar, Coin, Connection, Setting, Timer } from '@element-plus/icons-vue'
import MetricStrip from '@/components/MetricStrip.vue'
import { aiEnabled } from '@/stores/app'
import type { ApiEnvelope } from '@/types/api'
import request from '@/api/request'
import LogFilters from '@/components/LogFilters.vue'
import RecordTable from '@/components/RecordTable.vue'
import { usePagedList } from '@/utils/usePagedList'
import { formatDateTime } from '@/utils/datetime'

interface UsageRow {
  id: number
  user_id: number | null
  username: string | null
  real_name: string | null
  scene: string | null
  scene_label: string | null
  model: string | null
  input_tokens: number
  output_tokens: number
  latency_ms: number
  created_at: string | null
}

interface Summary {
  calls: number
  input_tokens: number
  output_tokens: number
  avg_latency_ms: number
  today_calls: number
}

interface UsagePage {
  list: UsageRow[]
  summary: Summary
  scene_labels: Record<string, string>
  total: number
  page: number
  page_size: number
}
const summary = ref<Summary>()

function fmtTokens(n: number) {
  return n >= 10000 ? `${(n / 10000).toFixed(1)} 万` : n.toLocaleString('zh-CN')
}

const keyword = ref('')
const scene = ref('')
const dates = ref<string[] | null>(null)
const categories = ref<Record<string, string>>({})
const { rows, page, pageSize, total, loading, load, search } = usePagedList<UsageRow>(
  async (params, signal) => {
    const { data } = await request.get<unknown, ApiEnvelope<UsagePage>>('/admin/ai-usage-logs', { params, signal })
    return { data: { ...data, items: data.list } }
  },
  () => ({
    scene: scene.value || undefined,
    keyword: keyword.value.trim() || undefined,
    from_date: dates.value?.[0], to_date: dates.value?.[1],
  }),
  20,
  data => {
    const usage = data as typeof data & UsagePage
    summary.value = usage.summary
    categories.value = usage.scene_labels
  },
)

function reset() {
  scene.value = keyword.value = ''
  dates.value = null
  return search()
}

onMounted(load)
</script>

<template>
  <div>
    <header class="workspace-heading has-actions">
      <div>
        <h1>AI 调用日志</h1>
        <p>按场景查看调用次数、平均耗时与用量。除全站今日调用外，汇总均随筛选条件更新。</p>
      </div>
      <div class="workspace-actions">
        <el-button :icon="Setting" @click="$router.push('/admin/settings?panel=ai')">服务配置</el-button>
        <el-button v-if="aiEnabled" type="primary" @click="$router.push('/admin/ai-assistant')">智能运维助手</el-button>
      </div>
    </header>

    <MetricStrip :items="[
      { label: '全站今日调用', value: summary?.today_calls, unit: '次', icon: Calendar },
      { label: '筛选范围内调用', value: summary?.calls, unit: '次', icon: Connection, tone: 'ok' },
      { label: '平均耗时', value: summary?.calls ? summary.avg_latency_ms : null, unit: 'ms', icon: Timer, tone: 'warn' },
      { label: '估算用量', value: summary ? fmtTokens(summary.input_tokens + summary.output_tokens) : null,
        caption: summary ? '输入 ' + fmtTokens(summary.input_tokens) + ' / 输出 ' + fmtTokens(summary.output_tokens) : undefined,
        unit: 'Token', icon: Coin, tone: 'violet' },
    ]" />

    <div class="table-card">
      <LogFilters v-model:keyword="keyword" v-model:category="scene" v-model:dates="dates"
        placeholder="搜索模型、场景或账号" category-name="场景" :categories="categories"
        @search="search" @reset="reset" />
      <RecordTable label="AI 调用日志" :rows="rows" row-key="id" :loading="loading" empty="暂无符合条件的调用记录"
        :columns="[
          { field: 'time', label: '调用时间', width: '17%' },
          { field: 'user', label: '调用账号', width: '15%' },
          { field: 'scene', label: '场景', width: '14%', placement: 'title' },
          { field: 'model', label: '模型' },
          { field: 'input_tokens', label: '输入估算', width: '11%' },
          { field: 'output_tokens', label: '输出估算', width: '11%' },
          { field: 'latency', label: '耗时', width: '11%', placement: 'status' },
        ]">
        <template #time="{ row }">
          <span class="time-text">{{ formatDateTime(row.created_at, '未记录') }}</span>
        </template>
        <template #user="{ row }">
          {{ row.real_name || row.username || (row.user_id ? '用户 #' + row.user_id : '未记录') }}
          <small v-if="row.username && row.real_name">{{ row.username }}</small>
        </template>
        <template #scene="{ row }">
          {{ row.scene_label || row.scene || '—' }}
        </template>
        <template #model="{ row }">
          <code>{{ row.model || '—' }}</code>
        </template>
        <template #input_tokens="{ row }">
          {{ row.input_tokens.toLocaleString('zh-CN') }}
        </template>
        <template #output_tokens="{ row }">
          {{ row.output_tokens.toLocaleString('zh-CN') }}
        </template>
        <template #latency="{ row }">
          <span class="time-text">{{ row.latency_ms.toLocaleString('zh-CN') }} ms</span>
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
code { font: 12px/1.65 var(--gx-mono); }
</style>
