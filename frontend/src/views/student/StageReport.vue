<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { stageApi } from '@/api/business'
import { aiEnabled, workflowRevision } from '@/stores/app'
import { currentSessionGeneration } from '@/api/session'
import StageDraftChanges from '@/components/StageDraftChanges.vue'
import { compareDrafts, type DraftDifference } from '@/utils/stageDraft'
import AiSuggestion from '@/components/AiSuggestion.vue'
import RevisionPanel from '@/components/RevisionPanel.vue'
import RevisionFollowups from '@/components/RevisionFollowups.vue'
import MaterialStatus from '@/components/MaterialStatus.vue'
import StageStepperBar from '@/components/StageStepperBar.vue'
import SubmissionWindowNotice from '@/components/SubmissionWindowNotice.vue'
import type { WorkflowAction } from '@/types/api'
import TerminologyChecker from '@/components/TerminologyChecker.vue'
import VersionDiffViewer from '@/components/VersionDiffViewer.vue'
import { materialWriteScope } from '@/utils/materialWrites'
import { downloadBlob } from '@/utils/download'

const diffVisible = ref(false)
const exporting = ref(false)

async function exportDocx() {
  exporting.value = true
  try {
    const res: any = await stageApi.studentExportDocx(stage)
    downloadBlob(res instanceof Blob ? res : new Blob([res]), `${conf.title}.docx`)
  } catch { /* 已提示 */ }
  finally { exporting.value = false }
}

// 每个路由实例只处理一个阶段；提交的第二步可能在用户切页后才执行。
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

const OPENING_SOURCES = ['科研项目', '自选课题', '企业课题', '其他']
const OPENING_CATEGORIES = ['学术研究', '社会调查', '工程实践', '其他']
const DEFAULT_OPENING_SCHEDULE = [
  '第 1 阶段（开题准备）：查阅文献资料，撰写开题报告，参加开题答辩并完成开题定稿；',
  '第 2 阶段（调研与设计）：在导师指导下进行学习、需求调研、系统架构与数据库设计；',
  '第 3 阶段（中期检查）：完成核心功能原型开发，参加毕业设计中期检查；',
  '第 4 阶段（初稿完成）：完善毕业设计系统及测试优化，完成毕业设计说明书（论文）初稿呈导师检查；',
  '第 5 阶段（预答辩检测）：完善系统与论文终稿，提交学院检测并参加毕业设计预答辩；',
  '第 6 阶段（定稿评阅）：完成系统及毕业设计说明书（论文）定稿，呈导师和评阅教师评阅；',
  '第 7 阶段（正式答辩）：准备答辩汇报材料，参加毕业设计正式答辩并完成成果归档。',
].join('\n')

function applyDefaultSchedule() {
  form.schedule_plan = DEFAULT_OPENING_SCHEDULE
  ElMessage.success('已套用校标 7 阶段时间安排模板，可按实际起止日期微调')
}

function applyTerminologyFix(fixed: Record<string, string>) {
  for (const [k, v] of Object.entries(fixed)) {
    if (k in form) form[k] = v
  }
}

const fieldLabelMap = computed(() =>
  Object.fromEntries(conf.fields.map(f => [f.key, f.label])),
)

interface FieldConf {
  key: string
  label: string
  required: boolean
  textarea: boolean
  rows?: number
  placeholder?: string
}

const STAGE_FIELDS: Record<string, { title: string; fields: FieldConf[] }> = {
  opening: {
    title: '开题报告提交',
    fields: [
      { key: 'title', label: '课题名称', required: true, textarea: false, placeholder: '请输入完整毕业论文（设计）课题名称' },
      { key: 'topic_source', label: '课题来源', required: false, textarea: false },
      { key: 'topic_category', label: '课题类型', required: false, textarea: false },
      { key: 'research_significance', label: '一、研究意义', required: false, textarea: true, rows: 4, placeholder: '从理论意义与实践价值两个层面阐述课题的研究与工程落地价值' },
      { key: 'research_background', label: '二、研究（设计）的目的', required: true, textarea: true, rows: 4, placeholder: '结合行业背景与痛点，分条阐述本课题拟解决的核心目标与量化指标' },
      { key: 'literature_review', label: '三、文献综述（或设计资料的准备情况）', required: false, textarea: true, rows: 5, placeholder: '建议按「（1）国外研究现状 → （2）国内研究现状 → （3）研究展望与总结」结构撰写' },
      { key: 'technical_route', label: '四、研究思路', required: false, textarea: true, rows: 4, placeholder: '建议按「需求分析 → 系统设计 → 功能实现 → 测试优化」梳理整体技术路线' },
      { key: 'research_method', label: '五、研究方法', required: true, textarea: true, rows: 3, placeholder: '说明拟采用的案例分析法、比较研究法、实验法、文献研究法等及具体应用方式' },
      { key: 'research_content', label: '六、研究内容', required: true, textarea: true, rows: 5, placeholder: '分模块阐述系统需求分析、架构设计、数据库设计、核心功能模块与界面设计' },
      { key: 'expected_results', label: '预期成果', required: false, textarea: true, rows: 3, placeholder: '如：（1）完成可运行的原型系统；（2）完成毕业设计说明书（论文）撰写' },
      { key: 'schedule_plan', label: '七、时间安排', required: true, textarea: true, rows: 4, placeholder: '按开题、调研设计、中期检查、初稿、预答辩、定稿评阅、正式答辩分阶段列出时间安排' },
      { key: 'references', label: '八、参考文献', required: false, textarea: true, rows: 4, placeholder: '按 GB/T 7714 格式列出主要参考文献，如：[1] 作者. 题名[J]. 期刊, 年份(期).' },
    ],
  },
  midterm: {
    title: '中期答辩材料',
    fields: [
      { key: 'progress_description', label: '总体进度说明', required: true, textarea: true },
      { key: 'completed_content', label: '已完成内容', required: true, textarea: true },
      { key: 'remaining_content', label: '剩余工作', required: false, textarea: true },
      { key: 'existing_problems', label: '存在问题', required: false, textarea: true },
      { key: 'next_plan', label: '下一步计划', required: true, textarea: true },
    ],
  },
  final: {
    title: '终期答辩材料',
    fields: [
      { key: 'summary', label: '工作总结', required: true, textarea: true },
      { key: 'innovation', label: '创新点', required: false, textarea: true },
      { key: 'technical_solution', label: '技术方案', required: true, textarea: true },
      { key: 'test_result', label: '测试结果', required: true, textarea: true },
    ],
  },
}

const { runWrite, previousWrite } = materialWriteScope(stage)
const conf = STAGE_FIELDS[stage]
const primaryFields = stage === 'opening'
  ? conf.fields.filter(f => !['topic_source', 'topic_category'].includes(f.key))
  : conf.fields
const extraFields: FieldConf[] = []
const owner = currentSessionGeneration()
let viewRequest = 0
const differences = ref<DraftDifference[]>([])
const detached = ref(false)
const mustCompare = computed(() => !detached.value && differences.value.length > 0)
const changesPanel = ref<HTMLElement>()

const view = ref<any>(null)
const nextAction = ref<WorkflowAction>()
const failed = ref(false)
const versions = ref<any[]>([])
const versionState = ref<'loading' | 'ready' | 'error'>('loading')
const operation = ref<'save' | 'submit' | 'withdraw' | null>(null)
const form = reactive<Record<string, string>>({})
const canEdit = computed(() => !!view.value?.can_edit && !failed.value && !mustCompare.value)
const canWithdraw = computed(() => !!view.value?.can_withdraw && !failed.value)
const precheckVisible = ref(false)
const precheckResult = ref<any>(null)
// 标题、单选项和原样套用的进度模板不能代表学生已撰写正文。
const writtenLength = computed(() => primaryFields.reduce((length, field) => {
  if (!field.textarea) return length
  const text = form[field.key]?.trim() || ''
  if (field.key === 'schedule_plan' && text === DEFAULT_OPENING_SCHEDULE) return length
  return length + text.replace(/\s/g, '').length
}, 0))
const precheckPayload = computed(() =>
  canEdit.value && operation.value !== 'submit' && writtenLength.value > 0
    ? {
        stage, content: { ...form },
        ...(view.value?.revision ? { report_id: view.value.id, version: view.value.current_version } : {}),
      }
    : null,
)
const missingRequired = computed(() => primaryFields.filter(f => f.required && !form[f.key]?.trim()))

function focusField(key: string) {
  const target = document.getElementById(`stage-field-${key}`)
  if (!target) return
  target.scrollIntoView({ block: 'center', behavior: 'smooth' })
  target.focus({ preventScroll: true })
}

watch([precheckPayload, aiEnabled], () => {
  precheckVisible.value = false
  precheckResult.value = null
})

const deadlineText = computed(() => {
  const info = view.value?.deadline_info
  if (!canEdit.value || !info?.deadline) return ''
  const dateStr = String(info.deadline).slice(0, 10)
  if (typeof info.days_left === 'number') {
    return info.days_left < 0
      ? `截止 ${dateStr}（已逾期 ${Math.abs(info.days_left)} 天）`
      : `截止 ${dateStr}（剩余 ${info.days_left} 天）`
  }
  return `截止 ${dateStr}`
})
let mounted = true
let versionRequest = 0

function resolveDifference(item: DraftDifference, useSaved: boolean) {
  if (useSaved) form[item.key] = item.saved
  differences.value = differences.value.filter(diff => diff.key !== item.key)
}

function showView(data: any) {
  if (view.value?.status !== data.status) nextAction.value = undefined
  view.value = data
  for (const f of conf.fields) form[f.key] = data.content?.[f.key] || ''
}

async function loadView() {
  const request = ++viewRequest
  failed.value = false
  try {
    const res = await stageApi.view(stage)
    if (mounted && request === viewRequest) showView(res.data)
  } catch {
    if (mounted && request === viewRequest) failed.value = true
  }
}

async function recoverDraft() {
  const request = ++viewRequest
  const before = view.value
  try {
    const { data } = await stageApi.view(stage)
    if (!mounted || request !== viewRequest || view.value !== before) return
    const editable = data.can_edit && data.cycle_id === before.cycle_id && (!before.id || before.id === data.id)
    const result = compareDrafts(conf.fields.map(f => f.key), before.content || {}, form, data.content || {}, editable)
    nextAction.value = undefined
    view.value = data
    Object.assign(form, result.values)
    detached.value = !editable
    differences.value = result.differences
    if (differences.value.length) {
      await nextTick()
      changesPanel.value?.scrollIntoView({ block: 'center' })
    } else if (editable) {
      ElMessage.info('已合并其他窗口的修改，请核对后重新保存或提交。')
    }
    await loadVersions()
  } catch { /* 保留本页输入。下一次手动操作仍会携带旧校验值，不会覆盖服务器。 */ }
}

// 审核或解锁通知到达时，更新只读页面。正在输入时不替换表单。
watch(workflowRevision, async () => {
  const before = view.value
  if (!before || operation.value || before.can_edit || failed.value || differences.value.length || owner !== currentSessionGeneration()) return
  const request = ++viewRequest
  try {
    const { data } = await stageApi.view(stage)
    if (!mounted || request !== viewRequest || view.value !== before || operation.value || owner !== currentSessionGeneration()) return
    if (data.draft_key === before.draft_key && data.edit_block_reason === before.edit_block_reason) return
    showView(data)
    await loadVersions()
  } catch { /* 后台更新失败时保留当前页面 */ }
})

async function loadVersions() {
  const current = ++versionRequest
  versionState.value = 'loading'
  try {
    const res = await stageApi.versions(stage)
    if (current !== versionRequest) return
    versions.value = res.data
    versionState.value = 'ready'
  } catch {
    if (current === versionRequest) versionState.value = 'error'
  }
}

async function persist(action: 'save' | 'submit') {
  if (!canEdit.value || operation.value || owner !== currentSessionGeneration()) return
  if (!view.value?.draft_key) { ElMessage.warning('请重新打开此页后再保存'); return }
  if (action === 'submit') {
    if (view.value?.submission_block) return
    const missing = missingRequired.value[0]
    if (missing) { focusField(missing.key); ElMessage.warning(`请填写${missing.label}`); return }
  }
  operation.value = action
  try {
    const draft = await stageApi.save(stage, { ...form }, view.value.draft_key)
    if (owner !== currentSessionGeneration()) return
    view.value = { ...view.value, ...draft.data }
    if (action === 'save') {
      if (mounted) ElMessage.success('草稿已保存')
      return
    }
    if (draft.data?.submission_block) {
      if (mounted) ElMessage.warning('草稿已保存，当前时段暂不能提交。')
      return
    }
    if (!draft.data?.draft_key) { ElMessage.warning('草稿已保存，请重新核对后提交'); return }
    const submitted = await stageApi.submit(stage, draft.data.draft_key)
    if (!mounted) return
    view.value = { ...view.value, ...submitted.data }
    ElMessage.success('已提交，等待教师审核')
    await Promise.all([loadView(), loadVersions()])
  } catch (error: any) {
    if (mounted && owner === currentSessionGeneration() && error?.response?.data?.code === 40900) await recoverDraft()
  } finally {
    operation.value = null
  }
}

async function withdraw() {
  if (!canWithdraw.value || operation.value) return
  const key = view.value.draft_key
  if (!key) { await loadView(); return }
  try {
    await ElMessageBox.confirm('确定撤回本次提交并转为草稿吗？撤回后可继续修改并重新提交。', '撤回修改', {
      type: 'warning',
      confirmButtonText: '确认撤回',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  if (!mounted || owner !== currentSessionGeneration() || key !== view.value?.draft_key) return
  operation.value = 'withdraw'
  try {
    const res = await stageApi.withdraw(stage, key)
    if (!mounted) return
    view.value = { ...view.value, ...res.data }
    ElMessage.success('已撤回为草稿，现在可以继续修改')
    await loadView()
  } catch (error: any) {
    if (mounted && owner === currentSessionGeneration() && error?.response?.data?.code === 40900) await loadView()
  } finally {
    operation.value = null
  }
}

onMounted(async () => {
  await previousWrite
  if (!mounted) return
  void loadView()
  void loadVersions()
})
onBeforeUnmount(() => { mounted = false; ++viewRequest; ++versionRequest })
</script>

<template>
  <StageStepperBar :status="view?.status || 'loading'" @action="nextAction = $event" :active-key="stageMeta.key" />
  <header class="student-heading stage-head-row">
    <div>
      <h1>{{ conf.title }}</h1>
      <p>完善本阶段内容并提交指导教师审核，审核前支持随时撤回修改</p>
    </div>
    <span v-if="deadlineText" class="stage-deadline">{{ deadlineText }}</span>
  </header>
  <div class="student-split">
    <section class="page-card student-form">
      <h3 class="block-title">材料信息</h3>
      <div v-if="failed" role="status">阶段材料读取失败。<el-button link type="primary" @click="loadView">重试</el-button></div>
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
            <span>如发现内容需要补充或修改，可在教师审核前撤回为草稿。</span>
          </div>
          <el-button size="small" :loading="operation === 'withdraw'" :disabled="!!operation" @click="runWrite(withdraw)">
            撤回修改
          </el-button>
        </div>

        <div v-if="differences.length" ref="changesPanel">
          <StageDraftChanges :differences="differences" :labels="fieldLabelMap" :detached="detached"
            @resolve="resolveDifference" />
        </div>
        <SubmissionWindowNotice
          v-if="canEdit && view.submission_block" :block="view.submission_block"
          :record-id="view.id" :cycle-id="view.cycle_id" :busy="!!operation" :read="() => stageApi.view(stage)"
          @checked="view.submission_block = $event"
        />
        <RevisionPanel v-if="view.revision && canEdit" :revision="view.revision" :fields="conf.fields"
          :draft="form" :versions="versions" @locate="focusField" />
        <el-form label-position="top" :disabled="!canEdit || !!operation">
          <div v-if="stage === 'opening'" class="opening-meta-row">
            <el-form-item id="stage-field-topic_source" tabindex="-1" label="课题来源（校标四选一）">
              <el-radio-group v-model="form.topic_source">
                <el-radio v-for="opt in OPENING_SOURCES" :key="opt" :value="opt">{{ opt }}</el-radio>
              </el-radio-group>
            </el-form-item>
            <el-form-item id="stage-field-topic_category" tabindex="-1" label="课题类型（校标四选一）">
              <el-radio-group v-model="form.topic_category">
                <el-radio v-for="opt in OPENING_CATEGORIES" :key="opt" :value="opt">{{ opt }}</el-radio>
              </el-radio-group>
            </el-form-item>
          </div>
          <el-form-item v-for="f in primaryFields" :key="f.key" :label="f.label" :required="f.required">
            <template v-if="f.key === 'schedule_plan' && stage === 'opening' && canEdit" #label>
              <div class="label-with-btn">
                <span>{{ f.label }}</span>
                <el-button link type="primary" size="small" @click="applyDefaultSchedule">套用校标 7 阶段时间模板</el-button>
              </div>
            </template>
            <el-input :id="`stage-field-${f.key}`" v-model="form[f.key]" :type="f.textarea ? 'textarea' : 'text'" :rows="f.rows || 3" :placeholder="f.placeholder || `请输入${f.label}`" />
          </el-form-item>
          <el-collapse v-if="extraFields.length" class="extra-fields"><el-collapse-item title="补充材料"><el-form-item v-for="f in extraFields" :key="f.key" :label="f.label"><el-input v-model="form[f.key]" type="textarea" :rows="3" :placeholder="f.placeholder || `请输入${f.label}`" /></el-form-item></el-collapse-item></el-collapse>
        </el-form>
        <div v-if="canEdit" class="form-actions">
          <el-button :loading="operation === 'save'" :disabled="!!operation" @click="runWrite(() => persist('save'))">保存草稿</el-button>
          <TerminologyChecker :fields="form" :field-labels="fieldLabelMap" :disabled="!!operation" @apply-fix="applyTerminologyFix" />
          <el-button type="primary" :loading="operation === 'submit'" :disabled="!!operation || !!view.submission_block" @click="runWrite(() => persist('submit'))">提交审核</el-button>
          <el-button v-if="view?.id" plain :loading="exporting" @click="exportDocx">导出 Word</el-button>
          <el-button v-if="(view?.current_version || 0) >= 2" plain @click="diffVisible = true">历史版本对比</el-button>
        </div>
        <div v-else-if="!mustCompare && (view?.id || (view?.current_version || 0) >= 2)" class="form-actions">
          <el-button v-if="view?.id" plain :loading="exporting" @click="exportDocx">导出 Word 表格</el-button>
          <el-button v-if="(view?.current_version || 0) >= 2" plain @click="diffVisible = true">查看历史版本变更对比（共 {{ view.current_version }} 版）</el-button>
        </div>
      </template>
    </section>
    <div class="stage-insights">
      <AiSuggestion
        v-if="canEdit"
        v-slot="{ result }"
        scene="stage_precheck"
        title="阶段材料预审"
        :payload="precheckPayload"
        :auto="writtenLength >= 32 || !!view?.revision"
        :delay="2600"
        :hint="view?.revision ? '停笔后将自动对照上次意见核查修改。' : '正文写满 32 字后，停笔片刻即可查看缺项和修改建议。'"
      >
        <RevisionFollowups :items="result.followups" :fields="conf.fields" @locate="focusField" />
        <p class="precheck-summary">{{ result.summary }}</p>
        <div v-if="missingRequired.length" class="precheck-missing">
          <span>待补必填项</span>
          <el-button
            v-for="field in missingRequired" :key="field.key"
            link type="primary" size="small" @click="focusField(field.key)"
          >{{ field.label }}</el-button>
        </div>
        <p v-else-if="result.missing_sections?.length" class="precheck-advice">{{ result.missing_sections[0] }}</p>
        <p v-if="result.format_issues?.length || result.actionable_tips?.length" class="precheck-advice">
          {{ result.format_issues?.[0] || result.actionable_tips[0] }}
        </p>
        <el-button link type="primary" size="small" @click="precheckResult = result; precheckVisible = true">查看完整预审报告</el-button>
      </AiSuggestion>
      <MaterialStatus :view="view" :failed="failed" :versions="versions" :version-state="versionState" :history="view?.review_history" @retry-versions="loadVersions" />
    </div>
    <VersionDiffViewer v-model="diffVisible" :stage="stage" role="student" />
    <el-drawer v-model="precheckVisible" title="提交前规范预审报告" size="min(540px, 100vw)" append-to-body>
      <div v-if="precheckResult" class="precheck-report">
          <div style="display:flex;align-items:center;justify-content:space-between;padding:14px 16px;background:#fafaf8;border:1px solid #e6e6e1;border-radius:9px;margin-bottom:14px">
            <div>
              <div style="font-size:12px;color:#71717a">规范度参考评分</div>
              <strong style="font-size:28px;color:#1b5e4a;font-variant-numeric:tabular-nums">{{ precheckResult.score }}</strong>
              <span style="font-size:12px;color:#71717a"> / 100</span>
            </div>
            <el-tag :type="precheckResult.score >= 80 ? 'success' : precheckResult.score >= 60 ? 'warning' : 'danger'">
              {{ precheckResult.level }}
            </el-tag>
          </div>
          <el-alert v-if="precheckResult.note" :type="precheckResult.degraded ? 'warning' : 'info'" :title="precheckResult.note" :closable="false" show-icon style="margin-bottom:14px" />
          <p style="font-size:13.5px;color:#27272a;line-height:1.7;margin:0 0 14px">{{ precheckResult.summary }}</p>
          <div v-if="precheckResult.missing_sections?.length" style="margin-bottom:14px">
            <h4 style="margin:0 0 6px;font-size:13.5px;color:#9f2831">缺失或薄弱栏目</h4>
            <ul style="margin:0;padding-left:18px;font-size:13px;color:#3f3f46;line-height:1.7">
              <li v-for="(item, idx) in precheckResult.missing_sections" :key="idx">{{ item }}</li>
            </ul>
          </div>
          <div v-if="precheckResult.format_issues?.length" style="margin-bottom:14px">
            <h4 style="margin:0 0 6px;font-size:13.5px;color:#925b0a">学术规范与表述建议</h4>
            <ul style="margin:0;padding-left:18px;font-size:13px;color:#3f3f46;line-height:1.7">
              <li v-for="(item, idx) in precheckResult.format_issues" :key="idx">{{ item }}</li>
            </ul>
          </div>
          <div v-if="precheckResult.actionable_tips?.length">
            <h4 style="margin:0 0 6px;font-size:13.5px;color:#1b5e4a">优先修改清单</h4>
            <ul style="margin:0;padding-left:18px;font-size:13px;color:#3f3f46;line-height:1.7">
              <li v-for="(item, idx) in precheckResult.actionable_tips" :key="idx">{{ item }}</li>
            </ul>
          </div>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.stage-insights {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  align-self: start;
  min-width: 0;
  gap: 14px;
}
.stage-insights :deep(.ai-suggestion) { margin: 0; }
@media (min-width: 801px) {
  .stage-insights { position: sticky; top: 0; }
}
.precheck-summary, .precheck-advice {
  margin: 0 0 8px;
  line-height: 1.6;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
  overflow-wrap: anywhere;
}
.precheck-report { overflow-wrap: anywhere; }
.precheck-missing {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 8px;
  margin-bottom: 8px;
  color: #925b0a;
}
.precheck-missing .el-button { margin: 0; }
.student-form .form-actions { flex-wrap: wrap; }
.stage-head-row {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.stage-deadline {
  font-size: 12.5px;
  color: #52525b;
  padding: 5px 11px;
  border-radius: 7px;
  background: #ffffff;
  border: 1px solid #e6e6e1;
  font-variant-numeric: tabular-nums;
}
.guide-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
  padding: 13px 16px;
  border-radius: 9px;
  margin-bottom: 18px;
  border: 1px solid #e6e6e1;
  background: #fafaf8;
}
.guide-banner.done {
  background: #f4faf7;
  border-color: #cfe3d9;
}
.guide-banner.pending {
  background: #fdf9ef;
  border-color: #efe1be;
}
.guide-copy {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.guide-copy strong {
  font-size: 13.5px;
  color: #18181b;
}
.guide-copy span {
  font-size: 12.5px;
  color: #52525b;
}
.opening-meta-row {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 8px 20px;
  padding: 12px 14px 2px;
  margin-bottom: 14px;
  background: #fafaf8;
  border: 1px solid #ecece6;
  border-radius: 9px;
}
.label-with-btn {
  display: inline-flex;
  align-items: center;
  gap: 12px;
}
</style>
