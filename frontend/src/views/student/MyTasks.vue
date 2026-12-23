<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Search } from '@element-plus/icons-vue'
import { useWorkflowRefresh } from '@/utils/useWorkflowRefresh'
import SectionContent from '@/components/SectionContent.vue'
import ViewModeToggle from '@/components/ViewModeToggle.vue'
import { usePageSection } from '@/utils/usePageSection'
import { useRouter } from 'vue-router'
import { taskApi } from '@/api/defense'

const smallScreen = window.matchMedia('(max-width: 800px)')
function readViewMode(key: string): 'table' | 'card' {
  try {
    const saved = localStorage.getItem(key)
    if (saved === 'table' || saved === 'card') return saved
  } catch { /* 存储受限时根据屏幕宽度选择视图。 */ }
  return smallScreen.matches ? 'card' : 'table'
}

const router = useRouter()
const viewStorageKey = () => smallScreen.matches ? 'gx:view:student-tasks:compact' : 'gx:view:student-tasks'
const viewKey = ref(viewStorageKey())
const viewMode = ref(readViewMode(viewKey.value))
function adaptView() {
  viewKey.value = viewStorageKey()
  viewMode.value = readViewMode(viewKey.value)
}
onMounted(() => smallScreen.addEventListener('change', adaptView))
onBeforeUnmount(() => smallScreen.removeEventListener('change', adaptView))
const section = usePageSection(async () => (await taskApi.mine()).data)
const tasks = computed(() => section.data?.tasks || [])
const year = computed(() => section.data?.academic_year)

const buckets = [
  { key: 'ALL', label: '全部任务' }, { key: 'TODO', label: '待我处理' },
  { key: 'IN_REVIEW', label: '等待审核' }, { key: 'WAITING', label: '待开放或解锁' },
  { key: 'OVERDUE', label: '已逾期' }, { key: 'DONE', label: '已完成' },
]
const selected = ref('ALL')
const cards = computed(() => buckets.map(item => ({
  ...item,
  count: item.key === 'ALL' ? tasks.value.length : tasks.value.filter((t: any) => t.work_state === item.key).length,
})))
const search = ref('')
const stage = ref('')
const dueFirst = ref(false)
const stages = computed<string[]>(() => Array.from(new Set<string>(tasks.value.map((t: any) => t.stage_cn).filter(Boolean))))
function clearFilters() {
  selected.value = 'ALL'
  stage.value = ''
  search.value = ''
  dueFirst.value = false
}
const visibleTasks = computed(() => {
  const order = ['OVERDUE', 'TODO', 'IN_REVIEW', 'WAITING', 'DONE']
  const keyword = search.value.trim().toLowerCase()
  return tasks.value.filter((t: any) =>
    (selected.value === 'ALL' || t.work_state === selected.value)
      && (!stage.value || stage.value === t.stage_cn)
      && (!keyword || [t.title, t.description, ...(t.requirements || [])].some(value => value?.toLowerCase().includes(keyword))))
    .sort((a: any, b: any) => {
      if (dueFirst.value) return (a.due_at || '9999').localeCompare(b.due_at || '9999')
      return order.indexOf(a.work_state) - order.indexOf(b.work_state)
    })
})

watch(cards, list => {
  if (!list.some(item => item.key === selected.value && item.count)) selected.value = 'ALL'
})

const detailVisible = ref(false)
const activeId = ref<number | null>(null)
const activeTask = computed(() => tasks.value.find((t: any) => t.id === activeId.value))
function openDetail(t: any) {
  activeId.value = t.id
  detailVisible.value = true
}
watch(activeTask, task => { if (!task) detailVisible.value = false })

// 等待下一个开放或截止时间，使用服务器的相对秒数，不受浏览器时区影响。
let timer: ReturnType<typeof setTimeout> | undefined
let wakeAt = 0
const pending = ref(false)
const hidden = ref(document.hidden)
let disposed = false
function schedule(seconds?: number | null) {
  clearTimeout(timer)
  wakeAt = seconds ? Date.now() + seconds * 1000 : 0
  if (!wakeAt || disposed || document.hidden) return
  timer = setTimeout(refreshTasks, Math.min(Math.max(0, wakeAt - Date.now()), 2_147_000_000))
}
watch(() => section.data, data => schedule(data?.refresh_after_seconds))
async function refreshTasks() {
  if (disposed || pending.value || document.hidden) return
  pending.value = true
  const previous = section.data
  try {
    await section.refresh()
    if (previous === section.data && wakeAt && Date.now() >= wakeAt) schedule(60)
  } finally { pending.value = false }
}
function visibilityChanged() {
  hidden.value = document.hidden
  if (document.hidden) clearTimeout(timer)
  else if (wakeAt) {
    if (Date.now() >= wakeAt) void refreshTasks()
    else schedule((wakeAt - Date.now()) / 1000)
  }
}
useWorkflowRefresh(refreshTasks, () => pending.value || hidden.value)
onMounted(() => document.addEventListener('visibilitychange', visibilityChanged))
onBeforeUnmount(() => {
  disposed = true
  clearTimeout(timer)
  document.removeEventListener('visibilitychange', visibilityChanged)
})

const STAGE_ROUTE: Record<string, string> = {
  SELECTION: '/student/topics',
  OPENING: '/student/opening',
  MIDTERM: '/student/midterm',
  FINAL: '/student/final',
  MATERIAL: '/student/material',
}

function statusType(s: string) {
  if (s === 'APPROVED') return 'success'
  if (s === 'SUBMITTED' || s === 'PENDING') return 'warning'
  if (s === 'REJECTED' || s === 'RESUBMIT_REQUIRED') return 'danger'
  return 'info'
}

function goStage(t: any) {
  router.push(t.action?.route || STAGE_ROUTE[t.stage] || '/student/progress')
}
</script>

<template>
  <div class="my-tasks-page">
    <header class="page-head-row">
      <div class="student-heading">
        <h1>我的任务</h1>
        <p>查看本学年的指导任务、截止时间与反馈。</p>
      </div>
      <el-button @click="router.push('/student/progress')">全流程进度</el-button>
    </header>

    <section v-if="tasks.length" class="task-filter page-card">
      <div class="task-tabs" role="group" aria-label="按任务状态筛选">
        <button v-for="item in cards" :key="item.key" type="button" class="task-tab"
          :disabled="!item.count" :aria-pressed="selected === item.key" @click="selected = item.key">
          <span class="label">{{ item.label }}</span>
          <span class="value">{{ item.count }}</span>
        </button>
      </div>
      <div class="task-filters">
        <el-input v-model="search" :prefix-icon="Search" aria-label="搜索任务或材料" placeholder="搜索任务或材料名称" clearable />
        <el-select v-model="stage" clearable aria-label="所属阶段" placeholder="全部阶段">
          <el-option v-for="title in stages" :key="title" :label="title" :value="title" />
        </el-select>
        <el-select v-model="dueFirst" aria-label="任务排序">
          <el-option label="优先级" :value="false" />
          <el-option label="截止时间" :value="true" />
        </el-select>
        <el-button link type="primary" @click="clearFilters">重置</el-button>
        <ViewModeToggle v-model="viewMode" :storage-key="viewKey" />
      </div>
    </section>

    <SectionContent :status="section.status" label="阶段任务" @retry="section.load">
      <section v-if="!tasks.length" class="page-card">
        <el-empty description="当前学年暂无已发布任务">
          <template #description>
            <p>当前学年{{ year ? `(${year})` : '' }}暂无已发布任务。<br />任务发布后将在此显示截止时间与所需材料。</p>
          </template>
          <el-button type="primary" @click="router.push('/student/topics')">前往题目中心</el-button>
        </el-empty>
      </section>

      <div v-else-if="!visibleTasks.length" class="page-card empty-result">
        没有符合筛选条件的任务。<el-button link type="primary" @click="clearFilters">清除筛选</el-button>
      </div>
      <Transition v-else name="view-fade" mode="out-in">
        <!-- 列表视图（默认，与教师端「指导任务」一致） -->
        <div v-if="viewMode === 'table'" key="table" class="table-card">
          <el-table :data="visibleTasks" class="tasks-table" @row-click="openDetail">
            <el-table-column label="任务名称" min-width="210">
              <template #default="{ row }">
                <div class="task-name-cell">
                  <strong>{{ row.title }}</strong>
                  <p v-if="row.waiting_reason || row.review_comment || row.description" class="task-sub">
                    {{ row.waiting_reason || (row.review_comment ? '审核意见 · ' + row.review_comment : row.description) }}
                  </p>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="所属阶段" width="104" align="center">
              <template #default="{ row }">
                <el-tag size="small" type="info">{{ row.stage_cn }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="所需材料" min-width="160">
              <template #default="{ row }">
                <div class="req-list">
                  <el-tag v-for="r in row.requirements" :key="r" size="small" effect="plain" class="req-tag">{{ r }}</el-tag>
                  <span v-if="!row.requirements?.length" class="muted">以任务说明为准</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="截止时间" width="132" align="center">
              <template #default="{ row }">
                <div class="due-cell" :class="{ overdue: !row.done && row.overdue }">
                  <span>{{ row.due_at ? row.due_at.replace('T', ' ').slice(0, 16) : '无截止时间' }}</span>
                  <small v-if="!row.done && row.overdue">已逾期</small>
                  <small v-else-if="row.submitted_late">逾期提交</small>
                  <small v-else-if="row.not_opened">未开始</small>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="提交状态" width="108" align="center">
              <template #default="{ row }">
                <el-tag size="small" :type="row.done ? 'success' : statusType(row.material_status)">
                  {{ row.done ? '已完成' : row.material_status_cn }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="144" align="center">
              <template #default="{ row }">
                <el-button link type="primary" size="small" @click.stop="openDetail(row)">详情</el-button>
                <el-button
                  link
                  type="primary"
                  size="small"
                  @click.stop="goStage(row)"
                >{{ row.action?.cta_label || '查看任务' }}</el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>

        <!-- 卡片视图（可选切换） -->
        <div v-else key="card" class="task-list">
          <section v-for="t in visibleTasks" :key="t.id" class="page-card task-card" :class="{ overdue: t.overdue, done: t.done }">
            <div class="task-head">
              <div class="task-title">
                <el-tag size="small" type="info">{{ t.stage_cn }}</el-tag>
                <strong>{{ t.title }}</strong>
                <el-tag v-if="t.done" size="small" type="success">已完成</el-tag>
                <el-tag v-else-if="t.overdue" size="small" type="danger">已逾期</el-tag>
                <el-tag v-else-if="t.not_opened" size="small" type="info">未开始</el-tag>
                <el-tag v-else-if="t.waiting_reason" size="small" type="info">待解锁</el-tag>
                <el-tag v-if="t.submitted_late" size="small" type="info">逾期提交</el-tag>
              </div>
              <div class="task-due">
                <template v-if="t.due_at">截止：<b>{{ t.due_at.replace('T', ' ').slice(0, 16) }}</b></template>
                <span v-else>无截止时间</span>
              </div>
            </div>
            <p v-if="t.waiting_reason" class="task-desc">{{ t.waiting_reason }}</p>
            <p v-if="t.description" class="task-desc">{{ t.description }}</p>
            <div class="task-meta">
              <div class="req-list">
                所需材料：
                <el-tag v-for="r in t.requirements" :key="r" size="small" effect="plain" class="req-tag">{{ r }}</el-tag>
                <span v-if="!t.requirements?.length" class="muted">以任务说明为准</span>
              </div>
              <div class="material-state">
                <span>提交状态：<el-tag size="small" :type="statusType(t.material_status)">{{ t.material_status_cn }}</el-tag></span>
                <span v-if="t.submitted_at">提交于 {{ t.submitted_at.replace('T', ' ').slice(0, 16) }}</span>
              </div>
            </div>
            <div v-if="t.review_comment" class="review-note">
              <strong>教师反馈：</strong>{{ t.review_comment }}
              <span v-if="t.reviewed_at">（{{ t.reviewed_at.replace('T', ' ').slice(0, 16) }}）</span>
            </div>
            <div class="task-foot">
              <span v-if="t.overdue && t.late_policy === 'DENY'" class="late-hint">该任务逾期不允许补交</span>
              <el-button size="small" @click="openDetail(t)">详情</el-button>
              <el-button size="small" type="primary" @click="goStage(t)">
                {{ t.action?.cta_label || '查看任务' }}
              </el-button>
            </div>
          </section>
        </div>
      </Transition>
    </SectionContent>

    <!-- 任务详情抽屉 -->
    <el-drawer v-model="detailVisible" :title="activeTask?.title || '任务详情'" size="min(520px, 100vw)" append-to-body>
      <div v-if="activeTask" class="drawer-body">
        <el-descriptions :column="1" border>
          <el-descriptions-item label="所属阶段">{{ activeTask.stage_cn }}</el-descriptions-item>
          <el-descriptions-item label="截止时间">{{ activeTask.due_at ? activeTask.due_at.replace('T', ' ').slice(0, 16) : '无截止时间' }}</el-descriptions-item>
          <el-descriptions-item label="提交状态">
            <el-tag size="small" :type="activeTask.done ? 'success' : statusType(activeTask.material_status)">
              {{ activeTask.done ? '已完成' : activeTask.material_status_cn }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item v-if="activeTask.submitted_at" label="提交时间">
            {{ activeTask.submitted_at.replace('T', ' ').slice(0, 16) }}
          </el-descriptions-item>
          <el-descriptions-item label="所需材料">
            <div class="req-list">
              <el-tag v-for="r in activeTask.requirements" :key="r" size="small" effect="plain" class="req-tag">{{ r }}</el-tag>
              <span v-if="!activeTask.requirements?.length" class="muted">以任务说明为准</span>
            </div>
          </el-descriptions-item>
        </el-descriptions>
        <p v-if="activeTask.waiting_reason" class="task-desc">{{ activeTask.waiting_reason }}</p>
        <div v-if="activeTask.description" class="drawer-block">
          <h4>任务说明</h4>
          <p>{{ activeTask.description }}</p>
        </div>
        <div v-if="activeTask.review_comment" class="review-note">
          <strong>教师反馈：</strong>{{ activeTask.review_comment }}
          <span v-if="activeTask.reviewed_at">（{{ activeTask.reviewed_at.replace('T', ' ').slice(0, 16) }}）</span>
        </div>
        <div class="drawer-foot">
          <span v-if="activeTask.overdue && activeTask.late_policy === 'DENY'" class="late-hint">该任务逾期不允许补交</span>
          <el-button type="primary" @click="detailVisible = false; goStage(activeTask)">
            {{ activeTask.action?.cta_label || '查看任务' }}
          </el-button>
        </div>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.page-head-row {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}
.page-head-row .student-heading { margin-bottom: 0; }

.task-filter { margin-bottom: 18px; }
.task-tabs, .task-filters { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 20px; }
.task-tabs { margin-bottom: 16px; border-bottom: 1px solid var(--gx-border); }
.task-tab { display: flex; align-items: center; gap: 8px; padding: 0 0 14px; color: var(--gx-text-body); font: inherit;
  border: none; background: none; border-bottom: 3px solid transparent; cursor: pointer; }
.task-tab[aria-pressed="true"] { color: var(--gx-link); border-color: currentColor; font-weight: 550; }
.task-tab:not(:disabled):hover { color: var(--gx-link); }
.task-tab:disabled { color: var(--gx-text-sub); cursor: default; }
.value { background: var(--gx-page-bg); padding: 2px 7px; border-radius: 7px; font-size: 12px; font-variant-numeric: tabular-nums; }
.task-tab[aria-pressed="true"] .value { background: var(--gx-wash); }
.task-filters { gap: 12px; }
.task-filters .el-input { width: 270px; }
.task-filters .el-select { width: 154px; }
.task-filters .view-toggle { margin-left: auto; }
.empty-result { text-align: center; color: var(--gx-text-sub); }
.tasks-table :deep(.el-table__row) { cursor: pointer; }
.task-name-cell strong { color: var(--gx-text-main); font-size: 13.5px; font-weight: 600; }
.task-sub { margin: 3px 0 0; font-size: 12px; color: var(--gx-text-sub); line-height: 1.5; }
.due-cell { display: flex; flex-direction: column; gap: 2px; font-size: 12.5px; color: var(--gx-text-body); font-variant-numeric: tabular-nums; }
.due-cell.overdue { color: var(--gx-danger); font-weight: 500; }
.due-cell small { font-size: 11px; }

.task-list { display: flex; flex-direction: column; gap: 14px; }
.task-card { min-width: 0; overflow-wrap: anywhere; border-left: 3px solid var(--gx-primary-border); }
.task-card.overdue { border-left-color: var(--gx-danger); }
.task-card.done { border-left-color: var(--gx-success); }
.task-head { display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap; }
.task-title { display: flex; flex-wrap: wrap; min-width: 0; max-width: 100%; align-items: center; gap: 10px; font-size: 15px; }
.task-due { font-size: 13px; color: var(--gx-text-body); }
.task-desc { font-size: 13px; color: var(--gx-text-body); margin: 10px 0; line-height: 1.65; }
.task-meta { display: flex; justify-content: space-between; gap: 16px; flex-wrap: wrap; font-size: 13px; }
.req-list, .material-state { display: flex; align-items: center; flex-wrap: wrap; min-width: 0; max-width: 100%; }
.req-list { gap: 4px 6px; }
.req-tag { max-width: 100%; height: auto; min-height: 20px; white-space: normal; }
.req-tag :deep(.el-tag__content) { min-width: 0; line-height: 1.4; }
.material-state { gap: 4px 16px; }
.task-foot { margin-top: 12px; display: flex; flex-wrap: wrap; justify-content: flex-end; align-items: center; gap: 12px; }
.late-hint { color: var(--gx-danger); font-size: 12px; }
.muted { color: var(--gx-text-muted); font-size: 12.5px; }

.drawer-body { display: flex; flex-direction: column; gap: 16px; }
.drawer-block h4 { margin: 0 0 6px; font-size: 13.5px; color: var(--gx-text-main); }
.drawer-block p { margin: 0; font-size: 13.5px; color: var(--gx-text-body); line-height: 1.75; white-space: pre-wrap; }
.drawer-foot { display: flex; align-items: center; justify-content: flex-end; gap: 12px; padding-top: 8px; }

.view-fade-enter-active,
.view-fade-leave-active {
  transition: opacity 150ms cubic-bezier(0.22, 1, 0.36, 1), transform 150ms cubic-bezier(0.22, 1, 0.36, 1);
}
.view-fade-enter-from { opacity: 0; transform: translateY(4px); }
.view-fade-leave-to { opacity: 0; transform: translateY(-2px); }

@media (max-width: 760px) {
  .task-tabs { gap: 10px 15px; }
  .task-tab { padding: 0 0 7px; gap: 4px; font-size: 13px; }
  .task-filters { display: grid; grid-template-columns: repeat(2,minmax(0,1fr)); }
  .task-filters .el-input { width: 100%; grid-column: 1 / 3; }
  .task-filters .el-select { width: 100%; }
  .task-filters .el-button { justify-self: start; }
  .task-filters .view-toggle { justify-self: end; white-space: nowrap; }
  .task-filters :deep(.vt-btn) { padding-inline: 7px; }
  .task-head, .task-meta { flex-direction: column; align-items: flex-start; gap: 8px; }
}
</style>
