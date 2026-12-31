<script setup lang="ts">
import LayoutCheck from '@/components/LayoutCheck.vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { stageApi } from '@/api/business'
import { workflowRevision } from '@/stores/app'
import { currentSessionGeneration } from '@/api/session'
import AiSuggestion from '@/components/AiSuggestion.vue'
import RevisionFollowups from '@/components/RevisionFollowups.vue'
import ReportDocument from '@/components/ReportDocument.vue'
import MaterialStatus from '@/components/MaterialStatus.vue'
import ReportTemplateButton from '@/components/ReportTemplateButton.vue'
import StageStepperBar from '@/components/StageStepperBar.vue'
import SubmissionWindowNotice from '@/components/SubmissionWindowNotice.vue'
import VersionDiffViewer from '@/components/VersionDiffViewer.vue'
import type { WorkflowAction } from '@/types/api'
import { materialWriteScope } from '@/utils/materialWrites'
import { downloadBlob } from '@/utils/download'
import { legacyStageFields } from '@/utils/stageFields'

const router = useRouter()
const stage = (useRoute().meta.stage as string) || 'opening'
const STAGE_META: Record<string, {
  key: 'OPENING' | 'MIDTERM' | 'FINAL'
  prevLabel: string
  prevRoute: string
  nextLabel: string
  nextRoute: string
}> = {
  opening: { key: 'OPENING', prevLabel: '我的选题', prevRoute: '/student/topics', nextLabel: '中期检查', nextRoute: '/student/midterm' },
  midterm: { key: 'MIDTERM', prevLabel: '开题报告', prevRoute: '/student/opening', nextLabel: '终期答辩材料', nextRoute: '/student/final' },
  final: { key: 'FINAL', prevLabel: '中期检查', prevRoute: '/student/midterm', nextLabel: '毕业材料提交', nextRoute: '/student/material' },
}
const stageMeta = STAGE_META[stage] || STAGE_META.opening


const label = ({ opening: '开题报告', midterm: '中期报告', final: '终期材料' } as Record<string, string>)[stage]
const { runWrite, previousWrite } = materialWriteScope(stage)
const owner = currentSessionGeneration()
const view = ref<any>()
const teacher = ref('')
const feedback = computed(() => {
  const data = view.value
  if (!data?.can_edit) return ''
  return data.revision?.comment || (['REJECTED', 'RESUBMIT_REQUIRED'].includes(data.status) ? data.review_comment : '')
})
const nextAction = ref<WorkflowAction>()
const versions = ref<any[]>([])
const versionState = ref<'loading' | 'ready' | 'error'>('loading')
const diffVisible = ref(false)
const newDraft = computed(() => {
  const report = view.value
  if (report?.status !== 'DRAFT' || !report.file || !(report.current_version || report.previous_draft)) return
  if (report.file.file_id !== versions.value[0]?.file?.file_id) return report.file
})
const compareLabel = computed(() => {
  if (view.value?.previous_draft) return '对比两份草稿'
  return newDraft.value ? '与上版对比' : '对比历史版本'
})
const failed = ref(false)
const exporting = ref(false)
const operation = ref<'upload' | 'submit' | 'withdraw' | null>(null)
const progress = ref<number | null>(null)
const canUpload = computed(() => !!view.value?.can_edit && !failed.value)
const canWithdraw = computed(() => !!view.value?.can_withdraw && !failed.value)
const legacyFields = computed(() => legacyStageFields[stage].fields.filter(f => view.value?.content?.[f.key]))
const reportPanel = ref<HTMLElement>()
let viewRequest = 0
const deadlineText = computed(() => {
  const info = view.value?.deadline_info
  if (!canUpload.value || !info?.deadline || view.value?.submission_block) return ''
  const dateStr = String(info.deadline).slice(0, 16).replace('T', ' ')
  if (typeof info.days_left === 'number') {
    return info.days_left < 0
      ? `阶段截止 ${dateStr}（已逾期）`
      : `阶段截止 ${dateStr}（${info.days_left === 0 ? '不足 1 天' : `剩余 ${info.days_left} 天`}）`
  }
  return `阶段截止 ${dateStr}`
})
let mounted = true
let versionRequest = 0


function active() {
  return mounted && owner === currentSessionGeneration()
}

async function loadVersions() {
  const current = ++versionRequest
  versionState.value = 'loading'
  try {
    const { data } = await stageApi.versions(stage)
    if (!active() || current !== versionRequest) return
    versions.value = data
    versionState.value = 'ready'
  } catch {
    if (active() && current === versionRequest) versionState.value = 'error'
  }
}

async function loadView(background = false) {
  if (!active()) return
  const request = ++viewRequest
  if (!background) failed.value = false
  try {
    const { data } = await stageApi.view(stage)
    if (!active() || request !== viewRequest) return
    if (background && view.value?.draft_key === data.draft_key &&
        view.value?.previous_draft?.file_id === data.previous_draft?.file_id &&
        data.edit_block_reason === view.value?.edit_block_reason &&
        data.submission_block?.message === view.value?.submission_block?.message) return
    if (view.value?.cycle_id !== data.cycle_id) {
      versions.value = []
      diffVisible.value = false
    }
    if (view.value?.previous_draft && !data.previous_draft) diffVisible.value = false
    view.value = data
    failed.value = false
    if (data.current_version) await loadVersions()
    else versionState.value = 'ready'
  } catch {
    if (active() && request === viewRequest && !background) failed.value = true
  }
}

async function write(action: 'upload' | 'submit' | 'withdraw', file?: File) {
  if (!active() || operation.value || (action === 'withdraw' ? !canWithdraw.value : !canUpload.value)) return
  if (action === 'submit' && (!view.value?.file || view.value.can_submit === false || view.value.submission_block)) return
  const key = view.value?.draft_key
  if (!key) { await loadView(); return }
  ++viewRequest
  operation.value = action
  try {
    if (action === 'withdraw') {
      try {
        await ElMessageBox.confirm('撤回后可以替换原件，已提交的版本仍会保留。', '撤回提交', {
          confirmButtonText: '确认撤回', cancelButtonText: '取消', type: 'warning',
        })
      } catch { return }
      if (!active() || key !== view.value?.draft_key) return
    }
    if (file) progress.value = 0
    const { data } = file
      ? await stageApi.upload(stage, file, key, percent => { if (active()) progress.value = percent })
      : action === 'submit' ? await stageApi.submit(stage, key) : await stageApi.withdraw(stage, key)
    if (!active()) return
    view.value = data
    ElMessage.success(file ? '原件已保存，预览核对后可提交审核' : action === 'submit' ? '已提交，等待教师审核' : '已撤回，可以替换文件')
    if (action === 'submit') await loadVersions()
  } catch (error: any) {
    if (!active()) return
    if (error?.response?.status === 409 || error?.response?.data?.code === 40900) {
      await loadView()
      ElMessage.warning('材料已更新，请核对当前版本后再操作')
    } else if (!error?.response || action === 'submit') {
      await loadView(true)
    }
  } finally {
    progress.value = null
    operation.value = null
  }
}
const withdraw = () => write('withdraw')

async function exportLegacy() {
  exporting.value = true
  try {
    const blob: any = await stageApi.studentExportDocx(stage)
    if (active()) downloadBlob(blob instanceof Blob ? blob : new Blob([blob]), label + '.docx')
  } catch { /* 请求层已经提示。 */ }
  finally { exporting.value = false }
}

watch(workflowRevision, () => {
  if (view.value && !operation.value && !failed.value) void loadView(true)
})
onMounted(async () => {
  await previousWrite
  await loadView()
})
onBeforeUnmount(() => { mounted = false; ++viewRequest; ++versionRequest })
</script>

<template>
  <StageStepperBar :status="view?.status || 'loading'" @action="nextAction = $event" @teacher="teacher = $event" :active-key="stageMeta.key" />
  <header class="student-heading stage-head-row">
    <div>
      <h1>{{ label }}</h1>
      <p v-if="feedback">请核对修改意见，上传完整修订稿后重新提交。</p>
      <p v-else-if="view?.status === 'APPROVED'">审核已通过，可查阅原件、版本记录和指导意见。</p>
      <p v-else-if="canWithdraw">导师正在审核，提交记录与原件已保存。</p>
      <p v-else>上传完整文件，核对预览后再提交导师审核。</p>
    </div>
    <div class="stage-actions">
      <el-button v-if="!failed && (newDraft || view?.current_version >= 2)" :disabled="!!operation" @click="diffVisible = true">
        {{ compareLabel }}
      </el-button>
      <ReportTemplateButton v-if="stage === 'opening'" kind="opening" />
    </div>
  </header>
  <div class="student-split stage-workspace">
    <section class="page-card student-form">
      <div v-if="failed" role="status">材料读取失败。<el-button link type="primary" @click="loadView()">重试</el-button></div>
      <el-skeleton v-else-if="!view" :rows="6" aria-label="正在读取阶段材料" aria-busy="true" />
      <template v-else>
        <div v-if="view.edit_block_reason" class="guide-banner blocked">
          <div class="guide-copy">
            <strong>当前阶段尚未解锁</strong>
            <span>{{ view.edit_block_reason }}</span>
          </div>
          <el-button size="small" type="primary" @click="router.push(view.edit_block_route || stageMeta.prevRoute)">
            {{ view.edit_block_cta || ('前往' + stageMeta.prevLabel) }} →
          </el-button>
        </div>

        <div v-else-if="view.status === 'APPROVED'" class="guide-banner done">
          <div class="guide-copy">
            <strong>本阶段已审核通过</strong>
            <span>{{ nextAction?.description || '可查看后续阶段要求。' }}</span>
          </div>
          <el-button size="small" type="primary" @click="router.push(nextAction?.route || stageMeta.nextRoute)">
            {{ nextAction?.cta_label || ('进入' + stageMeta.nextLabel) }} →
          </el-button>
        </div>

        <div v-else-if="canWithdraw" class="guide-banner pending">
          <div class="guide-copy">
            <strong>已提交，等待指导教师审核</strong>
            <span>如需替换文件，可在导师审核前撤回。</span>
          </div>
          <el-button size="small" :loading="operation === 'withdraw'" :disabled="!!operation" @click="runWrite(withdraw)">
            撤回提交
          </el-button>
        </div>


        <SubmissionWindowNotice v-if="canUpload && view.submission_block" :block="view.submission_block"
          :record-id="view.id" :cycle-id="view.cycle_id" :busy="!!operation" :read="() => stageApi.view(stage)"
          @checked="view.submission_block = $event" />
        <div v-if="feedback" class="feedback">
          <div class="feedback-head">
            <span v-if="teacher" class="teacher-avatar">{{ teacher.slice(0, 1) }}</span>
            <strong>{{ teacher ? teacher + '老师的修改意见' : '上次审核意见' }}</strong>
            <span class="feedback-tag">退回修改</span>
          </div>
          <blockquote>{{ feedback }}<time v-if="view.reviewed_at">{{ view.reviewed_at.slice(0, 16).replace('T', ' ') }}</time></blockquote>
        </div>
        <div v-if="canUpload || view.file" ref="reportPanel">
          <div class="report-title">
            <h2>{{ view.file ? '报告原件' : feedback ? '上传修订稿' : '上传' + label }}</h2>
            <small v-if="deadlineText" class="stage-deadline">{{ deadlineText }}</small>
            <LayoutCheck v-if="view.file" :input="{ source: stage, file_id: view.file.file_id }" :disabled="!!operation" />
          </div>
          <ReportDocument :label="label" :file="view.file" :can-upload="canUpload" :busy="!!operation" :progress="progress"
            @upload="file => runWrite(() => write('upload', file))" />
        </div>
        <div v-if="view.id && !view.file && legacyFields.length" class="legacy">
          <h3>历史表单</h3>
          <p v-if="canUpload">上传前可先导出旧表单留存。重新提交时请上传完整文件。</p>
          <el-button plain size="small" :loading="exporting" @click="exportLegacy">导出历史 Word 表格</el-button>
          <dl><template v-for="f in legacyFields" :key="f.key">
            <dt>{{ f.label }}</dt><dd>{{ view.content[f.key] }}</dd>
          </template></dl>
        </div>
        <footer v-if="canUpload" class="report-submit">
          <span v-if="view.file" role="status">请核对文件内容和版本。</span>
          <span v-else>上传后可先预览原件。</span>
          <el-button @click="router.push('/student/home')">返回工作台</el-button>
          <el-button type="primary" :loading="operation === 'submit'"
            :disabled="!!operation || !view.file || view.can_submit === false || !!view.submission_block"
            @click="runWrite(() => write('submit'))">{{ feedback ? '重新提交审核' : '提交审核' }}</el-button>
        </footer>
      </template>
    </section>
    <div class="stage-insights">
      <MaterialStatus :view="view" :label="label" :teacher="teacher" @compare="diffVisible = true" :failed="failed" :versions="versions" :version-state="versionState" :compare-label="newDraft || view?.current_version >= 2 ? compareLabel : undefined"
        :history="view?.review_history" @retry-versions="loadVersions" />
      <AiSuggestion v-if="canUpload && view.file && view.has_file_text && !operation" scene="stage_precheck"
        title="报告预审" :payload="{ stage, report_id: view.id, version: view.current_version, file_id: view.file.file_id }"
        hint="基于当前文件的可读文字提供建议，不影响提交。" @stale="loadView()" v-slot="{ result }">
        <RevisionFollowups :items="result.followups" :fields="[{ key: 'file_text', label: '原件正文' }]"
          @locate="reportPanel?.scrollIntoView({ block: 'start' })" />
        <p v-if="result.score != null">{{ result.level }} {{ result.score }}%</p>
        <p>{{ result.summary }}</p>
        <ul v-if="result.missing_sections?.length || result.format_issues?.length || result.actionable_tips?.length">
          <li v-for="(item, i) in [...result.missing_sections, ...result.format_issues, ...result.actionable_tips]" :key="i">{{ item }}</li>
        </ul>
        <div v-for="(point, idx) in result.reviews" :key="idx" class="report-guide">
          <b>{{ point.field }}</b>
          <blockquote>{{ point.quote }}</blockquote>
          <span>{{ point.tip }}</span>
        </div>
        <p v-if="result.layout_note">{{ result.layout_note }}</p>
        <small>{{ result.note }}</small>
      </AiSuggestion>
    </div>
    <VersionDiffViewer v-model="diffVisible" :stage="stage" role="student" :report-id="view?.id"
      :draft-file="newDraft" :previous-draft="view?.previous_draft" :draft-key="view?.draft_key" />
  </div>
</template>

<style scoped>
.stage-workspace { grid-template-columns: minmax(0, 1.75fr) minmax(315px, 1fr); }
.student-form { min-width: 0; display: flex; flex-direction: column; gap: 18px; }
.stage-insights { display: flex; flex-direction: column; gap: 18px; min-width: 0; overflow-wrap: anywhere; }
.stage-insights :deep(.ai-suggestion) { margin: 0; }
.report-guide { padding: 10px 12px; margin-block: 10px; background: var(--gx-surface-subtle); border-radius: 8px; }
.report-guide blockquote { margin: 6px 0; border-left: 2px solid var(--gx-primary); padding-left: 8px; color: var(--gx-text-sub); }
.stage-head-row, .stage-actions, .report-title, .report-submit, .feedback-head {
  display: flex; align-items: center; flex-wrap: wrap; gap: 10px;
}
.stage-head-row, .report-title { justify-content: space-between; }
.stage-actions .el-button, .report-submit .el-button { margin-left: 0; }
.report-title { margin-bottom: 18px; }
.report-title h2, .feedback-head strong, .legacy h3 { font-size: 17px; font-weight: 600; margin: 0; }
.stage-deadline { color: var(--gx-warning); font-size: 13px; }
.feedback-tag { margin-left: auto; padding: 3px 10px; border-radius: 8px; font-size: 12px; background: var(--gx-danger-bg); color: var(--gx-danger); }
.teacher-avatar { width: 36px; height: 36px; border-radius: 50%; display: grid; place-items: center; background: var(--gx-success-bg); color: var(--gx-success); }
.feedback blockquote { margin: 18px 0 0; padding: 18px; color: var(--gx-text-main); line-height: 1.85; white-space: pre-wrap;
  overflow-wrap: anywhere; background: var(--gx-danger-bg); border-radius: 14px; }
.feedback time { display: block; color: var(--gx-danger); font-size: 12px; margin-top: 10px; }
.report-submit { margin-top: auto; border-top: 1px solid var(--gx-border); padding-top: 18px; justify-content: flex-end; }
.report-submit span { flex: 1 1 175px; color: var(--gx-text-sub); font-size: 13px; }
.legacy { font-size: 14px; line-height: 1.8; overflow-wrap: anywhere; }
.legacy dt { margin-top: 12px; font-weight: 600; }
.legacy dd { margin: 4px 0 0; white-space: pre-wrap; color: var(--gx-text-body); }
.guide-banner { display: flex; align-items: center; justify-content: space-between; gap: 14px; flex-wrap: wrap;
  padding: 16px; border-radius: 12px; background: var(--gx-wash); }
.guide-banner.done { background: var(--gx-success-bg); }
.guide-banner.pending { background: var(--gx-warning-bg); }
.guide-copy { min-width: 0; overflow-wrap: anywhere; display: grid; gap: 4px; }
.guide-copy strong { font-size: 15px; font-weight: 550; }
.guide-copy span { color: var(--gx-text-body); font-size: 13px; }
@media (max-width: 800px) {
  .stage-workspace { grid-template-columns: minmax(0, 1fr); }
  .report-title h2, .feedback-head strong { font-size: 16px; }
}
</style>
