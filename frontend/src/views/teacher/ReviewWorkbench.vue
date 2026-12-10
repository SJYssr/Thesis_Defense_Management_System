<script setup lang="ts">
import FileDownload from '@/components/FileDownload.vue'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useReviewDetail } from '@/utils/useReviewDetail'
import { deferralApi, evaluationApi, reviewApi } from '@/api/defense'
import { aiEnabled } from '@/stores/app'
import { streamWorkflowAssist } from '@/utils/aiWorkflow'

const queue = ref<any[]>([])
const queueState = ref<'loading' | 'ready' | 'error'>('loading')
const activeTab = ref('todo')
const evalList = ref<any[]>([])
const evalLoading = ref(false)
const evalDialogVisible = ref(false)
const evalCurrent = ref<any | null>(null)
const evalScore = ref<number>(85)
const evalComment = ref('')
const evalSaving = ref(false)
const evalPendingCount = computed(() => evalList.value.filter((e) => e.status !== 'SUBMITTED').length)
const deferralList = ref<any[]>([])
const deferralLoading = ref(false)
const deferralPendingCount = computed(() => deferralList.value.filter((d) => d.status === 'PENDING_TEACHER').length)
const DEFERRAL_TAG: Record<string, string> = {
  PENDING_TEACHER: 'warning', PENDING_ADMIN: 'primary', APPROVED: 'success', REJECTED: 'danger', CANCELLED: 'info',
}
const { visible: detailVisible, detail, open, failed: detailFailed, retry } =
  useReviewDetail(async (id, signal) => (await reviewApi.getReview(id, signal)).data)
const scores = reactive<Record<string, number>>({})
const comment = ref('')
const qaMinutes = ref('')
const savingMinutes = ref(false)
const submitting = ref(false)
const aiQuestionsLoading = ref(false)
const aiQuestions = ref<any[]>([])
const aiMinutesPolishing = ref(false)

async function generateDefenseQuestions() {
  if (!detail.value?.assignment?.id || aiQuestionsLoading.value) return
  aiQuestionsLoading.value = true
  aiQuestions.value = []
  try {
    const res = await streamWorkflowAssist('defense_questions', {
      assignment_id: detail.value.assignment.id,
    }, { onError: (m) => ElMessage.warning(m) })
    if (Array.isArray(res?.questions)) aiQuestions.value = res.questions
  } catch (e: any) {
    ElMessage.warning(e?.message || 'AI 追问建议暂不可用')
  } finally {
    aiQuestionsLoading.value = false
  }
}

async function polishQaMinutes() {
  if (qaMinutes.value.trim().length < 4) {
    ElMessage.warning('请先在纪要框中输入现场速记要点')
    return
  }
  aiMinutesPolishing.value = true
  try {
    const res = await streamWorkflowAssist('defense_minutes_polish', {
      qa_minutes: qaMinutes.value,
    }, { onError: (m) => ElMessage.warning(m) })
    if (res?.polished_minutes) {
      qaMinutes.value = res.polished_minutes
      ElMessage.success('已整理为规范答辩问答纪要，请核对后点击保存')
    }
  } catch (e: any) {
    ElMessage.warning(e?.message || 'AI 整理纪要暂不可用')
  } finally {
    aiMinutesPolishing.value = false
  }
}

const mySubmitted = computed(() => queue.value.filter((q) => ['SUBMITTED'].includes(q.my_score?.status)))
const todo = computed(() => queue.value.filter((q) => !q.my_score || !['SUBMITTED'].includes(q.my_score.status)))

async function load() {
  if (queueState.value === 'error') queueState.value = 'loading'
  try {
    const res = await reviewApi.myQueue()
    queue.value = res.data || []
    queueState.value = 'ready'
  } catch {
    queueState.value = 'error'
  }
}

watch(detail, record => {
  if (!record) return
  Object.keys(scores).forEach(key => delete scores[key])
  Object.assign(scores, record.my_score?.scores || {})
  comment.value = record.my_score?.comment || ''
  qaMinutes.value = record.assignment?.qa_minutes || ''
  aiQuestions.value = []
}, { flush: 'sync' })

async function saveMinutes() {
  if (savingMinutes.value || !detail.value?.assignment?.id) return
  savingMinutes.value = true
  try {
    await reviewApi.saveMinutes(detail.value.assignment.id, qaMinutes.value)
    detail.value.assignment.qa_minutes = qaMinutes.value
    ElMessage.success('答辩问答纪要已保存')
  } catch { /* 已提示 */ }
  finally { savingMinutes.value = false }
}

function weightTotal() {
  const weights = detail.value?.rubric?.weights || []
  let total = 0
  for (const w of weights) {
    const v = scores[w.name]
    if (v != null) total += v * w.weight / 100
  }
  return Math.round(total * 10) / 10
}

function validateScores() {
  const weights = detail.value?.rubric?.weights || []
  for (const w of weights) {
    const v = scores[w.name]
    if (v == null) { ElMessage.warning(`请填写评分项「${w.name}」`); return false }
    if (v < 0 || v > 100) { ElMessage.warning(`「${w.name}」须在 0~100 之间`); return false }
  }
  return true
}

const STAGE_STATUS_CN: Record<string, string> = {
  NOT_SUBMITTED: '未提交', DRAFT: '草稿', SUBMITTED: '待审核',
  APPROVED: '已通过', REJECTED: '已驳回', RESUBMIT_REQUIRED: '需修改重交',
}
const FIELD_CN: Record<string, string> = {
  title: '标题', research_background: '研究背景', research_significance: '研究意义',
  research_content: '研究内容', research_method: '研究方法', technical_route: '技术路线',
  schedule_plan: '进度安排', references: '参考文献', progress_description: '进展说明',
  completed_content: '已完成内容', remaining_content: '未完成内容', existing_problems: '存在问题',
  next_plan: '下一步计划', thesis_summary: '论文摘要', innovation_points: '创新点',
  self_evaluation: '自我评价', defense_ppt_outline: '答辩大纲',
  summary: '工作总结', innovation: '创新点', technical_solution: '技术方案', test_result: '测试结果',
}

const savingDraft = ref(false)
async function saveDraft() {
  if (savingDraft.value || submitting.value || !detail.value) return
  savingDraft.value = true
  try {
    await reviewApi.saveDraft(detail.value.assignment.id, { scores, comment: comment.value })
    ElMessage.success('草稿已暂存')
    load()
  } catch {
    /* 已提示 */
  } finally {
    savingDraft.value = false
  }
}

async function submit() {
  const record = detail.value
  if (!record || savingDraft.value || submitting.value || !validateScores()) return
  submitting.value = true
  try {
    await reviewApi.submitScore(record.assignment.id, { scores, comment: comment.value })
    ElMessage.success('评分已提交并锁定')
    if (detail.value === record) detailVisible.value = false
    load()
  } finally {
    submitting.value = false
  }
}

async function loadEvaluations() {
  evalLoading.value = true
  try {
    const res = await evaluationApi.teacherList()
    evalList.value = res.data || []
  } catch { /* 已提示 */ }
  finally { evalLoading.value = false }
}

function openEvalDialog(row: any) {
  evalCurrent.value = row
  evalScore.value = row.score != null ? Number(row.score) : 85
  evalComment.value = row.comment || ''
  evalDialogVisible.value = true
}

async function submitEval(isFinal: boolean) {
  if (!evalCurrent.value || evalSaving.value) return
  if (evalScore.value == null || evalScore.value < 0 || evalScore.value > 100) {
    ElMessage.warning('评分须在 0~100 之间')
    return
  }
  evalSaving.value = true
  try {
    await evaluationApi.teacherSubmit(evalCurrent.value.id, {
      score: evalScore.value,
      comment: evalComment.value.trim() || undefined,
      submit: isFinal,
    })
    ElMessage.success(isFinal ? '评阅评分已正式提交' : '评阅草稿已暂存')
    evalDialogVisible.value = false
    await loadEvaluations()
  } catch { /* 已提示 */ }
  finally { evalSaving.value = false }
}

async function loadDeferrals() {
  deferralLoading.value = true
  try {
    const res = await deferralApi.teacherList()
    deferralList.value = res.data || []
  } catch { /* 已提示 */ }
  finally { deferralLoading.value = false }
}

async function approveDeferral(row: any) {
  const { value } = await ElMessageBox.prompt('指导教师初审意见（可选）', '同意缓答辩申请', {
    confirmButtonText: '同意并上报教务', cancelButtonText: '取消', inputValue: '情况属实，同意延期答辩',
  })
  await deferralApi.teacherApprove(row.id, value || '')
  ElMessage.success('已初审通过并流转至教务终审')
  await loadDeferrals()
}

async function rejectDeferral(row: any) {
  const { value } = await ElMessageBox.prompt('请填写驳回原因（必填）', '驳回缓答辩申请', {
    inputPattern: /\S+/, inputErrorMessage: '驳回原因必填', confirmButtonText: '确认驳回', cancelButtonText: '取消',
  })
  await deferralApi.teacherReject(row.id, value)
  ElMessage.success('已驳回该缓答辩申请')
  await loadDeferrals()
}

onMounted(() => {
  load()
  loadEvaluations()
  loadDeferrals()
})
</script>

<template>
  <div class="page-wrap">
    <div class="table-card">
      <div class="tab-bar">
        <div class="tabs">
          <div class="tab" :class="{ active: activeTab === 'todo' }" @click="activeTab = 'todo'">我的待评（{{ queueState === 'ready' ? todo.length : '—' }}）</div>
          <div class="tab" :class="{ active: activeTab === 'done' }" @click="activeTab = 'done'">已提交（{{ queueState === 'ready' ? mySubmitted.length : '—' }}）</div>
          <div class="tab" :class="{ active: activeTab === 'eval' }" @click="activeTab = 'eval'">导师 / 交叉评阅（{{ evalPendingCount }} 待评）</div>
          <div class="tab" :class="{ active: activeTab === 'deferral' }" @click="activeTab = 'deferral'">缓答辩初审（{{ deferralPendingCount }} 待审）</div>
        </div>
      </div>

      <template v-if="activeTab === 'deferral'">
        <div v-loading="deferralLoading">
          <el-empty v-if="!deferralList.length" description="暂无指导学生的缓答辩申请" />
          <el-table v-else :data="deferralList" class="mat-table">
            <el-table-column label="学生" width="130">
              <template #default="{ row }">
                <strong>{{ row.student_name }}</strong>
                <div class="muted">{{ row.student_no }}</div>
              </template>
            </el-table-column>
            <el-table-column prop="topic_title" label="课题" min-width="180" />
            <el-table-column prop="stage_cn" label="阶段" width="95" />
            <el-table-column prop="reason" label="申请理由" min-width="220" />
            <el-table-column label="状态" width="110" align="center">
              <template #default="{ row }">
                <el-tag size="small" :type="(DEFERRAL_TAG[row.status] as any) || 'info'">{{ row.status_cn }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="140">
              <template #default="{ row }">
                <template v-if="row.status === 'PENDING_TEACHER'">
                  <el-button size="small" type="success" text @click="approveDeferral(row)">同意</el-button>
                  <el-button size="small" type="danger" text @click="rejectDeferral(row)">驳回</el-button>
                </template>
                <span v-else class="muted">{{ row.teacher_comment || '—' }}</span>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </template>

      <template v-else-if="activeTab === 'eval'">
        <div v-loading="evalLoading">
          <el-empty v-if="!evalList.length" description="当前学年暂无导师评阅或交叉评阅任务" />
          <el-table v-else :data="evalList" class="mat-table">
            <el-table-column label="评阅角色" width="150">
              <template #default="{ row }">
                <el-tag size="small" :type="row.evaluator_role === 'SUPERVISOR' ? 'primary' : row.is_blind ? 'warning' : 'success'" effect="plain">
                  {{ row.role_cn }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="student_name" label="学生 / 盲审编号" min-width="140" />
            <el-table-column prop="student_no" label="学号 / 编号" width="130" />
            <el-table-column prop="topic_title" label="课题名称" min-width="220" />
            <el-table-column label="评阅分" width="90" align="center">
              <template #default="{ row }">
                <strong>{{ row.score != null ? row.score : '—' }}</strong>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="96" align="center">
              <template #default="{ row }">
                <el-tag size="small" :type="row.status === 'SUBMITTED' ? 'success' : 'info'">{{ row.status_cn }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="96">
              <template #default="{ row }">
                <el-button size="small" type="primary" text @click="openEvalDialog(row)">{{ row.status === 'SUBMITTED' ? '修改' : '打分' }}</el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </template>

      <template v-else>
        <el-skeleton v-if="queueState === 'loading'" :rows="3" aria-label="正在加载评审任务" aria-busy="true" />
        <div v-else-if="queueState === 'error'" role="status">评审任务加载失败。<el-button link type="primary" @click="load">重试</el-button></div>
        <el-empty v-else-if="!queue.length" description="暂无被指派的评审任务" />
        <el-table v-else :data="activeTab === 'todo' ? todo : mySubmitted" class="mat-table">
        <el-table-column label="学生 / 盲审编号" min-width="150">
          <template #default="{ row }">
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">
              <span>{{ row.student_name || '—' }}</span>
              <el-tag v-if="row.session?.is_blind" size="small" type="warning" effect="plain">盲审</el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="student_no" label="学号 / 编号" width="130" />
        <el-table-column prop="topic_title" label="课题" min-width="220">
          <template #default="{ row }">
            <span class="topic-title-cell">{{ row.topic_title || '—' }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="session.stage_cn" label="阶段" width="100" />
        <el-table-column label="答辩时间" width="160">
          <template #default="{ row }">{{ row.session.starts_at?.replace('T', ' ').slice(0, 16) }}</template>
        </el-table-column>
        <el-table-column label="我的评分" width="120">
          <template #default="{ row }">
            <el-tag v-if="row.my_score" size="small" :type="row.my_score.status === 'SUBMITTED' ? 'success' : row.my_score.status === 'REOPENED' ? 'danger' : 'info'">
              {{ row.my_score.status_cn }} v{{ row.my_score.version }}
            </el-tag>
            <span v-else class="muted">未评阅</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="96">
          <template #default="{ row }">
            <el-button size="small" type="primary" text @click="open(row.id)">{{ row.my_score?.status === 'SUBMITTED' ? '查看' : '评阅' }}</el-button>
          </template>
        </el-table-column>
      </el-table>
      </template>
    </div>

    <el-dialog v-model="evalDialogVisible" :title="evalCurrent ? `${evalCurrent.role_cn} - ${evalCurrent.student_name}` : '论文评阅打分'" width="500px">
      <template v-if="evalCurrent">
        <el-alert
          v-if="evalCurrent.is_blind"
          type="warning"
          :closable="false"
          show-icon
          style="margin-bottom: 12px"
          title="匿名交叉盲审：学生身份已脱敏，请客观评阅打分。"
        />
        <el-form label-width="90px">
          <el-form-item label="课题名称">{{ evalCurrent.topic_title }}</el-form-item>
          <el-form-item label="评阅分数">
            <el-input-number v-model="evalScore" :min="0" :max="100" :step="0.5" :precision="1" />
            <span style="margin-left: 8px; color: #909399; font-size: 12px">百分制（0~100）</span>
          </el-form-item>
          <el-form-item label="评阅意见">
            <el-input v-model="evalComment" type="textarea" :rows="4" maxlength="2000" show-word-limit placeholder="填写论文学术水平、工作量、规范性评价与修改建议" />
          </el-form-item>
        </el-form>
      </template>
      <template #footer>
        <el-button @click="evalDialogVisible = false">取消</el-button>
        <el-button :loading="evalSaving" @click="submitEval(false)">暂存草稿</el-button>
        <el-button type="primary" :loading="evalSaving" @click="submitEval(true)">正式提交</el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="detailVisible" size="min(720px, 100vw)" :title="`评阅工作台${detail?.assignment?.student_name ? ` - ${detail.assignment.student_name}` : ''}`">
      <div v-if="detailFailed" role="status">评阅详情加载失败。<el-button link type="primary" @click="retry">重试</el-button></div>
      <el-skeleton v-else-if="!detail" :rows="4" aria-label="正在加载评阅详情" aria-busy="true" />
      <template v-else>
        <div class="meta-line">
          <el-tag size="small">{{ detail.session.stage_cn }}</el-tag>
          <el-tag v-if="detail.session.is_blind" size="small" type="warning" effect="dark">匿名交叉盲审</el-tag>
          <span>{{ detail.session.starts_at?.replace('T', ' ').slice(0, 16) }}</span>
          <span v-if="detail.session.location">· {{ detail.session.location }}</span>
          <el-tag v-if="detail.my_score" size="small" type="success">{{ detail.my_score.status_cn }}</el-tag>
        </div>

        <el-alert
          v-if="detail.session.is_blind"
          type="warning"
          :closable="false"
          show-icon
          style="margin-bottom: 12px"
          title="本场次已开启匿名交叉盲审：学生姓名、学号、指导教师及原始文件名均已由服务端脱敏，请依据学术与工程质量客观评分。"
        />

        <div class="block-title">评审材料（只读，最小必要范围）</div>
        <div class="material-block">
          <p><b>课题：</b>{{ detail.materials.topic_title || '—' }}</p>
          <template v-for="(m, key) in detail.materials" :key="key">
            <div v-if="m && typeof m === 'object' && 'status' in m" class="stage-material">
              <b>{{ key === 'opening' ? '开题报告' : key === 'midterm' ? '中期报告' : '终期材料' }}（{{ STAGE_STATUS_CN[m.status] || m.status }}）</b>
              <div v-for="(v, k) in m.content" :key="k" class="field-row">
                <span class="k">{{ FIELD_CN[String(k)] || k }}：</span>{{ v || '—' }}
              </div>
            </div>
          </template>
          <div v-if="detail.materials.graduation_files?.length">
            <b>毕业材料文件</b>
            <div v-for="f in detail.materials.graduation_files" :key="f.file_id" class="field-row">
              <FileDownload :file-id="f.file_id" :filename="f.original_name">{{ f.original_name }}</FileDownload>
            </div>
          </div>
        </div>

        <div v-if="aiEnabled" class="ai-q-panel">
          <div class="ai-q-head">
            <span>AI 现场答辩追问建议{{ detail.session.is_blind ? '（盲审脱敏模式）' : '' }}</span>
            <el-button size="small" type="primary" plain :loading="aiQuestionsLoading" @click="generateDefenseQuestions">
              {{ aiQuestions.length ? '重新生成追问' : '生成 4 道高区分度提问' }}
            </el-button>
          </div>
          <div v-if="aiQuestions.length" class="ai-q-list">
            <div v-for="(q, i) in aiQuestions" :key="i" class="ai-q-item">
              <div class="ai-q-top">
                <b>Q{{ i + 1 }}：{{ q.question }}</b>
                <el-tag v-if="q.focus" size="small" effect="plain">{{ q.focus }}</el-tag>
              </div>
              <div v-if="q.expected_points" class="ai-q-pt">考察要点：{{ q.expected_points }}</div>
            </div>
          </div>
        </div>

        <div class="block-title">评分表（{{ detail.rubric ? `v${detail.rubric.version} · 最低评委 ${detail.rubric.min_examiners} 人` : '未配置' }}）</div>
        <template v-if="detail.rubric">
          <div v-for="w in detail.rubric.weights" :key="w.name" class="score-row">
            <span class="name">{{ w.name }}<i class="weight">{{ w.weight }}%</i></span>
            <el-input-number v-model="scores[w.name]" :min="0" :max="100" :disabled="detail.my_score?.status === 'SUBMITTED'" size="small" />
          </div>
          <div class="score-total">加权预览：<b>{{ weightTotal() }}</b> / 100（通过线 {{ detail.rubric.pass_line }}）</div>
          <el-input v-model="comment" type="textarea" :rows="3" placeholder="结构化评语：说明评分理由与改进建议"
                    :disabled="detail.my_score?.status === 'SUBMITTED'" style="margin-top: 10px" />
          <div class="foot-actions" v-if="detail.my_score?.status !== 'SUBMITTED'">
            <el-button :loading="savingDraft" :disabled="submitting" @click="saveDraft">暂存草稿</el-button>
            <el-button type="primary" :loading="submitting"
                       :disabled="savingDraft || !['IN_PROGRESS', 'FINISHED'].includes(detail.session.status)" @click="submit">正式提交(锁定)</el-button>
          </div>
          <div v-else class="locked-tip">评分已提交锁定。如需修改，请申请管理员复核重开。</div>
        </template>
        <el-alert v-else type="warning" title="本学年未配置启用的评分表，无法评分" />

        <div class="block-title" style="display:flex;align-items:center;justify-content:space-between">
          <span>答辩现场提问与回答纪要</span>
          <el-button v-if="aiEnabled" link type="primary" size="small" :loading="aiMinutesPolishing" @click="polishQaMinutes">
            AI 一键整理速记为规范纪要
          </el-button>
        </div>
        <el-input
          v-model="qaMinutes"
          type="textarea"
          :rows="4"
          maxlength="8000"
          show-word-limit
          placeholder="记录答辩现场评委核心提问及学生作答要点（将同步写入答辩评审签字表，成绩正式发布后学生可见）"
        />
        <div class="foot-actions">
          <el-button plain type="primary" :loading="savingMinutes" @click="saveMinutes">保存问答纪要</el-button>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
.muted { color: #909399; font-size: 12px; }
.meta-line { display: flex; gap: 10px; align-items: center; font-size: 13px; margin-bottom: 14px; }
.block-title { font-size: 14px; font-weight: 600; margin: 18px 0 10px; }
.material-block { background: #f7f9fc; border-radius: 8px; padding: 12px 16px; font-size: 13px; max-height: 40vh; overflow: auto; }
.stage-material { border-top: 1px dashed #e4e7ed; margin-top: 8px; padding-top: 8px; }
.field-row { padding: 2px 0; color: #606266; }
.field-row .k { color: #909399; }
.score-row { display: flex; justify-content: space-between; align-items: center; padding: 8px 0; font-size: 13px; }
.score-row .weight { color: #909399; font-style: normal; margin-left: 8px; font-size: 12px; }
.score-total { padding: 10px 0; font-size: 13px; text-align: right; }
.score-total b { color: #1878fd; font-size: 16px; }
.foot-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 10px; }
.locked-tip { text-align: right; color: #909399; font-size: 12px; padding-top: 10px; }
.ai-q-panel { margin-top: 14px; padding: 12px 14px; background: #f4faf7; border: 1px solid #d7e5de; border-radius: 8px; }
.ai-q-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 13px; font-weight: 600; color: #1b5e4a; }
.ai-q-list { margin-top: 10px; display: flex; flex-direction: column; gap: 8px; }
.ai-q-item { background: #fff; border: 1px solid #e6e6e1; border-radius: 7px; padding: 8px 10px; font-size: 12.5px; }
.ai-q-top { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; line-height: 1.5; color: #18181b; }
.ai-q-pt { margin-top: 4px; color: #52525b; font-size: 12px; line-height: 1.5; }
</style>
