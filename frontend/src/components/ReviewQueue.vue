<script setup lang="ts">
import { computed, onScopeDispose, ref } from 'vue'
import { Search } from '@element-plus/icons-vue'
import type { useReviewList } from '@/utils/reviewList'
import RecordTable from './RecordTable.vue'
import PageSelection from './PageSelection.vue'
import FileDownload from './FileDownload.vue'
import ResponsiveDateRangePicker from './ResponsiveDateRangePicker.vue'
import StatusFilters from './StatusFilters.vue'
import ReviewStages from './ReviewStages.vue'
import '@/styles/review.css'

// 只负责呈现、筛选和勾选。各审核页保留原始记录及其版本键，负责权限校验与提交。
const props = defineProps<{
  list: ReturnType<typeof useReviewList>
  items: any[]
  mode: 'selection' | 'stage' | 'material'
  title: string
  admin?: boolean
  batching?: boolean
}>()
const selected = defineModel<any[]>('selected', { required: true })
const emit = defineEmits<{
  open: [item: any]
  batch: [approve: boolean]
}>()
const { query, counts, loading, page, pageSize, total, deferred, load, search, reset, keywordChanged, chooseStatus } = props.list
const viewport = window.matchMedia('(max-width: 760px), (min-width: 901px) and (max-width: 1080px)')
const compact = ref(viewport.matches)
function sync() { compact.value = viewport.matches }
viewport.addEventListener('change', sync)
onScopeDispose(() => viewport.removeEventListener('change', sync))

const isSelection = computed(() => props.mode === 'selection')
const pending = computed(() => isSelection.value ? 'PENDING' : 'SUBMITTED')
const statusTabs = computed(() => [
  { label: '全部', value: '', count: counts.value.all },
  { label: '待审核', value: pending.value, count: counts.value.pending },
  { label: '已通过', value: 'APPROVED', count: counts.value.approved },
  ...(props.mode === 'stage'
    ? [{ label: '待修改', value: 'RESUBMIT_REQUIRED', count: counts.value.resubmit },
      { label: '已驳回', value: 'REJECTED', count: counts.value.rejected != null && counts.value.resubmit != null
        ? counts.value.rejected - counts.value.resubmit : null }]
    : [{ label: '未通过', value: isSelection.value ? 'REJECTED' : 'REJECTED,RESUBMIT_REQUIRED', count: counts.value.rejected }]),
])
function canSelect(row: any) {
  return row.status === pending.value && (props.mode !== 'stage' || row.can_edit !== false)
}
const selectable = computed(() => props.items.filter(canSelect))
const firstPending = computed(() => selectable.value[0])
const columns = computed(() => [
  { field: 'student', label: '学生', placement: 'title' as const, width: '19%' },
  { field: 'topic', label: props.mode === 'stage' ? '报告文件 / 题目' : '课题', placement: 'wide' as const },
  ...(props.admin ? [{ field: 'teacher_name', label: '指导教师', width: '10%' }] : []),
  isSelection.value ? { field: 'reason', label: '选题理由', width: '15%' }
    : props.mode === 'stage' ? { field: 'version', label: '提交版本', width: '10%' }
      : { field: 'quantity', label: '材料数', width: '9%' },
  { field: 'time', label: isSelection.value ? '申请时间' : '提交时间', width: '12%' },
  { field: 'status', label: '审核状态', width: '11%', placement: 'status' as const },
  { field: 'actions', label: '操作', width: '8%', placement: 'actions' as const },
])
function rowTitle(row: any) {
  return row.file?.original_name || row.topic_title || row.content?.title || (isSelection.value ? '题目已删除' : `${row.student_name || '学生'}的${props.title}`)
}
function timestamp(row: any) {
  const date = isSelection.value ? row.created_at : row.submitted_at
  return date?.slice(0, 16).replace('T', ' ') || '—'
}
</script>

<template>
  <div class="review-queue">
    <div class="review-top">
      <ReviewStages v-if="!isSelection" :admin="admin" />
      <RouterLink v-else class="topic-link" :to="admin ? '/admin/topics' : '/teacher/topics'">
        {{ admin ? '查看题目信息' : '我的题目' }} <el-icon><ArrowRight /></el-icon>
      </RouterLink>
      <div class="review-actions">
        <slot name="actions" />
        <el-button v-if="firstPending" type="primary" :disabled="loading || batching" @click="emit('open', firstPending)">
          处理下一份
        </el-button>
      </div>
    </div>
    <p v-if="deferred" class="review-update" role="status">有新消息，完成当前操作或取消勾选后会自动更新列表。</p>
    <section class="review-panel">
      <StatusFilters class="queue-tabs" label="按审核状态筛选" stack-counts
        :options="statusTabs" :value="query.status" @change="chooseStatus" />

      <div class="queue-filters">
        <el-input v-model="query.keyword" @input="keywordChanged" @keyup.enter="search" :prefix-icon="Search"
          :placeholder="mode === 'stage' ? '搜索学生姓名或学号' : '搜索学生姓名、学号或题目'" clearable
          class="queue-keyword" aria-label="搜索审核记录" />
        <ResponsiveDateRangePicker v-model="query.dates" @change="search" type="daterange" range-separator="至"
          :start-placeholder="isSelection ? '申请开始日期' : '提交开始日期'" end-placeholder="结束日期"
          value-format="YYYY-MM-DD" class="queue-dates" />
        <div class="queue-buttons">
          <el-button type="primary" @click="search">查询</el-button>
          <el-button @click="reset">重置</el-button>
        </div>
      </div>
      <div v-show="selectable.length" class="bulk-bar" :class="{ 'has-selection': selected.length }">
        <PageSelection v-model="selected" :rows="selectable" :disabled="loading || batching" label="全选本页待审核" />
        <div v-if="selected.length" class="queue-buttons">
          <el-button type="primary" :disabled="loading" :loading="batching" @click="emit('batch', true)">批量通过</el-button>
          <el-button type="danger" plain :disabled="loading" :loading="batching" @click="emit('batch', false)">批量驳回</el-button>
        </div>
      </div>
      <RecordTable class="queue-table" :label="title + '审核记录'" :columns="columns"
        :loading="loading" :rows="items" row-key="id" empty="暂无符合条件的记录">
        <template #student="{ row }">
          <div class="queue-student">
            <input v-if="selectable.length" v-model="selected" type="checkbox" :value="row"
              :disabled="loading || batching || !canSelect(row)" :aria-label="'选择' + row.student_name + '的' + title" />
            <span aria-hidden="true">{{ row.student_name?.slice(0, 1) || '—' }}</span>
            <div><strong>{{ row.student_name || '—' }}</strong><small>{{ row.student_no }}</small></div>
          </div>
        </template>
        <template #topic="{ row }">
          <span class="queue-title">{{ rowTitle(row) }}</span>
          <FileDownload v-if="row.file" :file-id="row.file.file_id" :filename="row.file.original_name" />
        </template>
        <template #teacher_name="{ row }">{{ row.teacher_name || '—' }}</template>
        <template #reason="{ row }"><span class="reason" :title="row.student_reason">{{ row.student_reason || '—' }}</span></template>
        <template #version="{ row }">{{ row.current_version ? `第 ${row.current_version} 版` : '—' }}</template>
        <template #quantity="{ row }">{{ (row.files || []).length }} 份</template>
        <template #time="{ row }"><time>{{ timestamp(row) }}</time></template>
        <template #status="{ row }"><span class="status-tag" :class="row.statusClass">{{ row.statusCn }}</span></template>
        <template #actions="{ row }">
          <el-button link type="primary" :disabled="loading || batching" @click="emit('open', row)">
            {{ canSelect(row) ? '审核' : '查看' }}
          </el-button>
        </template>
      </RecordTable>
      <footer class="queue-footer">
        <span>共 {{ total }} 条</span>
        <el-select v-model="pageSize" size="small" class="queue-size" aria-label="每页条数" @change="search">
          <el-option label="10 条/页" :value="10" />
          <el-option label="20 条/页" :value="20" />
        </el-select>
        <el-pagination v-model:current-page="page" :page-size="pageSize" :total="total" background
          :layout="compact ? 'prev, pager, next' : 'prev, pager, next, jumper'" :pager-count="5" @current-change="load" />
      </footer>
    </section>
  </div>
</template>

<style scoped>
.review-top, .review-actions, .queue-filters, .bulk-bar, .queue-buttons, .queue-footer, .queue-student {
  display: flex; align-items: center; flex-wrap: wrap; gap: 10px;
}
.review-top, .bulk-bar { justify-content: space-between; }
.review-top { margin: 0 0 16px; }
.topic-link { display: inline-flex; gap: 4px; align-items: center; color: var(--gx-link); text-decoration: none; font-weight: 500; }
.topic-link:hover { text-decoration: underline; }
.review-actions .el-button, .queue-buttons .el-button { margin: 0; }
.review-update { color: var(--gx-link); }
.review-panel { background: white; border: 1px solid var(--gx-border); border-radius: 16px; padding: 0 22px 18px; }
.queue-tabs { margin: 0; padding-top: 12px; }
.queue-filters { padding: 18px 0; gap: 12px; }
.queue-keyword { flex: 1 1 200px; max-width: 380px; min-width: 0; }
.queue-filters :deep(.queue-dates) { flex: 1 1 260px; max-width: 315px; min-width: 0; }
.queue-buttons { margin-left: auto; }
.bulk-bar { margin-bottom: 12px; }
.bulk-bar.has-selection { padding: 10px 14px; color: var(--gx-link); background: var(--gx-wash); border-radius: 10px; }
.bulk-bar .el-button { height: 32px; }
.queue-table strong { display: block; color: var(--gx-text-main); font-weight: 550; overflow-wrap: anywhere; }
.queue-table small, .queue-table time { font-size: 12px; color: var(--gx-text-sub); display: block; line-height: 1.6; }
@container records (min-width: 871px) {
  .queue-table time { max-width: 82px; }
}
@container records (max-width: 870px) {
  .queue-student > span { width: 30px; height: 30px; }
  .queue-title { font-weight: 550; font-size: 14px; }
}
.queue-student { flex-wrap: nowrap; gap: 8px; }
.queue-student input { flex: none; accent-color: var(--gx-primary); width: 16px; height: 16px; cursor: pointer; margin: 0; }
.queue-student input:disabled { visibility: hidden; }
.reason { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.queue-student > span {
  flex: none; display: grid; place-items: center; width: 34px; height: 34px; border-radius: 50%;
  color: var(--gx-link); background: var(--gx-wash); font-weight: 500;
}
.queue-table :deep(tr:nth-child(3n+2)) .queue-student > span { background: var(--gx-success-bg); color: var(--gx-success); }
.queue-table :deep(tr:nth-child(3n)) .queue-student > span { background: var(--gx-warning-bg); color: var(--gx-warning); }
.queue-title { display: block; overflow-wrap: anywhere; color: var(--gx-text-main); }
.queue-size { width: 106px; }
.queue-footer { margin-top: 18px; font-size: 13px; color: var(--gx-text-sub); }
.queue-footer .el-pagination { margin-left: auto; overflow-x: auto; max-width: 100%; }
@media (max-width: 760px), (min-width: 901px) and (max-width: 1080px) {
  .review-panel { padding-inline: 14px; }
  .review-actions .el-button, .queue-buttons .el-button { font-size: 13px; padding-inline: 12px; }
  .queue-tabs { padding-top: 8px; }
  .queue-keyword, .queue-filters :deep(.queue-dates) { max-width: none; }
}
@media (max-width: 620px) {
  .queue-keyword, .queue-filters :deep(.queue-dates) { flex-basis: 100%; }
  .queue-filters { padding: 14px 0; gap: 10px; }
  .queue-buttons { margin: 0; flex: 1 1 100%; }
  .queue-buttons .el-button { flex: 1; }
  .queue-footer .el-pagination { margin-left: 0; }
}
</style>
