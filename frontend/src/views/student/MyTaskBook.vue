<template>
  <div class="my-tb">
    <header class="student-heading">
      <div>
        <h1>毕业设计任务书</h1>
        <p>签收前请核对课题、指导教师和任务书原件。</p>
      </div>
      <div class="actions">
        <el-button @click="$router.push('/student/selection')">我的选题</el-button>
        <el-button v-if="tb?.id && !tb.file && !loadFailed" type="primary" @click="onExport">导出 Word 任务书</el-button>
      </div>
    </header>
    <el-alert v-if="tb?.require_ack_gate && tb.status !== 'ACKNOWLEDGED'" type="warning" :closable="false"
      show-icon class="gate-alert" title="签收任务书后才能上传开题报告。" />
    <p v-if="loadFailed" role="status">任务书读取失败。<el-button type="primary" link @click="load">重试</el-button></p>
    <el-skeleton v-else-if="loading && !tb" :rows="6" aria-label="正在加载任务书" aria-busy="true" />
    <div v-else-if="!tb?.has_topic" class="page-card empty">
      <h2>选题通过后，指导教师将下发毕业设计任务书</h2>
      <el-button type="primary" @click="$router.push('/student/topics')">前往题目中心</el-button>
    </div>
    <div v-else class="student-split">
      <article class="page-card">
        <h2>{{ tb.topic_title }}</h2>
        <p v-if="tb.status === 'WAITING_ISSUE'" class="wait">
          <el-icon><DocumentChecked /></el-icon>课题已确定，等待指导教师下发任务书。
        </p>
        <template v-else-if="tb.id">
          <ReportDocument v-if="tb.file" label="任务书" :file="tb.file" />
          <LegacyTaskBook v-else :tb="tb" />
        </template>
      </article>
      <section class="page-card">
        <header>
          <h2>签收信息</h2>
          <el-tag :type="tb.status === 'ACKNOWLEDGED' ? 'success' : 'warning'">{{ tb.status_cn }}</el-tag>
        </header>
        <dl>
          <dt>学年</dt><dd>{{ tb.academic_year }}</dd>
          <dt>学生</dt><dd>{{ tb.student_name }}　{{ tb.student_no }}</dd>
          <dt>学院</dt><dd>{{ tb.college_name || '—' }}</dd>
          <dt>专业</dt><dd>{{ tb.major_name || '—' }}</dd>
          <dt>指导教师</dt><dd>{{ tb.teacher_name }}　{{ tb.teacher_title }}</dd>
          <template v-if="tb.issued_at"><dt>下发时间</dt><dd>{{ formatDateTime(tb.issued_at) }}</dd></template>
          <template v-if="tb.acknowledged_at"><dt>签收时间</dt><dd>{{ formatDateTime(tb.acknowledged_at) }}</dd></template>
        </dl>
        <section v-if="tb.status === 'ISSUED'" class="ack-box">
          <h3>签收备注</h3>
          <el-input
            v-model="ackNote" aria-label="签收备注"
            type="textarea"
            :rows="2"
            maxlength="500"
            placeholder="可填写签收备注或已确认的计划说明（选填）"
          />
          <div class="ack-actions">
            <el-alert v-if="changed" type="warning" :closable="false" title="已加载新版本，原备注已保留。请重新阅读后再签收。" />
            <el-button type="primary" :loading="acking" :disabled="loading" @click="onAcknowledge">确认已阅读并签收任务书</el-button>
          </div>
        </section>
        <section v-else-if="tb.status === 'ACKNOWLEDGED'" class="ack-done">
          <p v-if="tb.student_ack_note"><strong>我的签收备注</strong> {{ tb.student_ack_note }}</p>
          <el-button type="primary" plain @click="router.push('/student/opening')">查看开题报告</el-button>
        </section>
      </section>
    </div>
  </div>
</template>

<script setup lang="ts">
import { useWorkflowRefresh } from '@/utils/useWorkflowRefresh'
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useRouter } from 'vue-router'
import { taskBookApi } from '@/api/business'
import ReportDocument from '@/components/ReportDocument.vue'
import LegacyTaskBook from '@/components/LegacyTaskBook.vue'
import { DocumentChecked } from '@element-plus/icons-vue'
import { formatDateTime } from '@/utils/datetime'
import { downloadBlob } from '@/utils/download'

const router = useRouter()
const loading = ref(false)
const changed = ref(false)
const loadFailed = ref(false)
const acking = ref(false)
const ackNote = ref('')
const tb = ref<any>(null)

async function load() {
  loadFailed.value = false
  loading.value = true
  try {
    tb.value = (await taskBookApi.studentMine()).data
  } catch {
    loadFailed.value = true
  } finally {
    loading.value = false
  }
}

async function onAcknowledge() {
  if (loadFailed.value || !tb.value?.version_key || tb.value.status !== 'ISSUED' || acking.value || loading.value) return
  acking.value = true
  try {
    const res = await taskBookApi.acknowledge(tb.value.version_key, ackNote.value.trim() || undefined)
    tb.value = res.data
    ackNote.value = ''
    changed.value = false
    ElMessage.success('任务书签收成功')
  } catch (error: any) {
    if (error?.response?.status === 409) {
      changed.value = true
      await load()
    }
  }
  finally { acking.value = false }
}

async function onExport() {
  if (!tb.value?.cycle_id) return
  try {
    const res: any = await taskBookApi.exportDocx(tb.value.cycle_id)
    const blob = res instanceof Blob ? res : new Blob([res])
    downloadBlob(blob, `毕业设计任务书_${tb.value.student_no || ''}.docx`)
  } catch { /* 已提示 */ }
}

onMounted(load)

useWorkflowRefresh(load,
  () => acking.value || loading.value || !!ackNote.value.trim())
</script>

<style scoped>
.my-tb { overflow-wrap: anywhere; }
header, .actions { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; justify-content: space-between; }
.actions .el-button { margin: 0; }
.gate-alert { margin-bottom: 18px; }
.student-split { align-items: start; }
.empty, .wait { display: grid; gap: 16px; justify-items: center; align-content: center; min-height: 220px; text-align: center; }
.wait { background: var(--gx-surface-subtle); color: var(--gx-text-body); margin: 0; padding: 14px; border-radius: 12px; }
.wait .el-icon { color: var(--gx-primary); font-size: 36px; }
h2, h3 { margin: 0; font-size: 17px; line-height: 1.65; }
article h2 { font-size: 19px; margin-bottom: 18px; }
h3 { font-size: 14px; }
dl { display: grid; grid-template-columns: max-content 1fr; gap: 15px; border-top: 1px solid var(--gx-border); padding-top: 18px; margin: 18px 0 0; }
dt, .ack-done p { color: var(--gx-text-sub); }
dd { text-align: right; margin: 0; font-weight: 500; }
.ack-actions, .ack-box, .ack-done { display: grid; gap: 12px; }
.ack-box, .ack-done { padding-top: 16px; border-top: 1px solid var(--gx-border); margin-top: 18px; }
.ack-done p { margin: 0; white-space: pre-wrap; }
</style>
