<template>
  <div class="gr-page">
    <header class="workspace-heading has-actions">
      <div>
        <h1>过程指导记录</h1>
        <p>批阅周报或登记指导记录，确认后计入学生的指导次数。</p>
      </div>
      <div class="workspace-actions">
        <ReportTemplateButton kind="weekly" />
        <el-button type="primary" @click="openCreate"><el-icon><Plus /></el-icon>&nbsp;登记指导</el-button>
      </div>
    </header>

    <p v-if="deferred" role="status">有新消息，完成当前操作或取消勾选后会自动更新周报。</p>
    <el-alert v-if="batchErrors.length" type="warning" :title="`上次有 ${batchErrors.length} 份周报未批阅，原意见已保留`"
              @close="batchErrors = []">
      <p v-for="item in batchErrors" :key="item.id">{{ item.label }} · {{ item.reason }}</p>
    </el-alert>
    <div class="table-card">
      <StatusFilters label="周报批阅状态" :value="query.status" :options="[
        { value: '', label: '全部记录', count: counts.all },
        { value: 'PENDING_FEEDBACK', label: '待批阅', count: counts.pending },
        { value: 'CONFIRMED', label: '已确认', count: counts.confirmed },
      ]" @change="chooseStatus" />
      <div class="record-tools">
        <el-input v-model="query.keyword" @input="keywordChanged" placeholder="搜索姓名、学号或记录内容" clearable
          prefix-icon="Search" @keyup.enter="onSearch" />
        <el-button @click="onSearch">查询</el-button>
        <el-checkbox v-if="pendingIds.length" class="tool-end" :disabled="batchBusy"
          :model-value="pendingIds.length === selectedPendingIds.length"
          :indeterminate="!!selectedPendingIds.length && pendingIds.length !== selectedPendingIds.length"
          @change="checked = $event ? pendingIds : []">全选本页待批阅</el-checkbox>
        <el-button v-if="selectedPendingIds.length" type="primary" :loading="batchBusy" @click="batchConfirm">
          批量确认（{{ selectedPendingIds.length }}）
        </el-button>
      </div>
      <RecordTable label="过程指导记录" :loading="loading" :rows="rows" row-key="id" empty="没有符合条件的指导记录"
        :columns="[
          { field: 'student', label: '学生', width: '15%', placement: 'title' },
          { field: 'week', label: '指导周次', width: '12%' },
          { field: 'mode', label: '方式', width: '9%' },
          { field: 'content', label: '周报与记录' },
          { field: 'comment', label: '指导意见' },
          { field: 'status', label: '状态', width: '11%', placement: 'status' },
          { field: 'actions', label: '操作', width: '15%', placement: 'actions' },
        ]">
        <template #student="{ row }">
          <div class="student-cell">
            <input type="checkbox" v-if="row.status === 'PENDING_FEEDBACK'" v-model="checked" :value="row.id"
              :disabled="batchBusy" :aria-label="`选择${row.student_name}第${row.week_no}周周报`" />
            <div>{{ row.student_name || '—' }}<small>{{ row.student_no }}</small></div>
          </div>
        </template>
        <template #week="{ row }">
          <div class="cell-stack">
            <strong>第 {{ row.week_no }} 周</strong>
            <small>{{ row.guidance_date || '—' }}</small>
          </div>
        </template>
        <template #mode="{ row }">
          <span class="mode-chip">{{ row.mode_cn }}</span>
        </template>
        <template #content="{ row }">
          <div v-if="row.file" class="cell-stack">
            <span class="wrap-text">{{ row.file.original_name }}</span>
            <FileDownload :key="row.file.file_id" :file-id="row.file.file_id" :filename="row.file.original_name" />
          </div>
          <div v-else class="wrap-text">{{ row.student_summary || '—' }}</div>
        </template>
        <template #comment="{ row }">
          <div v-if="row.teacher_feedback" class="wrap-text feedback">{{ row.teacher_feedback }}</div>
          <span v-else class="muted">尚未批阅</span>
        </template>
        <template #status="{ row }">
          <span class="status-tag" :class="row.status === 'CONFIRMED' ? 's-done' : 's-pending'">{{ row.status_cn }}</span>
        </template>
        <template #actions="{ row }">
          <el-button v-if="row.status === 'PENDING_FEEDBACK'" link type="primary" @click="openConfirm(row)">批阅确认</el-button>
          <el-button v-if="row.cycle_id" link @click="exportStudentDocx(row)">导出记录</el-button>
        </template>
      </RecordTable>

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
import StatusFilters from '@/components/StatusFilters.vue'
import RecordTable from '@/components/RecordTable.vue'
import { useReviewTarget } from '@/utils/useReviewTarget'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import FileDownload from '@/components/FileDownload.vue'
import ReportTemplateButton from '@/components/ReportTemplateButton.vue'
import ReportDocument from '@/components/ReportDocument.vue'
import { guidanceApi } from '@/api/business'
import AiDraftSuggestion from '@/components/AiDraftSuggestion.vue'
import { useReviewList } from '@/utils/reviewList'

import { downloadBlob } from '@/utils/download'

const checked = ref<number[]>([])
const pendingRows = computed(() => rows.value.filter(row => row.status === 'PENDING_FEEDBACK'))
const pendingIds = computed(() => pendingRows.value.map(row => row.id))
const selectedRows = computed(() => pendingRows.value.filter(row => checked.value.includes(row.id)))
const selectedPendingIds = computed(() => selectedRows.value.map(row => row.id))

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
    checked.value = []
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
  search: onSearch, chooseStatus, deferred } = useReviewList(guidanceApi.teacherList,
  () => confirmVisible.value || createVisible.value || saving.value || checked.value.length > 0, 15)
watch(rows, () => { checked.value = [] }, { flush: 'sync' })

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
.student-cell { display: flex; align-items: center; gap: 9px; }
.student-cell input { margin: 0; width: 17px; height: 17px; flex: none; accent-color: var(--gx-primary); cursor: pointer; }
.cell-stack { display: flex; flex-direction: column; gap: 1px; }
.cell-stack small { font-size: 11px; color: var(--gx-text-sub); }
.mode-chip { display: inline-block; padding: 2px 8px; border-radius: 5px; font-size: 11.5px; color: var(--gx-text-body); background: var(--gx-page-bg); white-space: nowrap; }
.wrap-text { white-space: pre-wrap; word-break: break-word; line-height: 1.6; font-size: 13px; color: var(--gx-text-main); }
.wrap-text.feedback { color: var(--gx-text-body); }
.muted { color: var(--gx-text-muted); font-size: 12.5px; }
.status-tag { display: inline-block; padding: 2px 9px; border-radius: 5px; font-size: 11.5px; font-weight: 500; white-space: nowrap; }
.s-done { color: var(--gx-success); background: var(--gx-success-bg); }
.s-pending { color: var(--gx-warning); background: var(--gx-warning-bg); }
.pagination-bar { display: flex; align-items: center; justify-content: space-between; padding-top: 14px; font-size: 12.5px; color: var(--gx-text-sub); }
.quote-box { background: var(--gx-surface-subtle); border: 1px solid var(--gx-border); border-radius: 8px; padding: 12px 14px; margin-bottom: 14px; white-space: pre-wrap; line-height: 1.6; font-size: 13px; color: var(--gx-text-body); }
.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
@media (max-width: 560px) {
  .grid2 { grid-template-columns: 1fr; gap: 0; }
}
</style>
