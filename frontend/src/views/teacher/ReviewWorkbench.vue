<script setup lang="ts">
import StatusFilters from '@/components/StatusFilters.vue'
import RecordTable from '@/components/RecordTable.vue'
import FileDownload from '@/components/FileDownload.vue'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useWorkflowRefresh } from '@/utils/useWorkflowRefresh'
import { useReviewTarget } from '@/utils/useReviewTarget'
import { useReviewDetail } from '@/utils/useReviewDetail'
import { deferralApi, evaluationApi, reviewApi } from '@/api/defense'
import AiDraftSuggestion from '@/components/AiDraftSuggestion.vue'
import AiSuggestion from '@/components/AiSuggestion.vue'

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
const mySubmitted = computed(() => queue.value.filter((q) => ['SUBMITTED'].includes(q.my_score?.status)))
const todo = computed(() => queue.value.filter((q) => !q.my_score || !['SUBMITTED'].includes(q.my_score.status)))

function seatName(row: any) {
  return row.is_blind_masked ? row.anonymous_code || row.student_no || '匿名席位' : row.student_name || '—'
}

const focus = computed(() => {
  if (queueState.value !== 'ready') return
  const row = todo.value.find(item => item.session.status === 'IN_PROGRESS') || todo.value[0]
  if (!row) return
  const session = row.session
  const mine = queue.value.filter(item => item.session_id === row.session_id)
  return { session, row, total: mine.length, completed: mine.filter(item => item.my_score?.status === 'SUBMITTED').length }
})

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
}, { flush: 'sync' })

async function saveMinutes() {
  if (savingMinutes.value || !detail.value?.assignment?.id) return
  savingMinutes.value = true
  try {
    const record = detail.value
    const notes = qaMinutes.value
    await reviewApi.saveMinutes(record.assignment.id, notes)
    record.assignment.qa_minutes = notes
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
    const record = detail.value
    const { data } = await reviewApi.saveDraft(record.assignment.id, {
      scores: { ...scores }, comment: comment.value, expected_draft: record.draft_key,
    })
    if (record === detail.value) record.draft_key = data.draft_key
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
    await reviewApi.submitScore(record.assignment.id, {
      scores: { ...scores }, comment: comment.value, expected_draft: record.draft_key,
    })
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

const busy = () => detailVisible.value || savingDraft.value || submitting.value || savingMinutes.value
  || evalDialogVisible.value || evalSaving.value

useReviewTarget(busy, row => open(row.id))
useWorkflowRefresh(() => Promise.all([load(), loadEvaluations(), loadDeferrals()]), busy)
onMounted(() => {
  load()
  loadEvaluations()
  loadDeferrals()
})
</script>

<template>
  <div class="page-wrap">
    <section v-if="focus && activeTab === 'todo'" class="focus-session">
      <div>
        <div class="session-title">
          <h2>{{ focus.session.title || focus.session.stage_cn }}</h2>
          <span>{{ focus.session.status_cn }}</span>
        </div>
        <p>{{ focus.session.starts_at?.replace('T', ' ').slice(0, 16) }} — {{ focus.session.ends_at?.slice(11, 16) }}
          <span v-if="focus.session.location">　/　{{ focus.session.location }}</span>
          <span v-if="focus.session.is_blind">　/　盲审场次</span>
        </p>
        <p>本场已提交 {{ focus.completed }} / {{ focus.total }}</p>
      </div>
      <el-button @click="open(focus.row.id)">进入评阅 <el-icon><ArrowRight /></el-icon></el-button>
    </section>

    <div class="table-card">
      <StatusFilters label="评阅任务" :value="activeTab" :options="[
        { value: 'todo', label: '我的待评', count: queueState === 'ready' ? todo.length : null },
        { value: 'done', label: '已提交', count: queueState === 'ready' ? mySubmitted.length : null },
        { value: 'eval', label: '导师与交叉评阅', count: evalPendingCount },
        { value: 'deferral', label: '缓答辩初审', count: deferralPendingCount },
      ]" @change="activeTab = $event" />
      <template v-if="activeTab === 'deferral'">
        <RecordTable label="缓答辩初审" :rows="deferralList" row-key="id" :loading="deferralLoading" empty="暂无指导学生的缓答辩申请"
          :columns="[
            { field: 'student', label: '学生', width: '15%', placement: 'title' },
            { field: 'topic_title', label: '课题' },
            { field: 'stage_cn', label: '阶段', width: '10%' },
            { field: 'reason', label: '申请理由' },
            { field: 'status', label: '状态', width: '13%', placement: 'status' },
            { field: 'actions', label: '操作', width: '15%', placement: 'actions' },
          ]">
          <template #student="{ row }">
            <strong>{{ row.student_name }}</strong>
            <div class="muted">{{ row.student_no }}</div>
          </template>
          <template #status="{ row }">
            <el-tag size="small" :type="(DEFERRAL_TAG[row.status] as any) || 'info'">{{ row.status_cn }}</el-tag>
          </template>
          <template #actions="{ row }">
            <template v-if="row.status === 'PENDING_TEACHER'">
              <el-button size="small" type="success" link @click="approveDeferral(row)">同意</el-button>
              <el-button size="small" type="danger" link @click="rejectDeferral(row)">驳回</el-button>
            </template>
            <span v-else class="muted">{{ row.teacher_comment || '—' }}</span>
          </template>
        </RecordTable>
      </template>
      <template v-else-if="activeTab === 'eval'">
        <RecordTable label="导师与交叉评阅" :rows="evalList" row-key="id" :loading="evalLoading" empty="当前学年暂无导师评阅或交叉评阅任务"
          :columns="[
            { field: 'student', label: '学生 / 盲审编号', width: '17%', placement: 'title' },
            { field: 'topic_title', label: '课题名称' },
            { field: 'role', label: '评阅角色', width: '18%' },
            { field: 'score', label: '评阅分', width: '11%' },
            { field: 'status', label: '状态', width: '12%', placement: 'status' },
            { field: 'actions', label: '操作', width: '10%', placement: 'actions' },
          ]">
          <template #student="{ row }">
            {{ row.is_blind ? row.student_no : row.student_name }}
            <small v-if="!row.is_blind">{{ row.student_no }}</small>
          </template>
          <template #role="{ row }">
            <el-tag size="small" :type="row.evaluator_role === 'SUPERVISOR' ? 'primary' : row.is_blind ? 'warning' : 'success'" effect="plain">
              {{ row.role_cn }}
            </el-tag>
          </template>
          <template #score="{ row }">
            <strong>{{ row.score != null ? row.score : '—' }}</strong>
          </template>
          <template #status="{ row }">
            <el-tag size="small" :type="row.status === 'SUBMITTED' ? 'success' : 'info'">{{ row.status_cn }}</el-tag>
          </template>
          <template #actions="{ row }">
            <el-button size="small" type="primary" link @click="openEvalDialog(row)">{{ row.status === 'SUBMITTED' ? '修改' : '打分' }}</el-button>
          </template>
        </RecordTable>
      </template>
      <template v-else>
        <el-skeleton v-if="queueState === 'loading'" :rows="3" aria-label="正在加载评审任务" aria-busy="true" />
        <div v-else-if="queueState === 'error'" role="status">评审任务加载失败。<el-button link type="primary" @click="load">重试</el-button></div>
        <el-empty v-else-if="!queue.length" description="暂无被指派的评审任务" />
        <RecordTable v-else label="答辩评分" :rows="activeTab === 'todo' ? todo : mySubmitted" row-key="id"
          :empty="activeTab === 'todo' ? '当前任务已全部评阅' : '暂无已提交的评分'"
          :columns="[
            { field: 'student', label: '学生 / 盲审编号', width: '16%', placement: 'title' },
            { field: 'topic_title', label: '课题' },
            { field: 'session', label: '评审场次', width: '19%' },
            { field: 'seat_status_cn', label: '出席状态', width: '11%' },
            { field: 'score', label: '我的评分', width: '14%', placement: 'status' },
            { field: 'actions', label: '操作', width: '9%', placement: 'actions' },
          ]">
          <template #student="{ row }">
            {{ seatName(row) }}
            <small>{{ row.is_blind_masked ? '匿名盲审' : row.student_no }}</small>
          </template>
          <template #session="{ row }">
            {{ row.session.title || row.session.stage_cn }}
            <small class="session-info">{{ row.session.stage_cn }} · {{ row.session.starts_at?.replace('T', ' ').slice(5, 16) }}</small>
          </template>
          <template #score="{ row }">
            <el-tag v-if="row.my_score" size="small" :type="row.my_score.status === 'SUBMITTED' ? 'success' : row.my_score.status === 'REOPENED' ? 'danger' : 'info'">
              {{ row.my_score.status_cn }} v{{ row.my_score.version }}
            </el-tag>
            <span v-else class="muted">未评阅</span>
          </template>
          <template #actions="{ row }">
            <el-button size="small" type="primary" link @click="open(row.id)">{{ row.my_score?.status === 'SUBMITTED' ? '查看' : '评阅' }}</el-button>
          </template>
        </RecordTable>
      </template>
    </div>

    <el-dialog v-model="evalDialogVisible" :title="evalCurrent ? `${evalCurrent.role_cn} · ${evalCurrent.is_blind ? evalCurrent.student_no : evalCurrent.student_name}` : '论文评阅打分'" width="500px">
      <template v-if="evalCurrent">
        <el-alert
          v-if="evalCurrent.is_blind"
          type="warning"
          :closable="false"
          show-icon
          style="margin-bottom: 12px"
          title="本次交叉评阅采用盲审，请独立打分。"
        />
        <el-form label-width="90px">
          <el-form-item label="课题名称">{{ evalCurrent.topic_title }}</el-form-item>
          <el-form-item label="评阅分数">
            <el-input-number v-model="evalScore" :min="0" :max="100" :step="0.5" :precision="1" />
            <span class="muted">百分制（0~100）</span>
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

    <el-dialog v-model="detailVisible" class="score-dialog" width="min(1180px, 96vw)" top="4vh"
      append-to-body destroy-on-close :close-on-click-modal="false"
      :title="detail ? '独立评分 · ' + seatName(detail.assignment) : '独立评分'">
      <div v-if="detailFailed" role="status">评阅详情加载失败。<el-button link type="primary" @click="retry">重试</el-button></div>
      <el-skeleton v-else-if="!detail" :rows="4" aria-label="正在加载评阅详情" aria-busy="true" />
      <template v-else>
        <div class="meta-line">
          <span v-if="detail.session.title">{{ detail.session.title }}</span>
          <span>{{ detail.session.stage_cn }}</span>
          <span>{{ detail.session.starts_at?.replace('T', ' ').slice(0, 16) }}</span>
          <span v-if="detail.session.location">{{ detail.session.location }}</span>
          <el-tag v-if="detail.assignment.seat_status_cn" size="small">{{ detail.assignment.seat_status_cn }}</el-tag>
          <el-tag v-if="detail.my_score" size="small" type="success">{{ detail.my_score.status_cn }}</el-tag>
        </div>
        <el-alert v-if="detail.assignment.is_blind_masked" type="warning" :closable="false" show-icon
          title="匿名盲审已隐藏学生身份、导师和原始文件名。请独立评分。" />
        <div class="score-workspace" :class="{ unconfigured: !detail.rubric }">
          <section class="score-panel">
            <h2>评审材料 <small>只读</small></h2>
            <div class="material-block">
              <p><b>课题　</b>{{ detail.materials.topic_title || '—' }}</p>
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

            <AiSuggestion
              v-if="detailVisible" scene="defense_questions" title="现场追问建议"
              :payload="{ assignment_id: detail.assignment.id }"
              :auto="detail.my_score?.status !== 'SUBMITTED' && ['PUBLISHED', 'IN_PROGRESS'].includes(detail.session.status)
                && ['SCHEDULED', 'ATTENDED', 'RETAKE'].includes(detail.assignment.seat_status)"
              hint="需要时可根据评审材料生成追问。"
              v-slot="{ result }"
            >
              <div class="ai-q-list">
                <div v-for="(q, i) in result.questions" :key="i" class="ai-q-item">
                  <div class="ai-q-top">
                    <b>Q{{ Number(i) + 1 }}：{{ q.question }}</b>
                    <span v-if="q.focus" class="ai-q-focus">{{ q.focus }}</span>
                  </div>
                  <div v-if="q.expected_points" class="ai-q-pt">考察要点：{{ q.expected_points }}</div>
                </div>
              </div>
            </AiSuggestion>
            <h2>现场问答纪要</h2>
            <el-input
              v-model="qaMinutes"
              type="textarea"
              :rows="4"
              maxlength="8000"
              show-word-limit
              placeholder="记录核心提问和学生作答要点"
            />
            <p class="muted">纪要将写入评审表，成绩正式发布后学生可见。</p>
            <AiDraftSuggestion
              v-if="detailVisible && !savingMinutes" :key="detail.assignment.id" v-model="qaMinutes"
              scene="defense_minutes_polish" title="问答纪要整理" :limit="8000"
              :payload="qaMinutes.trim().length >= 4 ? { assignment_id: detail.assignment.id, qa_minutes: qaMinutes.trim() } : null"
              :auto="qaMinutes.replace(/\s/g, '').length >= 16 && qaMinutes !== (detail.assignment.qa_minutes || '')"
              hint="新增或修改速记满 16 字后，停笔时自动整理问答。"
            />
            <div class="foot-actions">
              <el-button plain type="primary" :loading="savingMinutes" @click="saveMinutes">保存问答纪要</el-button>
            </div>
          </section>
          <section class="score-panel">
            <template v-if="detail.rubric">
              <h2>评分表 · 第 {{ detail.rubric.version }} 版<small>至少 {{ detail.rubric.min_examiners }} 名评委</small></h2>
              <div class="score-total" aria-live="polite">
                <span>加权预览<small>通过线 {{ detail.rubric.pass_line }} 分</small></span>
                <b>{{ weightTotal().toFixed(1) }}</b> / 100
              </div>
              <div v-for="w in detail.rubric.weights" :key="w.name" class="score-row">
                <span class="name">{{ w.name }}</span><span class="weight">{{ w.weight }}%</span>
                <el-input-number v-model="scores[w.name]" :min="0" :max="100" :aria-label="w.name"
                  :disabled="detail.my_score?.status === 'SUBMITTED'" />
              </div>
              <label for="score-note" class="score-label">评分评语</label>
              <el-input id="score-note" v-model="comment" type="textarea" :rows="5" placeholder="说明评分理由与改进建议"
                :disabled="detail.my_score?.status === 'SUBMITTED'" />
              <template v-if="detail.my_score?.status !== 'SUBMITTED'">
                <p class="muted">{{ ['IN_PROGRESS', 'FINISHED'].includes(detail.session.status)
                  ? '正式提交后将锁定本人的评分。' : '当前可暂存草稿，场次开始后方可正式提交。' }}</p>
                <div class="foot-actions">
                  <el-button :loading="savingDraft" :disabled="submitting" @click="saveDraft">暂存草稿</el-button>
                  <el-button type="primary" :loading="submitting"
                    :disabled="savingDraft || !['IN_PROGRESS', 'FINISHED'].includes(detail.session.status)" @click="submit">正式提交并锁定</el-button>
                </div>
              </template>
              <p v-else class="locked-tip">评分已提交并锁定。如需修改，请申请管理员复核重开。</p>
            </template>
            <el-alert v-else type="warning" :closable="false" show-icon title="该阶段尚未启用评分表，请联系教务人员配置后再评分。" />
          </section>
        </div>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.focus-session, .session-title, .meta-line, .score-panel h2, .score-total, .foot-actions {
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
}
.focus-session {
  margin-bottom: 18px; background: var(--gx-navy); color: white;
  border-radius: 16px; padding: 22px 26px; justify-content: space-between;
}
.session-title h2 { margin: 0; font-size: 20px; line-height: 1.5; }
.session-title span { color: white; background: rgb(255 255 255 / 15%); border-radius: 7px; padding: 3px 9px; font-size: 12px; }
.focus-session p { color: var(--gx-cloud); margin: 8px 0 0; font-size: 13px; }
.focus-session .el-button { color: var(--gx-deep); height: 40px; }
.session-info, .muted, .locked-tip { display: block; font-size: 12px; color: var(--gx-text-sub); line-height: 1.75; }
:global(.score-dialog.el-dialog) { background: var(--gx-page-bg); }
:global(.score-dialog.el-dialog .el-dialog__body) { max-height: calc(92dvh - 86px); overflow-y: auto; padding: 16px 22px 22px; }
:global(.score-dialog.el-dialog .el-dialog__header) { padding: 18px 48px 14px 22px; background: white; }
.meta-line + .el-alert { margin-top: 12px; }
.meta-line { color: var(--gx-text-body); font-size: 13px; }
.meta-line span + span:not(.el-tag)::before { content: '/'; padding-right: 10px; color: var(--gx-text-muted); }
.score-workspace { display: grid; grid-template-columns: 1fr 1fr; gap: 20px; margin-top: 16px; }
.score-panel {
  display: flex; min-width: 0; flex-direction: column; padding: 22px; background: white;
  border: 1px solid var(--gx-border); border-radius: 15px; overflow-wrap: anywhere;
}
.score-workspace.unconfigured { grid-template-columns: minmax(0, 1fr); }
.unconfigured .score-panel:last-child { order: -1; padding: 0; border: none; }
.score-panel:last-child { align-self: start; width: 100%; }
@media (min-width: 941px) and (min-height: 870px) {
  .score-workspace:not(.unconfigured) .score-panel:last-child { position: sticky; top: 0; }
}
.score-panel h2 { justify-content: space-between; margin: 0 0 14px; font-size: 17px; color: var(--gx-text-main); }
.score-panel h2:not(:first-child) { margin-top: 18px; }
.score-panel h2 small { font-size: 12px; color: var(--gx-text-sub); font-weight: 400; }
.material-block { background: var(--gx-surface-subtle); border-radius: 10px; padding: 14px 16px; font-size: 13px; max-height: 32dvh; overflow: auto; }
.material-block p { margin-top: 0; }
.stage-material { border-top: 1px dashed var(--gx-border); margin-top: 8px; padding-top: 8px; }
.field-row { padding-block: 3px; color: var(--gx-text-body); }
.field-row .k { color: var(--gx-text-sub); }
.score-total { background: var(--gx-navy); border-radius: 12px; color: white; padding: 18px; font-size: 14px; margin-bottom: 14px; }
.score-total small { display: block; color: var(--gx-cloud); margin-top: 5px; }
.score-total b { margin-left: auto; font-size: 34px; line-height: 1; }
.score-row { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; align-items: center; gap: 12px; padding: 12px 0; }
.score-row .name, .score-label { color: var(--gx-text-main); font-weight: 550; }
.score-label { margin-block: 15px 10px; }
.weight { color: var(--gx-text-sub); font-size: 13px; }
.foot-actions { justify-content: flex-end; margin-top: auto; padding-top: 18px; border-top: 1px solid var(--gx-border); }
.foot-actions .el-button { margin: 0; }
.score-panel > .muted { margin-bottom: 18px; }
@media (max-width: 940px) {
  .score-workspace { grid-template-columns: minmax(0, 1fr); gap: 14px; }
  .score-panel { padding: 16px; }
  .score-panel .score-row { gap: 7px; font-size: 13px; }
  .score-row .el-input-number { width: 120px; }
  .score-total { padding: 14px; gap: 6px; font-size: 12px; }
  .score-total b { font-size: 26px; }
  .focus-session { padding: 18px; }
  .session-title h2 { font-size: 18px; }
  .foot-actions { margin-top: 14px; }
}
.ai-q-list { max-height: 195px; overflow-y: auto; margin-top: 10px; display: flex; flex-direction: column; gap: 8px; }
.ai-q-item { background: #fff; border: 1px solid var(--gx-border); border-radius: 7px; padding: 8px 10px; font-size: 12.5px; }
.ai-q-top { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; line-height: 1.5; color: var(--gx-text-main); }
.ai-q-focus { flex: none; max-width: 30%; background: var(--gx-primary-light); color: var(--gx-primary); border-radius: 4px; padding: 1px 6px; font-size: 12px; }
.ai-q-pt { margin-top: 4px; color: var(--gx-text-body); font-size: 12px; line-height: 1.5; }
</style>
