<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { stageApi } from '@/api/business'
import { aiApi } from '@/api/common'
import { aiEnabled } from '@/stores/app'
import MaterialStatus from '@/components/MaterialStatus.vue'
import StageStepperBar from '@/components/StageStepperBar.vue'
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
const precheckVisible = ref(false)
const prechecking = ref(false)
const precheckResult = ref<any>(null)

async function runPrecheck() {
  precheckVisible.value = true
  prechecking.value = true
  precheckResult.value = null
  try {
    const res = await aiApi.precheck({ stage, content: { ...form } })
    precheckResult.value = res.data
  } catch { /* 已提示 */ }
  finally { prechecking.value = false }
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

interface FieldConf {
  key: string
  label: string
  required: boolean
  textarea: boolean
  placeholder?: string
}

const STAGE_FIELDS: Record<string, { title: string; fields: FieldConf[] }> = {
  opening: {
    title: '开题报告提交',
    fields: [
      { key: 'title', label: '报告题目', required: true, textarea: false },
      { key: 'research_background', label: '研究背景', required: true, textarea: true },
      { key: 'research_significance', label: '研究意义', required: false, textarea: true },
      { key: 'research_content', label: '研究内容', required: true, textarea: true },
      { key: 'research_method', label: '研究方法', required: true, textarea: true },
      { key: 'technical_route', label: '技术路线', required: false, textarea: true },
      { key: 'schedule_plan', label: '进度安排', required: true, textarea: true },
      { key: 'references', label: '参考文献', required: false, textarea: true },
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
const primaryFields = stage === 'opening' ? conf.fields.filter(f => f.required) : conf.fields
const extraFields = stage === 'opening' ? conf.fields.filter(f => !f.required) : []
const view = ref<any>(null)
const failed = ref(false)
const versions = ref<any[]>([])
const versionState = ref<'loading' | 'ready' | 'error'>('loading')
const operation = ref<'save' | 'submit' | 'withdraw' | null>(null)
const form = reactive<Record<string, string>>({})
const canEdit = computed(() => !!view.value?.can_edit && !failed.value)
const canWithdraw = computed(() => !!view.value?.can_withdraw && !failed.value)
const deadlineText = computed(() => {
  const info = view.value?.deadline_info
  if (!info?.deadline) return ''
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

async function loadView() {
  failed.value = false
  try {
    const res = await stageApi.view(stage)
    view.value = res.data
    for (const f of conf.fields) form[f.key] = res.data.content?.[f.key] || ''
  } catch {
    failed.value = true
  }
}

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
  if (!canEdit.value || operation.value) return
  if (action === 'submit') {
    const missing = conf.fields.find(f => f.required && !form[f.key]?.trim())
    if (missing) { ElMessage.warning(`请填写${missing.label}`); return }
  }
  operation.value = action
  try {
    const draft = await stageApi.save(stage, { ...form })
    view.value = { ...view.value, ...draft.data }
    if (action === 'save') {
      if (mounted) ElMessage.success('草稿已保存')
      return
    }
    const submitted = await stageApi.submit(stage)
    if (!mounted) return
    view.value = { ...view.value, ...submitted.data }
    ElMessage.success('已提交，等待教师审核')
    await Promise.all([loadView(), loadVersions()])
  } catch {
    /* 保留已输入的草稿；请求层显示服务端的具体原因 */
  } finally {
    operation.value = null
  }
}

async function withdraw() {
  if (!canWithdraw.value || operation.value) return
  try {
    await ElMessageBox.confirm('确定撤回本次提交并转为草稿吗？撤回后可继续修改并重新提交。', '撤回修改', {
      type: 'warning',
      confirmButtonText: '确认撤回',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  if (!mounted) return
  operation.value = 'withdraw'
  try {
    const res = await stageApi.withdraw(stage)
    if (!mounted) return
    view.value = { ...view.value, ...res.data }
    ElMessage.success('已撤回为草稿，现在可以继续修改')
    await loadView()
  } catch {
    /* 请求层已显示服务端原因 */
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
onBeforeUnmount(() => { mounted = false })
</script>

<template>
  <StageStepperBar :active-key="stageMeta.key" />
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
          <el-button size="small" type="primary" @click="router.push(stageMeta.prevRoute)">
            前往{{ stageMeta.prevLabel }} →
          </el-button>
        </div>

        <div v-else-if="view.status === 'APPROVED'" class="guide-banner done">
          <div class="guide-copy">
            <strong>本阶段已审核通过</strong>
            <span>您已满足前置条件，可继续推进下一阶段任务。</span>
          </div>
          <el-button size="small" type="primary" @click="router.push(stageMeta.nextRoute)">
            进入{{ stageMeta.nextLabel }} →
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

        <el-form label-position="top" :disabled="!canEdit || !!operation">
          <el-form-item v-for="f in primaryFields" :key="f.key" :label="f.label" :required="f.required">
            <el-input v-model="form[f.key]" :type="f.textarea ? 'textarea' : 'text'" :rows="2" :placeholder="`请输入${f.label}`" />
          </el-form-item>
          <el-collapse v-if="extraFields.length" class="extra-fields"><el-collapse-item title="补充材料（研究意义、技术路线与参考文献）"><el-form-item v-for="f in extraFields" :key="f.key" :label="f.label"><el-input v-model="form[f.key]" type="textarea" :rows="2" :placeholder="`请输入${f.label}`" /></el-form-item></el-collapse-item></el-collapse>
        </el-form>
        <div v-if="canEdit" class="form-actions">
          <el-button :loading="operation === 'save'" :disabled="!!operation" @click="runWrite(() => persist('save'))">保存草稿</el-button>
          <el-button v-if="aiEnabled" plain type="primary" :loading="prechecking" :disabled="!!operation" @click="runPrecheck">AI 提交前规范预审</el-button>
          <el-button type="primary" :loading="operation === 'submit'" :disabled="!!operation" @click="runWrite(() => persist('submit'))">提交审核</el-button>
          <el-button v-if="view?.id" plain :loading="exporting" @click="exportDocx">导出 Word</el-button>
          <el-button v-if="(view?.current_version || 0) >= 2" plain @click="diffVisible = true">历史版本对比</el-button>
        </div>
        <div v-else-if="view?.id || (view?.current_version || 0) >= 2" class="form-actions">
          <el-button v-if="view?.id" plain :loading="exporting" @click="exportDocx">导出 Word 表格</el-button>
          <el-button v-if="(view?.current_version || 0) >= 2" plain @click="diffVisible = true">查看历史版本变更对比（共 {{ view.current_version }} 版）</el-button>
        </div>
      </template>
    </section>
    <MaterialStatus :view="view" :failed="failed" :versions="versions" :version-state="versionState" :history="view?.review_history" @retry-versions="loadVersions" />
    <VersionDiffViewer v-model="diffVisible" :stage="stage" role="student" />
    <el-drawer v-model="precheckVisible" title="AI 提交前规范预审报告" size="540px" append-to-body>
      <div v-loading="prechecking" style="min-height: 200px">
        <template v-if="precheckResult">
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
        </template>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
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
</style>
