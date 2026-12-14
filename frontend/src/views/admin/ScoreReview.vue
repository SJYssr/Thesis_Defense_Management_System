<script setup lang="ts">
import { onMounted, onScopeDispose, ref } from 'vue'
import { useReviewTarget } from '@/utils/useReviewTarget'
import { useWorkflowRefresh } from '@/utils/useWorkflowRefresh'
import { ElMessage, ElMessageBox } from 'element-plus'
import { defenseApi, evaluationApi, reviewApi, rubricApi } from '@/api/defense'
import { academicYearApi } from '@/api/common'
import { downloadBlob } from '@/utils/download'

const evalDrawerVisible = ref(false)
const evalLoading = ref(false)
const evalAssigning = ref(false)
const evalBlind = ref(true)
const evalRows = ref<any[]>([])

const BLOCKER_CN: Record<string, string> = {
  SEAT_NOT_ATTENDED: '未标记到场',
  NO_SAMPLE: '暂时无法计算总分',
  EXCLUDED_SAMPLES: '存在无效评分',
  RECHECK_PENDING: '指定复核的评委尚未重交',
  SESSION_NOT_READY: '场次尚未开始或已取消',
  NO_RUBRIC: '未配置启用的评分表',
  INSUFFICIENT_EXAMINERS: '有效评委评分份数不足',
  MISSING_SUPERVISOR_SCORE: '缺少指导教师评阅分',
  MISSING_PEER_SCORE: '缺少交叉评阅人评分',
}

async function openEvalDrawer() {
  evalDrawerVisible.value = true
  await loadEvalRows()
}

async function loadEvalRows() {
  evalLoading.value = true
  try {
    const res = await evaluationApi.adminList(activeYear.value || undefined)
    evalRows.value = res.data?.items || []
  } catch { /* 已提示 */ }
  finally { evalLoading.value = false }
}

async function autoAssignPeers() {
  evalAssigning.value = true
  try {
    const res: any = await evaluationApi.assignPeer({
      academic_year: activeYear.value || undefined,
      is_blind: evalBlind.value,
    })
    ElMessage.success(res.message || `已分配 ${res.data?.assigned ?? 0} 名学生`)
    await loadEvalRows()
  } catch { /* 已提示 */ }
  finally { evalAssigning.value = false }
}

const exportingXlsx = ref(false)

async function exportResultsXlsx() {
  exportingXlsx.value = true
  try {
    const res: any = await reviewApi.exportResultsXlsx({ academic_year: activeYear.value || undefined })
    downloadBlob(res instanceof Blob ? res : new Blob([res]), `答辩成绩总表_${activeYear.value || '当前学年'}.xlsx`)
  } catch { /* 已提示 */ }
  finally { exportingXlsx.value = false }
}

async function exportResultDocx(row: any) {
  if (!row.result?.id) return
  try {
    const res: any = await reviewApi.exportResultDocx(row.result.id)
    downloadBlob(res instanceof Blob ? res : new Blob([res]), `答辩评审表_${row.student_no || row.result.id}_${row.student_name || ''}.docx`)
  } catch { /* 已提示 */ }
}

const sessions = ref<any[]>([])
const years = ref<string[]>([])
const activeYear = ref('')
const activeSession = ref<number | null>(null)
const rows = ref<any[]>([])
const page = ref(1)
const pageSize = 20
const sessionTotal = ref(0)
let sessionsRequest = 0
let resultsRequest = 0
let previewRequest = 0
const preview = ref<any | null>(null)
const rubrics = ref<any[]>([])
const rubricDialog = ref(false)
const rubricListVisible = ref(false)
const rubricForm = ref({
  academic_year: '', stage: 'FINAL', min_examiners: 3, pass_line: 60,
  weights: [
    { name: '报告质量', weight: 30 }, { name: '系统实现', weight: 40 }, { name: '答辩表现', weight: 30 },
  ],
})

const RESULT_TYPE: Record<string, string> = {
  PENDING: 'info', READY: 'warning', UNDER_REVIEW: 'danger', PUBLISHED: 'success', WITHDRAWN: 'info',
}

const busy = () => acting.value || rubricDialog.value || rubricListVisible.value || evalDrawerVisible.value
const acting = ref(false)
const loadingPreview = ref(false)
const previewError = ref(false)
const selectedId = ref<number | null>(null)
let navigation = 0
let targeted = false
onScopeDispose(() => { navigation++; sessionsRequest++; resultsRequest++; previewRequest++ })

async function loadSessions(target?: any) {
  const requestId = ++sessionsRequest
  clearSelection()
  const res = await defenseApi.adminList({ academic_year: activeYear.value || undefined, page: page.value, page_size: pageSize })
  if (requestId !== sessionsRequest) return
  sessions.value = res.data.items
  sessionTotal.value = res.data.total
  rubricForm.value.academic_year = activeYear.value
  const current = target ? sessions.value.find(s => s.id === target.session_id) : sessions.value[0]
  if (target && !current) {
    ElMessage.info('场次列表已变更，已打开通知对应的答辩场次。')
    sessions.value.unshift({ id: target.session_id, title: target.session_title, stage_cn: '通知直达', status_cn: '当前场次' })
  }
  activeSession.value = target?.session_id ?? current?.id ?? null
  if (activeSession.value) await loadResults(target?.assignment_id, target)
}

function clearSelection() {
  resultsRequest++
  activeSession.value = null
  rows.value = []
  closePreview()
}

function closePreview() {
  previewRequest++
  selectedId.value = null
  preview.value = null
  previewError.value = false
  loadingPreview.value = false
}

function changeYear() {
  navigation++
  page.value = 1
  void loadSessions()
}

function pageChanged() {
  navigation++
  void loadSessions()
}

async function loadResults(keep?: number, snapshot?: any, auto = true) {
  if (!activeSession.value) return
  const requestId = ++resultsRequest
  const previous = previewRequest
  const res = await reviewApi.results(activeSession.value)
  if (requestId !== resultsRequest) return
  rows.value = res.data
  if (previous !== previewRequest || !auto) return
  const target = keep ? rows.value.find(row => row.id === keep) : rows.value.find(row =>
    row.score_count && row.result?.status !== 'PUBLISHED')
  if (target) {
    if (snapshot && target.id === snapshot.assignment_id) showPreview(target, snapshot)
    else await doPreview(target)
  } else if (keep) {
    closePreview()
    ElMessage.info('该席位已移出当前场次')
  }
}

async function pickSession(s: any) {
  if (acting.value) return
  navigation++
  sessionsRequest++
  clearSelection()
  activeSession.value = s.id
  await loadResults()
}

function showPreview(row: any, data: any) {
  selectedId.value = row.id
  preview.value = { ...data, student_name: row.student_name, student_no: row.student_no }
}

async function doPreview(row: any) {
  const requestId = ++previewRequest
  selectedId.value = row.id
  preview.value = null
  loadingPreview.value = true
  previewError.value = false
  try {
    const res = await reviewApi.resultPreview(row.id)
    if (requestId === previewRequest) showPreview(row, res.data)
  } catch {
    if (requestId === previewRequest) previewError.value = true
  } finally {
    if (requestId === previewRequest) loadingPreview.value = false
  }
}

async function followNotification(id: number) {
  targeted = true
  const requestId = ++navigation
  sessionsRequest++
  clearSelection()
  loadingPreview.value = true
  try {
    const { data } = await reviewApi.resultPreview(id)
    if (requestId !== navigation || busy()) return
    activeYear.value = data.academic_year
    page.value = Math.floor(data.session_offset / pageSize) + 1
    await loadSessions(data)
  } catch {
    if (requestId === navigation) previewError.value = true
  } finally {
    if (requestId === navigation) loadingPreview.value = false
  }
}

async function act(kind: 'publish' | 'withdraw' | 'reopen', item?: any) {
  const p = preview.value
  if (!p || acting.value) return
  const student = `${p.student_name}（${p.student_no}）`
  acting.value = true
  try {
    if (kind === 'publish') {
      if (!p.publishable) return
      const remaining = p.waiting.length ? `仍有 ${p.waiting.length} 名评委未提交，发布后将锁定。` : ''
      await ElMessageBox.confirm(
        `确认发布 ${student} 的正式结论？${p.score} 分，${p.decision === 'PASS' ? '通过' : '不通过'}。${remaining}发布后学生即可查看。`,
        '发布正式结论', { type: 'warning', confirmButtonText: '确认发布' })
      if (preview.value !== p) return
      await reviewApi.publishPreview(p.assignment_id, p.context_key)
      ElMessage.success('正式结论已发布')
    } else {
      const reopen = kind === 'reopen'
      const message = reopen
        ? `只重开 ${item.examiner_name} 对 ${student} 的评分。其余评委的评分保留，原结论暂停展示。`
        : `撤回 ${student} 的正式结论后，学生端将显示成绩复核中。`
      const { value } = await ElMessageBox.prompt(message, reopen ? '复核重开评分' : '撤回发布', {
        inputPlaceholder: '请填写原因（2 至 500 字）', inputType: 'textarea', type: 'warning',
        inputValidator: (v: string) => (v?.trim().length >= 2 && v.trim().length <= 500) || '请填写 2 至 500 字的原因',
      })
      if (preview.value !== p) return
      if (reopen) await reviewApi.reopen(item.score_id, value.trim(), p.context_key)
      else await reviewApi.withdraw(p.result_id, value.trim(), p.context_key)
      ElMessage.success(reopen ? '已重开该评委的评分，等待重新提交' : '正式结论已撤回')
    }
    closePreview()
    await loadResults(p.assignment_id)
  } catch (error: any) {
    if (error?.response?.status === 409) {
      closePreview()
      await loadResults(p.assignment_id)
    }
  } finally { acting.value = false }
}

useReviewTarget(busy, row => { void followNotification(row.id) })
useWorkflowRefresh(() => loadResults(selectedId.value ?? undefined),
  () => busy() || loadingPreview.value)

async function loadRubrics() {
  const res = await rubricApi.list({})
  rubrics.value = res.data || []
}

const savingRubric = ref(false)
async function saveRubric() {
  if (savingRubric.value) return
  const weights = rubricForm.value.weights || []
  if (!weights.length || weights.some((w: any) => !String(w.name || '').trim())) {
    ElMessage.warning('请填写完整的评分项名称')
    return
  }
  const sum = weights.reduce((acc: number, w: any) => acc + Number(w.weight || 0), 0)
  if (Math.abs(sum - 100) > 0.01) {
    ElMessage.warning(`各项权重合计须等于 100%，当前为 ${sum}%`)
    return
  }
  savingRubric.value = true
  try {
    await rubricApi.create({ ...rubricForm.value })
    ElMessage.success('评分表已创建(未启用)')
    rubricDialog.value = false
    await loadRubrics()
  } catch {
    /* 已提示 */
  } finally {
    savingRubric.value = false
  }
}

async function enableRubric(r: any) {
  await rubricApi.enable(r.id)
  ElMessage.success(`已启用 v${r.version} 并冻结`)
  loadRubrics()
}

onMounted(async () => {
  const { data } = await academicYearApi.list()
  years.value = data.years
  if (!activeYear.value) activeYear.value = data.active_year
  await Promise.all([targeted ? Promise.resolve() : loadSessions(), loadRubrics()])
})
</script>

<template>
  <div class="page-wrap">
    <div class="table-card">
      <div class="tab-bar">
        <div class="tabs"><div class="tab active">成绩复核</div></div>
        <div class="tab-actions">
          <el-select v-model="activeYear" style="width:140px" @change="changeYear">
            <el-option v-for="year in years" :key="year" :label="year" :value="year" />
          </el-select>
          <el-button :loading="exportingXlsx" @click="exportResultsXlsx">导出成绩总表（Excel）</el-button>
          <el-button @click="openEvalDrawer">交叉评阅管理</el-button>
          <el-button @click="rubricListVisible = true">评分表版本</el-button>
          <el-button type="primary" @click="rubricDialog = true">新建评分表</el-button>
        </div>
      </div>

      <div class="layout-split">
        <div class="session-list">
          <div class="list-title">场次</div>
          <div v-for="s in sessions" :key="s.id" class="session-row" :class="{ active: activeSession === s.id }" @click="pickSession(s)">
            <b>{{ s.title || `场次#${s.id}` }}</b>
            <span class="muted">{{ s.stage_cn }} · {{ s.starts_at?.slice(5, 16).replace('T', ' ') }} · {{ s.status_cn }}</span>
          </div>
          <el-pagination v-if="sessionTotal > pageSize" v-model:current-page="page" :page-size="pageSize" :total="sessionTotal"
                         layout="prev, pager, next" :pager-count="5" @current-change="pageChanged" />
          <el-empty v-if="!sessions.length" description="暂无场次" :image-size="60" />
        </div>

        <div class="result-main">
          <div v-if="loadingPreview" role="status" class="review-msg">正在复算评分并核对发布条件…</div>
          <el-alert v-else-if="previewError" title="预览读取失败，请检查评分表配置后重新选择席位" type="warning" :closable="false" />
          <div v-if="preview" class="preview-card">
            <div class="preview-head">
              <b>{{ preview.student_name }}（{{ preview.student_no }}） · {{ preview.valid_count }} 份有效评分，至少需 {{ preview.min_required }} 份</b>
              <el-tag v-if="preview.status === 'PUBLISHED' && preview.recompute_match === true" type="success" size="small">与发布成绩一致</el-tag>
              <el-tag v-if="preview.publishable" type="warning" size="small">可发布</el-tag>
              <el-button text size="small" :disabled="acting" @click="closePreview">收起</el-button>
            </div>
            <div class="preview-body">
              <p v-if="preview.rechecking.length" class="review-msg">等待复核重交 · {{ preview.rechecking.join('、') }}</p>
              <p v-if="preview.waiting.length" class="review-msg">尚未提交 · {{ preview.waiting.join('、') }}</p>
              <div v-for="(v, k) in preview.item_avg" :key="k" class="avg-row">{{ k }} 均分：<b>{{ v ?? '缺项' }}</b></div>
              <div v-if="preview.trimmed" class="muted" style="margin: 4px 0">已启用答辩组去极值（自动去掉 1 个最高分与 1 个最低分）</div>
              <div v-if="preview.composite?.enabled" class="composite-box">
                <div class="composite-title">三方加权总评构成</div>
                <div class="composite-grid">
                  <span>导师评阅（{{ preview.composite.weights.supervisor }}%）：<b>{{ preview.composite.supervisor_score ?? '缺分' }}</b></span>
                  <span>交叉评阅（{{ preview.composite.weights.peer }}%）：<b>{{ preview.composite.peer_score ?? '缺分' }}</b></span>
                  <span>答辩小组（{{ preview.composite.weights.defense }}%）：<b>{{ preview.composite.defense_score ?? '缺分' }}</b></span>
                </div>
              </div>
              <div class="avg-total">加权总分：<b>{{ preview.score ?? '—' }}</b>
                <el-tag v-if="preview.decision" size="small" :type="preview.decision === 'PASS' ? 'success' : 'danger'">
                  {{ preview.decision === 'PASS' ? '通过' : '不通过' }}
                </el-tag>
              </div>
              <div class="detail-note" v-if="!preview.publishable && preview.status !== 'PUBLISHED'">
                未达发布条件：{{ (preview.blockers || []).map((b: string) => BLOCKER_CN[b] || b).join('；') || '评委人数/评分完整性/到场状态需全部满足。' }}
              </div>
              <div v-for="item in [...preview.detail, ...preview.excluded]" :key="item.score_id" class="examiner-line">
                <strong>{{ item.examiner_name || '未在本场名单' }} · 第 {{ item.version }} 版</strong>
                <span class="examiner-scores">
                  <span v-if="item.reason">未计入 · </span>
                  <span v-for="(value, name) in item.scores" :key="name">{{ name }} {{ value }} </span>
                </span>
                <el-button v-if="item.can_reopen" text size="small" type="danger" :disabled="acting" @click="act('reopen', item)">
                  复核重开
                </el-button>
                <div v-if="item.comment" class="examiner-note">{{ item.comment }}</div>
              </div>
              <div class="review-actions">
                <el-button v-if="preview.status === 'PUBLISHED'" type="warning" plain :disabled="acting" @click="act('withdraw')">撤回发布</el-button>
                <el-button v-if="preview.publishable" type="primary" :loading="acting" @click="act('publish')">发布正式结论</el-button>
              </div>
            </div>
          </div>
          <el-empty v-if="!rows.length" description="该场次暂无答辩席位" :image-size="70" />
          <el-table v-else :data="rows" class="mat-table">
            <el-table-column label="学生" width="100">
              <template #default="{ row }"><div><strong>{{ row.student_name }}</strong><div style="font-size:11px;color:#71717a">{{ row.student_no }}</div></div></template>
            </el-table-column>
            <el-table-column prop="topic_title" label="课题" min-width="170" />
            <el-table-column prop="seat_status_cn" label="席位" width="72" />
            <el-table-column label="评分" width="70" align="center">
              <template #default="{ row }">{{ row.score_count }} 份</template>
            </el-table-column>
            <el-table-column label="结论状态" width="88" align="center">
              <template #default="{ row }">
                <el-tag v-if="row.result" size="small" :type="(RESULT_TYPE[row.result.status] as any)">{{ row.result.status_cn }}</el-tag>
                <span v-else class="muted">{{ row.score_count ? '待核对' : '待评分' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="成绩" width="64" align="center">
              <template #default="{ row }">{{ row.result?.status === 'PUBLISHED' ? row.result.score : '—' }}</template>
            </el-table-column>
            <el-table-column label="操作" min-width="180">
              <template #default="{ row }">
                <el-button size="small" text type="primary" :disabled="acting" @click="doPreview(row)">
                  {{ row.id === selectedId ? '刷新预览' : '核对评分' }}
                </el-button>
                <el-button v-if="row.result?.status === 'PUBLISHED'" size="small" text @click="exportResultDocx(row)">导出评审表</el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </div>
    </div>

    <!-- 评分表配置 -->
    <el-dialog v-model="rubricDialog" title="评分表配置(学年+学院+阶段)" width="620px">
      <el-form label-width="90px">
        <el-form-item label="学年"><el-input v-model="rubricForm.academic_year" style="width: 200px" /></el-form-item>
        <el-form-item label="阶段">
          <el-select v-model="rubricForm.stage" style="width: 200px">
            <el-option label="开题答辩" value="OPENING" /><el-option label="中期答辩" value="MIDTERM" /><el-option label="终期答辩" value="FINAL" />
          </el-select>
        </el-form-item>
        <el-form-item label="最低评委数"><el-input-number v-model="rubricForm.min_examiners" :min="1" :max="20" /></el-form-item>
        <el-form-item label="通过线"><el-input-number v-model="rubricForm.pass_line" :min="0" :max="100" /></el-form-item>
        <el-form-item label="评分项">
          <div class="weights-editor">
            <div v-for="(w, i) in rubricForm.weights" :key="i" class="weight-row">
              <el-input v-model="w.name" style="width: 160px" placeholder="评分项" />
              <el-input-number v-model="w.weight" :min="1" :max="100" />
              <el-button text type="danger" @click="rubricForm.weights.splice(i, 1)">删除</el-button>
            </div>
            <div class="weight-total">
              合计: {{ rubricForm.weights.reduce((s, w) => s + w.weight, 0) }}%
              <el-button size="small" text type="primary" @click="rubricForm.weights.push({ name: '', weight: 20 })">+ 添加</el-button>
            </div>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="rubricDialog = false">取消</el-button>
        <el-button type="primary" @click="saveRubric">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="rubricListVisible" title="评分表版本(启用后冻结)" width="680px">
      <el-table :data="rubrics" size="small">
        <el-table-column prop="academic_year" label="学年" width="100" />
        <el-table-column prop="stage_cn" label="阶段" width="90" />
        <el-table-column prop="version" label="版本" width="60" />
        <el-table-column prop="min_examiners" label="最低评委" width="80" />
        <el-table-column label="权重" min-width="180">
          <template #default="{ row }">{{ row.weights.map((w: any) => `${w.name}${w.weight}%`).join(' / ') }}</template>
        </el-table-column>
        <el-table-column label="状态" width="80">
          <template #default="{ row }">
            <el-tag v-if="row.enabled" size="small" type="success">已启用</el-tag><el-tag v-else size="small">未启用</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="90">
          <template #default="{ row }">
            <el-button v-if="!row.enabled" size="small" text type="primary" @click="enableRubric(row)">启用</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>

    <el-drawer v-model="evalDrawerVisible" size="min(860px, 100vw)" :title="`交叉评阅管理（${activeYear || '当前学年'}）`">
      <div class="eval-toolbar">
        <el-checkbox v-model="evalBlind">匿名盲审（交叉评阅人端脱敏学生姓名与学号）</el-checkbox>
        <div style="display:flex;gap:8px">
          <el-button @click="loadEvalRows">刷新</el-button>
          <el-button type="primary" :loading="evalAssigning" @click="autoAssignPeers">一键自动分配交叉评阅人</el-button>
        </div>
      </div>
      <p class="muted" style="margin: 0 0 12px">系统自动回避直属指导教师，为当前学年尚未指派交叉评阅人的已选题学生均衡分配评阅教师。</p>
      <div v-loading="evalLoading">
        <el-empty v-if="!evalRows.length" description="当前学年暂无已选题学生" />
        <el-table v-else :data="evalRows" size="small">
          <el-table-column label="学生" width="120">
            <template #default="{ row }">
              <strong>{{ row.student_name }}</strong>
              <div class="muted">{{ row.student_no }}</div>
            </template>
          </el-table-column>
          <el-table-column prop="topic_title" label="课题" min-width="180" />
          <el-table-column prop="teacher_name" label="指导教师" width="90" />
          <el-table-column label="导师评阅分" width="95" align="center">
            <template #default="{ row }">
              <el-tag v-if="row.supervisor_eval?.status === 'SUBMITTED'" size="small" type="success">{{ row.supervisor_eval.score }}</el-tag>
              <span v-else class="muted">待评</span>
            </template>
          </el-table-column>
          <el-table-column label="交叉评阅人" width="120">
            <template #default="{ row }">
              <span v-if="row.peer_eval">
                {{ row.peer_eval.teacher_name }}
                <el-tag v-if="row.peer_eval.is_blind" size="small" type="warning" effect="plain">盲</el-tag>
              </span>
              <span v-else class="muted">未分配</span>
            </template>
          </el-table-column>
          <el-table-column label="交叉评阅分" width="95" align="center">
            <template #default="{ row }">
              <el-tag v-if="row.peer_eval?.status === 'SUBMITTED'" size="small" type="success">{{ row.peer_eval.score }}</el-tag>
              <span v-else class="muted">{{ row.peer_eval ? '待评' : '—' }}</span>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.layout-split { display: grid; grid-template-columns: 245px minmax(0, 1fr); gap: 18px; }
.session-list { border-right: 1px solid #ebeef5; padding-right: 12px; }
.list-title { font-weight: 600; font-size: 13px; margin-bottom: 10px; }
.session-row { padding: 10px 12px; border-radius: 8px; cursor: pointer; margin-bottom: 6px; display: flex; flex-direction: column; gap: 2px; }
.session-row:hover, .session-row.active { background: #f0f7ff; }
.session-row .muted { font-size: 12px; color: #909399; }
.muted { color: #909399; font-size: 12px; }
.preview-card { margin-bottom: 14px; background: #f7f9fc; border-radius: 10px; padding: 14px 18px; }
.preview-head { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
.preview-body { margin-top: 8px; font-size: 13px; }
.avg-row { padding: 2px 0; }
.avg-total { margin-top: 6px; font-size: 14px; }
.avg-total b { color: #1878fd; font-size: 18px; margin: 0 6px; }
.detail-note { color: #e6a23c; font-size: 12px; margin-top: 8px; }
.composite-box { margin: 10px 0; padding: 10px 12px; background: #fff; border: 1px solid #e4e7ed; border-radius: 8px; }
.composite-title { font-size: 12px; font-weight: 600; color: #303133; margin-bottom: 6px; }
.composite-grid { display: flex; flex-wrap: wrap; gap: 14px; font-size: 13px; color: #606266; }
.eval-toolbar { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px; margin-bottom: 8px; }
.weights-editor { width: 100%; }
.weight-row { display: flex; gap: 10px; align-items: center; margin-bottom: 8px; }
.weight-total { font-size: 12px; color: #909399; }
@media (max-width: 900px) { .layout-split { grid-template-columns: 1fr; } .session-list { border-right: none; } }
.review-msg { font-size: 13px; color: #885412; margin: 8px 0; }
.examiner-line { display: flex; flex-wrap: wrap; align-items: baseline; gap: 5px 12px; padding: 8px 0 4px; border-top: 1px solid #dce3ed; margin-top: 8px; }
.examiner-scores { flex: 1 1 230px; color: #4a586a; overflow-wrap: anywhere; }
.examiner-note { flex-basis: 100%; color: #49576b; white-space: pre-wrap; overflow-wrap: anywhere; }
.review-actions:not(:empty) { display: flex; justify-content: flex-end; padding-top: 12px; }
@media (max-width: 900px) {
  .layout-split { grid-template-columns: minmax(0, 1fr); }
  .session-list { border-right: none; max-height: 220px; overflow-y: auto; }
}
</style>
