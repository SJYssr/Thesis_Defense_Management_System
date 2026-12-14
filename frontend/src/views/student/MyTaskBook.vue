<template>
  <div class="my-tb" v-loading="loading">
    <StageStepperBar active-key="SELECTION" />

    <header class="page-head">
      <div>
        <h1>毕业设计任务书</h1>
        <p>查阅指导教师下发的课题任务、技术指标与进度要求，签收后即可按计划推进开题与研发</p>
      </div>
      <div v-if="tb && tb.id" class="head-actions">
        <el-button @click="onExport">导出 Word 任务书</el-button>
      </div>
    </header>

    <el-alert
      v-if="tb?.require_ack_gate && tb.status !== 'ACKNOWLEDGED'"
      type="warning"
      :closable="false"
      show-icon
      class="gate-alert"
      title="教务已开启任务书签收门槛：完成签收后方可提交开题报告。"
    />

    <div v-if="!loading && (!tb || !tb.has_topic)" class="empty-card">
      <el-empty description="您尚未完成选题，选题通过后指导教师将为您下发毕业设计任务书">
        <el-button type="primary" @click="$router.push('/student/topics')">前往题目中心</el-button>
      </el-empty>
    </div>

    <div v-else-if="!loading && tb.status === 'WAITING_ISSUE'" class="empty-card">
      <el-empty description="您的选题已确定，请等待指导教师起草并下发任务书">
        <p class="wait-meta">题目：{{ tb.topic_title }} · 指导教师：{{ tb.teacher_name || '—' }}</p>
      </el-empty>
    </div>

    <article v-else-if="tb && tb.id" class="paper-doc">
      <div class="doc-top">
        <div>
          <span class="doc-badge" :class="tb.status === 'ACKNOWLEDGED' ? 'ok' : 'wait'">{{ tb.status_cn }}</span>
          <h2 class="doc-title">{{ tb.topic_title }}</h2>
        </div>
        <div class="doc-times">
          <span>下发时间：{{ formatDateTime(tb.issued_at) }}</span>
          <span v-if="tb.acknowledged_at">签收时间：{{ formatDateTime(tb.acknowledged_at) }}</span>
        </div>
      </div>

      <el-descriptions :column="2" border class="doc-meta">
        <el-descriptions-item label="学生姓名">{{ tb.student_name }}（{{ tb.student_no }}）</el-descriptions-item>
        <el-descriptions-item label="学院 / 专业">{{ tb.college_name || '—' }} / {{ tb.major_name || '—' }}</el-descriptions-item>
        <el-descriptions-item label="指导教师">{{ tb.teacher_name }}{{ tb.teacher_title ? `（${tb.teacher_title}）` : '' }}</el-descriptions-item>
        <el-descriptions-item label="学年">{{ tb.academic_year }}</el-descriptions-item>
      </el-descriptions>

      <section class="doc-sec">
        <h3>一、研究（设计）目的与任务</h3>
        <div class="doc-text">{{ tb.main_tasks || '暂无' }}</div>
      </section>
      <section class="doc-sec">
        <h3>二、基本要求</h3>
        <div class="doc-text">{{ tb.basic_requirements || '暂无' }}</div>
      </section>
      <section class="doc-sec">
        <h3>三、进度安排</h3>
        <el-table v-if="tb.schedule_items?.length" :data="tb.schedule_items" size="small" border>
          <el-table-column prop="seq" label="序号" width="60" align="center" />
          <el-table-column prop="date_range" label="起止日期" width="180" />
          <el-table-column label="主要任务" min-width="260">
            <template #default="{ row }"><div style="white-space: pre-wrap; line-height: 1.6">{{ row.tasks }}</div></template>
          </el-table-column>
        </el-table>
        <div v-else class="doc-text">{{ tb.schedule_arrangement || '暂无' }}</div>
      </section>
      <section v-if="tb.reference_materials" class="doc-sec">
        <h3>四、主要参考资料</h3>
        <div class="doc-text">{{ tb.reference_materials }}</div>
      </section>

      <section v-if="tb.status === 'ISSUED'" class="ack-box">
        <h4>学生签收确认</h4>
        <el-input
          v-model="ackNote"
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
    </article>
  </div>
</template>

<script setup lang="ts">
import { useWorkflowRefresh } from '@/utils/useWorkflowRefresh'
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useRouter } from 'vue-router'
import { taskBookApi } from '@/api/business'
import StageStepperBar from '@/components/StageStepperBar.vue'
import { formatDateTime } from '@/utils/datetime'
import { downloadBlob } from '@/utils/download'

const router = useRouter()
const loading = ref(false)
const changed = ref(false)
const acking = ref(false)
const ackNote = ref('')
const tb = ref<any>(null)

async function load() {
  loading.value = true
  try {
    tb.value = (await taskBookApi.studentMine()).data
  } finally {
    loading.value = false
  }
}

async function onAcknowledge() {
  if (!tb.value?.version_key || tb.value.status !== 'ISSUED' || acking.value || loading.value) return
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
.my-tb { min-width: 0; }
.page-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 14px; flex-wrap: wrap; margin-bottom: 14px; }
.page-head h1 { margin: 0 0 4px; font-size: 21px; font-weight: 600; color: #18181b; }
.page-head p { margin: 0; font-size: 13px; color: #71717a; }
.gate-alert { margin-bottom: 14px; }
.empty-card { background: #fff; border: 1px solid #e6e6e1; border-radius: 10px; padding: 36px 20px; }
.wait-meta { color: #52525b; font-size: 13px; margin: 0; }
.paper-doc { background: #fff; border: 1px solid #e6e6e1; border-radius: 12px; padding: 26px 28px; }
.doc-top { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; flex-wrap: wrap; margin-bottom: 18px; }
.doc-badge { display: inline-block; padding: 2px 10px; border-radius: 5px; font-size: 12px; font-weight: 500; margin-bottom: 8px; }
.doc-badge.ok { color: #1b5e4a; background: #edf5f1; }
.doc-badge.wait { color: #1d4ed8; background: #eff6ff; }
.doc-title { margin: 0; font-size: 19px; color: #18181b; line-height: 1.4; }
.doc-times { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: #71717a; text-align: right; }
.doc-meta { margin-bottom: 20px; }
.doc-sec { margin-bottom: 18px; }
.doc-sec h3 { margin: 0 0 8px; font-size: 14.5px; color: #18181b; font-weight: 600; }
.doc-text { white-space: pre-wrap; line-height: 1.75; font-size: 13.5px; color: #3f3f46; background: #fafaf8; border: 1px solid #efefe9; border-radius: 8px; padding: 14px 16px; }
.ack-box { margin-top: 22px; padding: 16px 18px; background: #f4f9f6; border: 1px solid #cde4d8; border-radius: 10px; }
.ack-box h4 { margin: 0 0 10px; font-size: 14px; color: #1b5e4a; }
.ack-actions { margin-top: 12px; display: flex; justify-content: flex-end; }
.ack-done { margin-top: 16px; padding: 12px 16px; background: #edf5f1; border-radius: 8px; font-size: 13px; color: #1b5e4a; }
</style>
