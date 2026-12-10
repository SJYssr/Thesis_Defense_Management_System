<template>
  <div class="gl-page" v-loading="loading">
    <header class="page-head">
      <div>
        <h1>过程指导记录与周报打卡</h1>
        <p>按周记录毕设研发与论文撰写进展，及时获取指导教师反馈与确认</p>
      </div>
      <div class="head-actions">
        <el-button v-if="data.has_topic" plain :loading="exporting" @click="exportDocx">导出记录表（Word）</el-button>
        <el-button v-if="data.has_topic" type="primary" @click="openCreate">提交周报 / 进展打卡</el-button>
      </div>
    </header>

    <div v-if="data.has_topic" class="stat-strip">
      <div class="stat-box">
        <span class="sb-label">已获导师确认</span>
        <strong class="sb-num green">{{ data.confirmed_count }}</strong>
        <span v-if="data.min_required > 0" class="sb-sub">终期最低要求 {{ data.min_required }} 次</span>
        <span v-else class="sb-sub">教务未设硬性下限（建议持续打卡）</span>
      </div>
      <div class="stat-box">
        <span class="sb-label">待导师批阅</span>
        <strong class="sb-num amber">{{ data.pending_count }}</strong>
        <span class="sb-sub">提交后系统自动提醒导师</span>
      </div>
      <div class="stat-box">
        <span class="sb-label">累计记录总数</span>
        <strong class="sb-num">{{ data.items.length }}</strong>
        <span class="sb-sub">全部计入过程指导档案</span>
      </div>
    </div>

    <div v-if="!loading && !data.has_topic" class="table-card">
      <el-empty description="您尚未完成选题，确定题目后即可开始提交过程指导周报">
        <el-button type="primary" @click="$router.push('/student/topics')">前往题目中心</el-button>
      </el-empty>
    </div>

    <div v-else class="table-card">
      <el-table :data="data.items" empty-text="暂无过程指导记录，点击右上角提交本周进展">
        <el-table-column label="周次 / 日期" width="136">
          <template #default="{ row }">
            <div class="cell-stack">
              <strong>第 {{ row.week_no }} 周</strong>
              <small>{{ row.guidance_date || '—' }}</small>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="指导方式" width="102" align="center">
          <template #default="{ row }">
            <span class="mode-chip">{{ row.mode_cn }}</span>
          </template>
        </el-table-column>
        <el-table-column label="本周进展与遇到的问题" min-width="260">
          <template #default="{ row }"><div class="wrap-text">{{ row.student_summary || '—' }}</div></template>
        </el-table-column>
        <el-table-column label="导师指导意见" min-width="240">
          <template #default="{ row }">
            <div v-if="row.teacher_feedback" class="wrap-text feedback">{{ row.teacher_feedback }}</div>
            <span v-else class="muted">等待导师批阅</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="108" align="center">
          <template #default="{ row }">
            <span class="status-tag" :class="row.status === 'CONFIRMED' ? 's-done' : 's-pending'">{{ row.status_cn }}</span>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="dialogVisible" title="提交过程进展 / 周报" width="560px" append-to-body destroy-on-close>
      <el-form label-position="top">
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
        <el-form-item required>
          <template #label>
            <div style="display:flex;align-items:center;justify-content:space-between;width:100%">
              <span>本周进展、已完成内容与待解决难题（至少 5 字）</span>
              <el-button v-if="aiEnabled" link type="primary" size="small" :loading="polishing" @click="polishSummary">
                AI 一键整理为规范周报
              </el-button>
            </div>
          </template>
          <el-input v-model="form.student_summary" type="textarea" :rows="5" maxlength="4000" show-word-limit placeholder="请简明汇报本周完成的工作、代码/实验结果以及需要导师解答的问题" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submit">提交周报</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { guidanceApi } from '@/api/business'
import { aiEnabled } from '@/stores/app'
import { streamWorkflowAssist } from '@/utils/aiWorkflow'
import { downloadBlob } from '@/utils/download'

const polishing = ref(false)
async function polishSummary() {
  if (form.student_summary.trim().length < 4) {
    ElMessage.warning('请先输入至少 4 个字的本周工作要点')
    return
  }
  polishing.value = true
  try {
    const res = await streamWorkflowAssist('guidance_polish', {
      week_no: form.week_no,
      student_summary: form.student_summary,
    }, { onError: (m) => ElMessage.warning(m) })
    if (res?.polished_summary) {
      form.student_summary = res.polished_summary
      ElMessage.success('已按三段式规范整理本周周报')
    }
  } catch (e: any) {
    ElMessage.warning(e?.message || 'AI 整理暂不可用')
  } finally {
    polishing.value = false
  }
}

const loading = ref(false)
const submitting = ref(false)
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
  min_required: 0,
  confirmed_count: 0,
  pending_count: 0,
  items: [] as any[],
})

const todayStr = () => new Date().toISOString().slice(0, 10)
const form = reactive({
  week_no: 1,
  guidance_date: todayStr(),
  mode: 'WRITTEN',
  student_summary: '',
})

async function load() {
  loading.value = true
  try {
    const res = await guidanceApi.studentMine()
    Object.assign(data, res.data || {})
  } finally {
    loading.value = false
  }
}

function openCreate() {
  const maxWeek = data.items.reduce((m, r) => Math.max(m, Number(r.week_no) || 0), 0)
  Object.assign(form, { week_no: Math.min(52, maxWeek + 1), guidance_date: todayStr(), mode: 'WRITTEN', student_summary: '' })
  dialogVisible.value = true
}

async function submit() {
  if (!form.guidance_date) { ElMessage.warning('请选择日期'); return }
  if (form.student_summary.trim().length < 5) { ElMessage.warning('请填写至少 5 字的进展说明'); return }
  submitting.value = true
  try {
    await guidanceApi.studentCreate({ ...form })
    ElMessage.success('过程周报已提交，已通知导师批阅')
    dialogVisible.value = false
    await load()
  } catch { /* 已提示 */ }
  finally { submitting.value = false }
}

onMounted(load)
</script>

<style scoped>
.gl-page { min-width: 0; }
.page-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 14px; flex-wrap: wrap; margin-bottom: 14px; }
.page-head h1 { margin: 0 0 4px; font-size: 21px; font-weight: 600; color: #18181b; }
.page-head p { margin: 0; font-size: 13px; color: #71717a; }
.stat-strip { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; margin-bottom: 14px; }
.stat-box { background: #fff; border: 1px solid #e6e6e1; border-radius: 10px; padding: 14px 18px; display: flex; flex-direction: column; gap: 4px; }
.sb-label { font-size: 12.5px; color: #71717a; }
.sb-num { font-size: 24px; font-weight: 700; color: #18181b; font-variant-numeric: tabular-nums; }
.sb-num.green { color: #1b5e4a; }
.sb-num.amber { color: #b45309; }
.sb-sub { font-size: 11.5px; color: #8a97ad; }
.table-card { background: #fff; border: 1px solid #e6e6e1; border-radius: 10px; padding: 16px; }
.cell-stack { display: flex; flex-direction: column; gap: 1px; }
.cell-stack small { font-size: 11px; color: #71717a; }
.mode-chip { display: inline-block; padding: 2px 8px; border-radius: 5px; font-size: 11.5px; color: #3f3f46; background: #f3f3ef; white-space: nowrap; }
.wrap-text { white-space: pre-wrap; word-break: break-word; line-height: 1.6; font-size: 13px; color: #27272a; }
.wrap-text.feedback { color: #1b5e4a; }
.muted { color: #a1a1aa; font-size: 12.5px; }
.status-tag { display: inline-block; padding: 2px 9px; border-radius: 5px; font-size: 11.5px; font-weight: 500; white-space: nowrap; }
.s-done { color: #1b5e4a; background: #edf5f1; }
.s-pending { color: #925b0a; background: #fdf6e7; }
.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
@media (max-width: 720px) { .stat-strip, .grid2 { grid-template-columns: 1fr; } }
</style>
