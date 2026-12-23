<script setup lang="ts">
import StatusFilters from '@/components/StatusFilters.vue'
import RecordTable from '@/components/RecordTable.vue'
import { onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { excellenceApi, type ExcellenceCandidate } from '@/api/defense'
import { academicYearApi } from '@/api/common'
import ExcellenceNominationDialog from '@/components/ExcellenceNominationDialog.vue'
import { useReviewTarget } from '@/utils/useReviewTarget'
import { useWorkflowRefresh } from '@/utils/useWorkflowRefresh'
import { downloadBlob } from '@/utils/download'

const activeTab = ref('nominations')
const years = ref<string[]>([])
const activeYear = ref('')
const statusFilter = ref('')
const levelFilter = ref('')
const recordId = ref<number>()
const loading = ref(false)
const rows = ref<any[]>([])
const total = ref(0)
const page = ref(1)
const eligibleLoading = ref(false)
const eligibleRows = ref<ExcellenceCandidate[]>([])
const eligiblePage = ref(1)
const eligibleTotal = ref(0)
const thresholds = ref<{ min_score: number; max_plagiarism: number }>()
const exporting = ref(false)
const reviewing = ref(false)
const nomDialog = ref(false)
const candidate = ref<ExcellenceCandidate>()
let listRequest = 0
let candidateRequest = 0

const STATUS_TAG: Record<string, string> = { NOMINATED: 'warning', APPROVED: 'success', REJECTED: 'danger' }

async function loadNominations() {
  const request = ++listRequest
  loading.value = true
  try {
    const { data } = await excellenceApi.adminList({
      record_id: recordId.value,
      academic_year: recordId.value ? undefined : activeYear.value || undefined,
      status: statusFilter.value || undefined,
      award_level: levelFilter.value || undefined,
      page: page.value,
    })
    if (request !== listRequest) return
    rows.value = data.items
    total.value = data.total
    if (page.value > 1 && !data.items.length) {
      page.value = 1
      await loadNominations()
    }
  } catch {
    if (request === listRequest) { rows.value = []; total.value = 0 }
  } finally { if (request === listRequest) loading.value = false }
}

async function loadEligible() {
  const request = ++candidateRequest
  eligibleLoading.value = true
  try {
    const { data } = await excellenceApi.eligible(activeYear.value || undefined, eligiblePage.value)
    if (request !== candidateRequest) return
    eligibleRows.value = data.items
    eligibleTotal.value = data.total
    thresholds.value = data.thresholds
  } catch {
    if (request === candidateRequest) { eligibleRows.value = []; eligibleTotal.value = 0; thresholds.value = undefined }
  } finally { if (request === candidateRequest) eligibleLoading.value = false }
}

async function reloadAll() {
  await Promise.all([loadNominations(), loadEligible()])
}

function filterReviews() {
  recordId.value = undefined
  page.value = 1
  void loadNominations()
}

function changeYear() {
  eligiblePage.value = 1
  filterReviews()
  void loadEligible()
}

async function decide(row: any, awardLevel?: 'COLLEGE' | 'UNIVERSITY') {
  if (reviewing.value) return
  reviewing.value = true
  const revoke = row.status === 'APPROVED'
  const label = awardLevel === 'UNIVERSITY' ? '校级优秀' : '院级优秀'
  const action = revoke ? '撤销评定' : '驳回提名'
  try {
    const { value } = await ElMessageBox.prompt(
      awardLevel ? '确认评定为「' + label + '毕业论文」？可填写终审评语。' : '请填写' + action + '的原因，导师会收到该意见。',
      (awardLevel ? '终审通过' : action) + ' · ' + row.student_name,
      {
        confirmButtonText: awardLevel ? '批准为' + label : '确认' + action,
        cancelButtonText: '取消', inputType: 'textarea',
        inputValidator: (value: string) => {
          if (!awardLevel && !value?.trim()) return '原因必填'
          return (value || '').length <= 500 || '请控制在 500 字内'
        },
      },
    )
    if (awardLevel) {
      await excellenceApi.adminApprove(row.id, { award_level: awardLevel, comment: value || '', expected_version: row.version_key })
      ElMessage.success('已批准为' + label + '毕业论文，展馆按作者授权展示')
    } else {
      await excellenceApi.adminReject(row.id, value, revoke ? 'revoke' : 'reject', row.version_key)
      ElMessage.success('已' + action + '并通知导师')
    }
    await reloadAll()
  } catch (error: any) {
    if (error?.response?.status === 409) await reloadAll()
  } finally { reviewing.value = false }
}

async function exportXlsx() {
  exporting.value = true
  try {
    const res: any = await excellenceApi.exportXlsx(activeYear.value || undefined)
    downloadBlob(res instanceof Blob ? res : new Blob([res]), `优秀毕业论文汇总表_${activeYear.value || '当前学年'}.xlsx`)
  } catch { /* 已提示 */ }
  finally { exporting.value = false }
}

function openNominate(row: ExcellenceCandidate) {
  candidate.value = row
  nomDialog.value = true
}

const busy = () => nomDialog.value || reviewing.value
useReviewTarget(busy, row => {
  activeTab.value = 'nominations'
  recordId.value = row.id
  statusFilter.value = ''
  levelFilter.value = ''
  page.value = 1
  void loadNominations()
})
useWorkflowRefresh(reloadAll, busy)

onMounted(async () => {
  try {
    const { data } = await academicYearApi.list()
    years.value = data.years || []
    activeYear.value = data.active_year || ''
  } finally {
    if (!recordId.value) void loadNominations()
    void loadEligible()
  }
})
</script>

<template>
  <div class="page-wrap">
    <header class="workspace-heading has-actions">
      <div>
        <h1>优秀论文评选</h1>
        <p>按已发布的终期结论核实资格，再由教务评定奖项。</p>
      </div>
      <div class="workspace-actions">
        <el-button @click="$router.push('/excellence-showcase')">优秀毕设展馆</el-button>
        <el-button type="primary" @click="activeTab = 'eligible'">提名优秀作品</el-button>
      </div>
    </header>
    <section class="award-intro">
      <div>
        <h2>{{ activeYear }} 学年 · 优秀毕业设计</h2>
        <p v-if="thresholds">终期答辩正式成绩至少 {{ thresholds.min_score }} 分，查重率不高于 {{ thresholds.max_plagiarism }}%。</p>
        <p v-else>从已发布终期成绩的学生中筛选推优候选人。</p>
      </div>
      <img src="/art/award.svg" width="260" height="136" alt="" />
    </section>
    <div class="table-card">
      <div class="record-tools">
        <el-select v-model="activeYear" aria-label="学年" @change="changeYear">
          <el-option v-for="y in years" :key="y" :label="y" :value="y" />
        </el-select>
        <el-button class="tool-end" :loading="exporting" @click="exportXlsx">导出学年获奖汇总表</el-button>
      </div>
      <StatusFilters label="评选名单" :value="activeTab" :options="[
        { label: '推优评审名单', value: 'nominations', count: total },
        { label: '推优候选学生', value: 'eligible', count: eligibleTotal },
      ]" @change="activeTab = $event" />
      <template v-if="activeTab === 'nominations'">
        <el-alert v-if="recordId" type="info" show-icon title="正在核对此条提名，关闭提示可返回学年名单。" @close="filterReviews" />
        <div class="record-tools">
          <el-select v-model="statusFilter" placeholder="全部状态" clearable @change="filterReviews">
            <el-option label="待教务终审" value="NOMINATED" />
            <el-option label="已评为优秀" value="APPROVED" />
            <el-option label="已退回" value="REJECTED" />
          </el-select>
          <el-select v-model="levelFilter" placeholder="全部级别" clearable @change="filterReviews">
            <el-option label="院级优秀" value="COLLEGE" />
            <el-option label="校级优秀" value="UNIVERSITY" />
          </el-select>
        </div>
        <div v-loading="loading">
          <el-empty v-if="!rows.length" :description="recordId ? '未找到这条提名' : '暂无符合筛选条件的推优记录'" />
          <RecordTable v-else label="推优评审名单" :rows="rows" row-key="id"
            :columns="[
              { field: 'student', label: '学生', width: '11%', placement: 'title' },
              { field: 'topic_title', label: '课题名称', width: '18%' },
              { field: 'teacher_name', label: '指导教师', width: '8%' },
              { field: 'final_score', label: '终期分', width: '7%' },
              { field: 'rate', label: '查重率', width: '8%' },
              { field: 'award', label: '奖项级别', width: '10%' },
              { field: 'note', label: '推荐理由与审核意见' },
              { field: 'state', label: '状态', width: '10%', placement: 'status' },
              { field: 'actions', label: '操作', width: '11%', placement: 'actions' },
            ]">
            <template #student="{ row }">
              <strong>{{ row.student_name }}</strong>
              <div class="muted">{{ row.student_no }}</div>
            </template>
            <template #rate="{ row }">
              {{ row.plagiarism_rate != null ? row.plagiarism_rate + '%' : '—' }}
            </template>
            <template #award="{ row }">
              <el-tag size="small" :type="row.award_level === 'UNIVERSITY' ? 'danger' : 'warning'" effect="plain">{{ row.award_level_cn }}</el-tag>
            </template>
            <template #note="{ row }">
              <div class="review-copy">{{ row.nomination_reason }}</div>
              <div v-if="row.review_comment" class="muted review-copy">教务意见　{{ row.review_comment }}</div>
              <div v-if="row.blocker && row.status !== 'REJECTED'" class="warning">{{ row.blocker }}</div>
            </template>
            <template #state="{ row }">
              <el-tag size="small" :type="(STATUS_TAG[row.status] as any) || 'info'">{{ row.status_cn }}</el-tag>
            </template>
            <template #actions="{ row }">
              <template v-if="row.status === 'NOMINATED'">
                <el-button size="small" type="success" text :disabled="reviewing || !!row.blocker" @click="decide(row, 'COLLEGE')">评为院优</el-button>
                <el-button size="small" type="primary" text :disabled="reviewing || !!row.blocker" @click="decide(row, 'UNIVERSITY')">评为校优</el-button>
                <el-button size="small" type="danger" text :disabled="reviewing" @click="decide(row)">驳回</el-button>
              </template>
              <el-button v-else-if="row.status === 'APPROVED'" size="small" type="warning" text :disabled="reviewing" @click="decide(row)">撤销评定</el-button>
              <span v-else class="muted">已退回，可修改后重报</span>
            </template>
          </RecordTable>
          <el-pagination v-if="total > 20" v-model:current-page="page" :page-size="20" :total="total"
                         layout="prev, pager, next, total" @current-change="loadNominations" />
        </div>
      </template>

      <template v-else>
        <div v-loading="eligibleLoading">
          <el-empty v-if="!eligibleRows.length" description="当前学年暂无达到推优门槛的已发布终期成绩学生" />
          <RecordTable v-else label="推优候选学生" :rows="eligibleRows" row-key="cycle_id"
            :columns="[
              { field: 'student', label: '学生', width: '14%', placement: 'title' },
              { field: 'topic_title', label: '课题名称' },
              { field: 'teacher_name', label: '指导教师', width: '10%' },
              { field: 'final_score', label: '终期分', width: '9%' },
              { field: 'rate', label: '查重率', width: '12%' },
              { field: 'state', label: '推优状态', width: '13%', placement: 'status' },
              { field: 'actions', label: '操作', width: '16%', placement: 'actions' },
            ]">
            <template #student="{ row }">
              <strong>{{ row.student_name }}</strong>
              <div class="muted">{{ row.student_no }}</div>
            </template>
            <template #rate="{ row }">
              <el-tag v-if="row.plagiarism_rate != null" size="small" :type="thresholds && row.plagiarism_rate > thresholds.max_plagiarism ? 'danger' : 'info'" effect="plain">
                {{ row.plagiarism_rate }}%
              </el-tag>
              <span v-else class="muted">—</span>
            </template>
            <template #state="{ row }">
              <el-tag v-if="row.nomination_status" size="small" :type="(STATUS_TAG[row.nomination_status] as any) || 'info'">{{ row.nomination_status_cn }}</el-tag>
              <span v-else class="muted">未提名</span>
            </template>
            <template #actions="{ row }">
              <span v-if="row.blocker" class="warning">{{ row.blocker }}</span>
              <el-button
                v-else-if="!row.nomination_status || row.nomination_status === 'REJECTED'"
                size="small"
                type="primary"
                text
                :disabled="!row.plagiarism_ok"
                @click="openNominate(row)"
              >{{ row.previous_reason ? '修改后重报' : '直接提名' }}</el-button>
            </template>
          </RecordTable>
          <el-pagination v-if="eligibleTotal > 20" v-model:current-page="eligiblePage" :page-size="20" :total="eligibleTotal"
                         layout="prev, pager, next, total" @current-change="loadEligible" />
        </div>
      </template>
    </div>

    <ExcellenceNominationDialog v-if="nomDialog && candidate" v-model="nomDialog" :student="candidate"
                                @saved="reloadAll" @stale="reloadAll" />
  </div>
</template>

<style scoped>
.award-intro {
  display: flex; align-items: center; justify-content: space-between; gap: 14px; overflow: hidden;
  padding: 0 30px; background: var(--gx-navy); color: white; border-radius: var(--gx-radius-lg); margin-bottom: 20px;
}
.award-intro > div { padding: 18px 0; }
.award-intro h2 { font-size: 21px; margin: 0 0 10px; }
.award-intro p { margin: 0; color: var(--gx-cloud); font-size: 14px; line-height: 1.8; }
.award-intro img { display: block; object-fit: contain; max-width: 36%; }
.review-copy { white-space: pre-wrap; overflow-wrap: anywhere; }
.warning { color: var(--gx-warning); font-size: 13px; }
.el-pagination { margin-top: 16px; flex-wrap: wrap; }
.el-alert { margin-bottom: 14px; }
.muted { color: var(--gx-text-sub); font-size: 12px; }
@media (max-width: 640px) {
  .award-intro { padding: 0 0 0 18px; margin-bottom: 14px; gap: 0; }
  .award-intro h2 { font-size: 16px; line-height: 1.6; }
  .award-intro p { font-size: 12px; }
}
</style>
