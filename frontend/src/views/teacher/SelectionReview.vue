<template>
  <div class="selection-page">
    <!-- 统计卡 -->
    <div class="stat-cards" role="group" aria-label="按审核状态筛选">
      <button v-for="c in statCards" :key="c.label" type="button" class="stat-card"
        :aria-pressed="query.status === c.status" @click="chooseStatus(c.status)">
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
      </button>
    </div>
    <p v-if="deferred" class="review-update" role="status">有新消息，完成当前操作或取消勾选后会自动更新列表。</p>

    <!-- 主体两栏 -->
    <div class="review-layout">
      <div class="review-main">
        <!-- 筛选区 -->
        <div class="filter-card">
          <div class="filter-row">
            <div class="filter-item grow">
              <span class="filter-label">关键词</span>
              <el-input v-model="query.keyword" @input="keywordChanged" placeholder="学生姓名、学号或题目名称" clearable class="filter-input" @keyup.enter="onSearch" />
            </div>
            <div class="filter-item">
              <span class="filter-label">审核状态</span>
              <el-select v-model="query.status" @change="onSearch" class="filter-select" placeholder="全部状态">
                <el-option label="全部状态" value="" />
                <el-option label="待审核" value="PENDING" />
                <el-option label="已通过" value="APPROVED" />
                <el-option label="未通过" value="REJECTED" />
              </el-select>
            </div>
          </div>
          <div class="filter-row">
            <div class="filter-item">
              <span class="filter-label">申请时间</span>
              <ResponsiveDateRangePicker
                v-model="query.dates" @change="onSearch" type="daterange" range-separator="至"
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
              <el-button plain type="warning" @click="openChangeDrawer">
                换题 / 改题审批
                <el-tag v-if="pendingChangeCount > 0" size="small" type="danger" effect="dark" style="margin-left: 6px">{{ pendingChangeCount }}</el-tag>
              </el-button>
            </div>
          </div>

          <el-table v-loading="loading" :data="items" class="sel-table" element-loading-text="加载中…" empty-text="暂无符合条件的选题申请" @selection-change="onSelectionChange">
            <el-table-column type="selection" width="40" :selectable="(row: any) => row.status === 'PENDING'" />
            <el-table-column prop="index" label="序号" width="48" align="center" />
            <el-table-column label="学生姓名" width="90" align="center">
              <template #default="{ row }">
                <span class="stu-name">{{ row.student_name || '—' }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="student_no" label="学号" width="96" align="center" />
            <el-table-column v-if="isAdmin" label="指导教师" width="90" align="center">
              <template #default="{ row }">{{ row.teacher_name || '—' }}</template>
            </el-table-column>
            <el-table-column prop="topic_title" label="题目名称" min-width="190">
              <template #default="{ row }">
                <span class="topic-title">{{ row.topic_title || '题目已删除' }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="student_reason" label="选题理由" min-width="150">
              <template #default="{ row }">
                <span class="reason-text" :class="{ dash: !row.student_reason }">{{ row.student_reason || '—' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="申请时间" width="102" align="center">
              <template #default="{ row }">
                <div class="time-cell">
                  <span>{{ (row.created_at || '').slice(0, 10) }}</span>
                  <span>{{ (row.created_at || '').slice(11, 16) }}</span>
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
                <el-button v-if="row.status === 'PENDING'" link type="primary" size="small" @click="openDetail(row)">审核</el-button>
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
    <el-dialog v-model="detailVisible" title="选题审核详情" width="780px" append-to-body destroy-on-close class="detail-dialog">
      <template v-if="current">
          <div class="panel-body">
            <div class="sec-title"><i class="sec-icon blue" />基本信息</div>
            <div class="info-rows">
              <div class="info-row"><span class="k">学生姓名</span><span class="v">{{ current.student_name || '—' }}</span></div>
              <div class="info-row"><span class="k">学号</span><span class="v">{{ current.student_no || '—' }}</span></div>
              <div class="info-row"><span class="k">题目名称</span><span class="v">{{ current.topic_title || '题目已删除' }}</span></div>
              <div class="info-row"><span class="k">申请时间</span><span class="v">{{ fmt(current.created_at) }}</span></div>
              <div class="info-row"><span class="k">审核状态</span><span class="status-tag" :class="current.statusClass">{{ current.statusCn }}</span></div>
            </div>

            <el-alert v-if="current.status === 'PENDING' && current.remaining_slots != null"
              :closable="false" :type="current.remaining_slots <= 1 ? 'warning' : 'info'"
              :title="capacityHint(current)" />
            <div class="sec-title"><i class="sec-icon cyan" />选题理由</div>
            <div class="content-block">{{ current.student_reason || '未填写选题理由' }}</div>

            <template v-if="current.review_comment">
              <div class="sec-title"><i class="sec-icon purple" />审核意见</div>
              <div class="content-block">{{ current.review_comment }}</div>
            </template>

            <template v-if="current.status === 'PENDING'">
              <div class="sec-title"><i class="sec-icon green" />审核意见（驳回时必填）</div>
              <el-input v-model="comment" type="textarea" :rows="4" maxlength="500" show-word-limit placeholder="请输入审核意见" />
            </template>
          </div>
          <div v-if="current.status === 'PENDING'" class="panel-footer">
            <el-button @click="detailVisible = false">取消</el-button>
            <el-button type="danger" :loading="reviewing" @click="review(false)">不通过</el-button>
            <el-button type="primary" :disabled="current.remaining_slots === 0" :loading="reviewing" @click="review(true)">通过</el-button>
          </div>
        </template>
    </el-dialog>

    <!-- 换题 / 改题二级审批抽屉 (G2) -->
    <el-drawer v-model="changeDrawerVisible" :title="isAdmin ? '换题 / 改题教务终审' : '换题 / 改题导师初审'" size="min(860px, 95vw)" append-to-body>
      <el-table v-loading="changeLoading" :data="changeRows" size="small" empty-text="暂无换题或改题申请">
        <el-table-column label="学生" width="110">
          <template #default="{ row }"><div><b>{{ row.student_name }}</b><div style="font-size:11px;color:#71717a">{{ row.student_no }}</div></div></template>
        </el-table-column>
        <el-table-column prop="change_type_cn" label="类型" width="84" align="center" />
        <el-table-column prop="old_topic_title" label="原题目" min-width="150" />
        <el-table-column label="拟变更题目" min-width="160">
          <template #default="{ row }">
            <div>{{ row.new_topic_title }}</div>
            <div v-if="row.change_type === 'TOPIC_SWITCH'" style="font-size:11px;color:#71717a">目标导师：{{ row.new_teacher_name || '—' }}</div>
          </template>
        </el-table-column>
        <el-table-column prop="reason" label="理由" min-width="150" />
        <el-table-column label="状态" width="110" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === 'APPROVED' ? 'success' : row.status === 'REJECTED' ? 'danger' : row.status === 'CANCELLED' ? 'info' : 'warning'">
              {{ row.status_cn }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="120" align="center">
          <template #default="{ row }">
            <template v-if="row.status === (isAdmin ? 'PENDING_ADMIN' : 'PENDING_TEACHER')">
              <el-button link type="success" size="small" @click="approveChange(row)">同意</el-button>
              <el-button link type="danger" size="small" @click="rejectChange(row)">驳回</el-button>
            </template>
            <span v-else style="color:#a1a1aa;font-size:12px">{{ row.admin_comment || row.teacher_comment || '—' }}</span>
          </template>
        </el-table-column>
      </el-table>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { useReviewTarget } from '@/utils/useReviewTarget'
import ResponsiveDateRangePicker from '@/components/ResponsiveDateRangePicker.vue'
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search, Refresh, Select, CloseBold } from '@element-plus/icons-vue'
import { useReviewList } from '@/utils/reviewList'
import { selectionApi, topicChangeApi } from '@/api/business'

const changeDrawerVisible = ref(false)
const changeRows = ref<any[]>([])
const changeLoading = ref(false)
const pendingChangeCount = computed(() =>
  changeRows.value.filter((r) => r.status === (isAdmin.value ? 'PENDING_ADMIN' : 'PENDING_TEACHER')).length,
)

async function loadChanges() {
  changeLoading.value = true
  try {
    const res = isAdmin.value ? await topicChangeApi.adminList({ page: 1, page_size: 50 }) : await topicChangeApi.teacherList({ page: 1, page_size: 50 })
    changeRows.value = res.data?.items || []
  } catch { /* 忽略 */ }
  finally { changeLoading.value = false }
}

function openChangeDrawer() {
  changeDrawerVisible.value = true
  void loadChanges()
}

async function approveChange(row: any) {
  try {
    const { value } = await ElMessageBox.prompt(
      isAdmin.value ? '教务终审通过后将立即生效并同步课题与阶段材料，可填写审批意见：' : '导师初审同意后将流转至教务处终审，可填写初审意见：',
      isAdmin.value ? '教务终审通过' : '导师初审同意',
      { inputValue: '同意变更', inputValidator: () => true },
    )
    if (isAdmin.value) await topicChangeApi.adminApprove(row.id, (value || '').trim() || undefined)
    else await topicChangeApi.teacherApprove(row.id, (value || '').trim() || undefined)
    ElMessage.success(isAdmin.value ? '终审已通过，变更已生效' : '初审已同意，已提交教务终审')
    await Promise.all([loadChanges(), refresh()])
  } catch { /* 取消 */ }
}

async function rejectChange(row: any) {
  try {
    const { value } = await ElMessageBox.prompt('请输入驳回原因（必填）', '驳回换题/改题申请', {
      inputPattern: /\S+/,
      inputErrorMessage: '驳回原因不能为空',
    })
    if (isAdmin.value) await topicChangeApi.adminReject(row.id, value.trim())
    else await topicChangeApi.teacherReject(row.id, value.trim())
    ElMessage.success('已驳回该变更申请')
    await loadChanges()
  } catch { /* 取消 */ }
}

const route = useRoute()
const router = useRouter()
const isAdmin = computed(() => route.meta.reviewer === 'admin')
const listLoader = (params: Record<string, unknown>, signal?: AbortSignal) =>
  isAdmin.value ? selectionApi.adminList(params, signal) : selectionApi.teacherList(params, signal)

const CHECK_ICON = '<path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm-1.2 14.2L6.4 11.8l1.5-1.5 2.9 2.9 5.3-5.3 1.5 1.5-6.8 6.8z"/>'
const CLOCK_ICON = '<path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm1 10.9V6.5h-2v6.4l5 2.9 1-1.7-4-2.3z"/>'
const CROSS_ICON = '<path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm3.5 13.1-1.4 1.4L12 14.4l-2.1 2.1-1.4-1.4 2.1-2.1-2.1-2.1 1.4-1.4 2.1 2.1 2.1-2.1 1.4 1.4-2.1 2.1 2.1 2.1z"/>'

const { query, rows, rowOffset, total, loading, page, pageSize, load, counts, refresh, keywordChanged,
  chooseStatus, search: onSearch, reset: onReset, deferred } = useReviewList(listLoader,
  () => detailVisible.value || reviewing.value || selected.value.length > 0 || changeDrawerVisible.value)
const statCards = computed(() => [
  { label: '选题申请总数', status: '', value: counts.value.all, icon: '<path d="M6 2h9l5 5v13a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2zm9 1.5V8h4.5L15 3.5zM8 11h8v1.6H8V11zm0 4h8v1.6H8V15z"/>', tileBg: '#d7f0fe', iconColor: '#2563eb' },
  { label: '已通过', status: 'APPROVED', value: counts.value.approved, icon: CHECK_ICON, tileBg: '#ddfef0', iconColor: '#22c55e',
    ring: pct(counts.value.approved, counts.value.all), ringColor: '#22c55e' },
  { label: '待审核', status: 'PENDING', value: counts.value.pending, icon: CLOCK_ICON, tileBg: '#fef5ea', iconColor: '#f59e0b',
    ring: pct(counts.value.pending, counts.value.all), ringColor: '#f59e0b' },
  { label: '未通过', status: 'REJECTED', value: counts.value.rejected, icon: CROSS_ICON, tileBg: '#fee7ed', iconColor: '#ef4444',
    ring: pct(counts.value.rejected, counts.value.all), ringColor: '#ef4444' },
])
function pct(value: number | null, all: number | null) {
  if (value === null || all === null) return undefined
  return all ? Math.round((value / all) * 100) : 0
}

const STATUS_CN: Record<string, string> = { PENDING: '待审核', APPROVED: '已通过', REJECTED: '未通过', CANCELLED: '已撤销' }
const STATUS_CLASS: Record<string, string> = { PENDING: 's-pending', APPROVED: 's-passed', REJECTED: 's-failed', CANCELLED: 's-withdraw' }

const items = computed(() => rows.value.map((row, index) => ({
  ...row, index: rowOffset.value + index + 1,
  statusCn: row.released_by_capacity ? '名额已满' : STATUS_CN[row.status] || row.status,
  statusClass: STATUS_CLASS[row.status] || 's-withdraw',
})))

const current = ref<any>(null)
const detailVisible = ref(false)
const comment = ref('')
const reviewing = ref(false)
const selected = ref<any[]>([])

function onSelectionChange(sel: any[]) { selected.value = sel }

function openDetail(row: any) {
  current.value = {
    ...row, statusCn: row.released_by_capacity ? '名额已满' : STATUS_CN[row.status] || row.status,
    statusClass: STATUS_CLASS[row.status] || 's-withdraw',
  }
  comment.value = ''
  detailVisible.value = true
}

function fmt(value?: string | null) { return (value || '—').replace('T', ' ').slice(0, 16) }

function capacityHint(row: any) {
  const count = Math.max(0, row.pending_for_topic - 1)
  if (!row.remaining_slots) return '该题目名额已满，请刷新待办。'
  if (row.remaining_slots === 1 && count) {
    return '这是最后一个名额。通过后将结束其余 ' + count + ' 份待审申请，并通知对应学生改选。'
  }
  return '剩余 ' + row.remaining_slots + ' 个名额，当前共有 ' + row.pending_for_topic + ' 份待审申请。'
}

async function review(approve: boolean) {
  const record = current.value
  if (reviewing.value || !record) return
  if (!approve && !comment.value.trim()) { ElMessage.warning('请填写审核意见'); return }
  reviewing.value = true
  try {
    let released = 0
    if (isAdmin.value) {
      if (approve) released = (await selectionApi.adminApprove(record.id, comment.value || undefined)).data.released_count || 0
      else await selectionApi.adminReject(record.id, comment.value)
    } else if (approve) {
      const { data } = await selectionApi.approve(record.id, comment.value || undefined)
      // 仅本人单项审批且学校要求签收时继续。批量审核、中途切换记录或关闭弹窗都不自动跳转。
      released = data?.released_count || 0
      const cycle = data?.next_task_cycle
      if (Number.isSafeInteger(cycle) && cycle > 0 && detailVisible.value && current.value === record
          && !selected.value.length && router.currentRoute.value.path === '/teacher/selections') {
        detailVisible.value = false
        ElMessage.success(released ? '已通过并通知其余 ' + released + ' 名学生改选' : '选题已通过，学生签收任务书后即可开题')
        await router.push({ path: '/teacher/task-books', query: { review: String(cycle), from: 'selection' } })
        return
      }
    } else {
      await selectionApi.reject(record.id, comment.value)
    }
    ElMessage.success(released ? '已通过并通知其余 ' + released + ' 名学生改选' : approve ? '已通过' : '已驳回')
    if (current.value === record) detailVisible.value = false
    await refresh()
  } catch {
    /* 已提示 */
  } finally {
    reviewing.value = false
  }
}

async function onBatch(approve: boolean) {
  const pending = selected.value.filter(s => s.status === 'PENDING')
  if (!pending.length) { ElMessage.warning('请先勾选待审核的申请'); return }
  const proposed = new Map<number, number>()
  if (approve) {
    for (const item of pending) {
      const n = (proposed.get(item.topic_id) || 0) + 1
      if (n > item.remaining_slots) {
        ElMessage.warning('《' + item.topic_title + '》剩余 ' + item.remaining_slots + ' 个名额，请明确勾选要通过的申请。')
        return
      }
      proposed.set(item.topic_id, n)
    }
  }
  let commentText: string | undefined
  if (!approve) {
    const { value } = await ElMessageBox.prompt(
      `将为 ${pending.length} 条申请统一填写驳回意见（必填）`, '批量驳回',
      { inputPlaceholder: '请输入驳回意见', inputValidator: (v: string) => Boolean(v?.trim()) || '请输入驳回意见' },
    )
    commentText = value.trim()
  }
  await ElMessageBox.confirm(
    approve ? `确定批量通过选中的 ${pending.length} 条申请吗？满额后其余待审申请将自动结束，相关学生将收到改选提示。` : `确定批量驳回选中的 ${pending.length} 条申请吗？`,
    approve ? '批量通过' : '批量驳回',
    { type: approve ? 'success' : 'warning' },
  )
  const results = await Promise.allSettled(pending.map(s =>
    isAdmin.value
      ? (approve ? selectionApi.adminApprove(s.id, commentText) : selectionApi.adminReject(s.id, commentText))
      : (approve ? selectionApi.approve(s.id, commentText) : selectionApi.reject(s.id, commentText))))
  const success = results.filter(r => r.status === 'fulfilled').length
  ElMessage[success === pending.length ? 'success' : 'warning'](
    `成功${approve ? '通过' : '驳回'} ${success}/${pending.length} 条申请`)
  await refresh()
}

onMounted(() => { void refresh(); void loadChanges() })

useReviewTarget(() => detailVisible.value || reviewing.value, openDetail, listLoader)
</script>

<style scoped>
/* 统计卡 */
.stat-cards {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 12px;
  margin-bottom: 12px;
}
.review-update { margin: 0 0 12px; font-size: 13px; color: #365aa0; }
.stat-card[aria-pressed="true"] { outline: 2px solid #93b9f5; outline-offset: -2px; }
.stat-card:hover { background: #f7faff; }
.stat-card:focus-visible { outline: 2px solid #1d4ed8; outline-offset: 2px; }
.stat-card {
  border: 0; text-align: left; font: inherit; color: inherit; cursor: pointer;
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
.sel-table :deep(thead th) {
  background: #fafaf8;
  color: #52525b;
  font-weight: 600;
  font-size: 12px;
  padding: 8px 0;
}
.sel-table :deep(thead th .cell) { white-space: nowrap; padding: 0 6px; }
.sel-table :deep(td) { font-size: 12.5px; color: #3f3f46; padding: 8px 0; }
.sel-table :deep(td .cell) { white-space: normal; line-height: 1.45; padding: 0 6px; }
.sel-table :deep(.el-button + .el-button) { margin-left: 6px; }
.stu-name { color: #18181b; font-weight: 600; }
.topic-title { color: #18181b; font-weight: 500; word-break: break-word; }
.reason-text { word-break: break-word; }
.dash { color: #c2cbd8; }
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
.sec-icon {
  width: 16px;
  height: 16px;
  border-radius: 4px;
  flex-shrink: 0;
}
.sec-icon.blue { background: #1878fd; }
.sec-icon.cyan { background: #0e7490; }
.sec-icon.green { background: #22c55e; }
.sec-icon.purple { background: #8b5cf6; }
.info-rows { margin-bottom: 16px; }
.info-row {
  display: flex;
  padding: 5px 0;
  font-size: 12.5px;
  line-height: 1.5;
}
.info-row .k { width: 72px; flex-shrink: 0; color: #8a97ad; }
.info-row .v { flex: 1; min-width: 0; color: #3b4a5f; overflow-wrap: anywhere; }
.content-block {
  background: #f8fafc;
  border-radius: 8px;
  padding: 12px 14px;
  white-space: pre-wrap;
  font-size: 13px;
  color: #303133;
  line-height: 1.7;
  margin-bottom: 16px;
}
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
