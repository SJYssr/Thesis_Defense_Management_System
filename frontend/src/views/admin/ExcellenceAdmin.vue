<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { excellenceApi } from '@/api/defense'
import { academicYearApi } from '@/api/common'
import { aiEnabled } from '@/stores/app'
import { streamWorkflowAssist } from '@/utils/aiWorkflow'
import { downloadBlob } from '@/utils/download'

const draftingReason = ref(false)
async function draftNominationReason() {
  if (!nomForm.cycle_id || draftingReason.value) return
  draftingReason.value = true
  try {
    const res = await streamWorkflowAssist('excellence_reason', { cycle_id: nomForm.cycle_id }, {
      onError: (m) => ElMessage.warning(m),
    })
    if (res?.nomination_reason) {
      nomForm.nomination_reason = res.nomination_reason
      ElMessage.success('已生成规范推荐理由')
    }
  } catch (e: any) {
    ElMessage.warning(e?.message || 'AI 起草推荐理由暂不可用')
  } finally {
    draftingReason.value = false
  }
}

const activeTab = ref('nominations')
const years = ref<string[]>([])
const activeYear = ref('')
const statusFilter = ref('')
const levelFilter = ref('')

const loading = ref(false)
const rows = ref<any[]>([])
const eligibleLoading = ref(false)
const eligibleRows = ref<any[]>([])
const thresholds = ref({ min_score: 90, max_plagiarism: 15 })
const exporting = ref(false)

const nomDialog = ref(false)
const nomSubmitting = ref(false)
const nomForm = reactive({ cycle_id: 0, student_name: '', topic_title: '', award_level: 'COLLEGE', nomination_reason: '' })

const STATUS_TAG: Record<string, string> = { NOMINATED: 'warning', APPROVED: 'success', REJECTED: 'danger' }

async function loadNominations() {
  loading.value = true
  try {
    const res = await excellenceApi.adminList({
      academic_year: activeYear.value || undefined,
      status: statusFilter.value || undefined,
      award_level: levelFilter.value || undefined,
    })
    rows.value = res.data || []
  } catch { /* 已提示 */ }
  finally { loading.value = false }
}

async function loadEligible() {
  eligibleLoading.value = true
  try {
    const res = await excellenceApi.eligible(activeYear.value || undefined)
    eligibleRows.value = res.data?.items || []
    if (res.data?.thresholds) thresholds.value = res.data.thresholds
  } catch { /* 已提示 */ }
  finally { eligibleLoading.value = false }
}

async function reloadAll() {
  await Promise.all([loadNominations(), loadEligible()])
}

async function approve(row: any, awardLevel?: string) {
  const targetLevel = awardLevel || row.award_level || 'COLLEGE'
  const label = targetLevel === 'UNIVERSITY' ? '校级优秀' : '院级优秀'
  const { value } = await ElMessageBox.prompt(`确认评定为「${label}毕业论文」？可填写教务终审评语（选填）`, `终审通过 - ${row.student_name}`, {
    confirmButtonText: `批准为${label}`, cancelButtonText: '取消', inputValue: `同意评定为${label}毕业论文`,
  })
  await excellenceApi.adminApprove(row.id, { award_level: targetLevel, comment: value || '' })
  ElMessage.success(`已批准为${label}毕业论文，已自动收录全校展馆`)
  await reloadAll()
}

async function rejectOrRevoke(row: any) {
  const isRevoke = row.status === 'APPROVED'
  const { value } = await ElMessageBox.prompt(`请填写${isRevoke ? '撤销' : '驳回'}原因（必填）`, isRevoke ? '撤销优秀评选' : '驳回推优提名', {
    inputPattern: /\S+/, inputErrorMessage: '原因必填', confirmButtonText: '确认', cancelButtonText: '取消',
  })
  await excellenceApi.adminReject(row.id, value)
  ElMessage.success(isRevoke ? '已撤销优秀评选' : '已驳回推优提名')
  await reloadAll()
}

async function exportXlsx() {
  exporting.value = true
  try {
    const res: any = await excellenceApi.exportXlsx(activeYear.value || undefined)
    downloadBlob(res instanceof Blob ? res : new Blob([res]), `优秀毕业论文汇总表_${activeYear.value || '当前学年'}.xlsx`)
  } catch { /* 已提示 */ }
  finally { exporting.value = false }
}

function openNominate(row: any) {
  nomForm.cycle_id = row.cycle_id
  nomForm.student_name = row.student_name
  nomForm.topic_title = row.topic_title
  nomForm.award_level = 'COLLEGE'
  nomForm.nomination_reason = ''
  nomDialog.value = true
}

async function submitNomination() {
  if (nomForm.nomination_reason.trim().length < 5) {
    ElMessage.warning('请填写不少于 5 个字的推荐理由')
    return
  }
  nomSubmitting.value = true
  try {
    await excellenceApi.nominate({
      cycle_id: nomForm.cycle_id,
      award_level: nomForm.award_level,
      nomination_reason: nomForm.nomination_reason.trim(),
    })
    ElMessage.success('已提交提名')
    nomDialog.value = false
    await reloadAll()
  } catch { /* 已提示 */ }
  finally { nomSubmitting.value = false }
}

onMounted(async () => {
  const { data } = await academicYearApi.list()
  years.value = data.years || []
  activeYear.value = data.active_year || ''
  await reloadAll()
})
</script>

<template>
  <div class="page-wrap">
    <div class="table-card">
      <div class="tab-bar">
        <div class="tabs">
          <div class="tab" :class="{ active: activeTab === 'nominations' }" @click="activeTab = 'nominations'">推优评审名单（{{ rows.length }}）</div>
          <div class="tab" :class="{ active: activeTab === 'eligible' }" @click="activeTab = 'eligible'">达标候选学生（{{ eligibleRows.length }}）</div>
        </div>
        <div class="tab-actions">
          <el-select v-model="activeYear" style="width: 140px" @change="reloadAll">
            <el-option v-for="y in years" :key="y" :label="y" :value="y" />
          </el-select>
          <el-button :loading="exporting" @click="exportXlsx">导出获奖汇总表（Excel）</el-button>
        </div>
      </div>

      <template v-if="activeTab === 'nominations'">
        <div class="filter-bar">
          <el-select v-model="statusFilter" placeholder="全部状态" clearable style="width: 130px" @change="loadNominations">
            <el-option label="待教务终审" value="NOMINATED" />
            <el-option label="已评为优秀" value="APPROVED" />
            <el-option label="未通过" value="REJECTED" />
          </el-select>
          <el-select v-model="levelFilter" placeholder="全部级别" clearable style="width: 130px" @change="loadNominations">
            <el-option label="院级优秀" value="COLLEGE" />
            <el-option label="校级优秀" value="UNIVERSITY" />
          </el-select>
        </div>
        <div v-loading="loading">
          <el-empty v-if="!rows.length" description="当前学年暂无优秀论文推优记录" />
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
            <el-table-column prop="nomination_reason" label="推荐理由" min-width="180" show-overflow-tooltip />
            <el-table-column label="状态" width="105" align="center">
              <template #default="{ row }">
                <el-tag size="small" :type="(STATUS_TAG[row.status] as any) || 'info'">{{ row.status_cn }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="210">
              <template #default="{ row }">
                <template v-if="row.status !== 'APPROVED'">
                  <el-button size="small" type="success" text @click="approve(row, 'COLLEGE')">评为院优</el-button>
                  <el-button size="small" type="primary" text @click="approve(row, 'UNIVERSITY')">评为校优</el-button>
                  <el-button v-if="row.status === 'NOMINATED'" size="small" type="danger" text @click="rejectOrRevoke(row)">驳回</el-button>
                </template>
                <el-button v-else size="small" type="warning" text @click="rejectOrRevoke(row)">撤销评定</el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </template>

      <template v-else>
        <el-alert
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
            <el-table-column label="操作" width="100">
              <template #default="{ row }">
                <el-button
                  v-if="!row.nomination_status || row.nomination_status === 'REJECTED'"
                  size="small"
                  type="primary"
                  text
                  :disabled="!row.plagiarism_ok"
                  @click="openNominate(row)"
                >直接提名</el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </template>
    </div>

    <el-dialog v-model="nomDialog" title="教务直接提名优秀毕业论文" width="500px">
      <el-form label-width="85px">
        <el-form-item label="学生">{{ nomForm.student_name }}</el-form-item>
        <el-form-item label="课题">{{ nomForm.topic_title }}</el-form-item>
        <el-form-item label="推荐级别">
          <el-radio-group v-model="nomForm.award_level">
            <el-radio value="COLLEGE">院级优秀</el-radio>
            <el-radio value="UNIVERSITY">校级优秀</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="推荐理由">
          <div v-if="aiEnabled" style="width:100%;display:flex;justify-content:flex-end;margin-bottom:4px">
            <el-button link type="primary" size="small" :loading="draftingReason" @click="draftNominationReason">AI 起草规范推荐理由</el-button>
          </div>
          <el-input v-model="nomForm.nomination_reason" type="textarea" :rows="4" maxlength="2000" show-word-limit placeholder="填写推优说明与亮点摘要" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="nomDialog = false">取消</el-button>
        <el-button type="primary" :loading="nomSubmitting" @click="submitNomination">提交提名</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.filter-bar { display: flex; gap: 10px; margin-bottom: 14px; }
.muted { color: #909399; font-size: 12px; }
</style>
