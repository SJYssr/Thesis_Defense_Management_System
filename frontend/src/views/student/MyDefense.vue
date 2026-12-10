<script setup lang="ts">
import { computed, ref } from 'vue'
import SectionContent from '@/components/SectionContent.vue'
import StageStepperBar from '@/components/StageStepperBar.vue'
import { usePageSection } from '@/utils/usePageSection'
import { ElMessage } from 'element-plus'
import { defenseApi, reviewApi } from '@/api/defense'
import { downloadBlob } from '@/utils/download'
import { aiEnabled } from '@/stores/app'

async function exportMySheet(s: any) {
  if (!s.result?.id) return
  try {
    const res: any = await reviewApi.exportResultDocx(s.result.id)
    downloadBlob(res instanceof Blob ? res : new Blob([res]), `正式答辩评审表_${s.title || s.id}.docx`)
  } catch { /* 已提示 */ }
}

const section = usePageSection(async () => (await defenseApi.mine()).data)
const sessions = computed(() => section.data || [])
const ackingId = ref<number | null>(null)
// 确认已读后的回读保留场次和当前滚动位置。
const displayStatus = computed(() => section.status === 'loading' && ackingId.value !== null ? 'ready' : section.status)

const SEAT_CN: Record<string, string> = {
  SCHEDULED: '已排期', ATTENDED: '已到场', ABSENT: '缺席', POSTPONED: '已延期', RETAKE: '重答辩',
}
function seatTagType(status: string): 'warning' | 'success' | 'danger' | 'info' {
  if (status === 'ATTENDED') return 'success'
  if (status === 'ABSENT') return 'danger'
  if (status === 'SCHEDULED' || status === 'POSTPONED' || status === 'RETAKE') return 'warning'
  return 'info'
}

const STEP_CN = ['材料审核', '已排期', '已答辩', '评审中', '结论已发布']
function currentStep(s: any) {
  if (s.result?.status === 'PUBLISHED') return 4
  if (s.result) return 3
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

async function ack(s: any) {
  if (ackingId.value) return
  ackingId.value = s.assignment.id
  try {
    await defenseApi.acknowledge(s.assignment.id, s.revision)
    ElMessage.success('已确认')
  } catch {
    /* 请求层显示变更提示；重新读取后可确认最新安排。 */
  } finally {
    await section.load()
    ackingId.value = null
  }
}
</script>

<template>
  <StageStepperBar active-key="DEFENSE" />
  <header class="student-heading"><h1>我的答辩</h1><p>正式答辩场次、评委名单与发布后的结论</p></header>

  <section v-if="aiEnabled" class="page-card ai-tip">
    AI 模拟答辩为<b>练习功能，不计入正式成绩</b>。正式结论以下方场次发布为准。
    <el-button size="small" text type="primary" @click="$router.push('/student/ai-defense')">进入练习</el-button>
  </section>

  <SectionContent :status="displayStatus" label="答辩场次" @retry="section.load">
    <section v-if="!sessions.length" class="page-card">
      <el-empty description="尚未安排正式答辩">
        <template #image="{ }"><span /></template>
        <p>材料审核通过后，由学院统一安排答辩场次。安排发布后将在此显示时间、地点与评委。</p>
      </el-empty>
    </section>

    <div v-for="s in sessions" :key="s.id" class="page-card session-card">
      <div class="progress-bar">
        <div v-for="(step, i) in STEP_CN" :key="step" class="step" :class="{ active: i <= currentStep(s), passed: i < currentStep(s) }">
          <span class="dot">{{ i < currentStep(s) ? '✓' : i + 1 }}</span>
          <span class="label">{{ step }}</span>
        </div>
      </div>

      <div class="session-head">
        <div>
          <el-tag size="small">{{ s.stage_cn }}</el-tag>
          <el-tag v-if="s.assignment?.is_retake" size="small" type="warning" effect="dark">二辩 / 重答辩</el-tag>
          <strong class="title">{{ s.title || '答辩场次' }}</strong>
          <el-tag size="small" :type="s.status === 'PUBLISHED' ? 'success' : 'info'">{{ s.status_cn }}</el-tag>
        </div>
        <div class="when">
          {{ s.starts_at?.replace('T', ' ').slice(0, 16) }} ~ {{ s.ends_at?.replace('T', ' ').slice(0, 16) }}
        </div>
      </div>

      <div class="info-grid">
        <div><span class="k">地点</span>{{ s.is_online ? '线上' : s.location || '待定' }}
          <el-link v-if="s.online_link" type="primary" :href="s.online_link" target="_blank">会议链接</el-link>
        </div>
        <div><span class="k">席位状态</span><el-tag size="small" :type="seatTagType(s.assignment.seat_status)">{{ SEAT_CN[s.assignment.seat_status] || s.assignment.seat_status }}</el-tag></div>
        <div v-if="s.assignment.remark"><span class="k">备注</span>{{ s.assignment.remark }}</div>
      </div>

      <div class="examiners" v-if="s.examiners?.length">
        <span class="k">评委</span>
        <el-tag v-for="e in s.examiners" :key="e.teacher_id" size="small" effect="plain" class="ex-tag">
          {{ e.teacher_name }}（{{ e.role_cn }}）
        </el-tag>
      </div>

      <div v-if="s.changes?.length" class="changes">
        <strong>变更记录</strong>
        <div v-for="(c, i) in s.changes" :key="i" class="change-row">
          调整为 {{ c.after_starts_at?.replace('T', ' ').slice(0, 16) }}
          <span v-if="c.after_location">· 地点 {{ c.after_location }}</span>
          · 原因：{{ c.reason || '未说明' }}
        </div>
      </div>

      <div v-if="s.result?.status === 'PUBLISHED' && s.assignment?.qa_minutes" class="changes" style="margin-top: 10px">
        <strong>答辩现场问答纪要</strong>
        <div class="change-row" style="white-space: pre-wrap; margin-top: 4px">{{ s.assignment.qa_minutes }}</div>
      </div>

      <div class="result-card" :class="s.result?.status === 'PUBLISHED' && decisionType(s.result.decision)">
        <template v-if="s.result?.status === 'PUBLISHED'">
          <strong>正式结论</strong>
          <span v-if="s.result.score != null" class="score">{{ s.result.score }} 分</span>
          <el-tag :type="decisionType(s.result.decision)">
            {{ DECISION_CN[s.result.decision] || s.result.decision || '待定' }}
          </el-tag>
          <span v-if="s.result.published_at" class="muted">发布于 {{ s.result.published_at.replace('T', ' ').slice(0, 19) }}</span>
          <el-button v-if="s.result.id" size="small" plain style="margin-left: auto" @click="exportMySheet(s)">导出评审表（Word）</el-button>
        </template>
        <template v-else-if="s.status === 'CANCELLED'"><strong>场次已取消</strong></template>
        <template v-else-if="['WITHDRAWN', 'UNDER_REVIEW'].includes(s.result?.status)">
          <strong>成绩复核中</strong><span class="muted">评审结论正在复核，复核完成后将重新发布。</span>
        </template>
        <template v-else-if="s.assignment.seat_status === 'ATTENDED'">
          <strong>评审中</strong><span class="muted">结论尚未发布，发布后将在此显示成绩与决定。</span>
        </template>
        <template v-else-if="s.assignment.seat_status === 'SCHEDULED'"><strong>等待参加答辩</strong></template>
        <template v-else><strong>{{ SEAT_CN[s.assignment.seat_status] }}</strong></template>
      </div>

      <div class="card-foot" v-if="['PUBLISHED', 'IN_PROGRESS'].includes(s.status) && s.assignment.seat_status === 'SCHEDULED' && !s.assignment.acknowledged_at">
        <el-button type="primary" size="small" :disabled="ackingId !== null" :loading="ackingId === s.assignment.id" @click="ack(s)">确认已读</el-button>
      </div>
      <div class="card-foot acknowledged" v-else-if="s.assignment.acknowledged_at">
        已于 {{ s.assignment.acknowledged_at.replace('T', ' ').slice(0, 16) }} 确认
      </div>
    </div>
  </SectionContent>
</template>

<style scoped>
.ai-tip { padding: 12px 18px; font-size: 13px; color: #52525b; margin-bottom: 16px; border-left: 3px solid #c08a34; }
.session-card { min-width: 0; overflow-wrap: anywhere; margin-bottom: 18px; }
.progress-bar { display: flex; gap: 4px; margin-bottom: 18px; }
.step { flex: 1; min-width: 0; display: flex; flex-direction: column; align-items: center; text-align: center; font-size: 12px; color: #a1a1aa; }
.step .dot { display: inline-flex; width: 22px; height: 22px; border-radius: 50%; background: #f3f3ef; color: #71717a; align-items: center; justify-content: center; font-size: 11px; margin-bottom: 4px; }
.step.active { color: #1b5e4a; }
.step.active .dot { background: #1b5e4a; color: #ffffff; }
.step.passed .dot { background: #edf5f1; color: #1b5e4a; }
.session-head { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; }
.session-head > div, .info-grid > div { min-width: 0; max-width: 100%; }
.session-head .title { margin: 0 10px; font-size: 15px; }
.when { font-size: 13px; color: #303133; }
.info-grid { display: flex; gap: 28px; flex-wrap: wrap; margin: 14px 0; font-size: 13px; }
.info-grid .k, .examiners .k { color: #909399; margin-right: 8px; }
.examiners { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; font-size: 13px; margin-bottom: 12px; }
.ex-tag { max-width: 100%; height: auto; min-height: 20px; white-space: normal; }
.ex-tag :deep(.el-tag__content) { min-width: 0; line-height: 1.4; }
.changes { background: #fdf6ec; border-radius: 6px; padding: 10px 14px; font-size: 12px; margin-bottom: 12px; }
.changes strong { display: block; margin-bottom: 4px; color: #b88230; }
.change-row { padding: 2px 0; color: #7a5b1f; }
.result-card { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; padding: 14px 16px; background: #f4f6f9; border-radius: 8px; font-size: 13px; }
.result-card.success { background: var(--el-color-success-light-9); }
.result-card.danger { background: var(--el-color-danger-light-9); }
.result-card.warning { background: var(--el-color-warning-light-9); }
.result-card.success .score { color: #346b2b; }
.result-card.danger .score { color: #a33535; }
.result-card.warning .score { color: #865b13; }
.result-card .score { font-size: 22px; font-weight: 600; }
.result-card .muted { color: #909399; }
.card-foot { margin-top: 12px; display: flex; justify-content: flex-end; font-size: 12px; color: #909399; }
@media (max-width: 640px) {
  .info-grid { gap: 10px; flex-direction: column; }
}
</style>
