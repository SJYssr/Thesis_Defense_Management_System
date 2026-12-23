<template>
  <div class="topics-page">
    <MetricStrip :items="statCards" />

    <!-- 顶部标签切换：我的出题 / 学生自拟审批 -->
    <div class="mode-tabs">
      <button class="mode-tab" :class="{ active: activeTab === 'mine' }" @click="activeTab = 'mine'">
        我的出题（{{ summary.total }}）
      </button>
      <button class="mode-tab" :class="{ active: activeTab === 'proposals' }" @click="switchToProposals">
        学生自拟审批
        <span v-if="pendingProposalsCount" class="mode-badge">{{ pendingProposalsCount }}</span>
      </button>
    </div>

    <!-- 学生自拟审批面板 -->
    <div v-if="activeTab === 'proposals'" class="table-card">
      <div class="proposal-toolbar">
        <el-input v-model="propQuery.keyword" placeholder="搜索学生姓名 / 学号 / 自拟题目" clearable style="width: 260px" @keyup.enter="searchProposals" />
        <el-select v-model="propQuery.status" placeholder="全部状态" clearable style="width: 140px" @change="searchProposals">
          <el-option label="待审批" value="PROPOSED" />
          <el-option label="已批准立项" value="CLOSED" />
          <el-option label="已退回" value="PROPOSAL_REJECTED" />
          <el-option label="已撤回" value="PROPOSAL_WITHDRAWN" />
        </el-select>
        <el-button type="primary" @click="searchProposals">查询</el-button>
      </div>
      <el-table v-loading="propLoading" :data="proposalRows" class="topic-table" empty-text="暂无学生自拟题目申报">
        <el-table-column label="申报学生" width="130">
          <template #default="{ row }">
            <div class="stu-cell">
              <strong>{{ row.proposer_student_name || '—' }}</strong>
              <small>{{ row.proposer_student_no || '' }}</small>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="自拟题目与背景" min-width="260">
          <template #default="{ row }">
            <div class="prop-cell">
              <span class="topic-title">{{ row.title }}</span>
              <p v-if="row.description" class="prop-desc">{{ row.description }}</p>
              <p v-if="row.proposal_comment" class="prop-comment">审核意见：{{ row.proposal_comment }}</p>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="方向 / 难度" width="110" align="center">
          <template #default="{ row }">
            <span>{{ row.topic_type || '综合' }}</span>
            <small class="prop-sub">{{ DIFF_CN[row.difficulty || ''] || '中等' }}</small>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="96" align="center">
          <template #default="{ row }">
            <span class="status-tag" :class="row.status === 'PROPOSED' ? 's-pending' : row.status === 'CLOSED' ? 's-published' : 's-closed'">
              {{ proposalLabel(row.status) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="申报时间" width="152" align="center">
          <template #default="{ row }">{{ (row.created_at || '').replace('T', ' ').slice(0, 19) || '—' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="150" align="center">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openProposal(row)">
              {{ row.status === 'PROPOSED' ? '审核申报' : '查看详情' }}
            </el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination v-model:current-page="propPage" :page-size="propSize" :total="propTotal"
        layout="total, prev, pager, next" hide-on-single-page @current-change="loadProposals" />
    </div>

    <!-- 主体两栏 -->
    <div v-else class="topic-layout">
      <div class="topic-main">
        <!-- 筛选区 -->
        <div class="filter-card">
          <div class="filter-row">
            <div class="filter-item grow">
              <span class="filter-label">题目名称</span>
              <el-input v-model="query.keyword" placeholder="请输入题目名称" clearable class="filter-input" @keyup.enter="onSearch" />
            </div>
            <div class="filter-item">
              <span class="filter-label">题目方向</span>
              <el-select v-model="query.topicType" class="filter-select" clearable placeholder="全部方向">
                <el-option v-for="t in typeOptions" :key="t" :label="t" :value="t" />
              </el-select>
            </div>
            <div class="filter-item">
              <span class="filter-label">发布状态</span>
              <el-select v-model="query.status" class="filter-select" clearable placeholder="全部状态">
                <el-option label="已发布" value="PUBLISHED" />
                <el-option label="待发布" value="DRAFT" />
                <el-option label="已关闭" value="CLOSED" />
              </el-select>
            </div>
            <div class="filter-actions">
              <el-button type="primary" @click="onSearch"><el-icon><Search /></el-icon>&nbsp;查询</el-button>
              <el-button class="reset-btn" @click="onReset"><el-icon><Refresh /></el-icon>&nbsp;重置</el-button>
            </div>
          </div>
        </div>

        <!-- 表格卡 -->
        <div class="table-card">
          <div class="table-toolbar">
            <div class="toolbar-left">
              <el-button type="primary" @click="openCreate"><el-icon><Plus /></el-icon>&nbsp;新增题目</el-button>
              <el-button type="success" @click="onBatchPublish"><el-icon><VideoPlay /></el-icon>&nbsp;批量发布</el-button>
              <el-button type="warning" plain @click="onBatchClose">批量下架</el-button>
              <el-button type="danger" plain @click="onBatchDelete"><el-icon><Delete /></el-icon>&nbsp;批量删除</el-button>
            </div>
          </div>

          <el-table v-loading="loading" :data="pagedRows" class="topic-table" empty-text="暂无符合条件的题目" @selection-change="onSelectionChange">
            <el-table-column type="selection" width="38" />
            <el-table-column prop="index" label="序号" width="44" align="center" />
            <el-table-column prop="title" label="题目名称" min-width="220">
              <template #default="{ row }">
                <span class="topic-title">{{ row.title }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="topic_type" label="题目方向" width="96" align="center">
              <template #default="{ row }">
                <span v-if="row.topic_type" class="type-tag" :class="row.typeClass">{{ row.topic_type }}</span>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>
            <el-table-column label="选题人数" width="76" align="center">
              <template #default="{ row }">{{ row.approved_count }}/{{ row.max_students }}</template>
            </el-table-column>
            <el-table-column label="待审申请" width="72" align="center">
              <template #default="{ row }">
                <el-badge v-if="row.pending_count" :value="row.pending_count" type="warning" />
                <span v-else class="muted">0</span>
              </template>
            </el-table-column>
            <el-table-column label="发布状态" width="80" align="center">
              <template #default="{ row }">
                <span class="status-tag" :class="row.statusClass">{{ row.statusCn }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="createdAt" label="创建时间" width="110" align="center" sortable sort-by="createdAt">
              <template #default="{ row }">
                <span class="date-cell" :title="row.createdAt">{{ (row.createdAt || '').slice(0, 10) || '—' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="134" align="center">
              <template #default="{ row }">
                <el-button v-if="row.origin !== 'STUDENT' && row.status !== 'CLOSED'" link type="primary" size="small" @click="openEdit(row)">编辑</el-button>
                <el-button link type="primary" size="small" @click="viewDetail(row)">详情</el-button>
                <el-dropdown v-if="row.origin !== 'STUDENT'" trigger="hover" class="more-drop">
                  <el-button link type="primary" size="small">更多<el-icon><ArrowDown /></el-icon></el-button>
                  <template #dropdown>
                    <el-dropdown-menu>
                      <el-dropdown-item v-if="row.status === 'DRAFT'" @click="onPublish(row)">发布</el-dropdown-item>
                      <el-dropdown-item v-if="row.status === 'PUBLISHED'" @click="onClose(row)">下架</el-dropdown-item>
                      <el-dropdown-item v-if="row.status !== 'PUBLISHED'" @click="onDelete(row)">删除</el-dropdown-item>
                    </el-dropdown-menu>
                  </template>
                </el-dropdown>
              </template>
            </el-table-column>
          </el-table>

          <div class="pagination-bar">
            <span class="page-total">共 {{ filteredTotal }} 条数据</span>
            <el-select v-model="pageSize" size="small" class="page-size" @change="onSearch">
              <el-option label="10条/页" :value="10" />
              <el-option label="20条/页" :value="20" />
            </el-select>
            <el-pagination
              v-model:current-page="page" :page-size="pageSize" :total="filteredTotal"
              background layout="prev, pager, next, jumper" class="pager" @current-change="loadRows"
            />
          </div>
        </div>
      </div>

    </div>

    <!-- 新增/编辑题目: 弹窗（不再常驻右侧占位） -->
    <el-dialog v-model="formVisible" :title="form.id ? '编辑题目' : '新增题目'" width="640px"
               append-to-body destroy-on-close @closed="resetForm">
        <div class="panel-body">
          <div class="form-item">
            <label class="form-label required">题目名称</label>
            <el-input v-model="form.title" type="textarea" :rows="2" maxlength="100" show-word-limit placeholder="请输入题目名称" />
          </div>
          <div class="form-item">
            <label class="form-label required">题目方向</label>
            <el-select v-model="form.topic_type" filterable allow-create default-first-option placeholder="请选择题目方向" style="width: 100%">
              <el-option v-for="t in TYPE_PRESETS" :key="t" :label="t" :value="t" />
            </el-select>
          </div>
          <div class="form-item">
            <label class="form-label required">题目简介</label>
            <el-input v-model="form.description" type="textarea" :rows="4" :maxlength="topicLimit" show-word-limit placeholder="请输入题目简介" />
          </div>
          <div class="form-item">
            <label class="form-label required">研究要求</label>
            <el-input v-model="form.requirements" type="textarea" :rows="4" :maxlength="topicLimit" show-word-limit placeholder="请输入研究要求" />
          </div>
          <TopicAuditSuggestion
            v-if="formVisible && !saving"
            :topic-id="form.id || undefined"
            :title="form.title"
            v-model:description="form.description"
            v-model:requirements="form.requirements"
            :limit="topicLimit"
          />
          <div class="form-row2">
            <div class="form-item">
              <label class="form-label">难度</label>
              <el-select v-model="form.difficulty" style="width: 100%">
                <el-option label="简单" value="EASY" />
                <el-option label="中等" value="MEDIUM" />
                <el-option label="困难" value="HARD" />
              </el-select>
            </div>
            <div class="form-item">
              <label class="form-label">最大名额</label>
              <el-input-number v-model="form.max_students" :min="1" :max="10" style="width: 100%" />
            </div>
          </div>
          <div v-if="!form.id" class="form-item">
            <label class="form-label required">发布状态</label>
            <el-radio-group v-model="form.publishNow">
              <el-radio value="now">立即发布</el-radio>
              <el-radio value="draft">保存为草稿</el-radio>
            </el-radio-group>
          </div>
          <div v-else class="form-item">
            <label class="form-label">当前状态</label>
            <span class="status-tag" :class="editingStatusClass">{{ editingStatusCn }}</span>
          </div>
        </div>
        <div class="panel-footer">
          <el-button @click="formVisible = false">取消</el-button>
          <el-button type="primary" :loading="saving" @click="save">确定</el-button>
        </div>
    </el-dialog>

    <el-dialog v-model="proposalVisible" title="学生自拟题目" width="min(640px, 92vw)" destroy-on-close
      :show-close="!deciding" :close-on-click-modal="false" :close-on-press-escape="!deciding">
      <template v-if="proposal">
        <strong>{{ proposal.title }}</strong>
        <p>{{ proposal.proposer_student_name }} · {{ proposal.proposer_student_no }} · {{ proposalLabel(proposal.status) }}</p>
        <h4 class="detail-sub">背景与研究内容</h4>
        <p class="detail-text">{{ proposal.description }}</p>
        <h4 class="detail-sub">预期成果与要求</h4>
        <p class="detail-text">{{ proposal.requirements || '未填写' }}</p>
        <p v-if="proposal.proposal_comment">审核意见：{{ proposal.proposal_comment }}</p>
        <el-alert v-if="staleProposal" type="warning" :closable="false" title="学生已撤回或其他窗口已处理，未提交本次意见。">
          <p v-if="proposalComment">本窗口的意见：{{ proposalComment }}</p>
        </el-alert>
        <template v-if="!staleProposal && proposal.status === 'PROPOSED'">
          <AiSuggestion v-if="proposalVisible && !deciding && proposal.title.trim().length >= 4"
            scene="topic_audit" title="选题体检" :auto="true" :delay="1100"
            :payload="{ proposal_id: proposal.id }" @stale="staleProposal = true"
            v-slot="{ result }">
            <p>{{ result.verdict }}</p>
            <ul><li v-for="risk in result.risks" :key="risk">{{ risk }}</li></ul>
            <p v-for="item in result.similar_topics" :key="item.topic_id">相近题目 · {{ item.title }}</p>
          </AiSuggestion>
          <el-input v-model="proposalComment" type="textarea" :rows="3" maxlength="500" show-word-limit
            :disabled="deciding" placeholder="填写审核意见。退回时请说明修改方向，批准后自动完成选题。" />
        </template>
      </template>
      <template #footer>
        <el-button :disabled="deciding" @click="proposalVisible = false">关闭</el-button>
        <template v-if="!staleProposal && proposal?.status === 'PROPOSED'">
          <el-button type="danger" plain :disabled="deciding || !proposalComment.trim()" @click="decide(false)">退回修改</el-button>
          <el-button type="primary" :disabled="deciding" @click="decide(true)">批准并立项</el-button>
        </template>
      </template>
    </el-dialog>

    <!-- 查看详情 -->
    <el-dialog v-model="detailVisible" :title="detail?.title" width="620px">
      <el-descriptions :column="2" border>
        <el-descriptions-item label="题目方向">{{ detail?.topic_type || '—' }}</el-descriptions-item>
        <el-descriptions-item label="难度">{{ detail?.difficultyCn }}</el-descriptions-item>
        <el-descriptions-item label="选题人数">{{ detail?.approved_count }}/{{ detail?.max_students }}</el-descriptions-item>
        <el-descriptions-item label="待审申请">{{ detail?.pending_count }}</el-descriptions-item>
        <el-descriptions-item label="发布状态">{{ detail?.statusCn }}</el-descriptions-item>
        <el-descriptions-item label="创建时间">{{ detail?.createdAt }}</el-descriptions-item>
      </el-descriptions>
      <h4 class="detail-sub">题目简介</h4>
      <p class="detail-text">{{ detail?.description || '暂无简介' }}</p>
      <h4 class="detail-sub">研究要求</h4>
      <p class="detail-text">{{ detail?.requirements || '暂无要求' }}</p>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import MetricStrip from '@/components/MetricStrip.vue'
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search, Refresh, Plus, VideoPlay, Delete, ArrowDown, Files, CircleCheck, Clock, CircleClose } from '@element-plus/icons-vue'
import TopicAuditSuggestion from '@/components/TopicAuditSuggestion.vue'
import { topicApi } from '@/api/business'
import { useRoute, useRouter } from 'vue-router'
import AiSuggestion from '@/components/AiSuggestion.vue'
import { useWorkflowRefresh } from '@/utils/useWorkflowRefresh'
import { useReviewTarget } from '@/utils/useReviewTarget'
import { usePagedList } from '@/utils/usePagedList'

interface TopicItem {
  origin: string
  id: number; title: string; description: string | null; requirements: string | null
  topic_type: string | null; difficulty: string | null; max_students: number
  approved_count: number; pending_count: number; status: string
  publish_time: string | null; created_at: string | null
}
interface TopicRow extends TopicItem {
  index: number; statusCn: string; statusClass: string; typeClass: string
  difficultyCn: string; createdAt: string
}

const TYPE_CLASS: Record<string, string> = {
  软件开发: 't-blue', 硬件设计: 't-cyan', 算法研究: 't-green', 应用研究: 't-purple', 其他: 't-gray',
}
const TYPE_PRESETS = Object.keys(TYPE_CLASS).filter(t => t !== '其他')
const DIFF_CN: Record<string, string> = { EASY: '简单', MEDIUM: '中等', HARD: '困难' }

const saving = ref(false)
const activeTab = ref<'mine' | 'proposals'>('mine')
const route = useRoute()
const router = useRouter()
interface Proposal extends TopicItem {
  proposer_student_name: string
  proposer_student_no: string
  proposal_comment?: string
}
const pendingProposalsCount = ref(0)
const propQuery = reactive({ keyword: '', status: 'PROPOSED' })
const { rows: proposalRows, loading: propLoading, total: propTotal, page: propPage, pageSize: propSize,
  load: loadProposals, search: searchProposals, reload: reloadProposals } = usePagedList<Proposal>(
    topicApi.teacherProposals,
    () => ({ status: propQuery.status || undefined, keyword: propQuery.keyword.trim() || undefined }), 10)
const proposal = ref<Proposal>()
const proposalVisible = ref(false)
const proposalComment = ref('')
const deciding = ref(false)
const staleProposal = ref(false)
const proposalStatuses: Record<string, string> = {
  PROPOSED: '待审批', PROPOSAL_REJECTED: '已退回', PROPOSAL_WITHDRAWN: '已撤回', CLOSED: '已立项',
}
function proposalLabel(status: string) { return proposalStatuses[status] || status }

async function refreshProposals() {
  const res = await topicApi.teacherProposals({ page: 1, page_size: 1, status: 'PROPOSED' })
  pendingProposalsCount.value = res.data.total || 0
  if (activeTab.value === 'proposals') {
    await reloadProposals()
    if (!proposalRows.value.length && propPage.value > 1) await searchProposals()
  }
}
function switchToProposals() {
  activeTab.value = 'proposals'
  void loadProposals()
}
function openProposal(row: Proposal) {
  if (activeTab.value !== 'proposals') switchToProposals()
  staleProposal.value = false
  proposal.value = row
  proposalComment.value = ''
  proposalVisible.value = true
}
async function decide(approve: boolean) {
  const row = proposal.value
  if (!row || row.status !== 'PROPOSED' || deciding.value || staleProposal.value) return
  const comment = proposalComment.value.trim()
  if (!approve && !comment) return
  deciding.value = true
  try {
    const res = approve
      ? await topicApi.approveProposal(row.id, comment || undefined)
      : await topicApi.rejectProposal(row.id, comment)
    ElMessage.success(approve ? '已批准立项并完成选题' : '已退回，学生可沿用原稿修改')
    const cycle = res.data?.next_task_cycle
    const follow = approve && proposalVisible.value && route.path === '/teacher/topics'
      && Number.isSafeInteger(cycle) && cycle > 0 && !selected.value.length
    proposalVisible.value = false
    if (follow) {
      await router.push({ path: '/teacher/task-books', query: { review: String(cycle), from: 'proposal' } })
    } else await Promise.all([refreshProposals(), refresh()])
  } catch (error: any) {
    if (error?.response?.status === 409) {
      const latest = await topicApi.teacherProposals({ page: 1, page_size: 1, record_id: row.id })
      const current = latest.data.items[0]
      staleProposal.value = current?.status !== 'PROPOSED'
      if (current) proposal.value = current
      await refreshProposals()
    }
  } finally { deciding.value = false }
}
const selected = ref<TopicRow[]>([])
const summary = reactive({ total: 0, published: 0, draft: 0, closed: 0 })
const query = reactive({ keyword: '', topicType: '', status: '' })

const statCards = computed(() => [
  { label: '题目总数', value: summary.total, icon: Files },
  { label: '已发布', value: summary.published, icon: CircleCheck, tone: 'ok',
    ratio: pct(summary.published, summary.total) },
  { label: '待发布', value: summary.draft, icon: Clock, tone: 'warn',
    ratio: pct(summary.draft, summary.total) },
  { label: '已关闭', value: summary.closed, icon: CircleClose, tone: 'alert',
    ratio: pct(summary.closed, summary.total) },
])
function pct(value: number, total: number) { return total ? Math.round((value / total) * 100) : 0 }

const typeOptions = computed(() =>
  [...new Set([...TYPE_PRESETS, ...rows.value.map(r => r.topic_type || '').filter(Boolean)])])

const { page, pageSize, rows, total: filteredTotal, rowOffset, loading, load: loadRows, reload, search: onSearch } =
  usePagedList<TopicItem>(topicApi.teacherList, () => ({
    status: query.status || undefined, topic_type: query.topicType || undefined,
    keyword: query.keyword.trim() || undefined,
  }), 10)
const pagedRows = computed<TopicRow[]>(() => {
  return rows.value.map((r, i) => ({
    ...r, index: rowOffset.value + i + 1,
    statusCn: r.status === 'PUBLISHED' ? '已发布' : r.status === 'DRAFT' ? '待发布' : '已关闭',
    statusClass: r.status === 'DRAFT' ? 's-pending' : r.status === 'PUBLISHED' ? 's-published' : 's-closed',
    typeClass: TYPE_CLASS[r.topic_type || ''] || 't-gray',
    difficultyCn: DIFF_CN[r.difficulty || ''] || '—',
    createdAt: (r.created_at || '').replace('T', ' ').slice(0, 16) || '—',
  }))
})

async function loadSummary() {
  const statuses = ['', 'PUBLISHED', 'DRAFT', 'CLOSED']
  const results = await Promise.all(statuses.map(s => topicApi.teacherList({ page: 1, page_size: 1, status: s || undefined })))
  summary.total = results[0].data.total
  summary.published = results[1].data.total
  summary.draft = results[2].data.total
  summary.closed = results[3].data.total
}

async function refresh() { await Promise.all([reload(), loadSummary()]) }

function onReset() {
  Object.assign(query, { keyword: '', topicType: '', status: '' })
  return onSearch()
}
function onSelectionChange(sel: TopicRow[]) { selected.value = sel }

/* ---------- 新增 / 编辑表单 ---------- */
const topicLimit = 500
const emptyForm = () => ({
  id: 0, title: '', topic_type: '', description: '', requirements: '',
  difficulty: 'MEDIUM', max_students: 1, publishNow: 'draft',
})
const form = reactive(emptyForm())
const editingStatusCn = computed(() =>
  form.id ? (rows.value.find(r => r.id === form.id)?.status === 'PUBLISHED' ? '已发布'
    : rows.value.find(r => r.id === form.id)?.status === 'DRAFT' ? '待发布' : '已关闭') : '')
const editingStatusClass = computed(() =>
  form.id ? (rows.value.find(r => r.id === form.id)?.status === 'PUBLISHED' ? 's-published'
    : rows.value.find(r => r.id === form.id)?.status === 'DRAFT' ? 's-pending' : 's-closed') : '')

function resetForm() { Object.assign(form, emptyForm()) }
function openCreate() { resetForm(); formVisible.value = true }
function openEdit(row: TopicRow) {
  Object.assign(form, {
    id: row.id, title: row.title, topic_type: row.topic_type || '', description: row.description || '',
    requirements: row.requirements || '', difficulty: row.difficulty || 'MEDIUM',
    max_students: row.max_students, publishNow: 'draft',
  })
  formVisible.value = true
}
async function save() {
  if (!form.title.trim() || !form.topic_type || !form.description.trim() || !form.requirements.trim()) {
    ElMessage.warning('请完整填写题目名称、方向、简介与研究要求'); return
  }
  saving.value = true
  try {
    const body = {
      title: form.title.trim(), description: form.description, requirements: form.requirements,
      topic_type: form.topic_type, difficulty: form.difficulty, max_students: form.max_students,
    }
    if (form.id) {
      await topicApi.update(form.id, body)
      ElMessage.success('题目已更新')
    } else {
      const res = await topicApi.create(body)
      if (form.publishNow === 'now') await topicApi.publish(res.data.id)
      ElMessage.success(form.publishNow === 'now' ? '题目已创建并发布' : '题目草稿已创建')
    }
    formVisible.value = false
    resetForm()
    await refresh()
  } catch {
    /* 已提示 */
  } finally { saving.value = false }
}

const formVisible = ref(false)

/* ---------- 详情 ---------- */
const detailVisible = ref(false)
const detail = ref<TopicRow | null>(null)
function viewDetail(row: TopicRow) { detail.value = row; detailVisible.value = true }

/* ---------- 单条操作 ---------- */
async function onPublish(row: TopicRow) {
  await ElMessageBox.confirm(`发布后学生即可看到「${row.title}」，确定？`, '发布题目', { type: 'info' })
  await topicApi.publish(row.id)
  ElMessage.success('已发布')
  await refresh()
}
async function onClose(row: TopicRow) {
  await ElMessageBox.confirm(`下架后学生将无法再选择该题目，确定？`, '下架题目', { type: 'warning' })
  await topicApi.close(row.id)
  ElMessage.success('已下架')
  await refresh()
}
async function onDelete(row: TopicRow) {
  await ElMessageBox.confirm(`删除题目「${row.title}」？`, '删除', { type: 'error' })
  await topicApi.remove(row.id)
  ElMessage.success('已删除')
  if (form.id === row.id) resetForm()
  await refresh()
}

/* ---------- 批量操作 ---------- */
async function onBatchPublish() {
  const drafts = selected.value.filter(s => s.status === 'DRAFT')
  if (!drafts.length) { ElMessage.warning('请先勾选待发布题目'); return }
  await ElMessageBox.confirm(`确定发布 ${drafts.length} 个题目吗？`, '批量发布', { type: 'info' })
  const results = await Promise.allSettled(drafts.map(s => topicApi.publish(s.id)))
  const success = results.filter(r => r.status === 'fulfilled').length
  ElMessage[success === drafts.length ? 'success' : 'warning'](`成功发布 ${success}/${drafts.length} 个题目`)
  await refresh()
}
async function onBatchClose() {
  const published = selected.value.filter(s => s.status === 'PUBLISHED')
  if (!published.length) { ElMessage.warning('请先勾选已发布题目'); return }
  await ElMessageBox.confirm(`确定下架 ${published.length} 个题目吗？`, '批量下架', { type: 'warning' })
  const results = await Promise.allSettled(published.map(s => topicApi.close(s.id)))
  const success = results.filter(r => r.status === 'fulfilled').length
  ElMessage[success === published.length ? 'success' : 'warning'](`成功下架 ${success}/${published.length} 个题目`)
  await refresh()
}
async function onBatchDelete() {
  const deletable = selected.value.filter(s => s.origin !== 'STUDENT' && s.status !== 'PUBLISHED')
  if (!deletable.length) { ElMessage.warning('已发布题目不可删除，请先勾选草稿或已下架题目'); return }
  await ElMessageBox.confirm(`确定删除选中的 ${deletable.length} 个题目吗？`, '批量删除', { type: 'warning' })
  const results = await Promise.allSettled(deletable.map(s => topicApi.remove(s.id)))
  const success = results.filter(r => r.status === 'fulfilled').length
  ElMessage[success === deletable.length ? 'success' : 'warning'](`成功删除 ${success}/${deletable.length} 个题目`)
  await refresh()
}

const dialogBusy = () => formVisible.value || detailVisible.value || proposalVisible.value || deciding.value || selected.value.length > 0
useReviewTarget(dialogBusy, row => openProposal(row as Proposal), topicApi.teacherProposals)
useWorkflowRefresh(() => Promise.all([refresh(), refreshProposals()]), dialogBusy)
onMounted(() => {
  if (route.query.tab === 'proposals') activeTab.value = 'proposals'
  void Promise.allSettled([refresh(), refreshProposals()])
})
</script>

<style scoped>
/* 主体两栏 */
.topic-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
  align-items: start;
}
.topic-main { min-width: 0; display: flex; flex-direction: column; gap: 12px; }

/* 筛选区 */
.filter-card {
  background: #fff;
  border-radius: 8px;
  padding: 12px 14px;
  box-shadow: 0 1px 4px rgb(24 41 88 / 5%);
}
.filter-row { display: flex; align-items: center; gap: 14px; }
.filter-item { display: flex; align-items: center; gap: 8px; }
.filter-item.grow { flex: 1; min-width: 0; }
.filter-label { font-size: 13px; color: var(--gx-text-body); white-space: nowrap; }
.filter-input { width: 220px; }
.filter-select { width: 140px; }
.filter-actions { margin-left: auto; display: flex; gap: 8px; }
.reset-btn { border: 1px solid var(--gx-border); color: var(--gx-text-body); }

/* 表格卡 */
.table-card {
  background: #fff;
  border-radius: 8px;
  padding: 12px 14px 8px;
  box-shadow: 0 1px 4px rgb(24 41 88 / 5%);
}
.table-toolbar { display: flex; align-items: center; margin-bottom: 10px; }
.toolbar-left { display: flex; gap: 8px; flex-wrap: wrap; }
.topic-table :deep(thead th) {
  background: var(--gx-surface-subtle);
  color: var(--gx-text-body);
  font-weight: 600;
  font-size: 12px;
  padding: 8px 0;
}
.topic-table :deep(thead th .cell) { white-space: nowrap; padding: 0 6px; }
.topic-table :deep(td) { font-size: 12.5px; color: var(--gx-text-body); padding: 8px 0; }
.topic-table :deep(td .cell) { white-space: normal; line-height: 1.45; padding: 0 6px; }
.topic-table :deep(.el-button + .el-button) { margin-left: 6px; }
.topic-title { color: var(--gx-text-main); font-weight: 500; word-break: break-word; }
.date-cell { font-size: 12px; color: var(--gx-text-sub); white-space: nowrap; font-variant-numeric: tabular-nums; }
.muted { color: var(--gx-border-strong); }
.more-drop { margin-left: 6px; vertical-align: middle; }

/* 类型标签 */
.type-tag {
  display: inline-block;
  padding: 2px 10px;
  border-radius: 3px;
  font-size: 11px;
  line-height: 18px;
}
.t-blue { color: var(--gx-primary); background: #e3effe; }
.t-cyan { color: #0e7490; background: #dcf5fb; }
.t-green { color: #0e9f6e; background: #def7ec; }
.t-purple { color: var(--gx-purple); background: #ede9fe; }
.t-gray { color: var(--gx-text-sub); background: var(--gx-border); }

/* 状态标签 */
.status-tag {
  display: inline-block;
  padding: 2px 10px;
  border-radius: 3px;
  font-size: 11px;
  line-height: 18px;
}
.s-pending { color: var(--gx-warning); background: var(--gx-warning-bg); }
.s-published { color: var(--gx-success); background: var(--gx-success-bg); }
.s-closed { color: var(--gx-text-sub); background: var(--gx-border); }

/* 分页 */
.pagination-bar { display: flex; align-items: center; padding: 10px 4px 2px; }
.page-total { font-size: 12px; color: var(--gx-text-sub); margin-right: 12px; }
.page-size { width: 96px; margin-right: 12px; }
.pager { margin-left: auto; }

/* 右侧表单面板 */
.topic-form-panel {
  background: #fff;
  border-radius: 8px;
  box-shadow: 0 1px 4px rgb(24 41 88 / 5%);
  display: flex;
  flex-direction: column;
  min-height: 620px;
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 16px 12px;
  border-bottom: 1px solid var(--gx-border);
}
.panel-head h3 { font-size: 15px; color: var(--gx-text-main); margin: 0; }
.panel-close { color: var(--gx-text-sub); cursor: pointer; }
.panel-close:hover { color: var(--gx-primary); }
.panel-body { flex: 1; padding: 14px 16px; overflow-y: auto; }
.form-item { margin-bottom: 14px; }
.form-label {
  display: block;
  font-size: 13px;
  color: var(--gx-text-body);
  margin-bottom: 6px;
}
.form-label.required::before { content: '* '; color: var(--gx-danger); }
.form-row2 { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.panel-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 12px 16px;
  border-top: 1px solid var(--gx-border);
}

/* 详情 */
.detail-sub { margin: 16px 0 8px; color: var(--gx-text-main); }
.detail-text {
  white-space: pre-wrap;
  color: var(--gx-text-body);
  background: var(--gx-surface-subtle);
  border-radius: 6px;
  padding: 12px;
  margin: 0;
  line-height: 1.7;
}

@media (max-width: 1200px) {
  .topic-layout { grid-template-columns: 1fr; }
  .topic-form-panel { min-height: 0; }
}
@media (max-width: 900px) {

  .filter-row { flex-wrap: wrap; }
  .filter-item { flex: 1 1 220px; min-width: 0; }
  .filter-item.grow { flex: 1 1 220px; }
  .filter-item :deep(.el-input), .filter-item :deep(.el-select) { width: 100%; }
  .filter-actions { margin-left: 0; }
}
@media (max-width: 600px) {

  .filter-item { flex-basis: 100%; }
  .pagination-bar { flex-wrap: wrap; gap: 10px; }
  .pager { margin-left: 0; max-width: 100%; overflow-x: auto; }
}

/* 题目表单弹窗: 内容区自管滚动 */
:deep(.el-dialog__body) { padding-top: 6px; }
:deep(.el-dialog .panel-body) { max-height: 62vh; overflow-y: auto; }
:deep(.el-dialog .panel-footer) { padding-top: 12px; }
</style>
