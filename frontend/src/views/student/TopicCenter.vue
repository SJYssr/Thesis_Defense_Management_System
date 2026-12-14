<template>
  <div class="topic-center">
    <StageStepperBar active-key="SELECTION" />

    <header class="page-heading">
      <div>
        <h1>题目中心</h1>
        <p>浏览全部已发布题目，每个学生仅可最终选择一个题目</p>
      </div>
      <div class="heading-right">
        <el-button type="primary" plain :disabled="applicationBlocked" @click="openPropose()">申报自拟题目</el-button>
        <el-button @click="$router.push('/student/selection')">查看我的选题</el-button>
        <ViewModeToggle v-model="viewMode" storage-key="gx:view:student-topics" />
      </div>
    </header>

    <el-alert v-if="pendingProposal || applicationStatus" :closable="false" type="info" show-icon
      :title="pendingProposal ? '自拟题目待导师审批。如需改选，请先撤回申报。'
        : applicationStatus === 'APPROVED' ? '你已完成本学年选题，可在我的选题查看结果。' : '你已有待审选题，请在我的选题查看或撤回。'" />

    <!-- 我的自拟题目申报状态 -->
    <div v-if="proposals.length" class="proposal-strip">
      <div class="ps-head">
        <strong>我的自拟题目申报（{{ proposals.length }}）</strong>
      </div>
      <div class="ps-list">
        <div v-for="p in proposals" :key="p.id" class="ps-row">
          <div class="ps-main">
            <span class="ps-title">{{ p.title }}</span>
            <span class="ps-meta">意向导师：{{ p.teacher_name || '—' }} · {{ p.topic_type || '综合' }}</span>
            <p v-if="p.proposal_comment" class="ps-comment">审核意见：{{ p.proposal_comment }}</p>
          </div>
          <el-button v-if="p.status === 'PROPOSED'" type="danger" link :disabled="withdrawing" @click="withdraw(p)">撤回申报</el-button>
          <el-button v-else-if="p.id === proposals[0]?.id && canRevise(p)" type="primary" link @click="openPropose(p)">沿用原稿修改</el-button>
          <span class="ps-badge" :class="proposalClass(p.status)">{{ proposalStatusCn(p.status) }}</span>
        </div>
      </div>
    </div>

    <!-- 筛选区 -->
    <div class="filter-card">
      <div class="filter-item">
        <span class="filter-label">关键词</span>
        <el-input v-model="query.keyword" placeholder="题目 / 教师 / 技术栈" clearable class="filter-input" @keyup.enter="onSearch" />
      </div>
      <div class="filter-item">
        <span class="filter-label">专业</span>
        <el-select v-model="query.major_id" placeholder="全部专业" clearable class="filter-select">
          <el-option v-for="m in majors" :key="m.id" :label="m.name" :value="m.id" />
        </el-select>
      </div>
      <div class="filter-item">
        <span class="filter-label">难度</span>
        <el-select v-model="query.difficulty" placeholder="全部难度" clearable class="filter-select">
          <el-option label="简单" value="EASY" />
          <el-option label="中等" value="MEDIUM" />
          <el-option label="困难" value="HARD" />
        </el-select>
      </div>
      <div class="filter-item">
        <span class="filter-label">题目类型</span>
        <el-select v-model="topicType" placeholder="全部类型" clearable class="filter-select">
          <el-option v-for="t in typeOptions" :key="t" :label="t" :value="t" />
        </el-select>
      </div>
      <div class="filter-actions">
        <el-button type="primary" @click="onSearch">查询</el-button>
        <el-button @click="onReset">重置</el-button>
      </div>
    </div>

    <Transition name="view-fade" mode="out-in">
      <!-- 列表视图（默认，与教师/管理端统一） -->
      <div v-if="viewMode === 'table'" key="table" class="table-card">
        <el-table v-loading="loading" :data="items" class="topic-table" empty-text="暂无可选题目">
          <el-table-column type="index" label="序号" width="52" align="center" :index="(i: number) => (page - 1) * pageSize + i + 1" />
          <el-table-column label="题目名称与简介" min-width="260">
            <template #default="{ row }">
              <div class="t-cell">
                <a class="t-link" @click="openDetail(row)">{{ row.title }}</a>
                <p v-if="row.description" class="t-brief">{{ row.description }}</p>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="指导教师" width="110">
            <template #default="{ row }">
              <div class="teacher-cell">
                <span>{{ row.teacher_name || '—' }}</span>
                <small v-if="row.teacher_title">{{ row.teacher_title }}</small>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="面向专业" width="130">
            <template #default="{ row }">{{ row.major_name || '不限' }}</template>
          </el-table-column>
          <el-table-column label="方向 / 难度" width="126" align="center">
            <template #default="{ row }">
              <div class="tag-stack">
                <span class="tc-chip">{{ row.topic_type || '综合' }}</span>
                <span class="tc-chip diff">{{ difficultyCn(row.difficulty) }}</span>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="名额" width="84" align="center">
            <template #default="{ row }">
              <span class="quota-num" :class="{ full: row.approved_count >= row.max_students }">
                {{ row.approved_count }} / {{ row.max_students }}
              </span>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="136" align="center">
            <template #default="{ row }">
              <el-button link type="primary" size="small" @click="openDetail(row)">详情</el-button>
              <el-button v-if="row.approved_count >= row.max_students" link disabled size="small">名额已满</el-button>
              <el-button v-else link type="primary" size="small" :disabled="applicationBlocked" @click="openApply(row)">申请选题</el-button>
            </template>
          </el-table-column>
        </el-table>

        <div class="pagination-bar">
          <span class="page-total">共 {{ total }} 个题目</span>
          <el-pagination
            v-model:current-page="page" :page-size="pageSize" :total="total"
            background layout="prev, pager, next, jumper" class="pager" @current-change="load"
          />
        </div>
      </div>

      <!-- 卡片视图（可选切换） -->
      <div v-else key="card">
        <div v-loading="loading" class="topic-grid">
          <article v-for="t in items" :key="t.id" class="topic-card">
            <h3 class="tc-title" @click="openDetail(t)">{{ t.title }}</h3>
            <p class="tc-meta">指导教师：{{ t.teacher_name || '—' }}<span class="tc-dot" />面向专业：{{ t.major_name || '不限' }}</p>
            <div class="tc-tags">
              <span class="tc-chip">{{ t.topic_type || '综合' }}</span>
              <span class="tc-chip diff">{{ difficultyCn(t.difficulty) }}</span>
            </div>
            <p class="tc-desc">题目简介：{{ t.description || '暂无简介' }}</p>
            <div class="tc-footer">
              <span class="tc-count">已选人数：{{ t.approved_count }} / {{ t.max_students }}</span>
              <div class="tc-actions">
                <el-button size="small" @click="openDetail(t)">详情</el-button>
                <el-button v-if="t.approved_count >= t.max_students" size="small" disabled>名额已满</el-button>
                <el-button v-else size="small" type="primary" :disabled="applicationBlocked" @click="openApply(t)">申请选题</el-button>
              </div>
            </div>
          </article>
        </div>
        <el-empty v-if="!loading && !items.length" description="暂无可选题目" />

        <div class="pagination-bar">
          <span class="page-total">共 {{ total }} 个题目</span>
          <el-pagination
            v-model:current-page="page" :page-size="pageSize" :total="total"
            background layout="prev, pager, next, jumper" class="pager" @current-change="load"
          />
        </div>
      </div>
    </Transition>

    <!-- 题目详情 -->
    <el-dialog v-model="detailVisible" :title="current?.title" width="640px">
      <el-descriptions :column="2" border>
        <el-descriptions-item label="指导教师">{{ current?.teacher_name }}{{ current?.teacher_title ? `（${current.teacher_title}）` : '' }}</el-descriptions-item>
        <el-descriptions-item label="面向专业">{{ current?.major_name || '不限' }}</el-descriptions-item>
        <el-descriptions-item label="题目类型">{{ current?.topic_type || '毕业设计' }}</el-descriptions-item>
        <el-descriptions-item label="难度">{{ difficultyCn(current?.difficulty) }}</el-descriptions-item>
        <el-descriptions-item label="已选人数">{{ current?.approved_count }}/{{ current?.max_students }}</el-descriptions-item>
        <el-descriptions-item label="发布时间">{{ (current?.publish_time || '—').slice(0, 10) }}</el-descriptions-item>
      </el-descriptions>
      <h4 class="detail-sub">题目简介</h4>
      <p class="detail-text">{{ current?.description || '无' }}</p>
      <h4 class="detail-sub">题目要求</h4>
      <p class="detail-text">{{ current?.requirements || '无' }}</p>
      <template #footer>
        <el-button @click="detailVisible = false">关闭</el-button>
        <el-button
          v-if="current && current.approved_count < current.max_students" :disabled="applicationBlocked"
          type="primary"
          @click="detailVisible = false; openApply(current)"
        >申请该题目</el-button>
      </template>
    </el-dialog>

    <!-- 申请选题 -->
    <el-dialog v-model="applyVisible" title="申请选题" width="560px">
      <p class="apply-topic">{{ applyTarget?.title }}</p>
      <el-input
        v-model="applyForm.reason" type="textarea" :rows="5" maxlength="2000" show-word-limit
        placeholder="请说明您选择该题目的原因、相关基础与初步设想（至少 10 字）"
      />
      <template #footer>
        <el-button @click="applyVisible = false">取消</el-button>
        <el-button type="primary" :loading="applying" @click="submitApply">提交申请</el-button>
      </template>
    </el-dialog>

    <!-- 申报自拟题目 -->
    <el-dialog v-model="proposeVisible" title="申报自拟题目" width="600px" append-to-body destroy-on-close>
      <el-alert v-if="revisionNote" :title="'上次退回意见：' + revisionNote" :closable="false" type="warning" />
      <el-form label-position="top">
        <el-form-item label="意向指导教师" required>
          <el-select v-model="proposeForm.teacher_id" filterable placeholder="请选择意向指导教师" style="width: 100%">
            <el-option
              v-for="t in teachers"
              :key="t.id"
              :label="`${t.real_name}${t.title ? `（${t.title}）` : ''}${t.department ? ` · ${t.department}` : ''}`"
              :value="t.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="题目名称" required>
          <el-input v-model="proposeForm.title" maxlength="255" placeholder="请输入自拟题目名称" />
        </el-form-item>
        <div class="propose-grid2">
          <el-form-item label="题目方向">
            <el-select v-model="proposeForm.topic_type" filterable allow-create default-first-option style="width: 100%">
              <el-option v-for="t in typeOptions" :key="t" :label="t" :value="t" />
            </el-select>
          </el-form-item>
          <el-form-item label="预估难度">
            <el-select v-model="proposeForm.difficulty" style="width: 100%">
              <el-option label="简单" value="EASY" />
              <el-option label="中等" value="MEDIUM" />
              <el-option label="困难" value="HARD" />
            </el-select>
          </el-form-item>
        </div>
        <el-form-item label="题目背景与研究内容（至少 10 字）" required>
          <el-input v-model="proposeForm.description" type="textarea" :rows="4" :maxlength="proposalLimit" show-word-limit placeholder="请描述自拟题目的来源背景、拟解决的问题与核心功能" />
        </el-form-item>
        <el-form-item label="预期成果与技术路线（选填）">
          <el-input v-model="proposeForm.requirements" type="textarea" :rows="3" :maxlength="proposalLimit" show-word-limit placeholder="如技术栈、预期交付物、实验指标等" />
        </el-form-item>
      </el-form>
      <TopicAuditSuggestion
        v-if="proposeVisible && !proposing"
        :title="proposeForm.title"
        v-model:description="proposeForm.description"
        v-model:requirements="proposeForm.requirements"
        :limit="proposalLimit"
      />
      <template #footer>
        <el-button @click="proposeVisible = false">取消</el-button>
        <el-button type="primary" :loading="proposing" @click="submitPropose">提交自拟申报</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { useWorkflowRefresh } from '@/utils/useWorkflowRefresh'
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { topicApi, selectionApi } from '@/api/business'
import { userAdminApi } from '@/api/common'
import { useRoute } from 'vue-router'
import { reviewRecordId, useReviewTarget } from '@/utils/useReviewTarget'
import { usePagedList } from '@/utils/usePagedList'
import StageStepperBar from '@/components/StageStepperBar.vue'
import TopicAuditSuggestion from '@/components/TopicAuditSuggestion.vue'
import ViewModeToggle from '@/components/ViewModeToggle.vue'

function readViewMode(key: string): 'table' | 'card' {
  try {
    return localStorage.getItem(key) === 'card' ? 'card' : 'table'
  } catch {
    return 'table'
  }
}

const viewMode = ref<'table' | 'card'>(readViewMode('gx:view:student-topics'))
const majors = ref<{ id: number; name: string }[]>([])
const teachers = ref<{ id: number; real_name: string; title?: string; department?: string }[]>([])
const proposals = ref<any[]>([])
const proposeVisible = ref(false)
const proposing = ref(false)
const proposalLimit = 2000
const proposeForm = reactive({
  teacher_id: null as number | null,
  title: '',
  topic_type: '软件开发',
  difficulty: 'MEDIUM',
  description: '',
  requirements: '',
})

function proposalStatusCn(s: string) {
  if (s === 'PROPOSED') return '待导师审批'
  if (s === 'PROPOSAL_WITHDRAWN') return '已撤回'
  if (s === 'PROPOSAL_REJECTED') return '已退回修改'
  return '已批准立项'
}
function proposalClass(s: string) {
  if (s === 'PROPOSED') return 'ps-pending'
  if (['PROPOSAL_WITHDRAWN', 'PROPOSAL_REJECTED'].includes(s)) return 'ps-rejected'
  return 'ps-approved'
}
const route = useRoute()
const revisionNote = ref('')
const applicationStatus = ref('')
const withdrawing = ref(false)
const pendingProposal = computed(() => proposals.value.some(p => p.status === 'PROPOSED'))
const applicationBlocked = computed(() => !!applicationStatus.value || pendingProposal.value || withdrawing.value)
const canRevise = (p: any) => !applicationBlocked.value && ['PROPOSAL_REJECTED', 'PROPOSAL_WITHDRAWN'].includes(p.status)
let loadVersion = 0
async function loadProposals() {
  const request = ++loadVersion
  const [mine, selections] = await Promise.all([topicApi.myProposals(), selectionApi.mine()])
  if (request !== loadVersion) return
  proposals.value = mine.data || []
  applicationStatus.value = selections.data?.find((item: any) => item.blocks_application)?.status || ''
}
function openPropose(row?: any) {
  if (applicationBlocked.value) return
  revisionNote.value = row?.proposal_comment || ''
  Object.assign(proposeForm, {
    teacher_id: row?.teacher_id ?? null, title: row?.title || '', topic_type: row?.topic_type || '软件开发',
    difficulty: row?.difficulty || 'MEDIUM', description: row?.description || '', requirements: row?.requirements || '',
  })
  proposeVisible.value = true
}
async function withdraw(row: any) {
  if (withdrawing.value) return
  withdrawing.value = true
  try {
    await ElMessageBox.confirm('撤回后导师将无法继续审批。可沿用该稿重新申报，或改选已发布题目。', '撤回自拟题目',
      { confirmButtonText: '确认撤回', cancelButtonText: '取消' })
    await topicApi.withdrawProposal(row.id)
    ElMessage.success('已撤回，原稿已保留')
    await loadProposals()
  } catch (err: any) {
    if (err?.response?.status === 409) await loadProposals()
  } finally { withdrawing.value = false }
}
async function submitPropose() {
  if (!proposeForm.teacher_id) { ElMessage.warning('请选择意向指导教师'); return }
  if (proposeForm.title.trim().length < 2) { ElMessage.warning('请填写题目名称'); return }
  if (proposeForm.description.trim().length < 10) { ElMessage.warning('题目背景与研究内容至少 10 个字'); return }
  proposing.value = true
  try {
    await topicApi.propose({ ...proposeForm })
    ElMessage.success('自拟题目已提交，请等待意向导师审核')
    proposeVisible.value = false
    await loadProposals()
  } catch { /* 拦截器已提示 */ }
  finally { proposing.value = false }
}
const topicType = ref('')
const query = reactive({ keyword: '', difficulty: '', major_id: null as number | null })
const { page, pageSize, rows: items, total, loading, load, reload, search: onSearch } = usePagedList<any>(
  topicApi.list,
  () => ({
    keyword: query.keyword || undefined,
    difficulty: query.difficulty || undefined,
    major_id: query.major_id || undefined,
    topic_type: topicType.value || undefined,
  }),
  12,
)

const typeOptions = computed(() =>
  [...new Set(['软件开发', '算法研究', '应用研究', '硬件设计', ...items.value.map(t => t.topic_type || '').filter(Boolean)])])

function difficultyCn(diff?: string | null) {
  return ({ EASY: '简单', MEDIUM: '中等', HARD: '困难' } as Record<string, string>)[diff || ''] || '中等'
}

function onReset() {
  Object.assign(query, { keyword: '', difficulty: '', major_id: null })
  topicType.value = ''
  return onSearch()
}

const detailVisible = ref(false)
const current = ref<any>(null)
function openDetail(row: any) { current.value = row; detailVisible.value = true }

const applyVisible = ref(false)
const applyTarget = ref<any>(null)
const applyForm = reactive({ topic_id: 0, reason: '' })
const applying = ref(false)

function openApply(row: any) {
  if (applicationBlocked.value) return
  applyTarget.value = row
  applyForm.topic_id = row.id
  applyForm.reason = ''
  applyVisible.value = true
}

async function submitApply() {
  if (applyForm.reason.trim().length < 10) {
    ElMessage.warning('选题理由至少 10 个字')
    return
  }
  applying.value = true
  try {
    await selectionApi.apply({ ...applyForm })
    ElMessage.success('选题申请已提交，请等待教师审核')
    applyVisible.value = false
    applicationStatus.value = 'PENDING'
    await Promise.all([reload(), loadProposals()])
  } catch {
    /* 拦截器已提示 */
  } finally {
    applying.value = false
  }
}

onMounted(async () => {
  load()
  if (!reviewRecordId(route.query.review)) void loadProposals()
  try { majors.value = (await userAdminApi.majors()).data } catch { /* 忽略 */ }
  try { teachers.value = (await userAdminApi.teachers()).data || [] } catch { /* 忽略 */ }
})

const busy = () => detailVisible.value || proposeVisible.value || applyVisible.value || applying.value || proposing.value || withdrawing.value
useWorkflowRefresh(() => Promise.all([reload(), loadProposals()]), busy)
// 只从最新一份被退回的申报恢复原稿，旧通知不能自动开启重复申请。
useReviewTarget(busy, row => {
  const latest = proposals.value[0]
  if (latest?.id === row.id && canRevise(latest)) openPropose(latest)
}, async () => {
  await loadProposals()
  return { data: { items: proposals.value } }
})
</script>

<style scoped>
.page-heading {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}
.page-heading h1 { font-size: 22px; font-weight: 600; color: #18181b; letter-spacing: -0.02em; margin: 0 0 4px; }
.page-heading p { color: #71717a; font-size: 13px; margin: 0; }
.heading-right { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }

/* 筛选区 */
.filter-card {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
  padding: 14px 18px;
  margin-bottom: 14px;
}
.filter-item { display: flex; align-items: center; gap: 8px; }
.filter-label { font-size: 13px; color: #52525b; white-space: nowrap; }
.filter-input { width: 210px; }
.filter-select { width: 144px; }
.filter-actions { margin-left: auto; display: flex; gap: 8px; }

/* 列表视图 */
.topic-table :deep(thead th .cell) { white-space: nowrap; }
.topic-table :deep(td .cell) { white-space: normal; line-height: 1.5; }
.t-cell { display: flex; flex-direction: column; gap: 3px; }
.t-link {
  color: #18181b;
  font-weight: 600;
  font-size: 13.5px;
  cursor: pointer;
  word-break: break-word;
  transition: color 0.14s ease;
}
.t-link:hover { color: #1b5e4a; }
.t-brief { margin: 0; font-size: 12px; color: #71717a; line-height: 1.5; word-break: break-word; }
.teacher-cell { display: flex; flex-direction: column; gap: 1px; font-size: 13px; color: #27272a; }
.teacher-cell small { font-size: 11px; color: #71717a; }
.tag-stack { display: flex; align-items: center; justify-content: center; gap: 5px; flex-wrap: wrap; }
.quota-num { font-size: 13px; font-weight: 600; color: #1b5e4a; font-variant-numeric: tabular-nums; }
.quota-num.full { color: #a1a1aa; }

/* 卡片视图 */
.topic-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
  min-height: 120px;
}
.topic-card {
  background: #fff;
  border-radius: 10px;
  padding: 20px;
  border: 1px solid #e6e6e1;
  box-shadow: 0 1px 2px rgba(24, 24, 27, 0.03);
  display: flex;
  flex-direction: column;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.topic-card:hover { border-color: #d4d4cd; box-shadow: 0 6px 20px -8px rgba(24, 24, 27, 0.08); }
.tc-title {
  font-size: 15.5px;
  color: #18181b;
  margin: 0 0 8px;
  line-height: 1.45;
  cursor: pointer;
  word-break: break-word;
}
.tc-title:hover { color: #1b5e4a; }
.tc-meta { font-size: 12px; color: #71717a; margin: 0 0 12px; }
.tc-dot { display: inline-block; width: 3px; height: 3px; border-radius: 50%; background: #d4d4cd; margin: 0 8px; vertical-align: middle; }
.tc-tags { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 12px; }
.tc-chip {
  display: inline-block;
  color: #1b5e4a;
  background: #edf5f1;
  border-radius: 5px;
  font-size: 11.5px;
  line-height: 20px;
  padding: 1px 8px;
  font-weight: 500;
  white-space: nowrap;
}
.tc-chip.diff { color: #3f3f46; background: #f3f3ef; }
.tc-desc {
  flex: 1;
  color: #52525b;
  font-size: 13px;
  line-height: 1.65;
  margin: 0 0 14px;
  word-break: break-word;
}
.tc-footer { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.tc-count { font-size: 12.5px; color: #52525b; font-variant-numeric: tabular-nums; }
.tc-actions { display: flex; gap: 8px; }

/* 视图切换微动效 */
.view-fade-enter-active,
.view-fade-leave-active {
  transition: opacity 150ms cubic-bezier(0.22, 1, 0.36, 1), transform 150ms cubic-bezier(0.22, 1, 0.36, 1);
}
.view-fade-enter-from { opacity: 0; transform: translateY(4px); }
.view-fade-leave-to { opacity: 0; transform: translateY(-2px); }

/* 分页 */
.pagination-bar { display: flex; align-items: center; padding: 14px 2px 0; }
.page-total { font-size: 12.5px; color: #71717a; margin-right: 12px; }
.pager { margin-left: auto; }

/* 详情与申请 */
.detail-sub { margin: 16px 0 8px; color: #18181b; font-size: 14px; }
.detail-text {
  white-space: pre-wrap;
  color: #3f3f46;
  background: #fafaf8;
  border: 1px solid #efefe9;
  border-radius: 6px;
  padding: 12px;
  margin: 0;
  line-height: 1.7;
}
.apply-topic { font-size: 14px; font-weight: 600; color: #18181b; margin: 0 0 12px; }
.proposal-strip {
  background: #fff;
  border: 1px solid #e6e6e1;
  border-radius: 10px;
  padding: 14px 18px;
  margin-bottom: 14px;
}
.ps-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px; font-size: 13.5px; color: #18181b; }
.ps-list { display: flex; flex-direction: column; gap: 8px; }
.ps-row { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; padding: 10px 12px; background: #fafaf8; border-radius: 8px; border: 1px solid #efefe9; }
.ps-main { min-width: 0; flex: 1; }
.ps-title { display: block; font-size: 13.5px; font-weight: 600; color: #18181b; word-break: break-word; }
.ps-meta { font-size: 12px; color: #71717a; }
.ps-comment { margin: 4px 0 0; font-size: 12px; color: #925b0a; }
.ps-badge { font-size: 11.5px; font-weight: 500; padding: 2px 9px; border-radius: 5px; white-space: nowrap; flex-shrink: 0; }
.ps-pending { color: #925b0a; background: #fdf6e7; }
.ps-approved { color: #1b5e4a; background: #edf5f1; }
.ps-rejected { color: #9f2831; background: #fceef0; }
.propose-grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }

@media (max-width: 1100px) {
  .topic-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .filter-actions { margin-left: 0; }
}
@media (max-width: 720px) {
  .topic-grid { grid-template-columns: minmax(0, 1fr); }
  .filter-item { width: 100%; }
  .filter-input, .filter-select { width: 100%; flex: 1; }
  .filter-actions { width: 100%; }
}
</style>
