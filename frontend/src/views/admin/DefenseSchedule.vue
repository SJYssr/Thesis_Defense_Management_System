<script setup lang="ts">
import RecordTable from '@/components/RecordTable.vue'
import SessionCalendar from '@/components/SessionCalendar.vue'
import { Calendar, User, DocumentChecked, Clock, Location, ArrowRight, Plus, Search } from '@element-plus/icons-vue'
import { computed, onMounted, onScopeDispose, reactive, ref } from 'vue'
import { useCreateIntent } from '@/utils/useCreateIntent'
import { useWorkflowRefresh } from '@/utils/useWorkflowRefresh'
import { useReviewTarget } from '@/utils/useReviewTarget'
import { ElMessage, ElMessageBox } from 'element-plus'
import { defenseApi, deferralApi } from '@/api/defense'
import { academicYearApi, userAdminApi } from '@/api/common'
import { progressApi } from '@/api/business'

const createFromHome = useCreateIntent()
const sessions = ref<any[]>([])
const page = ref(1)
const pageSize = 20
const total = ref(0)
const effectiveTotal = ref(0)
let listSequence = 0
const rescheduleVisible = ref(false)
const rescheduling = ref(false)
const changeForm = reactive({ startsAt: '', endsAt: '', location: '', onlineLink: '', reason: '' })
const stats = ref<any>({})
const query = reactive({ academic_year: '', stage: '', status: '', keyword: '' })
const years = ref<string[]>([])
const activeYear = ref('')
const createVisible = ref(false)
const creating = ref(false)
type EligibleStudent = { cycle_id: number; student_name: string; student_no: string; all_passed: boolean; awaiting_schedule: boolean }
const createCandidate = ref<EligibleStudent>()
const opening = ref(false)
let detailRequest = 0
onScopeDispose(() => { detailRequest++; listSequence++ })
const detail = ref<any | null>(null)
type SessionSeat = {
  id: number; student_name: string; student_no: string; is_retake: boolean; anonymous_code?: string
  acknowledged_at?: string; seat_status: string; seat_status_cn: string; result_status_cn?: string; seat_actions: string[]
}
const seats = computed<SessionSeat[]>(() => detail.value?.assignments || [])
const detailVisible = ref(false)
const createForm = reactive({
  academic_year: '', stage: 'MIDTERM', title: '',
  date: '' as any, startTime: '09:00', endTime: '12:00',
  location: '', online_link: '', capacity: 10, is_blind: false,
})

const STATUS_TYPE: Record<string, string> = {
  DRAFT: 'info', READY: 'warning', PUBLISHED: 'success', IN_PROGRESS: 'primary', FINISHED: 'info', CANCELLED: 'danger',
}

const STATUS_LABEL: Record<string, string> = {
  DRAFT: '草稿', READY: '待发布', PUBLISHED: '已发布', IN_PROGRESS: '进行中', FINISHED: '已结束', CANCELLED: '已取消',
}

const dates = ref<{ date: string; count: number }[]>([])
const day = ref('')
const sessionKeyword = ref('')
const loading = ref(false)
const failed = ref(false)
const dateCount = computed(() => dates.value.reduce((sum, d) => sum + d.count, 0))

async function load() {
  const sequence = ++listSequence
  loading.value = true
  failed.value = false
  try {
    const { data } = await defenseApi.adminList({
      ...query, session_date: day.value || undefined, include_dates: true, page: page.value, page_size: pageSize,
    })
    if (sequence !== listSequence) return
    dates.value = data.dates
    sessions.value = data.items
    total.value = data.total
    effectiveTotal.value = data.effective_total
  } catch {
    if (sequence !== listSequence) return
    dates.value = []
    sessions.value = []
    total.value = effectiveTotal.value = 0
    failed.value = true
  } finally {
    if (sequence === listSequence) loading.value = false
  }
}

function search() {
  query.keyword = sessionKeyword.value.trim()
  page.value = 1
  load()
}
function selectDate(value: string) {
  day.value = value
  search()
}
function changeYear() {
  selectDate('')
  deferralRows.value = []
  loadDeferrals()
}

async function loadStats() {
  const { statsApi } = await import('@/api/defense')
  const res = await statsApi.defenseStats()
  stats.value = res.data
}

function openCreate(candidate?: EligibleStudent) {
  createCandidate.value = candidate
  eligibilityVisible.value = false
  Object.assign(createForm, { academic_year: candidate ? eligibilityData.value.academic_year : query.academic_year || activeYear.value,
    stage: candidate ? 'FINAL' : 'MIDTERM', title: '', date: day.value, startTime: '09:00', endTime: '12:00', location: '', online_link: '', capacity: 10, is_blind: false })
  createVisible.value = true
}

async function create() {
  if (!createForm.date) { ElMessage.warning('请选择日期'); return }
  const date = typeof createForm.date === 'string' ? createForm.date : createForm.date.toISOString().slice(0, 10)
  if (creating.value) return
  creating.value = true
  try {
    const { data } = await defenseApi.create({
      academic_year: createForm.academic_year, stage: createForm.stage, title: createForm.title,
      starts_at: `${date}T${createForm.startTime}:00`, ends_at: `${date}T${createForm.endTime}:00`,
      location: createForm.location, online_link: createForm.online_link, capacity: createForm.capacity,
      is_blind: createForm.is_blind, candidate_cycle_id: createCandidate.value?.cycle_id,
    })
    ElMessage.success(createCandidate.value ? '草稿已创建，学生已排入，请安排评委' : '场次草稿已创建，请安排评委和学生')
    createVisible.value = false
    detailRequest++
    detail.value = data
    detailVisible.value = true
    query.academic_year = data.academic_year
    day.value = date
    query.stage = query.status = query.keyword = sessionKeyword.value = ''
    page.value = 1
    await Promise.all([load(), loadStats(), loadDeferrals()])
  } catch (error: any) {
    if (createCandidate.value && error?.response?.status === 409) {
      const id = createCandidate.value.cycle_id
      createVisible.value = false
      await openEligibility(id)
    }
  } finally { creating.value = false }
}

async function openDetail(s: any) {
  const current = ++detailRequest
  opening.value = true
  try {
    const res = await defenseApi.detail(s.id)
    if (current !== detailRequest || createVisible.value || eligibilityVisible.value || deferralVisible.value) return
    detail.value = res.data
    detailVisible.value = true
  } finally {
    if (current === detailRequest) opening.value = false
  }
}

const publishing = ref(false)
function blocking(check: any): string[] {
  return [...check.missing, ...check.conflicts.map((c: any) => `【${c.type_cn}】${c.detail}`)]
}

async function validate(s?: any) {
  const target = s || detail.value
  const { data } = await defenseApi.validate(target.id)
  const problems = blocking(data)
  const messages = [...problems, ...data.warnings]
  if (!messages.length) ElMessage.success('排期校验通过')
  else await ElMessageBox.alert(messages.join('；'), problems.length ? '发布条件未满足' : '排期提醒', { type: 'warning' })
}

async function publish(s?: any) {
  if (publishing.value) return
  publishing.value = true
  const id = (s || detail.value).id
  try {
    // 从列表直接发布也要先让管理员核对即时名单和提醒。
    const target = s ? (await defenseApi.detail(id)).data : detail.value
    const check = target.preflight
    if (!check?.pass) {
      if (!check) { ElMessage.warning('场次状态已变化，请查看最新安排'); await load(); return }
      detail.value = target
      detailVisible.value = true
      ElMessage.warning('请先处理场次详情中的发布问题')
      return
    }
    const summary = `《${target.title || target.stage_cn}》安排了 ${target.examiner_count} 位评委、${target.assignment_count} 名学生。`
    await ElMessageBox.confirm(`${summary}${check.warnings.join('。')} 确认发布并通知相关师生？`, '发布场次', { type: 'warning' })
    await defenseApi.publish(id, check.context_key)
    ElMessage.success('场次已发布')
    await refreshDetailAndList(id)
  } catch (error: any) {
    if (error?.response?.status === 409) await refreshDetailAndList(id)
  } finally { publishing.value = false }
}

async function startSession(s?: any) {
  const target = s || detail.value
  await ElMessageBox.confirm(`确认开始「${target.title || '场次#' + target.id}」? 开始后会通知全部学生与评委。`, '开始答辩', { type: 'warning' })
  await defenseApi.start(target.id)
  ElMessage.success('答辩已开始')
  refreshDetailAndList(target.id)
}

async function finishSession(s?: any) {
  const target = s || detail.value
  await ElMessageBox.confirm('确认结束该场次? 结束后不可再开始, 之后可汇总评分。', '结束答辩', { type: 'warning' })
  await defenseApi.finish(target.id)
  ElMessage.success('答辩已结束')
  refreshDetailAndList(target.id)
}

async function cancelSession(s: any) {
  const { value } = await ElMessageBox.prompt('取消原因', '取消场次', { inputPattern: /.+/, inputErrorMessage: '必填' })
  await defenseApi.cancel(s.id, value)
  ElMessage.success('已取消')
  refreshDetailAndList(s.id)
}

const picker = ref<'students' | 'retake' | 'examiner' | null>(null)
const keyword = ref('')
const candidatePage = ref(1)
const candidateSize = 8
const candidateTotal = ref(0)
type Candidate = { id: number; name: string; number: string; alreadyAdded: boolean; reason?: string }
const candidates = ref<Candidate[]>([])
const candidateLoading = ref(false)
const savingMembers = ref(false)
const selectedCycles = ref<number[]>([])
const selectedTeacher = ref<number | null>(null)
const examinerRole = ref('EXAMINER')
let candidateRequest = 0

const onlyEligible = ref(true)
const eligibilityTarget = ref<number>()
const draftId = ref<number>()
let eligibilityRequest = 0
onScopeDispose(() => { eligibilityRequest++; candidateRequest++ })
const eligibilityVisible = ref(false)
const eligibilityLoading = ref(false)
const eligibilityStage = ref('FINAL')
const eligibilityOnlyReady = ref(false)
const eligibilityData = ref<any>(null)
const candidate = computed<EligibleStudent | undefined>(() => eligibilityTarget.value ? eligibilityData.value?.items[0] : undefined)

type EligibilityRow = EligibleStudent & { checks: Record<string, string | boolean>; already_scheduled: boolean }
const filteredEligibility = computed<EligibilityRow[]>(() => {
  const items = eligibilityData.value?.items || []
  if (!eligibilityOnlyReady.value) return items
  return items.filter((it: any) => it.all_passed && !it.already_scheduled)
})

async function openEligibility(cycleId?: number) {
  eligibilityTarget.value = cycleId
  eligibilityOnlyReady.value = false
  eligibilityVisible.value = true
  eligibilityStage.value = cycleId ? 'FINAL' : query.stage || 'FINAL'
  await loadEligibility()
}

async function loadEligibility() {
  const request = ++eligibilityRequest
  eligibilityData.value = null
  draftId.value = undefined
  eligibilityLoading.value = true
  try {
    const res = await defenseApi.eligibilityCheck({
      academic_year: eligibilityTarget.value ? undefined : query.academic_year || activeYear.value || undefined,
      stage: eligibilityStage.value, cycle_id: eligibilityTarget.value,
    })
    if (request !== eligibilityRequest || !eligibilityVisible.value) return
    eligibilityData.value = res.data
    draftId.value = res.data?.drafts?.[0]?.id
  } catch { /* 已提示 */ }
  finally { if (request === eligibilityRequest) eligibilityLoading.value = false }
}

async function enrollCandidate() {
  const id = draftId.value
  const row = candidate.value
  if (!id || !row?.awaiting_schedule || !row.all_passed || savingMembers.value) return
  savingMembers.value = true
  try {
    await defenseApi.addAssignments(id, [row.cycle_id], 'handoff')
    ElMessage.success('已排入草稿，核对名单并发布后学生才会收到通知')
    eligibilityVisible.value = false
    query.academic_year = eligibilityData.value.academic_year
    page.value = 1
    await Promise.all([openDetail({ id }), load(), loadStats()])
  } catch {
    if (eligibilityVisible.value) await loadEligibility()
  } finally { savingMembers.value = false }
}

const deferralVisible = ref(false)
const deferralLoading = ref(false)
const deferralRows = ref<any[]>([])
const pendingDeferralCount = computed(() => deferralRows.value.filter((r) => r.status === 'PENDING_ADMIN').length)

let deferralRequest = 0
async function loadDeferrals() {
  const sequence = ++deferralRequest
  deferralLoading.value = true
  try {
    const res = await deferralApi.adminList({ academic_year: query.academic_year || activeYear.value || undefined })
    if (sequence === deferralRequest) deferralRows.value = res.data || []
  } catch { /* 已提示 */ }
  finally { if (sequence === deferralRequest) deferralLoading.value = false }
}

async function openDeferralDrawer() {
  deferralVisible.value = true
  await loadDeferrals()
}

async function approveDeferral(row: any) {
  const { value } = await ElMessageBox.prompt('教务审批意见（可选，批准后原席位将自动延期并进入二辩池）', '批准缓答辩', {
    confirmButtonText: '确认批准', cancelButtonText: '取消', inputValue: '情况属实，同意延期参加二辩',
  })
  const res: any = await deferralApi.adminApprove(row.id, value || '')
  ElMessage.success(res.message || '已批准缓答辩申请')
  await Promise.all([loadDeferrals(), load(), loadStats()])
}

async function rejectDeferral(row: any) {
  const { value } = await ElMessageBox.prompt('请填写驳回原因（必填）', '驳回缓答辩', {
    inputPattern: /\S+/, inputErrorMessage: '驳回原因必填', confirmButtonText: '确认驳回', cancelButtonText: '取消',
  })
  await deferralApi.adminReject(row.id, value)
  ElMessage.success('已驳回缓答辩申请')
  await loadDeferrals()
}

const DEFERRAL_TAG: Record<string, string> = {
  PENDING_TEACHER: 'info', PENDING_ADMIN: 'warning', APPROVED: 'success', REJECTED: 'danger', CANCELLED: 'info',
}

async function loadCandidates() {
  const mode = picker.value
  if (!mode || !detail.value) return
  const request = ++candidateRequest
  const session = detail.value
  const paging = { page: candidatePage.value, page_size: candidateSize }
  candidateLoading.value = true
  candidates.value = []
  try {
    if (mode === 'retake') {
      const res = await defenseApi.retakeCandidates({ academic_year: session.academic_year, stage: session.stage })
      if (request !== candidateRequest) return
      const kw = keyword.value.trim().toLowerCase()
      const allItems = (res.data?.items || []).filter((row: any) =>
        !kw || String(row.student_name || '').toLowerCase().includes(kw) || String(row.student_no || '').toLowerCase().includes(kw)
      )
      candidateTotal.value = allItems.length
      candidates.value = allItems.map((row: any) => ({
        id: row.cycle_id,
        name: row.student_name,
        number: row.student_no,
        reason: row.reason,
        alreadyAdded: session.assignments.some((a: any) => a.cycle_id === row.cycle_id),
      }))
      return
    }
    if (mode === 'students' && onlyEligible.value) {
      const res = await defenseApi.eligibilityCheck({ academic_year: session.academic_year, stage: session.stage })
      if (request !== candidateRequest) return
      const kw = keyword.value.trim().toLowerCase()
      const allItems = (res.data?.items || []).filter((row: any) =>
        row.all_passed && !row.already_scheduled && (
          !kw || String(row.student_name || '').toLowerCase().includes(kw) || String(row.student_no || '').toLowerCase().includes(kw)
        )
      )
      candidateTotal.value = allItems.length
      candidates.value = allItems.map((row: any) => ({
        id: row.cycle_id,
        name: row.student_name,
        number: row.student_no,
        reason: '资格全绿',
        alreadyAdded: session.assignments.some((a: any) => a.cycle_id === row.cycle_id),
      }))
      return
    }
    const res = mode === 'students'
      ? await progressApi.adminList({ ...paging, academic_year: session.academic_year, active_cycles_only: true, student: keyword.value.trim() })
      : await userAdminApi.list('TEACHER', { ...paging, status: 1, keyword: keyword.value.trim() })
    if (request !== candidateRequest) return
    candidateTotal.value = res.data.total
    candidates.value = res.data.items.map((row: any) => mode === 'students'
      ? { id: row.cycle_id, name: row.student_name, number: row.student_no, alreadyAdded: session.assignments.some((a: any) => a.cycle_id === row.cycle_id) }
      : { id: row.profile_id, name: row.real_name, number: row.teacher_no, alreadyAdded: session.examiners.some((e: any) => e.teacher_id === row.profile_id) })
  } finally {
    if (request === candidateRequest) candidateLoading.value = false
  }
}

function openPicker(mode: 'students' | 'retake' | 'examiner') {
  picker.value = mode
  onlyEligible.value = true
  keyword.value = ''
  candidatePage.value = 1
  candidateTotal.value = 0
  selectedCycles.value = []
  selectedTeacher.value = null
  examinerRole.value = detail.value.examiners.some((e: any) => e.role === 'CHAIR') ? 'EXAMINER' : 'CHAIR'
  loadCandidates()
}

function searchCandidates() {
  candidatePage.value = 1
  loadCandidates()
}

async function saveMembers() {
  if (savingMembers.value) return
  const mode = picker.value
  const sessionId = detail.value.id
  savingMembers.value = true
  try {
    if ((mode === 'students' || mode === 'retake') && selectedCycles.value.length) {
      const source = mode === 'retake' ? 'retake' : onlyEligible.value ? 'qualified' : 'manual'
      await defenseApi.addAssignments(sessionId, selectedCycles.value, source)
      ElMessage.success(mode === 'retake' ? '二辩候选学生已排入场次' : '学生已排入场次')
    } else if (mode === 'examiner' && selectedTeacher.value) {
      await defenseApi.addExaminer(sessionId, { teacher_id: selectedTeacher.value, examiner_role: examinerRole.value })
      ElMessage.success('评委已加入场次')
    } else return
    picker.value = null
    await refreshDetailAndList(sessionId)
  } finally {
    savingMembers.value = false
  }
}

async function removeExaminer(ex: any) {
  await ElMessageBox.confirm(`确认移除评委「${ex.teacher_name}」？`, '移除评委')
  await defenseApi.removeExaminer(detail.value.id, ex.id)
  refreshDetailAndList(detail.value.id)
}

async function markSeat(a: any, status: string) {
  let remark
  if (status === 'POSTPONED' || status === 'ABSENT') {
    const r = await ElMessageBox.prompt('原因(延期/缺席必填)', '标记', { inputPattern: /.+/, inputErrorMessage: '必填' })
    remark = r.value
  }
  await defenseApi.setSeat(a.id, { seat_status: status, remark })
  refreshDetailAndList(detail.value.id)
}

function openReschedule() {
  changeForm.startsAt = detail.value.starts_at
  changeForm.endsAt = detail.value.ends_at
  changeForm.location = detail.value.location || ''
  changeForm.onlineLink = detail.value.online_link || ''
  changeForm.reason = ''
  rescheduleVisible.value = true
}

async function reschedule() {
  if (!changeForm.startsAt || !changeForm.endsAt || changeForm.startsAt >= changeForm.endsAt) {
    ElMessage.warning('请填写开始和结束时间，结束时间须晚于开始时间')
    return
  }
  const s = detail.value
  if (s.starts_at === changeForm.startsAt && s.ends_at === changeForm.endsAt &&
      (s.location || '') === changeForm.location.trim() && (s.online_link || '') === changeForm.onlineLink.trim()) {
    ElMessage.info('请先修改时间、地点或线上链接')
    return
  }
  if (!changeForm.reason.trim()) {
    ElMessage.warning('请填写改期原因')
    return
  }
  rescheduling.value = true
  try {
    await defenseApi.patch(s.id, {
      starts_at: changeForm.startsAt, ends_at: changeForm.endsAt,
      location: changeForm.location.trim(), online_link: changeForm.onlineLink.trim(),
      revision: s.revision, change_reason: changeForm.reason.trim(),
    })
    rescheduleVisible.value = false
    ElMessage.success('已改期并通知')
    await refreshDetailAndList(s.id)
  } finally {
    rescheduling.value = false
  }
}

async function refreshDetailAndList(id: number) {
  if (detailVisible.value && detail.value?.id === id) {
    const current = ++detailRequest
    const res = await defenseApi.detail(id)
    if (current === detailRequest && detail.value?.id === id) detail.value = res.data
  }
  await Promise.all([load(), loadStats()])
}

const scheduleBusy = () => publishing.value || opening.value || creating.value || createVisible.value || detailVisible.value ||
  eligibilityVisible.value || deferralVisible.value || rescheduleVisible.value || savingMembers.value
useReviewTarget(scheduleBusy, row => { void openDetail(row) })
useReviewTarget(scheduleBusy, row => { void openEligibility(row.id) }, undefined, 'candidate')
useWorkflowRefresh(() => Promise.all([load(), loadStats(), loadDeferrals()]), scheduleBusy)
onMounted(async () => {
  const { data } = await academicYearApi.list()
  years.value = data.years
  activeYear.value = data.active_year
  if (!query.academic_year) query.academic_year = data.active_year
  await Promise.all([load(), loadStats(), loadDeferrals()])
  if (!scheduleBusy()) createFromHome(openCreate)
})
</script>

<template>
  <div class="page-wrap">
    <header class="workspace-heading has-actions">
      <div>
        <h1>答辩排期</h1>
        <p>{{ query.academic_year }} 学年 · {{ dates.length }} 个答辩日，{{ dateCount }} 个场次</p>
      </div>
      <div class="workspace-actions">
        <el-badge :value="pendingDeferralCount" :hidden="!pendingDeferralCount">
          <el-button size="large" @click="openDeferralDrawer">缓答辩审批</el-button>
        </el-badge>
        <el-button @click="openEligibility()">资格审查</el-button>
        <el-button type="primary" :icon="Plus" @click="openCreate()">新建场次</el-button>
      </div>
    </header>

    <div class="record-tools">
      <el-select v-model="query.academic_year" aria-label="学年" @change="changeYear">
        <el-option v-for="year in years" :key="year" :label="year" :value="year" />
      </el-select>
      <el-select v-model="query.stage" placeholder="全部阶段" aria-label="答辩阶段" clearable @change="search">
        <el-option label="开题答辩" value="OPENING" /><el-option label="中期答辩" value="MIDTERM" /><el-option label="终期答辩" value="FINAL" />
      </el-select>
      <el-select v-model="query.status" placeholder="全部状态" aria-label="场次状态" clearable @change="search">
        <el-option v-for="(cn, k) in STATUS_LABEL" :key="k" :label="cn" :value="k" />
      </el-select>
      <el-input v-model="sessionKeyword" aria-label="场次名称或地点" placeholder="场次名称或地点" :prefix-icon="Search" clearable @keyup.enter="search" @clear="search" />
      <el-button @click="search">查询</el-button>
    </div>

    <SessionCalendar :dates="dates" :selected="day" @select="selectDate" />

    <div class="schedule-layout">
      <section v-loading="loading" class="table-card agenda">
        <div class="agenda-head">
          <h2>{{ day || '全部日期' }}</h2>
          <span>{{ total }} 个场次 · {{ effectiveTotal }} 个有效</span>
          <el-button v-if="day" link type="primary" @click="selectDate('')">清除日期</el-button>
        </div>
        <el-empty v-if="!sessions.length && !loading" :description="failed ? '场次加载失败' : '当前条件下暂无场次'">
          <el-button v-if="failed" @click="load">重新加载</el-button>
          <el-button v-else-if="day" @click="selectDate('')">查看全部日期</el-button>
        </el-empty>
        <article v-for="s in sessions" :key="s.id" class="session-item" :data-status="s.status">
          <div class="s-date">
            <small v-if="!day">{{ s.starts_at.slice(5, 10) }}</small>
            <strong>{{ s.starts_at.slice(11, 16) }}</strong>
            <small>{{ s.ends_at.slice(0, 10) !== s.starts_at.slice(0, 10) ? s.ends_at.slice(5, 10) + ' ' : '' }}{{ s.ends_at.slice(11, 16) }}</small>
          </div>
          <div class="s-main">
            <button class="s-title" type="button" @click="openDetail(s)">{{ s.title || s.stage_cn }}</button>
            <div class="s-meta"><el-icon><Location /></el-icon>{{ s.is_online ? '线上答辩' : s.location || '未定地点' }}
              <span>{{ s.stage_cn }}</span>
              <el-tag v-if="s.is_blind" size="small" type="warning">匿名盲审</el-tag>
            </div>
            <div class="s-meta">评委 {{ s.examiner_count }} 人 · 学生 {{ s.assignment_count }}/{{ s.capacity }}
              <span v-if="['PUBLISHED', 'IN_PROGRESS'].includes(s.status)">已确认 {{ s.acknowledged_count }} 人，待确认 {{ s.pending_ack_count }} 人</span>
              <span v-if="s.changes?.length" class="changed">已改期 {{ s.changes.length }} 次</span>
            </div>
          </div>
          <el-tag :type="(STATUS_TYPE[s.status] as any)">{{ s.status_cn }}</el-tag>
          <div class="session-actions">
            <el-button size="small" link type="primary" @click="openDetail(s)">查看</el-button>
            <el-button size="small" link @click="validate(s)">校验</el-button>
            <el-button v-if="s.allowed_actions.includes('publish')" size="small" plain type="primary" @click="publish(s)">发布</el-button>
            <el-button v-if="s.status === 'PUBLISHED'" size="small" plain type="success" @click="startSession(s)">开始</el-button>
            <el-button v-if="s.status === 'IN_PROGRESS'" size="small" plain @click="finishSession(s)">结束</el-button>
          </div>
        </article>
        <el-pagination v-if="total > pageSize" v-model:current-page="page" :page-size="pageSize" :total="total"
                       layout="prev, pager, next" :pager-count="5" @current-change="load" />
      </section>

      <aside>
        <section class="table-card overview">
          <h2>全校概览 <small>全部学年</small></h2>
          <div class="overview-count"><b>{{ stats.assigned_total ?? '—' }}</b> 已排席位 <el-icon><Calendar /></el-icon></div>
          <dl>
            <div><dt>待评审席位</dt><dd>{{ stats.pending_review ?? '—' }}</dd></div>
            <div><dt>未分配评委的已发布及进行中场次</dt><dd>{{ stats.sessions_no_examiner ?? '—' }}</dd></div>
            <div><dt>延期人数</dt><dd>{{ stats.postponed ?? '—' }}</dd></div>
            <div><dt>归档完成率</dt><dd>{{ stats.archive_rate == null ? '—' : stats.archive_rate + '%' }}</dd></div>
          </dl>
        </section>
        <section class="table-card next-actions">
          <h2>排期与复核</h2>
          <button @click="openDeferralDrawer"><el-icon><Clock /></el-icon>缓答辩审批 <span v-if="pendingDeferralCount">{{ pendingDeferralCount }} 项待审</span><el-icon><ArrowRight /></el-icon></button>
          <button @click="openEligibility()"><el-icon><User /></el-icon>核对学生资格<el-icon><ArrowRight /></el-icon></button>
          <router-link to="/admin/score-review"><el-icon><DocumentChecked /></el-icon>成绩复核<el-icon><ArrowRight /></el-icon></router-link>
        </section>
      </aside>
    </div>

    <!-- 场次详情抽屉 -->
    <el-drawer v-model="detailVisible" size="min(920px, 100vw)" :title="detail?.title || '场次详情'">
      <template v-if="detail">
        <div class="drawer-meta">
          <el-tag>{{ detail.stage_cn }}</el-tag>
          <el-tag v-if="detail.is_blind" type="warning" effect="dark">匿名盲审</el-tag>
          <el-tag :type="(STATUS_TYPE[detail.status] as any)">{{ detail.status_cn }}</el-tag>
          <span>{{ detail.starts_at?.replace('T', ' ').slice(0, 16) }} ~ {{ detail.ends_at?.replace('T', ' ').slice(0, 16) }}</span>
          <span>{{ detail.is_online ? '线上' : detail.location }}</span>
        </div>
        <div v-if="detail.online_link">线上链接：<el-link type="primary" :href="detail.online_link">{{ detail.online_link }}</el-link></div>

        <el-alert v-if="detail.preflight" style="margin-top:12px" :closable="false" show-icon
                  :type="detail.preflight.pass ? (detail.preflight.warnings.length ? 'warning' : 'success') : 'error'"
                  :title="detail.preflight.pass ? '已自动核对排期和评委安排' : '发布前还需处理'">
          <div v-for="(message, i) in [...blocking(detail.preflight), ...detail.preflight.warnings]" :key="i">{{ message }}</div>
        </el-alert>
        <div class="block-title">评委（{{ detail.examiners?.length || 0 }}）</div>
        <div class="member-rows">
          <span v-for="e in detail.examiners" :key="e.teacher_id" class="ex-item">
            <el-tag effect="plain">{{ e.teacher_name }}（{{ e.role_cn }}）</el-tag>
            <el-button v-if="e.removable" size="small" text type="danger" @click="removeExaminer(e)">移除</el-button>
          </span>
          <span v-if="!detail.examiners?.length" class="muted">未分配评委</span>
        </div>

        <div class="block-title">学生（{{ detail.assignments?.length || 0 }}/{{ detail.capacity }}）</div>
        <RecordTable label="答辩学生与席位" :rows="seats" row-key="id" empty="尚未排入学生"
          :columns="[
            { field: 'name', label: '姓名', width: '19%', placement: 'title' },
            { field: 'topic_title', label: '课题' },
            { field: 'ack', label: '安排确认', width: '14%' },
            { field: 'seat', label: '席位', width: '11%', placement: 'status' },
            { field: 'result', label: '结论', width: '12%' },
            { field: 'actions', label: '操作', width: '17%', placement: 'actions' },
          ]">
          <template #name="{ row }">
            {{ row.student_name }}
            <el-tag v-if="row.is_retake" size="small" type="warning" effect="plain" style="margin-left: 4px">二辩</el-tag>
            <small>{{ row.student_no }}</small>
            <small v-if="detail.is_blind">盲审编号 {{ row.anonymous_code }}</small>
          </template>
          <template #ack="{ row }">
            <template v-if="['PUBLISHED', 'IN_PROGRESS', 'FINISHED'].includes(detail.status)">
              <span v-if="row.acknowledged_at">{{ row.acknowledged_at.replace('T', ' ').slice(5, 16) }}</span>
              <span v-else>{{ row.seat_status === 'SCHEDULED' && detail.status !== 'FINISHED' ? '待确认' : '—' }}</span>
            </template>
            <span v-else>—</span>
          </template>
          <template #seat="{ row }">
            <el-tag size="small">{{ row.seat_status_cn }}</el-tag>
          </template>
          <template #result="{ row }">
            {{ row.result_status_cn || '—' }}
          </template>
          <template #actions="{ row }">
            <el-button v-if="['IN_PROGRESS', 'FINISHED'].includes(detail.status) && row.seat_actions.includes('attend')" size="small" text type="success" @click="markSeat(row, 'ATTENDED')">到场</el-button>
            <el-button v-if="detail.status === 'FINISHED' && row.seat_actions.includes('absent')" size="small" text type="danger" @click="markSeat(row, 'ABSENT')">缺席</el-button>
            <el-button v-if="['PUBLISHED', 'IN_PROGRESS', 'FINISHED'].includes(detail.status) && row.seat_actions.includes('postpone')" size="small" text type="warning" @click="markSeat(row, 'POSTPONED')">延期</el-button>
            <el-button v-if="['PUBLISHED', 'IN_PROGRESS', 'FINISHED'].includes(detail.status) && row.seat_actions.includes('reset')" size="small" text @click="markSeat(row, 'SCHEDULED')">恢复排期</el-button>
          </template>
        </RecordTable>

        <div v-if="detail.changes?.length" class="block-title">改期记录</div>
        <el-timeline v-if="detail.changes?.length">
          <el-timeline-item v-for="(c, i) in detail.changes" :key="i"
                            :timestamp="c.after_starts_at?.replace('T', ' ').slice(0, 16)">
            调整前 {{ c.before_starts_at?.replace('T', ' ').slice(0, 16) }} → 原因: {{ c.reason }}
          </el-timeline-item>
        </el-timeline>

        <div class="drawer-actions">
          <el-button v-if="detail.status === 'DRAFT'" @click="refreshDetailAndList(detail.id)">重新核对</el-button>
          <el-button v-else @click="validate()">校验冲突</el-button>
          <el-button v-if="detail.roster_editable" @click="openPicker('examiner')">添加评委</el-button>
          <el-button v-if="detail.roster_editable" :disabled="detail.assignment_count >= detail.capacity" @click="openPicker('students')">排入学生</el-button>
          <el-button v-if="detail.roster_editable" plain type="warning" :disabled="detail.assignment_count >= detail.capacity" @click="openPicker('retake')">导入二辩候选</el-button>
          <el-button v-if="detail.status === 'PUBLISHED'" type="warning" @click="openReschedule">改期</el-button>
          <el-button v-if="detail.allowed_actions.includes('publish')" type="primary" :disabled="!detail.preflight?.pass" :loading="publishing" @click="publish()">发布场次</el-button>
          <el-button v-if="detail.status === 'PUBLISHED'" type="success" @click="startSession()">开始答辩</el-button>
          <el-button v-if="detail.status === 'IN_PROGRESS'" @click="finishSession()">结束答辩</el-button>
          <el-button v-if="detail.allowed_actions.includes('cancel')" type="danger" plain @click="cancelSession(detail)">取消场次</el-button>
        </div>
      </template>
    </el-drawer>

    <el-dialog :model-value="!!picker" :title="picker === 'students' ? '排入学生' : picker === 'retake' ? '导入二辩 / 延期候选学生' : '添加评委'"
               width="min(500px, 94vw)" @close="picker = null">
      <div class="person-search">
        <el-input v-model="keyword" clearable :placeholder="picker === 'examiner' ? '输入姓名或工号' : '输入姓名或学号'"
                  @keyup.enter="searchCandidates" @clear="searchCandidates" />
        <el-button @click="searchCandidates">查询</el-button>
      </div>
      <div v-if="picker === 'students'" style="margin-top: 8px">
        <el-checkbox v-model="onlyEligible" @change="selectedCycles = []; searchCandidates()">仅显示资格审查全绿且未排期的学生</el-checkbox>
        <div v-if="!onlyEligible" class="muted">已显示全部在读学生，请人工核对资格。已有有效席位的学生无法重复排入。</div>
      </div>
      <div v-loading="candidateLoading" class="person-list">
        <label v-for="person in candidates" :key="person.id || person.number" class="person-option">
          <input v-if="picker === 'students' || picker === 'retake'" v-model="selectedCycles" type="checkbox" :value="person.id"
                 :disabled="!person.id || person.alreadyAdded || (!selectedCycles.includes(person.id) && selectedCycles.length >= detail.capacity - detail.assignment_count)" />
          <input v-else v-model="selectedTeacher" type="radio" :value="person.id" :disabled="!person.id || person.alreadyAdded" />
          <span>{{ person.name }}（{{ person.number }}）</span>
          <el-tag v-if="person.reason" size="small" type="warning" effect="plain" style="margin-left: 4px">{{ person.reason }}</el-tag>
          <small v-if="person.alreadyAdded">已加入</small>
        </label>
        <el-empty v-if="!candidateLoading && !candidates.length" :description="picker === 'retake' ? '当前阶段暂无待二辩/延期候选学生' : '未找到匹配人员'" :image-size="42" />
      </div>
      <el-pagination v-if="picker !== 'retake' && !(picker === 'students' && onlyEligible) && candidateTotal > candidateSize" v-model:current-page="candidatePage" :page-size="candidateSize"
                     :total="candidateTotal" layout="prev, pager, next" :pager-count="5" @current-change="loadCandidates" />
      <div v-if="picker === 'examiner' && detail" class="role-select">
        <span>评委角色</span>
        <el-select v-model="examinerRole" aria-label="评委角色" style="width: 150px">
          <el-option label="主席" value="CHAIR" :disabled="detail.examiners.some((e: any) => e.role === 'CHAIR')" />
          <el-option label="评委" value="EXAMINER" /><el-option label="评阅人" value="REVIEWER" />
        </el-select>
      </div>
      <template #footer>
        <el-button @click="picker = null">取消</el-button>
        <el-button type="primary" :loading="savingMembers"
                   :disabled="picker === 'examiner' ? !selectedTeacher : !selectedCycles.length"
                   @click="saveMembers">{{ picker === 'examiner' ? '确认添加' : '确认排入' }}</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="rescheduleVisible" title="答辩改期" width="min(520px, 94vw)">
      <el-form label-position="top">
        <el-form-item label="开始时间">
          <el-date-picker v-model="changeForm.startsAt" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" />
        </el-form-item>
        <el-form-item label="结束时间">
          <el-date-picker v-model="changeForm.endsAt" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" />
        </el-form-item>
        <el-form-item label="地点"><el-input v-model="changeForm.location" maxlength="255" /></el-form-item>
        <el-form-item label="线上链接"><el-input v-model="changeForm.onlineLink" maxlength="512" /></el-form-item>
        <el-form-item label="改期原因"><el-input v-model="changeForm.reason" type="textarea" maxlength="500" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="rescheduleVisible = false">取消</el-button>
        <el-button type="primary" :loading="rescheduling" @click="reschedule">保存并通知</el-button>
      </template>
    </el-dialog>
    <el-dialog v-model="createVisible" title="新建答辩场次" width="min(520px, 94vw)">
      <el-form label-position="top">
        <el-alert v-if="createCandidate" :closable="false" type="info" class="enroll-notice"
                  :title="`将同时排入 ${createCandidate.student_name}（${createCandidate.student_no}），发布后通知学生。`" />
        <el-form-item label="学年"><el-input v-model="createForm.academic_year" :disabled="!!createCandidate" style="width: 200px" /></el-form-item>
        <el-form-item label="阶段">
          <el-select v-model="createForm.stage" :disabled="!!createCandidate" style="width: 200px">
            <el-option label="开题答辩" value="OPENING" /><el-option label="中期答辩" value="MIDTERM" /><el-option label="终期答辩" value="FINAL" />
          </el-select>
        </el-form-item>
        <el-form-item label="场次名称"><el-input v-model="createForm.title" placeholder="如: 中期答辩第2场" /></el-form-item>
        <el-form-item label="日期"><el-date-picker v-model="createForm.date" type="date" value-format="YYYY-MM-DD" /></el-form-item>
        <el-form-item label="时间">
          <el-time-select v-model="createForm.startTime" start="08:00" step="00:30" end="20:00" style="flex: 1; min-width: 0" />
          <span style="margin: 0 8px">至</span>
          <el-time-select v-model="createForm.endTime" :start="createForm.startTime" step="00:30" end="22:00" style="flex: 1; min-width: 0" />
        </el-form-item>
        <el-form-item label="地点"><el-input v-model="createForm.location" placeholder="线下教室; 线上场留空并填链接" /></el-form-item>
        <el-form-item label="线上链接"><el-input v-model="createForm.online_link" placeholder="可选" /></el-form-item>
        <el-form-item label="容量"><el-input-number v-model="createForm.capacity" :min="1" :max="200" /></el-form-item>
        <el-form-item label="盲审模式">
          <el-switch v-model="createForm.is_blind" active-text="匿名交叉盲审" inactive-text="实名答辩" />
          <div class="muted">开启后系统自动生成盲审编号并强制直属导师回避，评委端全程脱敏学生与导师身份及文件名</div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="create">{{ createCandidate ? '创建草稿并排入' : '创建草稿' }}</el-button>
      </template>
    </el-dialog>

    <!-- 答辩资格审查抽屉 -->
    <el-drawer v-model="eligibilityVisible" :before-close="(done: () => void) => { if (!savingMembers) done() }" size="min(960px, 100vw)" :title="`答辩资格审查（${eligibilityData?.academic_year || query.academic_year || activeYear}）`">
      <div class="elig-toolbar">
        <el-select v-model="eligibilityStage" :disabled="!!eligibilityTarget" style="width: 130px" @change="loadEligibility">
          <el-option label="开题答辩" value="OPENING" />
          <el-option label="中期答辩" value="MIDTERM" />
          <el-option label="终期答辩" value="FINAL" />
        </el-select>
        <el-checkbox v-if="!eligibilityTarget" v-model="eligibilityOnlyReady">仅看资格全绿且未排期</el-checkbox>
        <el-button :disabled="savingMembers" @click="loadEligibility">刷新</el-button>
        <div v-if="eligibilityData?.summary" class="muted" style="margin-left:auto">
          共 {{ eligibilityData.summary.total }} 人 · 达标 <b>{{ eligibilityData.summary.passed }}</b> 人 · 未排期达标 <b>{{ eligibilityData.summary.unscheduled_passed }}</b> 人 · 已排期 {{ eligibilityData.summary.already_scheduled }} 人
        </div>
      </div>
      <div v-loading="eligibilityLoading">
        <section v-if="candidate" class="enroll-notice">
          <el-alert v-if="!candidate.awaiting_schedule" type="info" :closable="false" title="排期或材料状态已变化，这条待办无需再次处理。" />
          <el-alert v-else-if="!candidate.all_passed" type="warning" :closable="false" title="资格尚未达标，请先核对下方标红项目。" />
          <template v-else>
            <div class="muted">{{ candidate.student_name }}（{{ candidate.student_no }}）符合终期答辩条件。排入草稿后，发布时再通知学生。</div>
            <div class="enroll-actions">
              <template v-if="eligibilityData.drafts?.length">
                <el-select v-model="draftId" aria-label="可用终期草稿" :disabled="savingMembers" style="flex: 1; min-width: min(270px, 100%)">
                  <el-option v-for="draft in eligibilityData.drafts" :key="draft.id" :value="draft.id"
                    :label="`${draft.starts_at.slice(0, 16).replace('T', ' ')} · ${draft.title} · ${draft.location} · 余 ${draft.remaining} 位`" />
                </el-select>
                <el-button type="primary" :loading="savingMembers" @click="enrollCandidate">排入草稿</el-button>
              </template>
              <span v-else class="muted">暂无符合条件的终期草稿</span>
              <el-button :type="eligibilityData.drafts?.length ? 'default' : 'primary'" :disabled="savingMembers" @click="openCreate(candidate)">新建终期场次</el-button>
            </div>
          </template>
        </section>
        <el-empty v-if="!filteredEligibility.length && !eligibilityLoading" :description="eligibilityTarget ? '该生已不在当前流程，请返回待办查看最新状态' : '暂无符合条件的学生记录'" />
        <RecordTable v-else-if="filteredEligibility.length" label="学生资格审查" :rows="filteredEligibility" row-key="cycle_id"
          :columns="[
            { field: 'name', label: '学生', width: '13%', placement: 'title' },
            { field: 'topic_title', label: '课题' },
            { field: 'book', label: '任务书', width: '12%' },
            { field: 'guidance', label: '指导次数', width: '12%' },
            { field: 'stage', label: '前置阶段', width: '15%' },
            { field: 'check', label: '查重率', width: '13%' },
            { field: 'result', label: '综合结论', width: '12%', placement: 'status' },
          ]">
          <template #name="{ row }">
            <strong>{{ row.student_name }}</strong>
            <div class="muted">{{ row.student_no }}</div>
          </template>
          <template #book="{ row }">
            <el-tag size="small" :type="row.checks.task_book_ok ? 'success' : 'danger'" effect="plain">{{ row.checks.task_book_detail }}</el-tag>
          </template>
          <template #guidance="{ row }">
            <el-tag size="small" :type="row.checks.guidance_ok ? 'success' : 'danger'" effect="plain">{{ row.checks.guidance_detail }}</el-tag>
          </template>
          <template #stage="{ row }">
            <el-tag size="small" :type="row.checks.stage_reports_ok ? 'success' : 'danger'" effect="plain">{{ row.checks.stage_reports_detail }}</el-tag>
          </template>
          <template #check="{ row }">
            <el-tag size="small" :type="row.checks.plagiarism_ok ? 'success' : 'danger'" effect="plain">{{ row.checks.plagiarism_detail }}</el-tag>
          </template>
          <template #result="{ row }">
            <el-tag v-if="row.already_scheduled" size="small" type="info">已排期</el-tag>
            <el-tag v-else-if="row.all_passed" size="small" type="success">具备资格</el-tag>
            <el-tag v-else size="small" type="danger">未达标</el-tag>
          </template>
        </RecordTable>
      </div>
    </el-drawer>

    <!-- 缓/延期答辩教务终审抽屉 -->
    <el-drawer v-model="deferralVisible" size="min(860px, 100vw)" title="缓 / 延期答辩申请（教务终审）">
      <div v-loading="deferralLoading">
        <el-empty v-if="!deferralRows.length" description="暂无缓答辩申请记录" />
        <RecordTable v-else label="缓答辩申请" :rows="deferralRows" row-key="id"
          :columns="[
            { field: 'name', label: '学生', width: '13%', placement: 'title' },
            { field: 'stage_cn', label: '阶段', width: '10%' },
            { field: 'reason', label: '申请理由' },
            { field: 'teacher', label: '导师初审', width: '18%' },
            { field: 'status', label: '状态', width: '14%', placement: 'status' },
            { field: 'actions', label: '操作', width: '17%', placement: 'actions' },
          ]">
          <template #name="{ row }">
            <strong>{{ row.student_name }}</strong>
            <div class="muted">{{ row.student_no }}</div>
          </template>
          <template #teacher="{ row }">
            <div>{{ row.teacher_name }}</div>
            <div v-if="row.teacher_comment" class="muted">{{ row.teacher_comment }}</div>
          </template>
          <template #status="{ row }">
            <el-tag size="small" :type="(DEFERRAL_TAG[row.status] as any) || 'info'">{{ row.status_cn }}</el-tag>
          </template>
          <template #actions="{ row }">
            <template v-if="row.status === 'PENDING_ADMIN'">
              <el-button size="small" type="success" text @click="approveDeferral(row)">批准</el-button>
              <el-button size="small" type="danger" text @click="rejectDeferral(row)">驳回</el-button>
            </template>
            <span v-else class="muted">{{ row.admin_comment || '—' }}</span>
          </template>
        </RecordTable>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.enroll-notice { margin: 12px 0 16px; }
.enroll-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-top: 10px; }
.enroll-actions .el-button { margin-left: 0; }

.schedule-layout { display: grid; grid-template-columns: minmax(0, 1fr) minmax(260px, 29%); align-items: start; gap: 20px; }
.schedule-layout .table-card { margin: 0; min-width: 0; }
.schedule-layout h2 { margin: 0; font-size: 17px; line-height: 26px; }
.agenda-head, .s-meta, .session-item, .session-actions { display: flex; align-items: center; }
.agenda-head { gap: 12px; flex-wrap: wrap; border-bottom: 1px solid var(--gx-border); padding-bottom: 15px; }
.agenda-head span, h2 small { font-size: 13px; color: var(--gx-text-sub); font-weight: 400; }
.agenda-head .el-button { margin-left: auto; }
.session-item { --accent: var(--gx-apricot); gap: 16px; padding: 25px 0; }
.session-item + .session-item { border-top: 1px solid var(--gx-border); }
.session-item:last-child { padding-bottom: 6px; }
.session-item[data-status="PUBLISHED"] { --accent: var(--gx-iris); }
.session-item[data-status="IN_PROGRESS"] { --accent: var(--gx-mint); }
.session-item:is([data-status="FINISHED"], [data-status="CANCELLED"]) { --accent: var(--gx-border-strong); }
.s-date { display: grid; gap: 5px; font-family: var(--gx-mono); width: 61px; }
.s-date small { font-size: 12px; color: var(--gx-text-sub); }
.s-date strong { font-size: 16px; }
.s-main { flex: 1; position: relative; padding-left: 16px; overflow-wrap: anywhere; }
.s-main::before { content: ''; position: absolute; inset: 0 auto 0 0; width: 4px; background: var(--accent); border-radius: 4px; }
.s-title { text-align: left; padding: 0; border: 0; background: none; color: var(--gx-text-main); font: 600 15px/1.55 var(--gx-font); cursor: pointer; }
.s-title:hover { color: var(--gx-link); }
.s-meta { gap: 3px 6px; font-size: 12px; line-height: 1.6; margin-top: 6px; flex-wrap: wrap; color: var(--gx-text-sub); }
.s-meta .changed { color: var(--gx-warning); }
.session-actions { gap: 9px; justify-content: flex-end; }
.session-actions .el-button { margin: 0; font-size: 13px; }
aside { display: grid; gap: 18px; }
.overview h2 { display: flex; align-items: center; justify-content: space-between; }
.overview-count { display: flex; align-items: center; gap: 12px; padding: 18px; border-radius: 12px; background: var(--gx-navy); color: var(--gx-cloud); font-size: 14px; margin: 14px 0; }
.overview-count b { font: 600 34px var(--gx-mono); color: white; }
.overview-count .el-icon { font-size: 29px; color: var(--gx-apricot); margin-left: auto; }
dl { margin: 0; }
dl > div { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; color: var(--gx-text-body); font-size: 13px; line-height: 1.6; margin-top: 10px; }
dd { margin: 0; font: 600 15px var(--gx-mono); color: var(--gx-text-main); }
.next-actions { display: grid; gap: 10px; }
.next-actions :is(button, a) { display: flex; align-items: center; gap: 9px; font: 550 14px var(--gx-font); background: var(--gx-wash); color: var(--gx-link); border: 0; border-radius: 10px; padding: 15px 12px; text-decoration: none; cursor: pointer; }
.next-actions button:first-of-type { background: var(--gx-warning-bg); color: var(--gx-warning); }
.next-actions button:nth-of-type(2) { background: var(--gx-success-bg); color: var(--gx-success); }
.next-actions :is(button, a):hover { box-shadow: inset 0 0 0 1px currentColor; }
.next-actions .el-icon { font-size: 17px; }
.next-actions .el-icon:last-child { margin-left: auto; font-size: 13px; }
.next-actions span { font-size: 12px; }
@media (max-width: 1210px) {
  .schedule-layout { grid-template-columns: minmax(0, 1fr); }
  aside { grid-template-columns: 1fr 1fr; align-items: start; }
}
@media (max-width: 710px) {
  .schedule-layout, aside { gap: 14px; }
  aside { grid-template-columns: minmax(0, 1fr); }
  .session-item { display: grid; grid-template-columns: 46px minmax(0, 1fr) auto; padding: 18px 0; gap: 14px 8px; align-items: start; }
  .s-main { padding-left: 10px; }
  .s-title { font-size: 14px; }
  .s-date strong { font-size: 14px; }
  .session-actions { grid-column: 1 / -1; gap: 16px; }
  .session-actions .el-button { min-height: 32px; }
  .person-search, .role-select { flex-wrap: wrap; }
  .person-option { flex-wrap: wrap; overflow-wrap: anywhere; }
  .drawer-actions .el-button { margin: 0; }
}
.drawer-meta { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; font-size: 13px; margin-bottom: 8px; }
.block-title { font-weight: 600; font-size: 14px; margin: 18px 0 10px; }
.member-rows { font-size: 13px; display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
.ex-item { display: inline-flex; align-items: center; gap: 4px; }
.muted { color: var(--gx-text-sub); font-size: 12px; }
.person-search, .role-select { display: flex; align-items: center; gap: 10px; }
.person-list { min-height: 78px; margin: 12px 0; }
.person-option { display: flex; align-items: center; gap: 8px; padding: 7px 0; cursor: pointer; }
.person-option small { color: var(--el-text-color-secondary); }
.role-select { margin-top: 12px; }
.drawer-actions { margin-top: 22px; display: flex; flex-wrap: wrap; gap: 6px; }
.elig-toolbar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 12px; }
</style>
