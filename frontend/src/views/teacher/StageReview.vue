<template>
  <div class="stage-page">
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
              <el-input v-model="query.keyword" @input="keywordChanged" placeholder="学生姓名、学号或账号" clearable class="filter-input" @keyup.enter="onSearch" />
            </div>
            <div class="filter-item">
              <span class="filter-label">审核状态</span>
              <el-select v-model="query.status" @change="onSearch" class="filter-select" placeholder="全部状态">
                <el-option label="全部状态" value="" />
                <el-option label="待审核" value="SUBMITTED" />
                <el-option label="已通过" value="APPROVED" />
                <el-option label="需重新提交" value="RESUBMIT_REQUIRED" />
                <el-option label="已驳回" value="REJECTED" />
              </el-select>
            </div>
          </div>
          <div class="filter-row">
            <div class="filter-item">
              <span class="filter-label">提交时间</span>
              <!-- 阶段列表端点(/teacher/{stage})只有 keyword, 没有 date_from/date_to:
                   日期维度无法下推, 这里直接禁用控件并显式提示, 不做静默的前端过滤 -->
              <el-date-picker
                v-model="query.dates" @change="onSearch" type="daterange" range-separator="至"
                start-placeholder="开始日期" end-placeholder="结束日期"
                value-format="YYYY-MM-DD" class="filter-date" disabled
              />
              <span class="date-unsupported">阶段列表暂不支持按时间筛选</span>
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
            <ReportTemplateButton v-if="stage === 'opening'" kind="opening" />
          </div>

          <el-table v-loading="loading" :data="items" class="stage-table" element-loading-text="加载中…" empty-text="暂无符合条件的提交记录" @selection-change="onSelectionChange">
            <el-table-column type="selection" width="40" :selectable="(row: any) => row.status === 'SUBMITTED'" />
            <el-table-column prop="index" label="序号" width="48" align="center" />
            <el-table-column label="学生姓名" width="90" align="center">
              <template #default="{ row }"><span class="stu-name">{{ row.student_name || '—' }}</span></template>
            </el-table-column>
            <el-table-column prop="student_no" label="学号" width="96" align="center" />
            <el-table-column v-if="isAdmin" label="指导教师" width="90" align="center">
              <template #default="{ row }">{{ row.teacher_name || '—' }}</template>
            </el-table-column>
            <el-table-column label="报告文件 / 题目" min-width="200">
              <template #default="{ row }">
                <div v-if="row.file" class="list-file">
                  <span class="topic-title">{{ row.file.original_name }}</span>
                  <FileDownload :file-id="row.file.file_id" :filename="row.file.original_name" />
                </div>
                <span v-else class="topic-title">{{ row.content?.title || `${row.student_name || ''}的${STAGE_CN[stage]}` }}</span>
              </template>
            </el-table-column>
            <el-table-column label="版本" width="58" align="center">
              <template #default="{ row }">v{{ row.current_version }}</template>
            </el-table-column>
            <el-table-column label="提交时间" width="102" align="center">
              <template #default="{ row }">
                <div class="time-cell">
                  <span>{{ (row.submitted_at || '').slice(0, 10) || '—' }}</span>
                  <span>{{ (row.submitted_at || '').slice(11, 16) }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="审核状态" width="90" align="center">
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
    <el-dialog v-model="detailVisible" :title="STAGE_CN[stage] + '详情'" width="min(900px, 96vw)" append-to-body destroy-on-close class="detail-dialog">
      <div v-if="detailFailed" role="status">详情加载失败。<el-button link type="primary" @click="retry">重试</el-button></div>
      <el-skeleton v-else-if="!current" :rows="4" aria-label="正在加载审核详情" aria-busy="true" />
      <template v-else>
          <div class="panel-body">
            <div class="sec-title"><i class="sec-icon blue" />基本信息</div>
            <div class="info-rows">
              <div class="info-row"><span class="k">学生姓名</span><span class="v">{{ current.student_name || '—' }}</span></div>
              <div class="info-row"><span class="k">学号</span><span class="v">{{ current.student_no || '—' }}</span></div>
              <div class="info-row"><span class="k">题目名称</span><span class="v">{{ current.content?.title || `${current.student_name || ''}的${STAGE_CN[stage]}` }}</span></div>
              <div class="info-row"><span class="k">提交时间</span><span class="v">{{ fmt(current.submitted_at) }}</span></div>
              <div class="info-row">
                <span class="k">审核状态</span>
                <span class="v" style="display:flex;align-items:center;gap:10px">
                  <span class="status-tag" :class="current.statusClass">{{ current.statusCn }}</span>
                  <el-button v-if="(current.current_version || 0) >= 1" size="small" plain type="primary" @click="diffVisible = true">
                    提交记录（v{{ current.current_version }}）
                  </el-button>
                  <el-button v-if="!current.file && !current.file_draft" size="small" plain :loading="exportingDocx" @click="exportCurrentDocx">
                    导出 Word
                  </el-button>
                </span>
              </div>
            </div>

            <el-alert v-if="superseded" type="warning" :closable="false" show-icon
              title="材料状态或版本已更新，请核对最新记录。当前窗口未提交审批。">
              <template v-if="superseded.text">
                <p class="old-draft">第 {{ superseded.version }} 版评语草稿 · {{ superseded.text }}</p>
                <el-button v-if="!comment && canReview" size="small" @click="reuseDraft">沿用旧评语草稿</el-button>
              </template>
            </el-alert>
            <RevisionPanel v-if="current.revision && canReview" :revision="current.revision" :fields="revisionFields"
              @locate="focusField" />
            <div class="sec-title"><i class="sec-icon cyan" />{{ STAGE_CN[stage] }}内容</div>
            <div v-if="current.file" id="review-field-file_text" tabindex="-1" class="field-block">
              <ReportDocument :file="current.file" :label="STAGE_CN[stage]" />
            </div>
            <p v-else-if="current.file_draft">学生尚未提交当前草稿。</p>
            <template v-else>
              <div v-for="f in meta.fields" :key="f.key" :id="`review-field-${f.key}`" tabindex="-1" class="field-block">
                <div class="field-label">{{ f.label }}</div>
                <div class="content-block">{{ current.content?.[f.key] || '未填写' }}</div>
              </div>
            </template>

            <div class="sec-title"><i class="sec-icon purple" />审核历史</div>
            <ReviewHistory :records="current?.review_history || []" />

            <template v-if="canReview">
              <!-- P1-A: 材料/阶段审核不再写 FinalDefense.score，正式成绩唯一真源是 DefenseResult.score -->
              <el-alert
                v-if="stage === 'final'"
                class="state-alert" type="info" :closable="false"
                title="材料审核不再单独评分：正式成绩以答辩成绩（DefenseResult.score）为准"
              />
              <div class="sec-title"><i class="sec-icon green" />指导意见（退回修改 / 不通过时必填）</div>
              <AiSuggestion
                v-if="detailVisible && !reviewing && !isExaminer && (!current.file || current.has_file_text)"
                scene="stage_review_assist" title="辅审摘要与评语" @stale="reloadChangedReview(current)"
                :payload="{ stage, report_id: current.id, version: current.current_version }"
                v-slot="{ result, apply }"
              >
                <strong v-if="result.terminology?.issue_count">术语大小写提醒 {{ result.terminology.issue_count }} 处</strong>
                <RevisionFollowups :items="result.followups" :fields="revisionFields" @locate="focusField" />
                <div>{{ result.summary }}</div>
                <ul v-if="result.weaknesses?.length">
                  <li v-for="(weakness, index) in result.weaknesses" :key="index">{{ weakness }}</li>
                </ul>
                <p class="suggestion-text">{{ result.suggested_comment }}</p>
                <el-button v-if="result.suggested_comment && (comment + result.suggested_comment).length + (comment ? 1 : 0) <= 500"
                           size="small" type="primary" plain
                           @click="apply(() => appendSuggestion(result.suggested_comment))">
                  {{ comment ? '追加到现有评语' : '填入建议评语' }}
                </el-button>
                <span v-else>评语合计超过 500 字，请按需摘取。</span>
              </AiSuggestion>
              <el-input v-model="comment" type="textarea" :rows="4" maxlength="500" show-word-limit placeholder="请输入审核意见" />
            </template>
            <el-alert
              v-else-if="isExaminer" class="state-alert" type="warning" :closable="false"
              title="当前以评阅专家身份查看（只读）：材料审核无权操作，评分请在「评阅与答辩」中提交"
            />
            <el-alert
              v-else class="state-alert" type="info" :closable="false"
              :title="current.status === 'APPROVED' ? '该材料已审核通过' : '该材料不在待审核状态'"
            />
          </div>
          <div v-if="canReview" class="panel-footer">
            <el-button @click="detailVisible = false">取消</el-button>
            <el-button :loading="reviewing" @click="review('request_revision')">退回修改</el-button>
            <el-button type="danger" :loading="reviewing" @click="review('reject')">不通过</el-button>
            <el-button type="primary" :loading="reviewing" @click="review('approve')">通过</el-button>
          </div>
        </template>
    </el-dialog>

    <VersionDiffViewer
      v-model="diffVisible"
      :stage="stage"
      :role="isAdmin ? 'admin' : 'teacher'"
      :report-id="current?.id ?? null"
    />
  </div>
</template>

<script setup lang="ts">
import { useReviewTarget } from '@/utils/useReviewTarget'
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search, Refresh, Select, CloseBold } from '@element-plus/icons-vue'
import { useReviewDetail } from '@/utils/useReviewDetail'
import { useReviewList } from '@/utils/reviewList'
import { stageApi, type StageDecision } from '@/api/business'
import { legacyStageFields } from '@/utils/stageFields'
import ReportDocument from '@/components/ReportDocument.vue'
import ReportTemplateButton from '@/components/ReportTemplateButton.vue'
import FileDownload from '@/components/FileDownload.vue'
import ReviewHistory from '@/components/ReviewHistory.vue'
import VersionDiffViewer from '@/components/VersionDiffViewer.vue'
import AiSuggestion from '@/components/AiSuggestion.vue'
import RevisionPanel from '@/components/RevisionPanel.vue'
import RevisionFollowups from '@/components/RevisionFollowups.vue'
import { downloadBlob } from '@/utils/download'

const diffVisible = ref(false)
const exportingDocx = ref(false)
async function exportCurrentDocx() {
  if (!current.value?.id) return
  exportingDocx.value = true
  try {
    const res: any = isAdmin.value
      ? await stageApi.adminExportDocx(stage.value, current.value.id)
      : await stageApi.teacherExportDocx(stage.value, current.value.id)
    downloadBlob(res instanceof Blob ? res : new Blob([res]), `${STAGE_CN.value[stage.value] || stage.value}_${current.value.student_no || current.value.id}.docx`)
  } catch { /* 已提示 */ }
  finally { exportingDocx.value = false }
}

const route = useRoute()
const stage = computed(() => (route.meta.stage as string) || 'opening')
const isAdmin = computed(() => route.meta.reviewer === 'admin')
const listLoader = (params: Record<string, unknown>, signal?: AbortSignal) =>
  isAdmin.value ? stageApi.adminList(stage.value, params, signal) : stageApi.teacherList(stage.value, params, signal)

const meta = computed(() => legacyStageFields[stage.value])
const revisionFields = computed(() => current.value?.file ? [{ key: 'file_text', label: '原件正文' }] : meta.value.fields)
const STAGE_CN = computed<Record<string, string>>(() => ({
  opening: '开题报告',
  midterm: '中期报告',
  final: '终期答辩材料',
}))

const CHECK_ICON = '<path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm-1.2 14.2L6.4 11.8l1.5-1.5 2.9 2.9 5.3-5.3 1.5 1.5-6.8 6.8z"/>'
const CLOCK_ICON = '<path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm1 10.9V6.5h-2v6.4l5 2.9 1-1.7-4-2.3z"/>'
const CROSS_ICON = '<path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm3.5 13.1-1.4 1.4L12 14.4l-2.1 2.1-1.4-1.4 2.1-2.1-2.1-2.1 1.4-1.4 2.1 2.1 2.1-2.1 1.4 1.4-2.1 2.1 2.1 2.1z"/>'

const { query, rows, rowOffset, total, loading, page, pageSize, load, counts, refresh, keywordChanged,
  chooseStatus, search: onSearch, reset: onReset, deferred } = useReviewList(listLoader,
  () => detailVisible.value || reviewing.value || selected.value.length > 0 || diffVisible.value)
const statCards = computed(() => [
  { label: `${STAGE_CN.value[stage.value]}提交总数`, status: '', value: counts.value.all,
    icon: '<path d="M6 2h9l5 5v13a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2zm9 1.5V8h4.5L15 3.5zM8 11h8v1.6H8V11zm0 4h8v1.6H8V15z"/>',
    tileBg: '#d7f0fe', iconColor: '#2563eb' },
  { label: '已通过', status: 'APPROVED', value: counts.value.approved, icon: CHECK_ICON, tileBg: '#ddfef0', iconColor: '#22c55e',
    ring: pct(counts.value.approved, counts.value.all), ringColor: '#22c55e' },
  { label: '待审核', status: 'SUBMITTED', value: counts.value.pending, icon: CLOCK_ICON, tileBg: '#fef5ea', iconColor: '#f59e0b',
    ring: pct(counts.value.pending, counts.value.all), ringColor: '#f59e0b' },
  { label: '需重新提交', status: 'RESUBMIT_REQUIRED', value: counts.value.resubmit, icon: CROSS_ICON, tileBg: '#fee7ed', iconColor: '#ef4444',
    ring: pct(counts.value.resubmit, counts.value.all), ringColor: '#ef4444' },
])
function pct(value: number | null, all: number | null) {
  if (value === null || all === null) return undefined
  return all ? Math.round((value / all) * 100) : 0
}

const STATUS_CN: Record<string, string> = {
  DRAFT: '草稿', SUBMITTED: '待审核', APPROVED: '已通过',
  REJECTED: '已驳回', RESUBMIT_REQUIRED: '需重新提交', NOT_SUBMITTED: '未提交',
}
const STATUS_CLASS: Record<string, string> = {
  DRAFT: 's-draft', SUBMITTED: 's-pending', APPROVED: 's-passed',
  REJECTED: 's-failed', RESUBMIT_REQUIRED: 's-resubmit', NOT_SUBMITTED: 's-withdraw',
}

const items = computed(() => rows.value.map((row, index) => ({
  ...row, index: rowOffset.value + index + 1,
  statusCn: STATUS_CN[row.status] || row.status,
  statusClass: STATUS_CLASS[row.status] || 's-withdraw',
})))

const comment = ref('')
const superseded = ref<{ version: number; text: string } | null>(null)
function reuseDraft() {
  if (superseded.value && !comment.value) comment.value = superseded.value.text
}
function focusField(key: string) {
  const target = document.getElementById(`review-field-${key}`)
  target?.scrollIntoView({ block: 'center', behavior: 'smooth' })
  target?.focus({ preventScroll: true })
}
function appendSuggestion(text: string) {
  comment.value = comment.value ? comment.value + '\n' + text : text
}
const reviewing = ref(false)
const selected = ref<any[]>([])

function onSelectionChange(sel: any[]) { selected.value = sel }

const { visible: detailVisible, detail: current, failed: detailFailed, open, retry } = useReviewDetail(async (id, signal) => {
  const res = await (isAdmin.value ? stageApi.adminDetail(stage.value, id, signal) : stageApi.teacherDetail(stage.value, id, signal))
  return {
    ...res.data,
    statusCn: STATUS_CN[res.data.status] || res.data.status,
    statusClass: STATUS_CLASS[res.data.status] || 's-withdraw',
  }
})

function openDetail(row: any) {
  superseded.value = null
  comment.value = ''
  return open(row.id)
}

/** P1-A: 详情响应带 can_edit / is_examiner —— 编辑与审核权限由后端判定，不再用"角色是不是教师"推断 */
const canEdit = computed(() => current.value?.can_edit !== false)
const isExaminer = computed(() => current.value?.is_examiner === true)
const canReview = computed(() => current.value?.status === 'SUBMITTED' && canEdit.value)

function fmt(value?: string | null) { return (value || '—').replace('T', ' ').slice(0, 16) }

async function reloadChangedReview(record: any) {
  if (!record || !detailVisible.value || current.value !== record) return
  // 只重读详情，绝不重放审批请求。旧评语由审核人核对后自行沿用。
  if (comment.value || !superseded.value) superseded.value = { version: record.current_version, text: comment.value }
  comment.value = ''
  await Promise.all([open(record.id), refresh()])
}

/**
 * P1-A: 审核语义拆成三值，显式传 decision:
 *   approve 通过 / request_revision 退回修改 / reject 直接不通过
 */
async function review(action: StageDecision) {
  const record = current.value
  if (reviewing.value || !record) return
  const text = comment.value.trim() || undefined
  if (action !== 'approve' && !text) {
    ElMessage.warning(action === 'request_revision' ? '请填写退回修改的意见' : '请填写不通过的意见')
    return
  }
  reviewing.value = true
  try {
    const id = record.id
    if (isAdmin.value) {
      if (action === 'approve') await stageApi.adminApprove(stage.value, id, text, record.current_version)
      else await stageApi.adminReject(stage.value, id, text, action, record.current_version)
    } else if (action === 'approve') {
      await stageApi.approve(stage.value, id, text, record.current_version)
    } else {
      await stageApi.reject(stage.value, id, text, action, record.current_version)
    }
    const doneCn: Record<StageDecision, string> = { approve: '已通过', request_revision: '已退回修改', reject: '已驳回' }
    ElMessage.success(doneCn[action])
    if (current.value === record) detailVisible.value = false
    await refresh()
  } catch (error: any) {
    if (error?.response?.data?.code === 40900) await reloadChangedReview(record)
  } finally {
    reviewing.value = false
  }
}

async function onBatch(approve: boolean) {
  const pending = selected.value.filter(s => s.status === 'SUBMITTED')
  if (!pending.length) { ElMessage.warning('请先勾选待审核的提交'); return }
  let commentText: string | undefined
  if (!approve) {
    const { value } = await ElMessageBox.prompt(
      `将为 ${pending.length} 份提交统一填写驳回意见（必填）`, '批量驳回',
      { inputPlaceholder: '请输入驳回意见', inputValidator: (v: string) => Boolean(v?.trim()) || '请输入驳回意见' },
    )
    commentText = value.trim()
  }
  await ElMessageBox.confirm(
    approve ? `确定批量通过选中的 ${pending.length} 份提交吗？` : `确定批量驳回选中的 ${pending.length} 份提交吗？`,
    approve ? '批量通过' : '批量驳回',
    { type: approve ? 'success' : 'warning' },
  )
  const results = await Promise.allSettled(pending.map(s => (isAdmin.value
    ? (approve ? stageApi.adminApprove(stage.value, s.id, commentText, s.current_version) : stageApi.adminReject(stage.value, s.id, commentText, 'reject', s.current_version))
    : (approve ? stageApi.approve(stage.value, s.id, commentText, s.current_version) : stageApi.reject(stage.value, s.id, commentText, 'reject', s.current_version)))))
  const success = results.filter(r => r.status === 'fulfilled').length
  ElMessage[success === pending.length ? 'success' : 'warning'](
    `成功${approve ? '通过' : '驳回'} ${success}/${pending.length} 份提交`)
  await refresh()
}

onMounted(refresh)

useReviewTarget(() => detailVisible.value || reviewing.value, openDetail)
</script>

<style scoped>
.list-file { display: flex; align-items: start; flex-direction: column; gap: 3px; overflow-wrap: anywhere; }
.old-draft { white-space: pre-wrap; overflow-wrap: anywhere; margin: 6px 0 8px; }
.field-block:focus { outline: 2px solid #287c60; outline-offset: 4px; border-radius: 5px; }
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
.filter-select { width: 140px; }
.filter-date { width: 250px; }
.date-unsupported {
  font-size: 11.5px;
  color: #b07b2c;
  background: #fdf5e8;
  border: 1px solid #f4e3c4;
  border-radius: 4px;
  padding: 2px 6px;
  white-space: nowrap;
}
.filter-actions { margin-left: auto; display: flex; gap: 8px; }
.reset-btn { border: 1px solid #dcdfe6; color: #5a6b80; }

/* 表格卡 */
.table-card {
  background: #fff;
  border-radius: 8px;
  padding: 12px 14px 8px;
  box-shadow: 0 1px 4px rgba(15, 46, 93, 0.06);
}
.table-toolbar { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px; margin-bottom: 10px; }
.toolbar-left { display: flex; gap: 8px; }
.pass-btn { border-color: #b7e6c8; color: #22a353; }
.pass-btn:hover { border-color: #22a353; }
.reject-btn { border-color: #f6c3cb; color: #e74c3c; }
.reject-btn:hover { border-color: #e74c3c; }
.stage-table :deep(thead th) {
  background: #fafaf8;
  color: #52525b;
  font-weight: 600;
  font-size: 12px;
  padding: 8px 0;
}
.stage-table :deep(thead th .cell) { white-space: nowrap; padding: 0 6px; }
.stage-table :deep(td) { font-size: 12.5px; color: #3f3f46; padding: 8px 0; }
.stage-table :deep(td .cell) { white-space: normal; line-height: 1.45; padding: 0 6px; }
.stage-table :deep(.el-button + .el-button) { margin-left: 6px; }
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
.field-block { margin-bottom: 10px; }
.field-label { font-size: 12.5px; font-weight: 600; color: #5e6d82; margin-bottom: 6px; }
.content-block {
  background: #f8fafc;
  border-radius: 8px;
  padding: 10px 12px;
  white-space: pre-wrap;
  font-size: 12.5px;
  color: #303133;
  line-height: 1.7;
  min-height: 20px;
}
.score-block {
  display: flex;
  align-items: center;
  gap: 12px;
  margin: 14px 0 4px;
}
.score-label { font-size: 13px; color: #5e6d82; }
.state-alert { margin-top: 14px; }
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
