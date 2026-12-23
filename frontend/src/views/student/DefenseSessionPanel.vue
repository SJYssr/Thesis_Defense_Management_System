<script setup lang="ts">
import { computed } from 'vue'
import { Calendar, Clock, Location, Check, Medal, FolderOpened, ArrowRight, Document, DataAnalysis } from '@element-plus/icons-vue'

const props = defineProps<{ session: any; single: boolean; ackingId: number | null }>()
defineEmits<{ acknowledge: []; defer: []; export: [] }>()

const s = computed(() => props.session)
const seat = computed(() => s.value.assignment)
const scheduled = computed(() => !s.value.result && ['PUBLISHED', 'IN_PROGRESS'].includes(s.value.status) && seat.value.seat_status === 'SCHEDULED')
const published = computed(() => s.value.result?.status === 'PUBLISHED' ? s.value.result : null)
const canArchive = computed(() => s.value.stage === 'FINAL' && published.value?.decision === 'PASS')
const date = computed(() => s.value.starts_at?.slice(0, 10))
const duration = computed(() => {
  const end = s.value.ends_at || ''
  const until = end.startsWith(date.value) ? end.slice(11, 16) : formatTime(end)
  return [s.value.starts_at?.slice(11, 16), until].filter(Boolean).join(' — ')
})
function formatTime(raw?: string) {
  return raw?.replace('T', ' ').slice(0, 16)
}
const SEAT_CN: Record<string, string> = {
  SCHEDULED: '已排期', ATTENDED: '已到场', ABSENT: '缺席', POSTPONED: '已延期', RETAKE: '重答辩',
}
function seatTagType(status: string): 'warning' | 'success' | 'danger' | 'info' {
  if (status === 'ATTENDED') return 'success'
  if (status === 'ABSENT') return 'danger'
  if (status === 'SCHEDULED' || status === 'POSTPONED' || status === 'RETAKE') return 'warning'
  return 'info'
}

const STEP_CN = ['材料审核', '已排期', '已答辩', '评审中', '结论发布']
function currentStep(s: any) {
  if (s.status === 'CANCELLED') return -1
  if (s.result?.status === 'PUBLISHED') return 4
  if (s.result || s.phase === 'SCORES_SUBMITTED') return 3
  if (s.assignment.seat_status === 'ATTENDED') return 2
  return 1
}

const DECISION_CN: Record<string, string> = { PASS: '通过', FAIL: '不通过', POSTPONED: '延期' }
function decisionType(decision: string) {
  if (decision === 'PASS') return 'success'
  if (decision === 'FAIL') return 'danger'
  if (decision === 'POSTPONED') return 'warning'
  return 'info'
}

const active = computed(() => currentStep(s.value))
</script>

<template>
  <article class="session-panel">
    <div v-if="published" class="result-hero">
      <div class="final-score">
        <span>{{ s.stage_cn }}成绩</span>
        <div v-if="published.score != null"><b>{{ published.score }}</b> 分</div>
        <strong v-else>已发布</strong>
      </div>
      <div class="decision">
        <div>
          <h2>答辩{{ DECISION_CN[published.decision] || '结论' }}</h2>
          <el-tag :type="decisionType(published.decision)">已发布</el-tag>
        </div>
        <p v-if="seat.topic_title">{{ seat.topic_title }}</p>
        <small>{{ s.academic_year }} 学年<span v-if="published.published_at">　/　{{ formatTime(published.published_at) }} 发布</span></small>
        <el-button v-if="!single && published.id" size="small" @click="$emit('export')">导出本场评审表</el-button>
      </div>
      <el-icon v-if="published.decision === 'PASS'" class="award"><Medal /></el-icon>
    </div>

    <section v-else class="schedule">
      <div v-if="date" class="date-block">
        <span>{{ date.slice(0, 4) }} 年 {{ date.slice(5, 7) }} 月</span>
        <b>{{ date.slice(8) }}</b>
      </div>
      <el-icon v-else><Calendar /></el-icon>
      <div class="session-meta">
        <div>
          <span>{{ s.stage_cn }}</span>
          <el-tag v-if="seat.is_retake" type="warning" size="small">重答辩</el-tag>
          <el-tag size="small" :type="s.status === 'PUBLISHED' ? 'success' : 'info'">场次{{ s.status_cn }}</el-tag>
        </div>
        <h2>{{ s.title || '答辩场次' }}</h2>
        <div>
          <span><el-icon><Clock /></el-icon> {{ duration || '时间待定' }}</span>
          <span><el-icon><Location /></el-icon> {{ s.is_online ? '线上答辩' : s.location || '地点待定' }}</span>
          <el-link v-if="s.online_link && s.status !== 'CANCELLED'" type="primary" :href="s.online_link" target="_blank" rel="noopener noreferrer">进入会议</el-link>
        </div>
      </div>
      <div v-if="scheduled" class="actions">
        <el-button v-if="!single" @click="$emit('defer')">申请缓答辩</el-button>
        <el-button v-if="!seat.acknowledged_at" type="primary" :disabled="ackingId !== null"
          :loading="ackingId === seat.id" @click="$emit('acknowledge')">确认已读</el-button>
        <span v-else class="ack"><el-icon><Check /></el-icon> 已确认安排</span>
      </div>
    </section>

    <div class="split">
      <div class="column">
        <section v-if="published" class="page-card minutes">
          <template v-if="seat.qa_minutes">
            <h2>现场问答纪要</h2>
            <p class="transcript">{{ seat.qa_minutes }}</p>
          </template>
          <template v-else>
            <h2>答辩记录</h2>
            <dl>
              <template v-if="seat.student_name"><dt>学生</dt><dd>{{ seat.student_name }}　{{ seat.student_no }}</dd></template>
              <template v-if="seat.teacher_name"><dt>指导教师</dt><dd>{{ seat.teacher_name }}</dd></template>
              <dt>答辩阶段</dt><dd>{{ s.stage_cn }}</dd>
              <dt>学年</dt><dd>{{ s.academic_year }}</dd>
            </dl>
            <h3>现场问答纪要</h3>
            <p class="muted">本场暂无公开的问答纪要。</p>
          </template>
          <RouterLink v-if="canArchive" class="next" to="/student/my-archive">
            <el-icon><FolderOpened /></el-icon>
            <div><b>成果归档</b><small>核对归档清单、查看学院确认状态，管理成果公开范围。</small></div>
            <el-icon><ArrowRight /></el-icon>
          </RouterLink>
        </section>
        <template v-else>
          <section class="page-card">
            <h2>答辩进度</h2>
            <ol v-if="active >= 0">
              <li v-for="(step, i) in STEP_CN" :key="step" :class="{ active: i === active, passed: i < active }" :aria-current="i === active ? 'step' : undefined">
                <span><el-icon v-if="i < active"><Check /></el-icon><template v-else>{{ i + 1 }}</template></span>
                {{ step }}
              </li>
            </ol>
            <div class="status" role="status">
              <strong v-if="s.status === 'CANCELLED'">场次已取消，请留意学院的新安排。</strong>
              <template v-else-if="['WITHDRAWN', 'UNDER_REVIEW'].includes(s.result?.status)">
                <strong>成绩复核中</strong>　复核完成后，学院将重新发布评审结论。
              </template>
              <span v-else-if="s.phase === 'SCORES_SUBMITTED'">学院正在核对评分，结论发布后可在这里查看。</span>
              <span v-else-if="s.phase === 'CHECK_IN'">答辩已开始，请按安排到场。</span>
              <span v-else-if="s.phase === 'AWAITING_ATTENDANCE'">请联系学院核对出席记录。</span>
              <span v-else-if="seat.seat_status === 'ATTENDED'">评审中，结论发布后可查看正式成绩。</span>
              <span v-else-if="scheduled">{{ seat.acknowledged_at ? '已确认安排，请按时参加答辩。' : '核对时间和地点后，请点击「确认已读」并按时参加答辩。' }}</span>
              <span v-else>{{ SEAT_CN[seat.seat_status] || seat.seat_status_cn }}</span>
            </div>
          </section>
          <section class="page-card">
            <h2>答辩课题</h2>
            <h3>{{ seat.topic_title || '课题信息待确认' }}</h3>
            <dl>
              <template v-if="seat.student_name"><dt>学生</dt><dd>{{ seat.student_name }}　{{ seat.student_no }}</dd></template>
              <template v-if="seat.teacher_name"><dt>指导教师</dt><dd>{{ seat.teacher_name }}</dd></template>
              <dt>答辩阶段</dt><dd>{{ s.stage_cn }}</dd>
            </dl>
            <p class="muted">正式成绩由学院复核并发布。</p>
          </section>
        </template>

        <section v-if="s.changes?.length" class="page-card changes">
          <h2>场次变更</h2>
          <div v-for="(c, i) in s.changes" :key="i">
            <strong>{{ formatTime(c.after_starts_at) }}　{{ c.after_location }}</strong>
            <p>{{ c.reason || '未填写变更原因' }}</p>
          </div>
        </section>
      </div>

      <div class="column">
        <section class="page-card">
          <h2>{{ published ? '场次信息' : '本场评委' }}</h2>
          <dl>
            <template v-if="published">
              <dt>场次</dt><dd>{{ s.title }}<span v-if="seat.is_retake">（重答辩）</span></dd>
              <dt>答辩时间</dt><dd>{{ date }}<br />{{ duration }}</dd>
              <dt>答辩地点</dt><dd>{{ s.is_online ? '线上答辩' : s.location || '未填写' }}</dd>
            </template>
            <dt>出席状态</dt><dd><el-tag :type="seatTagType(seat.seat_status)" size="small">{{ seat.seat_status_cn || SEAT_CN[seat.seat_status] || seat.seat_status }}</el-tag></dd>
            <template v-if="seat.acknowledged_at"><dt>确认已读</dt><dd>{{ formatTime(seat.acknowledged_at) }}</dd></template>
            <template v-if="seat.remark"><dt>备注</dt><dd>{{ seat.remark }}</dd></template>
          </dl>
          <div v-if="s.examiners?.length" class="examiners">
            <div v-for="e in s.examiners" :key="e.teacher_id">
              <span>{{ e.teacher_name?.slice(0, 1) }}</span>
              <b>{{ e.teacher_name }}</b><small>{{ e.role_cn }}</small>
            </div>
          </div>
          <p v-else-if="!published" class="muted">暂无可展示的评委信息。</p>
        </section>
        <section class="page-card links">
          <RouterLink to="/student/material"><el-icon><Document /></el-icon> 查看毕业材料 <el-icon><ArrowRight /></el-icon></RouterLink>
          <RouterLink to="/student/progress"><el-icon><DataAnalysis /></el-icon> 全流程进度 <el-icon><ArrowRight /></el-icon></RouterLink>
        </section>
      </div>
    </div>
  </article>
</template>

<style scoped>
.session-panel { --gap: 20px; display: grid; gap: var(--gap); overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
.session-panel + .session-panel { margin-top: 28px; padding-top: 28px; border-top: 1px solid var(--gx-border-strong); }
h2 { margin: 0; font-size: 17px; line-height: 1.55; }
p { margin: 0; }
b { font-weight: 550; }
small, .muted { color: var(--gx-text-sub); font-size: 13px; }
.muted { margin-top: 18px; }
.result-hero, .schedule {
  display: flex; align-items: center; padding: 30px 32px; gap: 26px; background: var(--gx-navy); color: white;
  border-radius: var(--gx-radius-lg); min-height: 181px;
}
.final-score { flex: none; min-width: 168px; color: var(--gx-cloud); }
.final-score b { font-family: var(--gx-serif); line-height: 1.15; font-weight: 600; font-size: 60px; color: white; margin-right: 6px; }
.final-score > :last-child { display: block; margin-top: 10px; }
.decision { border-left: 1px solid rgb(255 255 255 / 18%); padding-left: 26px; min-width: 0; }
.decision > div, .session-meta > div, .session-meta span, .actions, .ack { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; }
.decision h2, .session-meta h2 { font-size: 21px; }
.decision p { margin: 12px 0; font-weight: 500; font-size: 16px; }
.decision small { color: var(--gx-cloud); display: block; margin-top: 8px; }
.decision .el-button { margin-top: 12px; }
.award { margin-left: auto; flex: none; margin-right: 8px; color: var(--gx-apricot); font-size: 82px; }
.schedule { background: white; color: var(--gx-text-main); border: 1px solid var(--gx-border); }
.date-block { flex: none; display: grid; gap: 6px; border-radius: 12px; padding: 14px 18px; text-align: center; color: var(--gx-link); background: var(--gx-wash); font-size: 13px; }
.date-block b { font: 600 36px/1.2 var(--gx-mono); }
.session-meta { min-width: 0; flex: 1; }
.session-meta > div { font-size: 14px; color: var(--gx-text-body); gap: 8px 16px; }
.session-meta span, .ack { gap: 6px; }
.session-meta h2 { margin: 8px 0; }
.session-meta .el-icon { color: var(--gx-primary); font-size: 16px; }
.actions { justify-content: flex-end; }
.actions .el-button { margin: 0; }
.ack { color: var(--gx-success); font-size: 13px; }
.split { display: grid; gap: var(--gap); grid-template-columns: minmax(0, 1.75fr) minmax(292px, 1fr); }
.column { display: flex; flex-direction: column; gap: var(--gap); min-width: 0; }
.minutes { flex: 1; display: flex; flex-direction: column; }
.minutes .muted { margin-block: 8px 30px; }
.minutes h3 { padding-top: 18px; border-top: 1px solid var(--gx-border); }
.transcript, .changes p { white-space: pre-wrap; line-height: 1.95; color: var(--gx-text-body); }
.transcript, .changes > div, dl, .examiners { padding-top: 18px; border-top: 1px solid var(--gx-border); margin: 16px 0; }
.examiners { margin-bottom: 0; display: grid; gap: 14px; }
.examiners div { display: flex; align-items: center; gap: 12px; }
.examiners span { display: grid; place-items: center; width: 34px; height: 34px; border-radius: 50%; background: var(--gx-wash); color: var(--gx-link); }
.examiners div:nth-child(even) span { color: var(--gx-success); background: var(--gx-success-bg); }
.examiners small { margin-left: auto; }
.changes > div:last-child { margin-bottom: 0; }
.changes p { margin-top: 6px; }
dl { display: grid; gap: 13px; grid-template-columns: max-content 1fr; margin-bottom: 0; }
dt { color: var(--gx-text-sub); }
dd { text-align: right; margin: 0; font-weight: 500; }
a.next, .links a { display: flex; align-items: center; gap: 12px; text-decoration: none; color: var(--gx-text-main); padding: 12px 0; font-weight: 500; }
a.next, .status { margin-top: auto; background: var(--gx-wash); color: var(--gx-link); border-radius: 10px; padding: 17px; }
.next small { display: block; color: var(--gx-text-body); font-weight: 400; margin-top: 5px; }
.next .el-icon:first-child, .links .el-icon:first-child { font-size: 20px; color: var(--gx-link); flex: none; }
.links a + a { border-top: 1px solid var(--gx-border); }
.links :first-child { padding-top: 0; }
.links a:last-child { padding-bottom: 0; }
.links .el-icon:last-child, .next .el-icon:last-child { margin-left: auto; flex: none; }
a.next:hover { background: var(--gx-cloud); }
.links a:hover { color: var(--gx-link); }
h3 { margin: 20px 0 0; font-weight: 550; font-size: 16px; line-height: 1.65; }
ol { padding: 0; margin: 22px 0; display: flex; list-style: none; }
li { position: relative; flex: 1; display: grid; justify-items: center; gap: 10px; color: var(--gx-text-sub); font-size: 13px; }
li:not(:last-child)::before { content: ''; position: absolute; left: 50%; width: 100%; top: 15px; height: 2px; background: var(--gx-border); }
li.passed::before { background: var(--gx-mint); }
li span { position: relative; display: grid; place-items: center; border-radius: 50%; background: var(--gx-page-bg); width: 32px; height: 32px; }
li.active, li.passed { color: var(--gx-link); font-weight: 550; }
li.active span { background: var(--gx-primary); color: white; }
li.passed span { background: var(--gx-success-bg); color: var(--gx-success); }
.status { margin-top: 16px; }
@media (max-width: 1030px) {
  .split { grid-template-columns: minmax(0, 1fr); }
  .award { font-size: 58px; }
  .final-score { min-width: 108px; }
}
@media (max-width: 700px) {
  .session-panel { --gap: 14px; }
  .schedule, .result-hero { padding: 18px; flex-wrap: wrap; gap: 16px; }
  .award { display: none; }
  .final-score { min-width: 0; font-size: 12px; }
  .final-score b { font-size: 38px; }
  .decision { flex: 1; padding-left: 14px; }
  .decision p, .decision small { font-size: 12px; }
  .decision h2, .session-meta h2 { font-size: 16px; }
  .session-meta { flex-basis: 162px; }
  .session-meta > div { font-size: 13px; }
  .date-block { font-size: 12px; padding: 10px; }
  .actions { width: 100%; }
  li { font-size: 11px; }
  .status { padding: 12px; }
}
</style>
