<script setup lang="ts">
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
    if (request === candidateRequest) { eligibleRows.value = []; eligibleTotal.value = 0 }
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
    <div class="table-card">
      <div class="tab-bar">
        <div class="tabs">
          <div class="tab" :class="{ active: activeTab === 'nominations' }" @click="activeTab = 'nominations'">推优评审名单（{{ total }}）</div>
          <div class="tab" :class="{ active: activeTab === 'eligible' }" @click="activeTab = 'eligible'">推优候选学生（{{ eligibleTotal }}）</div>
        </div>
        <div class="tab-actions">
          <el-select v-model="activeYear" style="width: 140px" @change="changeYear">
            <el-option v-for="y in years" :key="y" :label="y" :value="y" />
          </el-select>
          <el-button :loading="exporting" @click="exportXlsx">导出获奖汇总表（Excel）</el-button>
        </div>
      </div>

      <template v-if="activeTab === 'nominations'">
        <el-alert v-if="recordId" type="info" show-icon title="正在核对此条提名，关闭提示可返回学年名单。" @close="filterReviews" />
        <div class="filter-bar">
          <el-select v-model="statusFilter" placeholder="全部状态" clearable style="width: 130px" @change="filterReviews">
            <el-option label="待教务终审" value="NOMINATED" />
            <el-option label="已评为优秀" value="APPROVED" />
            <el-option label="已退回" value="REJECTED" />
          </el-select>
          <el-select v-model="levelFilter" placeholder="全部级别" clearable style="width: 130px" @change="filterReviews">
            <el-option label="院级优秀" value="COLLEGE" />
            <el-option label="校级优秀" value="UNIVERSITY" />
          </el-select>
        </div>
        <div v-loading="loading">
          <el-empty v-if="!rows.length" :description="recordId ? '未找到这条提名' : '暂无符合筛选条件的推优记录'" />
          <el-table v-else :data="rows" class="mat-table">
            <el-table-column label="学生" width="125">
              <template #default="{ row }">
                <strong>{{ row.student_name }}</strong>
                <div class="muted">{{ row.student_no }}</div>
              </template>
            </el-table-column>
            <el-table-column prop="topic_title" label="课题名称" min-width="200" />
            <el-table-column prop="teacher_name" label="指导教师" width="90" />
            <el-table-column prop="final_score" label="终期分" width="75" align="center" />
            <el-table-column label="查重率" width="80" align="center">
              <template #default="{ row }">{{ row.plagiarism_rate != null ? row.plagiarism_rate + '%' : '—' }}</template>
            </el-table-column>
            <el-table-column label="奖项级别" width="100" align="center">
              <template #default="{ row }">
                <el-tag size="small" :type="row.award_level === 'UNIVERSITY' ? 'danger' : 'warning'" effect="plain">{{ row.award_level_cn }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="推荐理由与审核意见" min-width="200">
              <template #default="{ row }">
                <div class="review-copy">{{ row.nomination_reason }}</div>
                <div v-if="row.review_comment" class="muted review-copy">教务意见　{{ row.review_comment }}</div>
                <div v-if="row.blocker && row.status !== 'REJECTED'" class="warning">{{ row.blocker }}</div>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="105" align="center">
              <template #default="{ row }">
                <el-tag size="small" :type="(STATUS_TAG[row.status] as any) || 'info'">{{ row.status_cn }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="210">
              <template #default="{ row }">
                <template v-if="row.status === 'NOMINATED'">
                  <el-button size="small" type="success" text :disabled="reviewing || !!row.blocker" @click="decide(row, 'COLLEGE')">评为院优</el-button>
                  <el-button size="small" type="primary" text :disabled="reviewing || !!row.blocker" @click="decide(row, 'UNIVERSITY')">评为校优</el-button>
                  <el-button size="small" type="danger" text :disabled="reviewing" @click="decide(row)">驳回</el-button>
                </template>
                <el-button v-else-if="row.status === 'APPROVED'" size="small" type="warning" text :disabled="reviewing" @click="decide(row)">撤销评定</el-button>
                <span v-else class="muted">已退回，可修改后重报</span>
              </template>
            </el-table-column>
          </el-table>
          <el-pagination v-if="total > 20" v-model:current-page="page" :page-size="20" :total="total"
                         layout="prev, pager, next, total" @current-change="loadNominations" />
        </div>
      </template>

      <template v-else>
        <el-alert v-if="thresholds"
          type="info"
          :closable="false"
          show-icon
          style="margin-bottom: 12px"
          :title="`当前推优门槛（可在系统配置中调整）：终期答辩正式成绩 ≥ ${thresholds.min_score} 分，查重率 ≤ ${thresholds.max_plagiarism}%。`"
        />
        <div v-loading="eligibleLoading">
          <el-empty v-if="!eligibleRows.length" description="当前学年暂无达到推优门槛的已发布终期成绩学生" />
          <el-table v-else :data="eligibleRows" class="mat-table">
            <el-table-column label="学生" width="125">
              <template #default="{ row }">
                <strong>{{ row.student_name }}</strong>
                <div class="muted">{{ row.student_no }}</div>
              </template>
            </el-table-column>
            <el-table-column prop="topic_title" label="课题名称" min-width="200" />
            <el-table-column prop="teacher_name" label="指导教师" width="95" />
            <el-table-column prop="final_score" label="终期分" width="80" align="center" />
            <el-table-column label="查重率" width="90" align="center">
              <template #default="{ row }">
                <el-tag v-if="row.plagiarism_rate != null" size="small" :type="row.plagiarism_ok ? 'success' : 'danger'" effect="plain">
                  {{ row.plagiarism_rate }}%
                </el-tag>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>
            <el-table-column label="推优状态" width="110" align="center">
              <template #default="{ row }">
                <el-tag v-if="row.nomination_status" size="small" :type="(STATUS_TAG[row.nomination_status] as any) || 'info'">{{ row.nomination_status_cn }}</el-tag>
                <span v-else class="muted">未提名</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="140">
              <template #default="{ row }">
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
            </el-table-column>
          </el-table>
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
.filter-bar { display: flex; flex-wrap: wrap; gap: 10px; margin: 12px 0; }
.review-copy { white-space: pre-wrap; overflow-wrap: anywhere; }
.warning { color: #a84908; font-size: 13px; }
.el-pagination { margin-top: 16px; flex-wrap: wrap; }
.muted { color: #909399; font-size: 12px; }
</style>
