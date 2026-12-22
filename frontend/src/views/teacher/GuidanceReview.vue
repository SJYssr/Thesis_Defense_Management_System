<template>
  <div class="gr-page">
    <header class="page-head">
      <div>
        <h1>过程指导记录与周报批阅</h1>
        <p>批阅指导学生提交的周报文件，或主动登记线上、线下指导记录</p>
      </div>
      <div class="head-actions">
        <el-input v-model="query.keyword" @input="keywordChanged" placeholder="搜索学生姓名 / 学号 / 内容" clearable style="width: 230px" @keyup.enter="onSearch" />
        <el-select v-model="query.status" placeholder="全部状态" clearable style="width: 130px" @change="onSearch">
          <el-option :label="`待导师批阅（${counts.pending ?? '—'}）`" value="PENDING_FEEDBACK" />
          <el-option label="导师已确认" value="CONFIRMED" />
        </el-select>
        <el-button type="primary" @click="onSearch">查询</el-button>
        <el-button v-if="selectedPendingIds.length" type="success" plain :loading="batchBusy" @click="batchConfirm">
          批量确认（{{ selectedPendingIds.length }}）
        </el-button>
        <ReportTemplateButton kind="weekly" />
        <el-button type="primary" plain @click="openCreate">主动登记指导</el-button>
      </div>
    </header>

    <p v-if="deferred" role="status">有新消息，完成当前操作或取消勾选后会自动更新周报。</p>
    <el-alert v-if="batchErrors.length" type="warning" :title="`上次有 ${batchErrors.length} 份周报未批阅，原意见已保留`"
              @close="batchErrors = []">
      <p v-for="item in batchErrors" :key="item.id">{{ item.label }} · {{ item.reason }}</p>
    </el-alert>
    <div class="table-card">
      <el-table v-loading="loading" :data="rows" empty-text="暂无过程指导记录" @selection-change="(val: any[]) => selectedRows = val">
        <el-table-column type="selection" width="42" :selectable="(row: any) => row.status === 'PENDING_FEEDBACK'" />
        <el-table-column label="学生" width="130">
          <template #default="{ row }">
            <div class="cell-stack">
              <strong>{{ row.student_name || '—' }}</strong>
              <small>{{ row.student_no || '' }}</small>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="周次 / 日期" width="120">
          <template #default="{ row }">
            <div class="cell-stack">
              <strong>第 {{ row.week_no }} 周</strong>
              <small>{{ row.guidance_date || '—' }}</small>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="方式" width="94" align="center">
          <template #default="{ row }"><span class="mode-chip">{{ row.mode_cn }}</span></template>
        </el-table-column>
        <el-table-column label="周报 / 指导记录" min-width="230">
          <template #default="{ row }">
            <div v-if="row.file" class="cell-stack">
              <span class="wrap-text">{{ row.file.original_name }}</span>
              <FileDownload :key="row.file.file_id" :file-id="row.file.file_id" :filename="row.file.original_name" />
            </div>
            <div v-else class="wrap-text">{{ row.student_summary || '—' }}</div>
          </template>
        </el-table-column>
        <el-table-column label="导师指导意见" min-width="220">
          <template #default="{ row }">
            <div v-if="row.teacher_feedback" class="wrap-text feedback">{{ row.teacher_feedback }}</div>
            <span v-else class="muted">尚未批阅</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="108" align="center">
          <template #default="{ row }">
            <span class="status-tag" :class="row.status === 'CONFIRMED' ? 's-done' : 's-pending'">{{ row.status_cn }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="150" align="center">
          <template #default="{ row }">
            <el-button v-if="row.status === 'PENDING_FEEDBACK'" link type="primary" size="small" @click="openConfirm(row)">批阅确认</el-button>
            <el-button v-if="row.cycle_id" link size="small" @click="exportStudentDocx(row)">导出表</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pagination-bar">
        <span>共 {{ total }} 条记录</span>
        <el-pagination
          v-model:current-page="page" :page-size="pageSize" :total="total"
          background layout="prev, pager, next" @current-change="load"
        />
      </div>
    </div>

    <!-- 批阅确认弹窗 -->
    <el-dialog v-model="confirmVisible" :title="`批阅 ${confirmTarget?.student_name || ''} · 第 ${confirmTarget?.week_no || ''} 周周报`" width="min(900px, 96vw)" top="4vh" append-to-body destroy-on-close>
      <ReportDocument v-if="confirmTarget?.file" label="周报" :file="confirmTarget.file" />
      <div v-else class="quote-box">{{ confirmTarget?.student_summary }}</div>
      <el-alert v-if="stale" type="warning" :closable="false" title="这份周报已在其他窗口批阅。已保留原评语，下方草稿未提交，可复制保存。" />
      <AiDraftSuggestion
        v-else-if="confirmVisible && !saving && confirmTarget?.student_summary && confirmTarget?.status === 'PENDING_FEEDBACK'"
        :key="confirmTarget.id" v-model="confirmFeedback" scene="guidance_feedback"
        title="周报指导意见" @stale="alreadyReviewed" :limit="4000" :auto="true" :payload="{ record_id: confirmTarget.id }"
      />
      <el-input
        v-model="confirmFeedback"
        :readonly="confirmTarget?.status !== 'PENDING_FEEDBACK'"
        type="textarea"
        :rows="4"
        maxlength="4000"
        show-word-limit
        placeholder="请填写针对性指导意见与下阶段建议（至少 2 字）"
      />
      <template #footer>
        <el-button @click="confirmVisible = false">取消</el-button>
        <el-button v-if="confirmTarget?.status === 'PENDING_FEEDBACK' && !stale" type="primary" :loading="saving" @click="submitConfirm">确认批阅</el-button>
      </template>
    </el-dialog>

    <!-- 主动登记指导记录 -->
    <el-dialog v-model="createVisible" title="主动登记过程指导记录" width="580px" append-to-body destroy-on-close>
      <el-form label-position="top">
        <el-form-item label="选择指导学生" required>
          <el-select v-model="createForm.cycle_id" filterable placeholder="请选择学生" style="width: 100%">
            <el-option
              v-for="s in guidedStudents"
              :key="s.cycle_id"
              :label="`${s.student_name}（${s.student_no}）· ${s.topic_title}`"
              :value="s.cycle_id"
            />
          </el-select>
        </el-form-item>
        <div class="grid2">
          <el-form-item label="第几周" required>
            <el-input-number v-model="createForm.week_no" :min="1" :max="52" style="width: 100%" />
          </el-form-item>
          <el-form-item label="指导日期" required>
            <el-date-picker v-model="createForm.guidance_date" type="date" value-format="YYYY-MM-DD" style="width: 100%" />
          </el-form-item>
        </div>
        <el-form-item label="指导方式">
          <el-radio-group v-model="createForm.mode">
            <el-radio value="OFFLINE">线下当面</el-radio>
            <el-radio value="ONLINE">线上指导</el-radio>
            <el-radio value="WRITTEN">书面指导</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="讨论主题 / 学生进展摘要（选填）">
          <el-input v-model="createForm.student_summary" type="textarea" :rows="3" maxlength="4000" placeholder="如：实验室检查中期原型系统与接口文档" />
        </el-form-item>
        <el-form-item label="导师指导意见（必填）" required>
          <el-input v-model="createForm.teacher_feedback" type="textarea" :rows="4" maxlength="4000" show-word-limit placeholder="请记录核心指导建议与后续修改要求" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitCreate">登记并生效</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { useReviewTarget } from '@/utils/useReviewTarget'
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import FileDownload from '@/components/FileDownload.vue'
import ReportTemplateButton from '@/components/ReportTemplateButton.vue'
import ReportDocument from '@/components/ReportDocument.vue'
import { guidanceApi } from '@/api/business'
import AiDraftSuggestion from '@/components/AiDraftSuggestion.vue'
import { useReviewList } from '@/utils/reviewList'

import { downloadBlob } from '@/utils/download'

const selectedRows = ref<any[]>([])
const selectedPendingIds = computed(() => selectedRows.value.filter((r) => r.status === 'PENDING_FEEDBACK').map((r) => r.id))

const batchBusy = ref(false)
const batchErrors = ref<{ id: number; label: string; reason: string }[]>([])

async function batchConfirm() {
  const ids = [...selectedPendingIds.value]
  if (batchBusy.value || !ids.length) return
  const names = new Map(selectedRows.value.map(r => [r.id, `${r.student_name} · 第 ${r.week_no} 周`]))
  batchBusy.value = true
  try {
    const { value } = await ElMessageBox.prompt(
      `将为选中的 ${ids.length} 条待批阅周报填写统一指导意见并确认：`,
      '批量批阅确认',
      {
        inputType: 'textarea',
        inputPlaceholder: '例如：已阅本周进展，按计划继续推进下一阶段开发与论文撰写',
        inputValidator: (v: string) => (v && v.trim().length >= 2) || '请至少输入 2 个字指导意见',
      },
    )
    const res: any = await guidanceApi.teacherBatchConfirm(ids, value.trim())
    batchErrors.value = (res.data?.errors || []).map((e: { id: number; reason: string }) =>
      ({ ...e, label: names.get(e.id) || '周报' }))
    ElMessage[batchErrors.value.length ? 'warning' : 'success'](res.message || '批量确认完成')
    selectedRows.value = []
    await reload()
  } catch { /* 取消或失败 */ }
  finally { batchBusy.value = false }
}

async function exportStudentDocx(row: any) {
  try {
    const res: any = await guidanceApi.teacherExportDocx(row.cycle_id)
    downloadBlob(res instanceof Blob ? res : new Blob([res]), `过程指导记录表_${row.student_no || row.cycle_id}_${row.student_name || ''}.docx`)
  } catch { /* 已提示 */ }
}

const { query, page, pageSize, rows, total, loading, counts, load, refresh: reload, keywordChanged,
  search: onSearch, deferred } = useReviewList(guidanceApi.teacherList,
  () => confirmVisible.value || createVisible.value || saving.value || selectedRows.value.length > 0, 15)

const saving = ref(false)
const confirmVisible = ref(false)
const confirmTarget = ref<any>(null)
const confirmFeedback = ref('')
const stale = ref(false)
function alreadyReviewed() {
  if (!confirmVisible.value) return
  stale.value = true
  void reload()
}

function openConfirm(row: any) {
  stale.value = false
  confirmTarget.value = row
  confirmFeedback.value = row.teacher_feedback || ''
  confirmVisible.value = true
}

async function submitConfirm() {
  const rec = confirmTarget.value
  if (saving.value || stale.value || rec?.status !== 'PENDING_FEEDBACK') return
  if (confirmFeedback.value.trim().length < 2) {
    ElMessage.warning('请填写指导意见（至少 2 字）'); return
  }
  saving.value = true
  try {
    await guidanceApi.teacherConfirm(rec.id, confirmFeedback.value.trim())
    ElMessage.success('已批阅确认')
    if (confirmTarget.value === rec) confirmVisible.value = false
    await reload()
  } catch (error: any) {
    if (error?.response?.status === 409 && confirmTarget.value === rec) alreadyReviewed()
  }
  finally { saving.value = false }
}

const guidedStudents = ref<any[]>([])
const createVisible = ref(false)
const todayStr = () => new Date().toISOString().slice(0, 10)
const createForm = reactive({
  cycle_id: null as number | null,
  week_no: 1,
  guidance_date: todayStr(),
  mode: 'OFFLINE',
  student_summary: '',
  teacher_feedback: '',
})

async function openCreate() {
  Object.assign(createForm, { cycle_id: null, week_no: 1, guidance_date: todayStr(), mode: 'OFFLINE', student_summary: '', teacher_feedback: '' })
  createVisible.value = true
  try {
    guidedStudents.value = (await guidanceApi.teacherStudents()).data || []
  } catch { guidedStudents.value = [] }
}

async function submitCreate() {
  if (!createForm.cycle_id) { ElMessage.warning('请选择指导学生'); return }
  if (createForm.teacher_feedback.trim().length < 2) { ElMessage.warning('请填写导师指导意见'); return }
  saving.value = true
  try {
    await guidanceApi.teacherCreate({ ...createForm })
    ElMessage.success('过程指导记录已登记')
    createVisible.value = false
    await reload()
  } catch { /* 已提示 */ }
  finally { saving.value = false }
}

onMounted(load)

useReviewTarget(() => confirmVisible.value || createVisible.value || saving.value, openConfirm, guidanceApi.teacherList)
</script>

<style scoped>
.gr-page { min-width: 0; }
.page-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 14px; flex-wrap: wrap; margin-bottom: 14px; }
.head-actions :deep(.el-button + .el-button) { margin-left: 0; }
.page-head h1 { margin: 0 0 4px; font-size: 21px; font-weight: 600; color: #18181b; }
.page-head p { margin: 0; font-size: 13px; color: #71717a; }
.head-actions { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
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
.pagination-bar { display: flex; align-items: center; justify-content: space-between; padding-top: 14px; font-size: 12.5px; color: #71717a; }
.quote-box { background: #fafaf8; border: 1px solid #efefe9; border-radius: 8px; padding: 12px 14px; margin-bottom: 14px; white-space: pre-wrap; line-height: 1.6; font-size: 13px; color: #3f3f46; }
.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
</style>
