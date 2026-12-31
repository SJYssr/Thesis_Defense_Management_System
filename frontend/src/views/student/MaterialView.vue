<script setup lang="ts">
import LayoutCheck from '@/components/LayoutCheck.vue'
import FileDownload from '@/components/FileDownload.vue'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { materialApi } from '@/api/business'
import MaterialCompare from '@/components/MaterialCompare.vue'
import type { DocumentGroup } from '@/utils/documentDiff'
import { uploadApi } from '@/api/common'
import { aiEnabled } from '@/stores/app'
import { useWorkflowRefresh } from '@/utils/useWorkflowRefresh'
import type { UploadKind, UploadPolicy } from '@/types/api'
import MaterialStatus from '@/components/MaterialStatus.vue'
import StageStepperBar from '@/components/StageStepperBar.vue'
import SubmissionWindowNotice from '@/components/SubmissionWindowNotice.vue'
import type { WorkflowAction } from '@/types/api'
import { materialWriteScope } from '@/utils/materialWrites'

const router = useRouter()
const view = ref<any>(null)
const nextAction = ref<WorkflowAction>()
const { runWrite, previousWrite } = materialWriteScope('material')
const readFailed = ref(false)
const uploading = ref<string | null>(null)
const deletingId = ref<number | null>(null)
const submitting = ref(false)
const withdrawing = ref(false)
const savingPlagiarism = ref(false)
const uploadingPlagReport = ref(false)
const plagRate = ref<number | undefined>(undefined)
const plagSource = ref('中国知网')

const teacher = ref('')
const policy = ref<UploadPolicy | null>(null)
const policyFailed = ref(false)
const busy = computed(() => !!uploading.value || deletingId.value !== null || submitting.value || withdrawing.value || savingPlagiarism.value || uploadingPlagReport.value)
const canEdit = computed(() => !!view.value?.can_edit && !readFailed.value)
const canWithdraw = computed(() => !!view.value?.can_withdraw && !readFailed.value)
const unsavedPlagiarism = computed(() => !!view.value && (
  (plagRate.value ?? null) !== (view.value.plagiarism_rate ?? null)
  || plagSource.value !== (view.value.plagiarism_source || '中国知网')
))
let mounted = true

/**
 * 各类材料允许上传的扩展名分组(不是扩展名清单本身)。
 * 具体扩展名由后端 /files/upload-policy 下发, 前端不另立清单:
 * 原先这里写死 accept='.mp4,.zip' 而后端白名单没有 .mp4, 演示视频必然被拒。
 */
const MATERIAL_TYPES: { value: string; label: string; kinds: UploadKind[]; required?: boolean }[] = [
  { value: 'THESIS', label: '毕业论文', kinds: ['DOCUMENT'], required: true },
  { value: 'DESIGN', label: '毕业设计作品', kinds: ['DOCUMENT', 'ARCHIVE', 'IMAGE', 'MEDIA'] },
  { value: 'SOURCE_CODE', label: '源代码', kinds: ['ARCHIVE'] },
  { value: 'MANUAL', label: '说明文档', kinds: ['DOCUMENT', 'IMAGE'] },
  { value: 'VIDEO', label: '演示视频', kinds: ['MEDIA', 'ARCHIVE'] },
  { value: 'OTHER', label: '其他附件', kinds: ['DOCUMENT', 'ARCHIVE', 'IMAGE', 'MEDIA'] },
]

/** 由策略生成 accept; 策略未就绪时上传入口保持禁用, 不要写成 '*' */
function acceptOf(t: { kinds: UploadKind[] }): string | undefined {
  const p = policy.value
  if (!p) return undefined
  const exts = t.kinds.flatMap((k) => p.by_kind[k] ?? [])
  return exts.length ? exts.join(',') : undefined
}

const policyHint = computed(() => {
  const p = policy.value
  if (!p) return ''
  const total = Object.values(p.by_kind).reduce((n, list) => n + list.length, 0)
  const parts = ['支持 ' + total + ' 种格式(文档/压缩包/图片/音视频)']
  if (p.max_upload_size_mb > 0) parts.push('单文件 ≤ ' + p.max_upload_size_mb + 'MB')
  if (p.max_upload_daily_mb > 0) parts.push('每日合计 ≤ ' + p.max_upload_daily_mb + 'MB')
  return parts.join(', ')
})

function extensionOf(name: string): string {
  const i = name.lastIndexOf('.')
  return i >= 0 ? name.slice(i).toLowerCase() : ''
}

/** 上传前预校验: 扩展名与大小先本地拦一遍, 给出具体原因而不是等后端 40010 一行提示 */
function precheck(file: File): string | null {
  const p = policy.value
  if (!p) return null
  const ext = extensionOf(file.name)
  if (!ext || !p.allowed_extensions.includes(ext)) {
    return '不支持的文件类型: ' + (ext || '(无扩展名)')
  }
  if (p.max_upload_size_mb > 0 && file.size > p.max_upload_size_mb * 1024 * 1024) {
    return '文件超过 ' + p.max_upload_size_mb + 'MB 限制(当前 ' + (file.size / 1024 / 1024).toFixed(2) + 'MB)'
  }
  return null
}

async function loadPolicy() {
  policyFailed.value = false
  try {
    policy.value = (await uploadApi.policy()).data
  } catch {
    policyFailed.value = true
  }
}

let requestId = 0
function displayMaterial(data: any) {
  if (view.value?.status !== data.status) nextAction.value = undefined
  view.value = data
  plagRate.value = data.plagiarism_rate ?? undefined
  plagSource.value = data.plagiarism_source || '中国知网'
}
async function load() {
  const id = ++requestId
  readFailed.value = false
  try {
    const res = await materialApi.mine()
    if (mounted && id === requestId) displayMaterial(res.data)
  } catch {
    if (mounted && id === requestId) readFailed.value = true
  }
}

useWorkflowRefresh(async () => {
  const before = view.value
  if (!before || readFailed.value) return
  const id = ++requestId
  const { data } = await materialApi.mine()
  if (mounted && id === requestId && before === view.value && !busy.value && !unsavedPlagiarism.value) {
    displayMaterial(data)
  }
}, () => busy.value || unsavedPlagiarism.value)

async function savePlagiarismInfo() {
  if (!canEdit.value || busy.value) return
  if (plagRate.value == null || plagRate.value < 0 || plagRate.value > 100) {
    ElMessage.warning('请输入 0 ~ 100 之间的有效查重率')
    return
  }
  savingPlagiarism.value = true
  try {
    const res = await materialApi.savePlagiarism(
      { plagiarism_rate: plagRate.value, plagiarism_source: plagSource.value },
      view.value?.cycle_id,
    )
    if (mounted) {
      view.value = { ...view.value, ...res.data }
      ElMessage.success('查重信息已保存')
    }
  } catch { /* 已提示 */ }
  finally { savingPlagiarism.value = false }
}

function handlePlagReportUpload(file: File) {
  void runWrite(() => uploadPlagReport(file))
  return false
}

async function uploadPlagReport(file: File) {
  if (!canEdit.value || !policy.value || busy.value) return
  const blocked = precheck(file)
  if (blocked) { ElMessage.error(blocked); return }
  uploadingPlagReport.value = true
  try {
    const res = await materialApi.uploadPlagiarismReport(file, view.value?.cycle_id)
    if (mounted) {
      view.value = { ...view.value, ...res.data }
      ElMessage.success('查重报告已上传')
    }
  } catch { /* 已提示 */ }
  finally { uploadingPlagReport.value = false }
}

async function handleUpload(file: File, materialType: string) {
  await runWrite(() => uploadFile(file, materialType))
  return false
}

async function uploadFile(file: File, materialType: string) {
  if (!canEdit.value || !policy.value || busy.value) return
  const blocked = precheck(file)
  if (blocked) {
    ElMessage.error(blocked)
    return
  }
  uploading.value = materialType
  try {
    // P7-A: 上传支持 business_type/business_id 业务挂载; 配额用尽(40013)与单文件超限(40010)由请求层分别提示
    const res = await materialApi.uploadFile(file, materialType, {
      business_type: 'MATERIAL',
      business_id: view.value?.id as number | undefined,
    }, view.value?.cycle_id)
    if (mounted) {
      view.value = { ...view.value, ...res.data }
      ElMessage.success('上传成功')
    }
  } catch {
    /* 已提示 */
  } finally {
    uploading.value = null
  }
}

function groupFor(kind: string): DocumentGroup | undefined {
  return view.value?.comparison_groups?.find((g: DocumentGroup) => g.material_type === kind)
}

async function removeFile(row: any) {
  if (!canEdit.value || busy.value) return
  deletingId.value = row.id
  try {
    const sent = groupFor(row.material_type)?.versions.some(v => v.file.file_id === row.file_id && !v.draft)
    const note = sent ? '该文件曾送审，仍保留在历史版本中。' : ''
    await ElMessageBox.confirm(`确定从当前清单移除「${row.original_name}」吗？${note}`, '移除文件', { type: 'warning' })
    if (!mounted) return
    const res = await materialApi.removeFile(row.id)
    view.value = { ...view.value, ...res.data }
  } catch {
    /* 用户取消或请求层已提示 */
  } finally {
    deletingId.value = null
  }
}

async function submit() {
  if (!canEdit.value || busy.value) return
  if (view.value?.submission_block || view.value?.missing_requirements?.length) return
  const { cycle_id, submission_key } = view.value
  if (!submission_key) { await load(); return }
  if (unsavedPlagiarism.value) { ElMessage.warning('请先保存修改的查重信息'); return }
  submitting.value = true
  try {
    await ElMessageBox.confirm('提交后将进入教师审核流程, 确定提交?', '提示', { type: 'warning' })
    if (!mounted) return
    if (view.value?.submission_key !== submission_key) return
    const res = await materialApi.submit(cycle_id, submission_key)
    if (!mounted) return
    view.value = { ...view.value, ...res.data }
    ElMessage.success('已提交，等待教师审核')
    await load()
  } catch (error: any) {
    if (mounted && error?.response?.data?.code === 40900) await load()
  } finally {
    submitting.value = false
  }
}

async function withdraw() {
  if (!canWithdraw.value || busy.value) return
  const key = view.value.submission_key
  if (!key) { await load(); return }
  try {
    await ElMessageBox.confirm('确定撤回已提交的毕业材料为草稿吗？撤回后可继续增删文件并重新提交。', '撤回提交', {
      type: 'warning',
      confirmButtonText: '确认撤回',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  if (!mounted || view.value?.submission_key !== key) return
  withdrawing.value = true
  try {
    const res = await materialApi.withdraw(key)
    if (!mounted) return
    view.value = { ...view.value, ...res.data }
    ElMessage.success('已撤回为草稿，可替换文件后重新提交')
    await load()
  } catch (error: any) {
    if (mounted && error?.response?.data?.code === 40900) await load()
  } finally {
    withdrawing.value = false
  }
}

onMounted(async () => {
  void loadPolicy()
  await previousWrite
  if (mounted) void load()
})
onBeforeUnmount(() => { mounted = false })
const latestThesis = computed(() => Math.max(0, ...(view.value?.files || []).filter((f: any) => f.material_type === 'THESIS').map((f: any) => f.id)))
</script>

<template>
  <StageStepperBar :status="view?.status || 'loading'" @action="nextAction = $event" @teacher="teacher = $event" active-key="MATERIAL" />
  <header class="student-heading"><h1>毕业材料提交</h1><p>提交论文定稿、配套附件和查重信息，核对完成后送审。</p></header>
  <div class="student-split">
    <section class="page-card student-form">
      <h3 class="block-title">材料信息</h3>
      <div v-if="readFailed" role="status">毕业材料读取失败。<el-button link type="primary" @click="load">重试</el-button></div>
      <el-skeleton v-else-if="!view" :rows="6" aria-label="正在读取毕业材料" aria-busy="true" />
      <template v-else>
        <div v-if="view.edit_block_reason" class="guide-banner blocked">
          <div class="guide-copy">
            <strong>毕业材料尚未解锁</strong>
            <span>{{ view.edit_block_reason }}</span>
          </div>
          <el-button size="small" type="primary" @click="router.push(view.edit_block_route || '/student/final')">{{ view.edit_block_cta || '前往终期答辩材料' }} →</el-button>
        </div>
        <div v-else-if="view.status === 'APPROVED'" class="guide-banner done">
          <div class="guide-copy">
            <strong>毕业材料已审核通过</strong>
            <span>{{ nextAction?.description || '可前往正式答辩查看安排。' }}</span>
          </div>
          <el-button size="small" type="primary" @click="router.push(nextAction?.route || '/student/my-defense')">{{ nextAction?.cta_label || '查看正式答辩' }} →</el-button>
        </div>
        <div v-else-if="canWithdraw" class="guide-banner pending">
          <div class="guide-copy">
            <strong>毕业材料已提交，等待教师审核</strong>
            <span>审核前如需替换论文或补充附件，可先撤回为草稿。</span>
          </div>
          <el-button size="small" :loading="withdrawing" :disabled="busy" @click="runWrite(withdraw)">撤回提交</el-button>
        </div>

        <el-alert v-if="canEdit && view.review_comment && ['REJECTED', 'RESUBMIT_REQUIRED'].includes(view.status)"
          title="请按审核意见修改后重新提交" type="warning" :closable="false" show-icon>
          {{ view.review_comment }}
        </el-alert>
        <SubmissionWindowNotice
          v-if="canEdit && view.submission_block" :block="view.submission_block"
          :record-id="view.id" :cycle-id="view.cycle_id" :busy="busy" :read="materialApi.mine"
          @checked="view.submission_block = $event"
        />
        <el-alert
          v-if="canEdit && view.missing_requirements?.length" type="info" :closable="false"
          title="提交前还需要完成" show-icon
        >
          <div v-for="reason in view.missing_requirements" :key="reason">{{ reason }}</div>
        </el-alert>
        <div v-if="policyFailed && canEdit" role="status">上传规则读取失败。<el-button link type="primary" @click="loadPolicy">重试</el-button></div>
        <p v-else-if="!policy && canEdit" role="status" class="upload-hint">正在读取上传规则…</p>
        <p v-else-if="canEdit && policyHint" class="upload-hint">{{ policyHint }}</p>
        <div class="upload-grid">
          <div v-for="t in MATERIAL_TYPES" :key="t.value" class="upload-field">
            <div class="material-label">
              {{ t.label }} <span v-if="t.required" class="required">必交</span>
              <MaterialCompare :group="groupFor(t.value)" :material-id="view.id" role="student" :disabled="busy" />
              <small v-if="!canEdit">{{ view.files?.filter((f: any) => f.material_type === t.value).length || 0 }} 份</small>
            </div>
            <el-upload v-if="canEdit" :show-file-list="false" :accept="acceptOf(t)" :disabled="!policy || busy" :before-upload="(file: File) => handleUpload(file, t.value)">
              <span class="upload-control"><el-icon><Upload /></el-icon> {{ uploading === t.value ? '正在上传…' : `上传${t.label}` }}</span>
            </el-upload>
            <div v-for="f in (view?.files || []).filter((x: any) => x.material_type === t.value)" :key="f.id" class="file-row">
              <el-icon><Document /></el-icon><FileDownload :file-id="f.file_id" :filename="f.original_name" class="file-name">{{ f.original_name }}</FileDownload>
              <LayoutCheck v-if="t.value === 'THESIS' && f.id === latestThesis" :input="{ source: 'thesis', file_id: f.file_id }" :disabled="busy" />
              <small>{{ (f.size / 1024 / 1024).toFixed(2) }}MB</small>
              <el-button v-if="view?.can_edit" link type="danger" :disabled="busy" :loading="deletingId === f.id" @click="runWrite(() => removeFile(f))">删除</el-button>
            </div>
          </div>
        </div>
        <div class="plag-card">
          <div class="plag-head">
            <strong>{{ canEdit ? '论文查重信息登记' : '论文查重信息' }}</strong>
            <el-tag v-if="view.plagiarism_rate != null" size="small" :type="view.plagiarism_passed ? 'success' : 'danger'">
              {{ view.plagiarism_rate }}% · {{ view.plagiarism_passed ? '符合要求' : `超过上限 ${view.max_plagiarism_rate ?? 30}%` }}
            </el-tag>
            <el-tag v-else-if="canEdit" size="small" type="info">
              {{ view.enforce_plagiarism_gate ? `必填（上限 ${view.max_plagiarism_rate ?? 30}%）` : `选填（参考上限 ${view.max_plagiarism_rate ?? 30}%）` }}
            </el-tag>
          </div>
          <p v-if="!canEdit" class="plag-detail">{{ view.plagiarism_source || (view.plagiarism_rate == null ? '尚未登记查重率' : '未注明检测平台') }}</p>
          <div v-else class="plag-row">
            <el-input-number v-model="plagRate" :min="0" :max="100" :precision="2" :step="0.5" :disabled="busy" aria-label="查重率百分比" placeholder="查重率(%)" />
            <el-select v-model="plagSource" aria-label="检测平台" :disabled="busy" style="width: 150px">
              <el-option label="中国知网" value="中国知网" />
              <el-option label="维普论文检测" value="维普论文检测" />
              <el-option label="万方检测" value="万方检测" />
              <el-option label="PaperPass" value="PaperPass" />
              <el-option label="其他平台" value="其他平台" />
            </el-select>
            <el-button size="small" type="primary" plain :loading="savingPlagiarism" :disabled="busy" @click="runWrite(savePlagiarismInfo)">保存查重率</el-button>
            <el-upload :show-file-list="false" :accept="acceptOf({ kinds: ['DOCUMENT', 'IMAGE'] })" :disabled="!policy || busy || uploadingPlagReport" :before-upload="handlePlagReportUpload">
              <el-button size="small" :loading="uploadingPlagReport">{{ view.plagiarism_report_file_id ? '重传查重报告' : '上传查重报告' }}</el-button>
            </el-upload>
          </div>
          <div v-if="view.plagiarism_report_file_id" class="file-row" style="margin-top:6px">
            <el-icon><Document /></el-icon>
            <FileDownload :file-id="view.plagiarism_report_file_id" :filename="view.plagiarism_report_name || '查重报告.pdf'" class="file-name">
              {{ view.plagiarism_report_name || '查重报告' }}
            </FileDownload>
          </div>
        </div>
        <p v-if="canEdit && unsavedPlagiarism" class="upload-hint" role="status">查重信息有修改，请先保存再提交审核。</p>
        <div class="form-actions">
          <el-button v-if="aiEnabled" @click="$router.push('/student/ai-knowledge')">查看知识准备</el-button>
          <el-button v-if="canEdit" type="primary" :disabled="busy || unsavedPlagiarism || !!view.submission_block || !!view.missing_requirements?.length" :loading="submitting" @click="runWrite(submit)">提交审核</el-button>
        </div>
      </template>
    </section>
    <MaterialStatus label="毕业材料" :teacher="teacher" :view="view" :failed="readFailed" :history="view?.review_history || []" />
  </div>
</template>
<style scoped>
.guide-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
  padding: 13px 16px;
  border-radius: 9px;
  margin-bottom: 18px;
  border: 1px solid var(--gx-border);
  background: var(--gx-surface-subtle);
}
.guide-banner.done { background: var(--gx-success-bg); border-color: transparent; }
.guide-banner.pending { background: var(--gx-warning-bg); border-color: transparent; }
.guide-copy { display: flex; flex-direction: column; gap: 3px; }
.guide-copy strong { font-size: 13.5px; color: var(--gx-text-main); }
.guide-copy span { font-size: 12.5px; color: var(--gx-text-body); }
.upload-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; margin-top: 18px; }
.upload-field { min-width: 0; }
.material-label { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-weight: 550; margin-bottom: 8px; }
.material-label small { color: var(--gx-text-sub); font-weight: 400; }
.required { color: var(--gx-danger); font-size: 12px; font-weight: 500; }
.upload-hint { margin: 0 0 16px; font-size: 12px; color: var(--gx-text-sub); }
.upload-field :deep(.el-upload) { width: 100%; }
.upload-control { width: 100%; text-align: left; border: 1px dashed var(--gx-primary-border); background: #f7f8ff; color: var(--gx-link); padding: 12px 14px; border-radius: 8px; cursor: pointer; display: flex; gap: 8px; align-items: center; transition: border-color 0.15s ease, color 0.15s ease; }
.upload-control:hover { border-color: var(--gx-primary); color: var(--gx-primary); background: var(--gx-primary-light); }
.upload-field :deep(.el-upload.is-disabled) .upload-control { cursor: not-allowed; opacity: .6; }
.file-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; padding: 8px 0; font-size: 12.5px; }
.file-name { color: var(--gx-primary); flex: 1; justify-content: flex-start; min-width: 0; height: auto; white-space: normal; overflow-wrap: anywhere; text-align: left; }
.file-name :deep(span) { display: block; min-width: 0; }
.file-row small { color: var(--gx-text-sub); font-variant-numeric: tabular-nums; }
.plag-card { margin: 16px 0 20px; padding: 14px 16px; background: var(--gx-surface-subtle); border: 1px solid var(--gx-border); border-radius: 9px; }
.plag-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 10px; font-size: 13.5px; color: var(--gx-text-main); }
.plag-detail { margin: 0; font-size: 13px; color: var(--gx-text-sub); }
.plag-row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
@media (max-width: 550px), (min-width: 901px) and (max-width: 1080px) {
  .upload-grid { grid-template-columns: minmax(0, 1fr); }
}
</style>
