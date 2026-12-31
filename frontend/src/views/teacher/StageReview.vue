<template>
  <div class="stage-page">
    <ReviewQueue mode="stage" :title="STAGE_CN[stage]" :items="items" :list="list"
      v-model:selected="selected" :admin="isAdmin" :batching="batching" @open="openDetail"
      @batch="onBatch">
      <template #actions>
        <ReportTemplateButton v-if="stage === 'opening'" kind="opening" />
      </template>
    </ReviewQueue>

    <el-dialog v-model="detailVisible" :title="STAGE_CN[stage] + '审阅'" width="min(1220px, 96vw)" append-to-body destroy-on-close class="detail-dialog review-dialog">
      <div v-if="detailFailed" role="status">详情加载失败。<el-button link type="primary" @click="retry">重试</el-button></div>
      <el-skeleton v-else-if="!current" :rows="4" aria-label="正在加载审核详情" aria-busy="true" />
      <template v-else>
        <div class="panel-body reading-grid">
          <section class="report-pane">
            <header class="reading-head">
              <strong>提交原件</strong>
              <div>
                <el-button v-if="(current.current_version || 0) >= 1" link type="primary" @click="diffVisible = true">
                  {{ current.current_version > 1 ? '版本对比' : '提交记录' }}（{{ current.current_version }}）
                </el-button>
                <el-button v-if="!current.file && !current.file_draft" link :loading="exportingDocx" @click="exportCurrentDocx">
                  导出 Word
                </el-button>
              </div>
            </header>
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
          </section>
          <section class="decision-pane">
            <header class="reading-head">
              <strong>{{ isExaminer ? '评阅详情' : isAdmin ? '教务审核' : '导师审核' }}</strong>
              <span class="status-tag" :class="current.statusClass">{{ current.statusCn }}</span>
            </header>
            <dl class="review-meta">
              <dt>提交学生</dt><dd>{{ current.student_name || '—' }} · {{ current.student_no || '—' }}</dd>
              <dt>题目名称</dt><dd>{{ current.topic_title || current.content?.title || STAGE_CN[stage] }}</dd>
              <dt>提交时间</dt><dd>{{ fmt(current.submitted_at) }}</dd>
            </dl>
            <el-alert v-if="superseded" type="warning" :closable="false" show-icon
              title="材料状态或版本已更新，请核对最新记录。当前窗口未提交审批。">
              <template v-if="superseded.text">
                <p class="old-draft">第 {{ superseded.version }} 版评语草稿 · {{ superseded.text }}</p>
                <el-button v-if="!comment && canReview" size="small" @click="reuseDraft">沿用旧评语草稿</el-button>
              </template>
            </el-alert>
            <RevisionPanel v-if="current.revision && canReview" :revision="current.revision" :fields="revisionFields"
              @locate="focusField" />
            <template v-if="canReview">
              <!-- P1-A: 材料/阶段审核不再写 FinalDefense.score，正式成绩唯一真源是 DefenseResult.score -->
              <el-alert
                v-if="stage === 'final'"
                class="state-alert" type="info" :closable="false"
                title="本次仅审核终期材料，正式成绩由答辩评委评分并经教务复核后发布。"
              />
              <div class="sec-title"><i class="sec-icon green" />审核意见</div>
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
              <el-input v-model="comment" type="textarea" :rows="4" maxlength="500" show-word-limit placeholder="填写修改建议，退回修改或不通过时必填" aria-label="审核意见" />
            </template>
            <el-alert
              v-else-if="isExaminer" class="state-alert" type="warning" :closable="false"
              title="当前以评阅专家身份查看（只读）：材料审核无权操作，评分请在「评阅与答辩」中提交"
            />
            <el-alert
              v-else class="state-alert" type="info" :closable="false"
              :title="current.status === 'APPROVED' ? '该材料已审核通过' : '该材料不在待审核状态'"
            />
            <div class="sec-title history-heading">审核历史</div>
            <ReviewHistory :records="current.review_history || []" />
          </section>
        </div>
        <div v-if="canReview" class="panel-footer">
          <el-button @click="detailVisible = false">取消</el-button>
          <el-button type="danger" plain :loading="reviewing" @click="review('reject')">不通过</el-button>
          <el-button :loading="reviewing" @click="review('request_revision')">退回修改</el-button>
          <el-button type="primary" :loading="reviewing" @click="review('approve')">审核通过</el-button>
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
import ReviewQueue from '@/components/ReviewQueue.vue'
import { useReviewTarget } from '@/utils/useReviewTarget'
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useReviewDetail } from '@/utils/useReviewDetail'
import { useReviewBatch, useReviewList } from '@/utils/reviewList'
import { stageApi, type StageDecision } from '@/api/business'
import { legacyStageFields } from '@/utils/stageFields'
import ReportDocument from '@/components/ReportDocument.vue'
import ReportTemplateButton from '@/components/ReportTemplateButton.vue'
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

const list = useReviewList(listLoader,
  () => detailVisible.value || reviewing.value || selected.value.length > 0 || diffVisible.value)

const { rows, rowOffset, refresh } = list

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

const { batching, onBatch } = useReviewBatch(list, async (approve, isCurrent) => {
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
  if (!isCurrent()) return
  const results = await Promise.allSettled(pending.map(s => (isAdmin.value
    ? (approve ? stageApi.adminApprove(stage.value, s.id, commentText, s.current_version) : stageApi.adminReject(stage.value, s.id, commentText, 'reject', s.current_version))
    : (approve ? stageApi.approve(stage.value, s.id, commentText, s.current_version) : stageApi.reject(stage.value, s.id, commentText, 'reject', s.current_version)))))
  const success = results.filter(r => r.status === 'fulfilled').length
  ElMessage[success === pending.length ? 'success' : 'warning'](
    `成功${approve ? '通过' : '驳回'} ${success}/${pending.length} 份提交`)
  if (isCurrent()) await refresh()
})

onMounted(refresh)

useReviewTarget(() => detailVisible.value || reviewing.value || batching.value, openDetail)
</script>

<style scoped>
.old-draft { white-space: pre-wrap; overflow-wrap: anywhere; margin: 6px 0 8px; }
.field-block { margin-bottom: 12px; }
.field-block:focus { outline: 2px solid var(--gx-primary); outline-offset: 4px; border-radius: 8px; }
.field-label { font-weight: 550; color: var(--gx-text-sub); margin-bottom: 6px; }
.review-dialog .reading-grid {
  display: grid; grid-template-columns: minmax(0, 1.6fr) minmax(360px, 1fr);
  gap: 18px; max-height: calc(90dvh - 152px); background: var(--gx-page-bg); padding: 18px;
}
.report-pane, .decision-pane {
  min-width: 0; padding: 18px 20px; border: 1px solid var(--gx-border); border-radius: 14px;
  background: white; overflow-wrap: anywhere; max-height: calc(90dvh - 190px); overflow-y: auto;
}
.reading-head { display: flex; align-items: center; flex-wrap: wrap; justify-content: space-between; gap: 10px; margin-bottom: 18px; }
.reading-head strong { font-size: 17px; color: var(--gx-text-main); }
.review-meta { display: grid; grid-template-columns: max-content 1fr; gap: 10px 18px; border-bottom: 1px solid var(--gx-border); padding-bottom: 16px; }
.review-meta dt { font-size: 13px; color: var(--gx-text-sub); }
.review-meta dd { margin: 0; color: var(--gx-text-main); text-align: right; }
.history-heading { margin-top: 20px; }
@media (max-width: 940px) {
  .review-dialog .reading-grid { display: flex; flex-direction: column; gap: 12px; padding: 10px; max-height: calc(95dvh - 178px); }
  .report-pane, .decision-pane { flex: none; max-height: none; overflow: visible; padding: 14px; }
}
</style>
