<script setup lang="ts">
import { computed, onScopeDispose, ref } from 'vue'
import { Search } from '@element-plus/icons-vue'
import type { useReviewList } from '@/utils/reviewList'
import FileDownload from './FileDownload.vue'
import ResponsiveDateRangePicker from './ResponsiveDateRangePicker.vue'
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
  selectedCount: number
}>()
const emit = defineEmits<{
  open: [item: any]
  select: [items: any[]]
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
  { label: '全部', key: '', count: counts.value.all },
  { label: '待审核', key: pending.value, count: counts.value.pending },
  { label: '已通过', key: 'APPROVED', count: counts.value.approved },
  ...(props.mode === 'stage'
    ? [{ label: '待修改', key: 'RESUBMIT_REQUIRED', count: counts.value.resubmit },
      { label: '已驳回', key: 'REJECTED', count: counts.value.rejected != null && counts.value.resubmit != null
        ? counts.value.rejected - counts.value.resubmit : null }]
    : [{ label: '未通过', key: isSelection.value ? 'REJECTED' : 'REJECTED,RESUBMIT_REQUIRED', count: counts.value.rejected }]),
])
const firstPending = computed(() => props.items.find(row => row.status === pending.value))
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
      <div class="queue-tabs" role="group" aria-label="按审核状态筛选">
        <button v-for="tab in statusTabs" :key="tab.key" type="button"
          :aria-pressed="query.status === tab.key" @click="chooseStatus(tab.key)">
          {{ tab.label }} <span>{{ tab.count ?? '—' }}</span>
        </button>
      </div>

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
      <div v-if="selectedCount" class="bulk-bar">
        <span>已选 {{ selectedCount }} 项</span>
        <div class="queue-buttons">
          <el-button type="primary" :loading="batching" @click="emit('batch', true)">批量通过</el-button>
          <el-button type="danger" plain :loading="batching" @click="emit('batch', false)">批量驳回</el-button>
        </div>
      </div>
      <el-table v-loading="loading" :data="items" class="queue-table" empty-text="暂无符合条件的记录"
        @selection-change="emit('select', $event)">
        <el-table-column type="selection" width="42" :selectable="(row: any) => row.status === pending && !batching" />
        <el-table-column v-if="compact" label="提交记录" min-width="165">
          <template #default="{ row }">
            <div class="compact-top">
              <strong>{{ row.student_name || '—' }}</strong>
              <span class="status-tag" :class="row.statusClass">{{ row.statusCn }}</span>
            </div>
            <div class="compact-title">{{ rowTitle(row) }}</div>
            <small>{{ row.student_no }}<template v-if="admin && row.teacher_name"> · {{ row.teacher_name }}老师</template></small>
            <small>{{ timestamp(row) }}<template v-if="mode === 'stage' && row.current_version"> · 第 {{ row.current_version }} 版</template></small>
          </template>
        </el-table-column>
        <template v-else>
          <el-table-column label="学生" width="158">
            <template #default="{ row }">
              <div class="queue-student">
                <span>{{ row.student_name?.slice(0, 1) || '—' }}</span>
                <div><strong>{{ row.student_name || '—' }}</strong><small>{{ row.student_no }}</small></div>
              </div>
            </template>
          </el-table-column>
          <el-table-column :label="mode === 'stage' ? '报告文件 / 题目' : '课题'" min-width="188">
            <template #default="{ row }">
              <span class="queue-title">{{ rowTitle(row) }}</span>
              <FileDownload v-if="row.file" :file-id="row.file.file_id" :filename="row.file.original_name" />
            </template>
          </el-table-column>
          <el-table-column v-if="admin" label="指导教师" width="94">
            <template #default="{ row }">{{ row.teacher_name || '—' }}</template>
          </el-table-column>
          <el-table-column v-if="isSelection" label="选题理由" min-width="130" show-overflow-tooltip>
            <template #default="{ row }">{{ row.student_reason || '—' }}</template>
          </el-table-column>
          <el-table-column v-if="mode === 'stage'" label="提交版本" width="88">
            <template #default="{ row }">{{ row.current_version ? `第 ${row.current_version} 版` : '—' }}</template>
          </el-table-column>
          <el-table-column v-if="mode === 'material'" label="材料数" width="80">
            <template #default="{ row }">{{ (row.files || []).length }} 份</template>
          </el-table-column>
          <el-table-column :label="isSelection ? '申请时间' : '提交时间'" width="122">
            <template #default="{ row }"><time>{{ timestamp(row) }}</time></template>
          </el-table-column>
          <el-table-column label="审核状态" width="117">
            <template #default="{ row }"><span class="status-tag" :class="row.statusClass">{{ row.statusCn }}</span></template>
          </el-table-column>
        </template>
        <el-table-column label="操作" :width="compact ? 54 : 70" align="center" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" :disabled="batching" @click="emit('open', row)">
              {{ row.status === pending ? '审核' : '查看' }}
            </el-button>
          </template>
        </el-table-column>
      </el-table>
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
.review-top, .review-actions, .queue-filters, .bulk-bar, .queue-buttons, .queue-footer, .compact-top, .queue-student {
  display: flex; align-items: center; flex-wrap: wrap; gap: 10px;
}
.review-top, .bulk-bar, .compact-top { justify-content: space-between; }
.review-top { margin: 0 0 16px; }
.topic-link { display: inline-flex; gap: 4px; align-items: center; color: var(--gx-link); text-decoration: none; font-weight: 500; }
.topic-link:hover { text-decoration: underline; }
.review-actions .el-button, .queue-buttons .el-button { margin: 0; }
.review-update { color: var(--gx-link); }
.review-panel { background: white; border: 1px solid var(--gx-border); border-radius: 16px; padding: 0 22px 18px; }
.queue-tabs {
  display: flex; align-items: center; gap: 26px; border-bottom: 1px solid var(--gx-border);
  white-space: nowrap; overflow: auto; scrollbar-width: thin;
}
.queue-tabs button {
  background: transparent; color: var(--gx-text-sub); cursor: pointer; border: none; border-bottom: 3px solid transparent;
  font: inherit; font-weight: 500; padding: 18px 2px 15px;
}
.queue-tabs button:focus-visible { outline-offset: -2px; }
.queue-tabs button[aria-pressed="true"], .queue-tabs button:hover { color: var(--gx-primary); }
.queue-tabs button[aria-pressed="true"] { border-color: var(--gx-primary); }
.queue-tabs span { margin-left: 4px; }
.queue-filters { padding: 18px 0; gap: 12px; }
.queue-keyword { flex: 1 1 200px; max-width: 380px; min-width: 0; }
.queue-filters :deep(.queue-dates) { flex: 1 1 260px; max-width: 315px; min-width: 0; }
.queue-buttons { margin-left: auto; }
.bulk-bar { margin-bottom: 12px; padding: 10px 14px; color: var(--gx-link); background: var(--gx-wash); border-radius: 10px; }
.bulk-bar .el-button { height: 32px; }
.queue-table :deep(.cell) { padding-inline: 10px; }
.queue-table :deep(.el-table__cell) { padding: 15px 0; }
.queue-table strong { display: block; color: var(--gx-text-main); font-weight: 550; overflow-wrap: anywhere; }
.queue-table small, .queue-table time { font-size: 12px; color: var(--gx-text-sub); display: block; line-height: 1.6; }
.queue-table time { max-width: 82px; }
.queue-student { flex-wrap: nowrap; }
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
.compact-top { margin-bottom: 4px; gap: 6px; }
.compact-title { overflow-wrap: anywhere; font-size: 13px; margin-bottom: 4px; line-height: 1.6; }
@media (max-width: 760px), (min-width: 901px) and (max-width: 1080px) {
  .review-panel { padding-inline: 14px; }
  .review-actions .el-button, .queue-buttons .el-button { font-size: 13px; padding-inline: 12px; }
  .queue-tabs { gap: 16px; font-size: 13px; }
  .queue-tabs button { padding: 14px 0; }
  .queue-table :deep(.cell) { padding-inline: 4px; }
  .queue-table :deep(.el-table-column--selection .cell) { padding-left: 2px; }
  .queue-table :deep(.el-button) { padding-inline: 0; }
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
