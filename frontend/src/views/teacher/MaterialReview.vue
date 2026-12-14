<template>
  <div class="material-page">
    <!-- 统计卡 -->
    <div class="stat-cards">
      <div v-for="c in statCards" :key="c.label" class="stat-card">
        <div class="stat-icon" :style="{ background: c.tileBg, color: c.iconColor }">
          <svg viewBox="0 0 24 24" fill="currentColor" v-html="c.icon" />
        </div>
        <div class="stat-info">
          <div class="stat-num">{{ c.value ?? '—' }}</div>
          <div class="stat-label">{{ c.label }}</div>
        </div>
        <div v-if="c.ring !== undefined" class="stat-ring" :style="{ '--pct': c.ring, '--ring-color': c.ringColor }">
          <span>{{ c.ring }}%</span>
        </div>
      </div>
    </div>

    <!-- 主体两栏 -->
    <div class="review-layout">
      <div class="review-main">
        <!-- 筛选区 -->
        <div class="filter-card">
          <div class="filter-row">
            <div class="filter-item grow">
              <span class="filter-label">关键词</span>
              <el-input v-model="query.keyword" placeholder="学生姓名、学号或题目名称" clearable class="filter-input" @keyup.enter="onSearch" />
            </div>
            <div class="filter-item">
              <span class="filter-label">审核状态</span>
              <el-select v-model="query.status" class="filter-select" placeholder="全部状态">
                <el-option label="全部状态" value="" />
                <el-option label="待审核" value="SUBMITTED" />
                <el-option label="已通过" value="APPROVED" />
                <el-option label="未通过" value="REJECTED" />
              </el-select>
            </div>
          </div>
          <div class="filter-row">
            <div class="filter-item">
              <span class="filter-label">提交时间</span>
              <ResponsiveDateRangePicker
                v-model="query.dates" type="daterange" range-separator="至"
                start-placeholder="开始日期" end-placeholder="结束日期"
                value-format="YYYY-MM-DD" class="filter-date"
              />
            </div>
            <div class="filter-actions">
              <el-button type="primary" @click="onSearch"><el-icon><Search /></el-icon>&nbsp;查询</el-button>
              <el-button class="reset-btn" @click="onReset"><el-icon><Refresh /></el-icon>&nbsp;重置</el-button>
            </div>
          </div>
        </div>

        <!-- 表格卡 -->
        <div class="table-card">
          <div class="table-toolbar">
            <div class="toolbar-left">
              <el-button class="pass-btn" @click="onBatch(true)"><el-icon><Select /></el-icon>&nbsp;批量通过</el-button>
              <el-button class="reject-btn" @click="onBatch(false)"><el-icon><CloseBold /></el-icon>&nbsp;批量驳回</el-button>
            </div>
          </div>

          <el-table v-loading="loading" :data="items" class="mat-table" element-loading-text="加载中…" empty-text="暂无符合条件的毕业材料" @selection-change="onSelectionChange">
            <el-table-column type="selection" width="40" />
            <el-table-column prop="index" label="序号" width="48" align="center" />
            <el-table-column label="学生姓名" width="90" align="center">
              <template #default="{ row }"><span class="stu-name">{{ row.student_name || '—' }}</span></template>
            </el-table-column>
            <el-table-column prop="student_no" label="学号" width="96" align="center" />
            <el-table-column prop="topic_title" label="题目名称" min-width="200">
              <template #default="{ row }">
                <span class="topic-title">{{ row.topic_title || '—' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="材料数" width="66" align="center">
              <template #default="{ row }">{{ (row.files || []).length }}</template>
            </el-table-column>
            <el-table-column label="提交时间" width="102" align="center">
              <template #default="{ row }">
                <div class="time-cell">
                  <span>{{ (row.submitted_at || '').slice(0, 10) || '—' }}</span>
                  <span>{{ (row.submitted_at || '').slice(11, 16) }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="审核状态" width="84" align="center">
              <template #default="{ row }">
                <span class="status-tag" :class="row.statusClass">{{ row.statusCn }}</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="76" align="center">
              <template #default="{ row }">
                <el-button v-if="row.status === 'SUBMITTED'" link type="primary" size="small" @click="openDetail(row)">审核</el-button>
                <el-button v-else link type="primary" size="small" @click="openDetail(row)">查看</el-button>
              </template>
            </el-table-column>
          </el-table>

          <div class="pagination-bar">
            <span class="page-total">共 {{ total }} 条数据</span>
            <el-select v-model="pageSize" size="small" class="page-size" @change="onSearch">
              <el-option label="10条/页" :value="10" />
              <el-option label="20条/页" :value="20" />
            </el-select>
            <el-pagination
              v-model:current-page="page" :page-size="pageSize" :total="total"
              background layout="prev, pager, next, jumper" class="pager" @current-change="load"
            />
          </div>
        </div>
      </div>

    </div>

    <!-- 详情: 弹窗展示（不再常驻右侧占位） -->
    <el-dialog v-model="detailVisible" title="毕业材料详情" width="780px" append-to-body destroy-on-close class="detail-dialog">
      <div v-if="detailFailed" role="status">详情加载失败。<el-button link type="primary" @click="retry">重试</el-button></div>
      <el-skeleton v-else-if="!current" :rows="4" aria-label="正在加载审核详情" aria-busy="true" />
      <template v-else>
          <div class="panel-body">
            <div class="sec-title"><i class="sec-icon blue" />基本信息</div>
            <div class="info-rows">
              <div class="info-row"><span class="k">学生姓名</span><span class="v">{{ current.student_name || '—' }}</span></div>
              <div class="info-row"><span class="k">学号</span><span class="v">{{ current.student_no || '—' }}</span></div>
              <div class="info-row"><span class="k">题目名称</span><span class="v">{{ current.topic_title || '—' }}</span></div>
              <div class="info-row"><span class="k">提交时间</span><span class="v">{{ fmt(current.submitted_at) }}</span></div>
              <div class="info-row"><span class="k">审核状态</span><span class="status-tag" :class="current.statusClass">{{ current.statusCn }}</span></div>
              <div class="info-row">
                <span class="k">查重结果</span>
                <span class="v" style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
                  <template v-if="current.plagiarism_rate != null">
                    <el-tag size="small" :type="current.plagiarism_passed ? 'success' : 'danger'">
                      {{ current.plagiarism_rate }}%（{{ current.plagiarism_source || '未注明平台' }}）
                    </el-tag>
                    <FileDownload
                      v-if="current.plagiarism_report_file_id"
                      :file-id="current.plagiarism_report_file_id"
                      :filename="current.plagiarism_report_name || '查重报告.pdf'"
                    >查重报告</FileDownload>
                  </template>
                  <span v-else style="color:#8a97ad">学生暂未登记</span>
                </span>
              </div>
            </div>

            <div class="sec-title"><i class="sec-icon cyan" />提交材料</div>
            <div v-if="(current.files || []).length" class="file-list">
              <div v-for="f in current.files" :key="f.id" class="file-item">
                <span class="file-badge" :class="fileBadgeClass(f)">{{ fileExt(f).slice(0, 4).toUpperCase() || 'FILE' }}</span>
                <div class="file-info">
                  <div class="file-name" :title="f.original_name">{{ f.original_name }}</div>
                  <div class="file-meta">{{ f.material_type_cn || '附件' }} · {{ fmtSize(f.size) }}</div>
                </div>
                <FileDownload :file-id="f.file_id" :filename="f.original_name" class="file-dl">
                  <el-icon><Download /></el-icon>&nbsp;下载
                </FileDownload>
              </div>
            </div>
            <el-empty v-else description="未上传材料文件" :image-size="55" />

            <div class="sec-title"><i class="sec-icon purple" />审核历史</div>
            <ReviewHistory :records="current?.review_history || []" />

            <template v-if="current.status === 'SUBMITTED'">
              <div class="sec-title"><i class="sec-icon green" />指导意见（驳回时必填）</div>
              <el-input v-model="comment" type="textarea" :rows="4" maxlength="500" show-word-limit placeholder="请输入审核意见" />
            </template>
          </div>
          <div v-if="current.status === 'SUBMITTED'" class="panel-footer">
            <el-button @click="detailVisible = false">取消</el-button>
            <el-button type="danger" :loading="reviewing" @click="review(false)">不通过</el-button>
            <el-button type="primary" :loading="reviewing" @click="review(true)">通过</el-button>
          </div>
        </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { useReviewTarget } from '@/utils/useReviewTarget'
import ResponsiveDateRangePicker from '@/components/ResponsiveDateRangePicker.vue'
import FileDownload from '@/components/FileDownload.vue'
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search, Refresh, Select, CloseBold, Download } from '@element-plus/icons-vue'
import { useReviewDetail } from '@/utils/useReviewDetail'
import { useReviewList } from '@/utils/reviewList'
import { materialApi } from '@/api/business'
import ReviewHistory from '@/components/ReviewHistory.vue'

const CHECK_ICON = '<path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm-1.2 14.2L6.4 11.8l1.5-1.5 2.9 2.9 5.3-5.3 1.5 1.5-6.8 6.8z"/>'
const CLOCK_ICON = '<path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm1 10.9V6.5h-2v6.4l5 2.9 1-1.7-4-2.3z"/>'
const CROSS_ICON = '<path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm3.5 13.1-1.4 1.4L12 14.4l-2.1 2.1-1.4-1.4 2.1-2.1-2.1-2.1 1.4-1.4 2.1 2.1 2.1-2.1 1.4 1.4-2.1 2.1 2.1 2.1z"/>'

const { query, rows, rowOffset, total, loading, page, pageSize, load, reload, search: onSearch, reset: onReset } =
  useReviewList(materialApi.teacherList)

const counts = reactive<Record<string, number | null>>({ all: null, approved: null, pending: null, rejected: null })
const statCards = computed(() => [
  { label: '毕业材料提交总数', value: counts.all,
    icon: '<path d="M6 2h9l5 5v13a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2zm9 1.5V8h4.5L15 3.5zM8 11h8v1.6H8V11zm0 4h8v1.6H8V15z"/>',
    tileBg: '#d7f0fe', iconColor: '#2563eb' },
  { label: '已通过', value: counts.approved, icon: CHECK_ICON, tileBg: '#ddfef0', iconColor: '#22c55e',
    ring: pct(counts.approved, counts.all), ringColor: '#22c55e' },
  { label: '待审核', value: counts.pending, icon: CLOCK_ICON, tileBg: '#fef5ea', iconColor: '#f59e0b',
    ring: pct(counts.pending, counts.all), ringColor: '#f59e0b' },
  { label: '未通过', value: counts.rejected, icon: CROSS_ICON, tileBg: '#fee7ed', iconColor: '#ef4444',
    ring: pct(counts.rejected, counts.all), ringColor: '#ef4444' },
])
function pct(value: number | null, all: number | null) {
  if (value === null || all === null) return undefined
  return all ? Math.round((value / all) * 100) : 0
}

const STATUS_CN: Record<string, string> = {
  DRAFT: '草稿', SUBMITTED: '待审核', APPROVED: '已通过', REJECTED: '未通过',
  RESUBMIT_REQUIRED: '需重新提交', NOT_SUBMITTED: '未提交',
}
const STATUS_CLASS: Record<string, string> = {
  DRAFT: 's-draft', SUBMITTED: 's-pending', APPROVED: 's-passed', REJECTED: 's-failed',
  RESUBMIT_REQUIRED: 's-resubmit', NOT_SUBMITTED: 's-withdraw',
}

const items = computed(() => rows.value.map((row, index) => ({
  ...row, index: rowOffset.value + index + 1,
  statusCn: STATUS_CN[row.status] || row.status,
  statusClass: STATUS_CLASS[row.status] || 's-withdraw',
})))

async function loadSummary() {
  const statuses = ['', 'APPROVED', 'SUBMITTED', 'REJECTED']
  const results = await Promise.all(statuses.map(s => materialApi.teacherList({ status: s || undefined, page: 1, page_size: 1 })))
  counts.all = results[0].data.total
  counts.approved = results[1].data.total
  counts.pending = results[2].data.total
  counts.rejected = results[3].data.total
}

async function refresh() { await Promise.all([reload(), loadSummary()]) }

const comment = ref('')
const reviewing = ref(false)
const selected = ref<any[]>([])

function onSelectionChange(sel: any[]) { selected.value = sel }

const { visible: detailVisible, detail: current, failed: detailFailed, open, retry } = useReviewDetail(async (id, signal) => {
  const res = await (materialApi.teacherDetail(id, signal))
  return {
    ...res.data,
    statusCn: STATUS_CN[res.data.status] || res.data.status,
    statusClass: STATUS_CLASS[res.data.status] || 's-withdraw',
  }
})

function openDetail(row: any) {
  comment.value = ''
  return open(row.id)
}

function fmt(value?: string | null) { return (value || '—').replace('T', ' ').slice(0, 16) }
function fmtSize(size?: number) {
  if (!size && size !== 0) return '—'
  return size >= 1024 * 1024 ? `${(size / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(size / 1024))} KB`
}
function fileExt(f: any) { return (f.original_name || '').split('.').pop() || '' }
function fileBadgeClass(f: any) {
  const ext = fileExt(f).toLowerCase()
  if (['doc', 'docx'].includes(ext)) return 'fb-word'
  if (ext === 'pdf') return 'fb-pdf'
  if (['ppt', 'pptx'].includes(ext)) return 'fb-ppt'
  if (['zip', 'rar', '7z', 'tar', 'gz'].includes(ext)) return 'fb-zip'
  return 'fb-other'
}

async function review(approve: boolean) {
  const record = current.value
  if (reviewing.value || !record) return
  if (!approve && !comment.value.trim()) { ElMessage.warning('请填写审核意见'); return }
  reviewing.value = true
  try {
    if (approve) await materialApi.approve(record.id, comment.value || undefined)
    else await materialApi.reject(record.id, comment.value || undefined)
    ElMessage.success(approve ? '已通过' : '已驳回')
    if (current.value === record) detailVisible.value = false
    await refresh()
  } catch {
    /* 已提示 */
  } finally {
    reviewing.value = false
  }
}

async function onBatch(approve: boolean) {
  const pending = selected.value.filter(s => s.status === 'SUBMITTED')
  if (!pending.length) { ElMessage.warning('请先勾选待审核的材料'); return }
  let commentText: string | undefined
  if (!approve) {
    const { value } = await ElMessageBox.prompt(
      `将为 ${pending.length} 份材料统一填写驳回意见（必填）`, '批量驳回',
      { inputPlaceholder: '请输入驳回意见', inputValidator: (v: string) => Boolean(v?.trim()) || '请输入驳回意见' },
    )
    commentText = value.trim()
  }
  await ElMessageBox.confirm(
    approve ? `确定批量通过选中的 ${pending.length} 份材料吗？` : `确定批量驳回选中的 ${pending.length} 份材料吗？`,
    approve ? '批量通过' : '批量驳回',
    { type: approve ? 'success' : 'warning' },
  )
  const results = await Promise.allSettled(pending.map(s =>
    approve ? materialApi.approve(s.id, commentText) : materialApi.reject(s.id, commentText)))
  const success = results.filter(r => r.status === 'fulfilled').length
  ElMessage[success === pending.length ? 'success' : 'warning'](
    `成功${approve ? '通过' : '驳回'} ${success}/${pending.length} 份材料`)
  await refresh()
}

onMounted(refresh)

useReviewTarget(() => detailVisible.value || reviewing.value, openDetail)
</script>

<style scoped>
/* 统计卡 */
.stat-cards {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 12px;
  margin-bottom: 12px;
}
.stat-card {
  position: relative;
  background: #fff;
  border-radius: 8px;
  padding: 14px;
  display: flex;
  align-items: flex-start;
  gap: 12px;
  box-shadow: 0 1px 4px rgba(15, 46, 93, 0.06);
  min-height: 88px;
}
.stat-icon {
  width: 42px;
  height: 42px;
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.stat-icon svg { width: 22px; height: 22px; }
.stat-info { flex: 1; min-width: 0; padding-right: 44px; }
.stat-num {
  font-size: 26px;
  font-weight: 700;
  color: #1f2d3d;
  font-family: 'DIN Alternate', 'Helvetica Neue', sans-serif;
  line-height: 1.15;
}
.stat-label { font-size: 12.5px; color: #8a97ad; margin-top: 2px; }
.stat-ring {
  --pct: 0;
  --ring-color: #f59e0b;
  position: absolute;
  right: 12px;
  top: 14px;
  width: 46px;
  height: 46px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  background:
    radial-gradient(closest-side, #fff 72%, transparent 73% 100%),
    conic-gradient(var(--ring-color) calc(var(--pct) * 1%), #eef1f6 0);
}
.stat-ring span { font-size: 10px; font-weight: 600; color: #5a6b80; }

/* 主体两栏 */
.review-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
  align-items: start;
}
.review-main { min-width: 0; display: flex; flex-direction: column; gap: 12px; }

/* 筛选区 */
.filter-card {
  background: #fff;
  border-radius: 8px;
  padding: 12px 14px;
  box-shadow: 0 1px 4px rgba(15, 46, 93, 0.06);
}
.filter-row { display: flex; align-items: center; gap: 14px; }
.filter-row + .filter-row { margin-top: 10px; }
.filter-item { display: flex; align-items: center; gap: 8px; }
.filter-item.grow { flex: 1; min-width: 0; }
.filter-label { font-size: 13px; color: #5a6b80; white-space: nowrap; }
.filter-input { width: 100%; max-width: 360px; min-width: 0; }
.filter-select { width: 132px; }
.filter-date { width: 250px; }
.filter-actions { margin-left: auto; display: flex; gap: 8px; }
.reset-btn { border: 1px solid #dcdfe6; color: #5a6b80; }

/* 表格卡 */
.table-card {
  background: #fff;
  border-radius: 8px;
  padding: 12px 14px 8px;
  box-shadow: 0 1px 4px rgba(15, 46, 93, 0.06);
}
.table-toolbar { display: flex; align-items: center; margin-bottom: 10px; }
.toolbar-left { display: flex; gap: 8px; }
.pass-btn { border-color: #b7e6c8; color: #22a353; }
.pass-btn:hover { border-color: #22a353; }
.reject-btn { border-color: #f6c3cb; color: #e74c3c; }
.reject-btn:hover { border-color: #e74c3c; }
.mat-table :deep(thead th) {
  background: #fafaf8;
  color: #52525b;
  font-weight: 600;
  font-size: 12px;
  padding: 8px 0;
}
.mat-table :deep(thead th .cell) { white-space: nowrap; padding: 0 6px; }
.mat-table :deep(td) { font-size: 12.5px; color: #3f3f46; padding: 8px 0; }
.mat-table :deep(td .cell) { white-space: normal; line-height: 1.45; padding: 0 6px; }
.mat-table :deep(.el-button + .el-button) { margin-left: 6px; }
.stu-name { color: #18181b; font-weight: 600; }
.topic-title { color: #18181b; font-weight: 500; word-break: break-word; }
.time-cell { display: flex; flex-direction: column; line-height: 1.5; }
.time-cell span { white-space: nowrap; }

/* 状态标签 */
.status-tag {
  display: inline-block;
  padding: 2px 10px;
  border-radius: 10px;
  font-size: 11px;
  line-height: 18px;
}
.s-pending { color: #e67e22; background: #fdf1e3; }
.s-passed { color: #27ae60; background: #e4f7ec; }
.s-failed { color: #e74c3c; background: #fdeaea; }
.s-resubmit { color: #d97706; background: #fef3c7; }
.s-draft { color: #64748b; background: #eef1f5; }
.s-withdraw { color: #8a97ad; background: #eef1f5; }

/* 分页 */
.pagination-bar { display: flex; align-items: center; padding: 10px 4px 2px; }
.page-total { font-size: 12px; color: #8a97a8; margin-right: 12px; }
.page-size { width: 96px; margin-right: 12px; }
.pager { margin-left: auto; }

/* 右侧详情面板 */
.detail-panel {
  background: #fff;
  border-radius: 8px;
  box-shadow: 0 1px 4px rgba(15, 46, 93, 0.06);
  display: flex;
  flex-direction: column;
  min-height: 640px;
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 16px 12px;
  border-bottom: 1px solid #eef2f8;
}
.panel-head h3 { font-size: 15px; color: #1f2d3d; margin: 0; }
.panel-close { color: #8a97ad; cursor: pointer; }
.panel-close:hover { color: #1878fd; }
.panel-empty { flex: 1; display: flex; flex-direction: column; justify-content: center; }
.panel-body { flex: 1; padding: 14px 16px; overflow-y: auto; }
.sec-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13.5px;
  font-weight: 600;
  color: #1f2d3d;
  margin: 4px 0 10px;
}
.sec-icon { width: 16px; height: 16px; border-radius: 4px; flex-shrink: 0; }
.sec-icon.blue { background: #1878fd; }
.sec-icon.cyan { background: #0e7490; }
.sec-icon.green { background: #22c55e; }
.sec-icon.purple { background: #8b5cf6; }
.info-rows { margin-bottom: 16px; }
.info-row { display: flex; padding: 5px 0; font-size: 12.5px; line-height: 1.5; }
.info-row .k { width: 72px; flex-shrink: 0; color: #8a97ad; }
.info-row .v { flex: 1; min-width: 0; color: #3b4a5f; overflow-wrap: anywhere; }

.file-list { display: flex; flex-direction: column; gap: 8px; margin-bottom: 16px; }
.file-item {
  display: flex;
  align-items: center;
  gap: 10px;
  background: #f8fafc;
  border-radius: 8px;
  padding: 9px 12px;
}
.file-badge {
  width: 34px;
  height: 34px;
  border-radius: 6px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 9px;
  font-weight: 700;
  color: #fff;
  flex-shrink: 0;
}
.fb-word { background: #3b82f6; }
.fb-pdf { background: #ef4444; }
.fb-ppt { background: #f97316; }
.fb-zip { background: #8b5cf6; }
.fb-other { background: #94a3b8; }
.file-info { flex: 1; min-width: 0; }
.file-name {
  font-size: 12.5px;
  color: #1f2d3d;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.file-meta { font-size: 11px; color: #8a97ad; margin-top: 2px; }
.file-dl { flex-shrink: 0; font-size: 12px; }

.panel-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 12px 16px;
  border-top: 1px solid #eef2f8;
}

@media (max-width: 1200px) {
  .review-layout { grid-template-columns: 1fr; }
  .detail-panel { min-height: 0; }
}
@media (max-width: 900px) {
  .stat-cards { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .filter-row { flex-wrap: wrap; }
  .filter-item { flex: 1 1 220px; min-width: 0; }
  .filter-item.grow { flex: 1 1 220px; }
  .filter-item :deep(.el-input), .filter-item :deep(.el-select), .filter-item :deep(.el-date-editor) { width: 100%; }
  .filter-actions { margin-left: 0; }
}
@media (max-width: 600px) {
  .stat-cards { grid-template-columns: minmax(0, 1fr); }
  .stat-card { min-height: 70px; align-items: center; }
  .filter-item { flex-basis: 100%; }
  .filter-actions { flex-basis: 100%; }
  .pagination-bar { flex-wrap: wrap; gap: 10px; }
  .pager { margin-left: 0; max-width: 100%; overflow-x: auto; }
  .panel-footer { flex-wrap: wrap; }
}

/* 详情弹窗: 内容区自管滚动, 去掉 el-dialog 默认内边距 */
:deep(.detail-dialog .el-dialog__body) { padding: 0; }
:deep(.detail-dialog .panel-body) { max-height: 62vh; overflow-y: auto; }
:deep(.detail-dialog .panel-footer) { padding: 12px 16px; border-top: 1px solid #eef2f8; }
</style>
