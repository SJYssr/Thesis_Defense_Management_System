<template>
  <div class="my-selection">
    <StageStepperBar active-key="SELECTION" @action="nextAction = $event" />
    <header class="student-heading">
      <div><h1>我的选题</h1><p>查看选题结果、审核意见和变更申请。</p></div>
      <div class="actions">
        <el-button @click="$router.push('/student/topics')">题目中心</el-button>
        <el-button v-if="current?.status === 'APPROVED'" type="primary" @click="$router.push('/student/task-book')">查看任务书</el-button>
      </div>
    </header>
    <p v-if="failed" role="status">选题读取失败。<el-button link type="primary" @click="load">重试</el-button></p>
    <el-skeleton v-else-if="!loaded" :rows="6" aria-label="正在读取选题" aria-busy="true" />
    <template v-else>
      <section v-if="current" class="selected-topic">
        <header>
          <b>当前课题</b>
          <span class="status-tag" :class="statusClass(current.status)">选题{{ statusCn(current.status) }}</span>
        </header>
        <h2>{{ current.topic_title || '题目已删除' }}</h2>
        <footer>
          <span>指导教师　{{ current.teacher_name || '待确认' }}</span>
          <span>申请于 {{ fmt(current.created_at) }}</span>
          <span v-if="current.review_time">审核于 {{ fmt(current.review_time) }}</span>
          <el-button v-if="current.status === 'APPROVED' && nextAction && nextAction.route !== '/student/selection'" @click="$router.push(nextAction.route)">
            {{ nextAction.cta_label }} <el-icon class="el-icon--right"><ArrowRight /></el-icon>
          </el-button>
        </footer>
      </section>
      <section v-else class="page-card empty">
        <h2>{{ emptyHint }}</h2>
        <el-button type="primary" @click="$router.push('/student/topics')">前往题目中心</el-button>
      </section>

      <div class="student-split">
        <section class="page-card">
          <header><h2>申请与审核记录</h2><small>共 {{ records.length }} 条</small></header>
          <ol>
            <li v-for="row in pagedRecords" :key="row.key">
              <header>
                <b>{{ row.operator }}　{{ row.action }}</b>
                <span class="status-tag" :class="row.cls">{{ row.status }}</span>
                <time>{{ row.time }}</time>
              </header>
              <small>{{ row.topic }}</small>
              <p v-if="row.note" class="comment">
                {{ row.note }}
              </p>
              <el-button v-if="row.cancelable" link type="danger" @click="cancel(row.raw)">撤销申请</el-button>
            </li>
          </ol>
          <p v-if="!records.length">申请后可在这里查看审核进度。</p>
          <el-pagination v-if="records.length > pageSize" v-model:current-page="page" :page-size="pageSize"
            :total="records.length" :pager-count="5" background layout="prev, pager, next" size="small" />
        </section>
        <aside>
          <section class="page-card">
            <header>
              <h2>改题与换题</h2>
              <el-button v-if="current?.status === 'APPROVED' && !pendingChange && !changesFailed" type="primary" link @click="openChangeDialog">申请变更</el-button>
            </header>
            <p v-if="changesFailed" role="status">变更记录读取失败。<el-button link type="primary" @click="load">重试</el-button></p>
            <p v-else-if="!changeRequests.length">{{ current?.status === 'APPROVED' ? '当前没有变更申请。' : '选题通过后可以申请变更。' }}改题或换题需经导师初审和教务终审。</p>
            <article v-for="row in changeRequests" :key="row.id">
              <header>
                <b>{{ row.change_type_cn }}</b>
                <el-tag size="small" :type="row.status === 'APPROVED' ? 'success' : row.status === 'REJECTED' ? 'danger' : row.status === 'CANCELLED' ? 'info' : 'warning'">{{ row.status_cn }}</el-tag>
              </header>
              <small>原课题　{{ row.old_topic_title }}</small>
              <p>拟变更为　{{ row.new_topic_title }}</p>
              <p>申请理由　{{ row.reason }}</p>
              <p v-if="row.teacher_comment">导师意见　{{ row.teacher_comment }}</p>
              <p v-if="row.admin_comment">教务意见　{{ row.admin_comment }}</p>
              <el-button v-if="['PENDING_TEACHER', 'PENDING_ADMIN'].includes(row.status)" link type="danger" @click="cancelChange(row)">撤回申请</el-button>
            </article>
          </section>
          <section v-if="current?.teacher_name" class="page-card">
            <h2>指导教师</h2>
            <div class="teacher">
              <span>{{ current.teacher_name.slice(0, 1) }}</span><b>{{ current.teacher_name }}</b>
              <el-button v-if="current.status === 'APPROVED'" type="primary" link @click="$router.push('/student/guidance')">过程指导周报</el-button>
            </div>
          </section>
        </aside>
      </div>
    </template>

    <el-dialog v-model="changeVisible" title="申请改题或换题" width="560px" append-to-body destroy-on-close>
      <el-form label-position="top">
        <el-form-item label="变更类型" required>
          <el-radio-group v-model="changeForm.change_type">
            <el-radio value="TITLE_ADJUST">题目微调（保留原导师，修改题目名称/要求）</el-radio>
            <el-radio value="TOPIC_SWITCH">更换新课题（从已发布未满额课题中选择）</el-radio>
          </el-radio-group>
        </el-form-item>
        <template v-if="changeForm.change_type === 'TITLE_ADJUST'">
          <el-form-item label="新题目名称（至少 4 字）" required>
            <el-input v-model="changeForm.new_title" maxlength="255" placeholder="请输入调整后的毕业设计题目名称" />
          </el-form-item>
          <el-form-item label="调整后课题简介（选填）">
            <el-input v-model="changeForm.new_description" type="textarea" :rows="2" maxlength="4000" />
          </el-form-item>
        </template>
        <el-form-item v-else label="选择目标新课题" required>
          <el-select v-model="changeForm.new_topic_id" filterable placeholder="请选择已发布且未满额的目标题目" style="width: 100%">
            <el-option v-for="t in switchTopics" :key="t.id" :label="`${t.title}（导师：${t.teacher_name || '—'}）`" :value="t.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="申请理由（至少 5 字）" required>
          <el-input v-model="changeForm.reason" type="textarea" :rows="3" maxlength="2000" show-word-limit placeholder="请说明需要微调或更换题目的具体原因" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="changeVisible = false">取消</el-button>
        <el-button type="primary" :loading="changeSaving" @click="submitChange">提交申请</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ArrowRight } from '@element-plus/icons-vue'
import { useWorkflowRefresh } from '@/utils/useWorkflowRefresh'
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { selectionApi, topicApi, topicChangeApi } from '@/api/business'
import StageStepperBar from '@/components/StageStepperBar.vue'
import type { WorkflowAction } from '@/types/api'

const failed = ref(false)
const loaded = ref(false)
const changesFailed = ref(false)
const nextAction = ref<WorkflowAction>()
const items = ref<any[]>([])
const changeRequests = ref<any[]>([])
const changeVisible = ref(false)
const changeSaving = ref(false)
const switchTopics = ref<any[]>([])
const changeForm = reactive({
  change_type: 'TITLE_ADJUST' as 'TITLE_ADJUST' | 'TOPIC_SWITCH',
  new_topic_id: null as number | null,
  new_title: '',
  new_description: '',
  reason: '',
})

async function openChangeDialog() {
  changeForm.change_type = 'TITLE_ADJUST'
  changeForm.new_topic_id = null
  changeForm.new_title = current.value?.topic_title || ''
  changeForm.new_description = ''
  changeForm.reason = ''
  changeVisible.value = true
  try {
    const res = await topicApi.list({ status: 'PUBLISHED', page: 1, page_size: 100 })
    switchTopics.value = (res.data?.items || []).filter((t: any) => t.id !== current.value?.topic_id)
  } catch { /* 忽略 */ }
}

async function submitChange() {
  if (changeForm.reason.trim().length < 5) { ElMessage.warning('请填写至少 5 字的申请理由'); return }
  if (changeForm.change_type === 'TITLE_ADJUST' && changeForm.new_title.trim().length < 4) {
    ElMessage.warning('请填写至少 4 字的新题目名称'); return
  }
  if (changeForm.change_type === 'TOPIC_SWITCH' && !changeForm.new_topic_id) {
    ElMessage.warning('请选择目标新课题'); return
  }
  changeSaving.value = true
  try {
    await topicChangeApi.studentCreate({
      change_type: changeForm.change_type,
      new_topic_id: changeForm.change_type === 'TOPIC_SWITCH' ? changeForm.new_topic_id : undefined,
      new_title: changeForm.change_type === 'TITLE_ADJUST' ? changeForm.new_title.trim() : undefined,
      new_description: changeForm.change_type === 'TITLE_ADJUST' ? (changeForm.new_description.trim() || undefined) : undefined,
      reason: changeForm.reason.trim(),
    })
    ElMessage.success('变更申请已提交，等待指导教师初审')
    changeVisible.value = false
    await load()
  } catch { /* 已提示 */ }
  finally { changeSaving.value = false }
}

async function cancelChange(row: any) {
  try {
    await ElMessageBox.confirm('确定撤回本次改题/换题申请吗？', '撤回申请', { type: 'warning' })
    await topicChangeApi.studentCancel(row.id)
    ElMessage.success('申请已撤回')
    await load()
  } catch { /* 取消 */ }
}
const page = ref(1)
const pageSize = 10

const current = computed(() =>
  items.value.find(i => i.is_current && (i.status === 'APPROVED' || i.status === 'PENDING')))

const emptyHint = computed(() => {
  const last = items.value[0]
  if (!last) return '尚未申请题目'
  if (last.status === 'CANCELLED') return '上次申请已撤销，可以重新选题'
  if (last.released_by_capacity) return '《' + last.topic_title + '》名额已满，可直接改选其他题目。'
  if (last.status === 'REJECTED') return last.review_comment || '申请未通过，可重新选题。'
  return '当前没有进行中的选题申请'
})

interface RecordRow {
  key: string; time: string; topic: string; action: string; note?: string
  operator: string; status: string; cls: string; cancelable: boolean; raw: any
}

const pendingChange = computed(() => changeRequests.value.some(row => ['PENDING_TEACHER', 'PENDING_ADMIN'].includes(row.status)))
const records = computed<RecordRow[]>(() => {
  const rows: RecordRow[] = []
  for (const s of items.value) {
    const time = fmt(s.created_at)
    rows.push({
      key: `${s.id}-submit`, time, topic: s.topic_title || '题目已删除',
      action: '提交选题申请', note: s.student_reason, operator: '学生',
      status: s.status === 'CANCELLED' ? '已撤销' : s.status === 'PENDING' ? '待审核' : '已提交',
      cls: s.status === 'CANCELLED' ? 's-withdraw' : s.status === 'PENDING' ? 's-pending' : 's-info',
      cancelable: s.is_current && s.status === 'PENDING', raw: s,
    })
    if (s.review_time) {
      const approved = s.status === 'APPROVED'
      rows.push({
        key: `${s.id}-review`, time: fmt(s.review_time), topic: s.topic_title || '题目已删除',
        action: s.status === 'CANCELLED' ? '撤销申请' : s.released_by_capacity ? '名额已满，可重新选题' : approved ? '审核通过' : '审核驳回',
        note: s.review_comment, operator: s.released_by_capacity ? '系统' : s.reviewer_name || '审核人',
        status: s.released_by_capacity ? '已结束' : approved ? '已通过' : s.status === 'REJECTED' ? '未通过' : '已撤销',
        cls: approved ? 's-passed' : s.status === 'REJECTED' ? 's-failed' : 's-withdraw',
        cancelable: false, raw: s,
      })
    }
  }
  return rows.sort((a, b) => b.time.localeCompare(a.time) || Number(b.key.endsWith('-review')) - Number(a.key.endsWith('-review')))
})

const pagedRecords = computed(() =>
  records.value.slice((page.value - 1) * pageSize, page.value * pageSize))

let revision = 0
async function load() {
  const request = ++revision
  failed.value = false
  const [res, changes] = await Promise.allSettled([selectionApi.mine(), topicChangeApi.studentList()])
  if (request !== revision) return
  if (res.status === 'fulfilled') {
    items.value = res.value.data || []
    page.value = Math.min(page.value, Math.max(1, Math.ceil(records.value.length / pageSize)))
  } else failed.value = true
  changesFailed.value = changes.status === 'rejected'
  if (changes.status === 'fulfilled') changeRequests.value = changes.value.data || []
  loaded.value = true
}

async function cancel(row: any) {
  try {
    await ElMessageBox.confirm('确定撤销该选题申请吗？撤销后可重新申请其他题目。', '撤销申请', { type: 'warning' })
    await selectionApi.cancel(row.id)
    ElMessage.success('已撤销')
    await load()
  } catch { /* 用户取消或请求层已提示 */ }
}

function statusCn(status: string) {
  return ({ PENDING: '待审核', APPROVED: '已通过', REJECTED: '未通过', CANCELLED: '已撤销' } as Record<string, string>)[status] || status
}
function statusClass(status: string) {
  return ({ PENDING: 's-pending', APPROVED: 's-passed', REJECTED: 's-failed', CANCELLED: 's-withdraw' } as Record<string, string>)[status] || 's-withdraw'
}
function fmt(value?: string | null) { return (value || '—').replace('T', ' ').slice(0, 16) }

onMounted(load)

useWorkflowRefresh(load,
  () => changeVisible.value || changeSaving.value)
</script>

<style scoped>
.my-selection { overflow-wrap: anywhere; }
header, footer, .teacher, .actions, .empty { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
header, .empty { justify-content: space-between; }
.actions .el-button { margin: 0; }
b { font-weight: 550; }
h2 { font-size: 17px; line-height: 1.55; margin: 0; }
.selected-topic, .empty { margin-bottom: 20px; }
.selected-topic { padding: 26px 30px; background: var(--gx-navy); color: white; border-radius: var(--gx-radius-lg); }
.selected-topic header { color: var(--gx-cloud); }
.selected-topic h2 { font-size: 22px; margin: 14px 0; }
.selected-topic footer { color: var(--gx-cloud); gap: 10px 24px; font-size: 13px; }
.selected-topic .el-button { margin-left: auto; }
.student-split { align-items: start; grid-template-columns: minmax(0, 1.8fr) minmax(300px, 1fr); }
aside { display: grid; gap: 18px; }
aside p, .page-card p { color: var(--gx-text-body); font-size: 14px; line-height: 1.8; margin: 10px 0 0; white-space: pre-wrap; }
ol { list-style: none; margin: 20px 0 0 6px; padding: 0; }
li { position: relative; padding: 0 0 24px 22px; }
li:last-child { padding-bottom: 0; }
li:not(:last-child)::before { content: ''; background: var(--gx-border); width: 2px; position: absolute; left: 0; top: 12px; bottom: -12px; }
li::after { content: ''; position: absolute; width: 10px; height: 10px; border-radius: 50%; background: var(--gx-primary); left: -4px; top: 7px; }
li header { justify-content: flex-start; }
time, small { font-size: 13px; color: var(--gx-text-sub); }
time, .teacher .el-button { margin-left: auto; }
li small, article small { display: block; margin-top: 8px; }
.comment { background: var(--gx-surface-subtle); border-radius: 9px; padding: 12px 16px; }
.el-pagination, .teacher { margin-top: 18px; }
.teacher span { background: var(--gx-success-bg); color: var(--gx-success); display: grid; place-items: center; font-weight: 550; border-radius: 50%; width: 38px; height: 38px; }
article { border-top: 1px solid var(--gx-border); padding-top: 14px; margin-top: 14px; }
li .el-button, article .el-button { margin-top: 12px; }
.status-tag { display: inline-block; padding: 4px 9px; border-radius: 7px; font-size: 12px; font-weight: 500; }
.s-passed { color: var(--gx-success); background: var(--gx-success-bg); }
.s-pending { color: var(--gx-warning); background: var(--gx-warning-bg); }
.s-info { color: var(--gx-link); background: var(--gx-wash); }
.s-failed { color: var(--gx-danger); background: var(--gx-danger-bg); }
.s-withdraw { color: var(--gx-text-sub); background: var(--gx-page-bg); }
@media (max-width: 980px) {
  .student-split { grid-template-columns: minmax(0,1fr); }
}
@media (max-width: 700px) {
  .selected-topic { padding: 18px; }
  .selected-topic h2 { font-size: 18px; }
  time { margin-left: 0; }
  .selected-topic footer { flex-direction: column; align-items: start; gap: 6px; }
  .selected-topic .el-button { margin: 8px 0 0; }
}
</style>
