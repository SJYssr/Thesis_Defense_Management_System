<template>
  <div class="gl-page">
    <header class="student-heading">
      <div>
        <h1>过程指导周报</h1>
        <p>周报经指导教师确认后计入指导次数。</p>
      </div>
      <div class="head-actions">
        <ReportTemplateButton kind="weekly" />
        <el-button v-if="data.has_topic" :loading="exporting" @click="exportDocx">导出指导记录</el-button>
        <el-button v-if="data.has_topic" type="primary" :icon="Plus" :disabled="failed || loading" @click="openCreate">
          {{ data.draft_file ? '继续提交周报' : '新增周报' }}
        </el-button>
      </div>
    </header>
    <p v-if="failed" role="status">周报读取失败。<el-button type="primary" link @click="load">重新读取</el-button></p>
    <el-skeleton v-else-if="loading && !data.has_topic" :rows="5" aria-busy="true" />
    <section v-else-if="!data.has_topic" class="page-card empty">
      <el-icon><Notebook /></el-icon>
      <h2>选题通过后，可以开始提交周报</h2>
      <el-button type="primary" @click="$router.push('/student/topics')">前往题目中心</el-button>
    </section>
    <div v-else class="guidance-layout">
      <section class="page-card index">
        <header><h2>本期周报</h2><span class="verified">{{ data.confirmed_count }} 次已确认</span></header>
        <small v-if="data.min_required > 0">终期至少需 {{ data.min_required }} 次指导</small>
        <div class="summary">
          <span>共 {{ data.items.length }} 份记录</span>
          <span>{{ data.pending_count }} 份待批阅</span>
        </div>
        <button v-if="data.draft_file" type="button" class="week draft" @click="openCreate">
          <span class="number"><el-icon><Notebook /></el-icon></span>
          <span><b>{{ data.draft_file.original_name }}</b><small>已保存草稿，继续提交</small></span>
        </button>
        <nav v-if="data.items.length" aria-label="本期周报列表">
          <button v-for="item in data.items" :key="item.id" type="button" class="week"
            :aria-current="current?.id === item.id ? 'true' : undefined" @click="selectedId = item.id">
            <span class="number">{{ String(item.week_no).padStart(2, '0') }}</span>
            <span><b>{{ item.file?.original_name || item.student_summary || '第 ' + item.week_no + ' 周指导记录' }}</b>
              <small>{{ item.guidance_date }}　·　{{ item.mode_cn }}　·　{{ item.status_cn }}</small>
            </span>
          </button>
        </nav>
        <el-select v-if="data.items.length" :model-value="current?.id" class="week-select" aria-label="选择周报" @change="selectedId = $event">
          <el-option v-for="item in data.items" :key="item.id"
            :label="'第 ' + item.week_no + ' 周　' + item.guidance_date + '　' + item.status_cn" :value="item.id" />
        </el-select>
        <p v-if="!data.items.length && !data.draft_file" class="muted">提交后可在这里按周查阅历史记录。</p>
      </section>
      <section v-if="current" :key="current.id" class="page-card detail">
        <header>
          <h2>第 {{ current.week_no }} 周指导记录</h2>
          <el-tag :type="current.status === 'CONFIRMED' ? 'success' : 'warning'">{{ current.status_cn }}</el-tag>
        </header>
        <p class="meta">{{ current.guidance_date }}　/　{{ current.mode_cn }}<span v-if="current.teacher_name">　/　{{ current.teacher_name }}</span></p>
        <div class="feedback" :class="{ reviewed: current.teacher_feedback }">
          <header><b>指导教师意见</b><small v-if="current.confirmed_at">{{ current.confirmed_at.slice(0, 16).replace('T', ' ') }}</small></header>
          <p>{{ current.teacher_feedback || (current.status === 'CONFIRMED' ? '教师已确认本次指导。' : '等待指导教师批阅。') }}</p>
        </div>
        <ReportDocument v-if="current.file" label="周报" :file="current.file" />
        <p v-else-if="current.student_summary" class="summary-text">{{ current.student_summary }}</p>
      </section>
      <section v-else class="page-card empty">
        <el-icon><Notebook /></el-icon>
        <h2>{{ data.draft_file ? '草稿已保存，尚未提交' : '记录第一次指导' }}</h2>
        <p>填写周次与日期，上传周报原件，预览核对后提交给导师。</p>
        <el-button type="primary" plain @click="openCreate">{{ data.draft_file ? '查看草稿' : '上传本周周报' }}</el-button>
      </section>
    </div>

    <el-dialog v-model="dialogVisible" title="提交周报" width="min(900px, 96vw)" top="4vh" append-to-body destroy-on-close
      :show-close="!submitting" :close-on-click-modal="false" :close-on-press-escape="!submitting">
      <el-form label-position="top" :disabled="submitting || stale">
        <div class="grid2">
          <el-form-item label="第几周" required>
            <el-input-number v-model="form.week_no" :min="1" :max="52" style="width: 100%" />
          </el-form-item>
          <el-form-item label="指导 / 记录日期" required>
            <el-date-picker v-model="form.guidance_date" type="date" value-format="YYYY-MM-DD" style="width: 100%" />
          </el-form-item>
        </div>
        <el-form-item label="交流方式">
          <el-radio-group v-model="form.mode">
            <el-radio value="WRITTEN">书面 / 周报</el-radio>
            <el-radio value="ONLINE">线上指导</el-radio>
            <el-radio value="OFFLINE">线下当面</el-radio>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <el-alert v-if="stale" title="周报或学年已变更，请重新核对当前文件。" :closable="false" type="warning">
        <el-button size="small" :loading="loading" @click="refreshDraft">重新载入</el-button>
      </el-alert>
      <ReportDocument label="周报" :file="data.draft_file" :can-upload="!stale" :busy="submitting"
        :progress="progress" @upload="upload" />
      <p v-if="data.draft_file" class="muted">文件草稿已保存，提交后导师才能批阅。</p>
      <template #footer>
        <el-button :disabled="submitting" @click="dialogVisible = false">关闭</el-button>
        <el-button type="primary" :disabled="!data.draft_file || submitting || stale"
          :loading="submitting && progress === null" @click="submit">提交周报</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { useWorkflowRefresh } from '@/utils/useWorkflowRefresh'
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Notebook, Plus } from '@element-plus/icons-vue'
import ReportTemplateButton from '@/components/ReportTemplateButton.vue'
import ReportDocument from '@/components/ReportDocument.vue'
import { guidanceApi } from '@/api/business'
import type { ReportFile } from '@/types/api'
import { downloadBlob } from '@/utils/download'

const loading = ref(true)
const failed = ref(false)
const selectedId = ref<number>()
const current = computed(() => data.items.find(item => item.id === selectedId.value) || data.items[0])
const submitting = ref(false)
const stale = ref(false)
const progress = ref<number | null>(null)
const exporting = ref(false)
const dialogVisible = ref(false)

async function exportDocx() {
  exporting.value = true
  try {
    const res: any = await guidanceApi.studentExportDocx()
    downloadBlob(res instanceof Blob ? res : new Blob([res]), '毕业设计过程指导记录表.docx')
  } catch { /* 已提示 */ }
  finally { exporting.value = false }
}
const data = reactive({
  has_topic: false,
  cycle_id: 0,
  draft_file: null as ReportFile | null,
  min_required: 0,
  confirmed_count: 0,
  pending_count: 0,
  items: [] as any[],
})

const todayStr = () => {
  const today = new Date()
  return new Date(today.getTime() - today.getTimezoneOffset() * 60000).toISOString().slice(0, 10)
}
const form = reactive({
  week_no: 1,
  guidance_date: todayStr(),
  mode: 'WRITTEN',
})

async function load() {
  loading.value = true
  try {
    const res = await guidanceApi.studentMine()
    Object.assign(data, { draft_file: null, cycle_id: 0 }, res.data || {})
    stale.value = false
    failed.value = false
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}

async function refreshDraft() {
  const cycleId = data.cycle_id
  await load()
  if (data.cycle_id !== cycleId) dialogVisible.value = false
}

async function upload(file: File) {
  if (submitting.value || stale.value || !data.cycle_id) return
  submitting.value = true
  progress.value = 0
  try {
    const res = await guidanceApi.upload(file, data.cycle_id, data.draft_file?.file_id || 0, p => { progress.value = p })
    data.draft_file = res.data
  } catch (error: any) {
    if (error?.response?.status === 409) stale.value = true
  } finally {
    submitting.value = false
    progress.value = null
  }
}

function openCreate() {
  const maxWeek = data.items.reduce((m, r) => Math.max(m, Number(r.week_no) || 0), 0)
  Object.assign(form, { week_no: Math.min(52, maxWeek + 1), guidance_date: todayStr(), mode: 'WRITTEN' })
  dialogVisible.value = true
}

async function submit() {
  if (!form.guidance_date) { ElMessage.warning('请选择日期'); return }
  if (!form.week_no) { ElMessage.warning('请填写周次'); return }
  if (submitting.value || stale.value || !data.draft_file) return
  submitting.value = true
  try {
    const res = await guidanceApi.studentCreate({ ...form, expected_cycle_id: data.cycle_id, file_id: data.draft_file.file_id })
    selectedId.value = res.data?.id
    data.draft_file = null
    ElMessage.success('过程周报已提交，已通知导师批阅')
    dialogVisible.value = false
    await load()
  } catch (error: any) {
    if (error?.response?.status === 409) stale.value = true
  } finally { submitting.value = false }
}

onMounted(load)

useWorkflowRefresh(load,
  () => dialogVisible.value || submitting.value || loading.value)
</script>

<style scoped>
.gl-page { overflow-wrap: anywhere; }
.guidance-layout { display: grid; grid-template-columns: minmax(305px, 1fr) minmax(0, 1.95fr); gap: 20px; align-items: start; }
header, .head-actions, .summary, .week { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
header, .summary { justify-content: space-between; }
.head-actions .el-button { margin: 0; }
h2 { font-size: 17px; line-height: 1.6; margin: 0; }
.verified { background: var(--gx-success-bg); color: var(--gx-success); padding: 5px 9px; border-radius: 8px; font-size: 12px; }
.summary, .meta, .muted, .empty p { color: var(--gx-text-sub); font-size: 13px; }
.summary { padding: 14px 0; border-bottom: 1px solid var(--gx-border); margin-bottom: 12px; }
nav { display: grid; gap: 6px; max-height: 60dvh; overflow: auto; }
.week { width: 100%; flex-wrap: nowrap; padding: 12px; border: 0; border-radius: 11px; background: white; font: inherit; text-align: left; color: var(--gx-text-main); cursor: pointer; }
.week > span:last-child { flex: 1; min-width: 0; }
.week b { display: -webkit-box; overflow: hidden; font-size: 14px; line-height: 1.6; -webkit-line-clamp: 2; -webkit-box-orient: vertical; }
.week:hover { background: var(--gx-surface-subtle); }
.week[aria-current] { background: var(--gx-wash); color: var(--gx-link); }
.week.draft { background: var(--gx-warning-bg); margin-bottom: 12px; }
.number { width: 33px; height: 33px; border-radius: 10px; background: var(--gx-page-bg); display: grid; place-items: center; font: 550 14px var(--gx-mono); }
.week[aria-current] .number { background: var(--gx-primary); color: white; }
.index .week-select { display: none; }
small { display: block; color: var(--gx-text-sub); margin-top: 4px; font-size: 12px; }
.feedback { border-radius: 10px; background: var(--gx-surface-subtle); margin: 18px 0; padding: 14px 16px; }
.feedback.reviewed { background: var(--gx-success-bg); }
.feedback.reviewed b { color: var(--gx-success); }
.feedback p, .summary-text { white-space: pre-wrap; line-height: 1.8; margin: 8px 0 0; color: var(--gx-text-body); }
.empty { display: grid; justify-items: center; align-content: center; text-align: center; min-height: 320px; gap: 12px; }
.empty .el-icon { color: var(--gx-link); background: var(--gx-wash); font-size: 28px; padding: 16px; box-sizing: content-box; border-radius: 16px; }
.empty p { margin: 0 0 8px; }
.grid2 { display: grid; grid-template-columns: repeat(2,minmax(0,1fr)); gap: 12px; }
@media (max-width: 1040px) {
  .guidance-layout { grid-template-columns: minmax(0,1fr); gap: 14px; }
  nav { display: none; }
  .index .week-select { display: block; }
}
@media (max-width: 520px) {
  .grid2 { grid-template-columns: minmax(0,1fr); gap: 0; }
  .head-actions { gap: 8px; }
  .head-actions :deep(.el-button) { padding-inline: 12px; }
}
</style>
