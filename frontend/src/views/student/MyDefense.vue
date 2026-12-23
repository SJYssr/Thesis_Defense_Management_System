<script setup lang="ts">
import { useWorkflowRefresh } from '@/utils/useWorkflowRefresh'
import { computed, reactive, ref } from 'vue'
import SectionContent from '@/components/SectionContent.vue'
import { ArrowRight, Calendar, Download, Mic } from '@element-plus/icons-vue'
import DefenseSessionPanel from './DefenseSessionPanel.vue'
import { usePageSection } from '@/utils/usePageSection'
import { ElMessage, ElMessageBox } from 'element-plus'
import { defenseApi, deferralApi, reviewApi } from '@/api/defense'
import { downloadBlob } from '@/utils/download'
import { aiEnabled } from '@/stores/app'

const deferrals = usePageSection(async () => (await deferralApi.studentList()).data || [])
const deferralDialog = ref(false)
const deferralSubmitting = ref(false)
const deferralForm = reactive({ stage: 'FINAL', assignment_id: null as number | null, reason: '' })
const DEFERRAL_TAG: Record<string, string> = {
  PENDING_TEACHER: 'info', PENDING_ADMIN: 'warning', APPROVED: 'success', REJECTED: 'danger', CANCELLED: 'info',
}

function openDeferralDialog(s?: any) {
  deferralForm.stage = s?.stage || 'FINAL'
  deferralForm.assignment_id = s?.assignment?.id || null
  deferralForm.reason = ''
  deferralDialog.value = true
}

async function submitDeferral() {
  if (deferralSubmitting.value) return
  if (deferralForm.reason.trim().length < 5) {
    ElMessage.warning('请填写不少于 5 个字的缓答辩理由')
    return
  }
  deferralSubmitting.value = true
  try {
    await deferralApi.studentCreate({
      stage: deferralForm.stage,
      assignment_id: deferralForm.assignment_id,
      reason: deferralForm.reason.trim(),
    })
    ElMessage.success('缓答辩申请已提交，等待指导教师初审')
    deferralDialog.value = false
    await deferrals.refresh()
  } catch { /* 已提示 */ }
  finally { deferralSubmitting.value = false }
}

async function cancelDeferral(row: any) {
  try {
    await ElMessageBox.confirm('确认撤回该缓答辩申请？', '撤回申请', { type: 'warning' })
    await deferralApi.studentCancel(row.id)
    ElMessage.success('已撤回申请')
    await deferrals.refresh()
  } catch { /* 取消操作或请求层已提示 */ }
}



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

const single = computed(() => displayStatus.value === 'ready' && sessions.value.length === 1 ? sessions.value[0] : null)
const published = computed(() => single.value?.result?.status === 'PUBLISHED')
const scheduled = computed(() => sessions.value.filter((s: any) =>
  !s.result && ['PUBLISHED', 'IN_PROGRESS'].includes(s.status) && s.assignment.seat_status === 'SCHEDULED'))
function formatTime(raw?: string) {
  return raw?.slice(0, 10) || ''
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

useWorkflowRefresh(() => Promise.all([section.refresh(), deferrals.refresh()]),
  () => deferralDialog.value || deferralSubmitting.value || !!ackingId.value)
</script>

<template>
  <header class="student-heading defense-head">
    <div>
      <h1>{{ published ? '正式答辩结论' : '正式答辩' }}</h1>
      <p v-if="published">{{ single.title }}　/　{{ formatTime(single.starts_at) }}</p>
      <p v-else-if="single">{{ single.academic_year }} 学年　/　{{ single.stage_cn }}</p>
      <p v-else>查看答辩安排、评委和学院发布的正式结论。</p>
    </div>
    <div class="actions">
      <template v-if="published">
        <el-button v-if="single.result.id" :icon="Download" @click="exportMySheet(single)">导出评审表</el-button>
        <el-button v-if="single.stage === 'FINAL' && single.result.decision === 'PASS'" type="primary" @click="$router.push('/student/my-archive')">查看成果归档</el-button>
        <el-button v-else type="primary" @click="$router.push('/student/progress')">全流程进度</el-button>
      </template>
      <template v-else>
        <el-button @click="openDeferralDialog(scheduled.length === 1 ? scheduled[0] : undefined)">申请缓答辩</el-button>
        <el-button v-if="aiEnabled" :icon="Mic" type="primary" @click="$router.push('/student/ai-defense')">模拟答辩练习</el-button>
      </template>
    </div>
  </header>

  <SectionContent :status="displayStatus" label="答辩场次" @retry="section.load">
    <section v-if="!sessions.length" class="page-card no-session">
      <el-icon class="cal"><Calendar /></el-icon>
      <h2>尚未安排正式答辩</h2>
      <p>材料审核通过后，学院会在这里发布场次。届时请核对时间、地点并确认已读。</p>
      <div class="actions">
        <el-button @click="$router.push('/student/material')">查看毕业材料</el-button>
        <el-button type="primary" plain @click="$router.push('/student/progress')">全流程进度 <el-icon><ArrowRight /></el-icon></el-button>
      </div>
    </section>
    <DefenseSessionPanel
      v-for="s in sessions" :key="s.assignment.id" :session="s" :single="!!single" :acking-id="ackingId"
      @acknowledge="ack(s)" @defer="openDeferralDialog(s)" @export="exportMySheet(s)"
    />
  </SectionContent>
  <footer class="defense-foot">
    <span v-if="aiEnabled">模拟答辩仅供练习，练习结果不计入正式成绩。</span>
    <el-button v-if="published || scheduled.length === 1" type="primary" link @click="openDeferralDialog()">申请其他阶段缓答辩</el-button>
  </footer>

  <SectionContent :status="deferrals.status" label="缓答辩申请记录" :rows="1" @retry="deferrals.load">
    <section v-if="deferrals.data?.length" class="page-card requests">
      <h2>缓答辩申请记录</h2>
      <article v-for="row in deferrals.data" :key="row.id">
        <div class="actions">
          <strong>{{ row.stage_cn }}</strong>
          <el-tag size="small" :type="(DEFERRAL_TAG[row.status] as any) || 'info'">{{ row.status_cn }}</el-tag>
          <el-button v-if="['PENDING_TEACHER', 'PENDING_ADMIN'].includes(row.status)" link type="danger" @click="cancelDeferral(row)">撤回申请</el-button>
        </div>
        <p>{{ row.reason }}</p>
        <p v-if="row.teacher_comment">指导教师意见　{{ row.teacher_comment }}</p>
        <p v-if="row.admin_comment">教务意见　{{ row.admin_comment }}</p>
      </article>
    </section>
  </SectionContent>

  <el-dialog v-model="deferralDialog" title="申请缓答辩" :close-on-click-modal="false" :show-close="!deferralSubmitting" :close-on-press-escape="!deferralSubmitting" width="min(500px, 94vw)">
    <el-form label-position="top">
      <el-form-item label="答辩阶段">
        <el-select v-model="deferralForm.stage" :disabled="deferralForm.assignment_id != null || deferralSubmitting">
          <el-option label="开题答辩" value="OPENING" />
          <el-option label="中期答辩" value="MIDTERM" />
          <el-option label="终期答辩" value="FINAL" />
        </el-select>
      </el-form-item>
      <el-form-item label="申请理由">
        <el-input v-model="deferralForm.reason" type="textarea" :rows="4" maxlength="2000" show-word-limit :disabled="deferralSubmitting" placeholder="说明需要延期的具体原因，至少填写 5 个字。" />
      </el-form-item>
    </el-form>
    <p>提交后由指导教师初审，教务部门终审。</p>
    <template #footer>
      <el-button :disabled="deferralSubmitting" @click="deferralDialog = false">取消</el-button>
      <el-button type="primary" :loading="deferralSubmitting" @click="submitDeferral">提交申请</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.defense-head, .actions, .defense-foot { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.defense-head, .defense-foot { justify-content: space-between; }
.actions .el-button { margin: 0; }
.no-session { display: grid; place-items: center; align-content: center; min-height: 350px; gap: 14px; text-align: center; }
.no-session h2, .requests h2 { font-size: 18px; margin: 0; }
.cal { color: var(--gx-primary); font-size: 30px; padding: 16px; background: var(--gx-wash); border-radius: 20px; box-sizing: content-box; }
.no-session p, .defense-foot, .requests p { margin: 0; color: var(--gx-text-sub); font-size: 13px; line-height: 1.8; }
.no-session .actions { justify-content: center; margin-top: 10px; }
.defense-foot { margin: 16px 0; }
.requests article { margin-top: 16px; border-top: 1px solid var(--gx-border); padding-top: 16px; overflow-wrap: anywhere; }
.requests p { color: var(--gx-text-body); margin-top: 8px; white-space: pre-wrap; }
.requests .el-button { margin-left: auto; }
</style>
