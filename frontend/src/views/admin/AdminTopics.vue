<template>
  <div class="topics-page">
    <header class="workspace-heading has-actions">
      <div>
        <h1>题目信息</h1>
        <p>查看各专业出题情况、指导教师与学生名额。</p>
      </div>
      <div class="workspace-actions">
        <el-button @click="$router.push('/admin/selections')">选题审核</el-button>
        <el-button :loading="exporting" :icon="Download" @click="onExport">导出题目</el-button>
        <el-button type="primary" @click="openCreate">新增题目</el-button>
      </div>
    </header>

    <MetricStrip :items="statCards" />

    <div class="table-card">
      <div class="record-tools">
        <el-input v-model="query.keyword" aria-label="题目名称" placeholder="搜索题目名称" :prefix-icon="Search" clearable @keyup.enter="onSearch" @clear="onSearch" />
        <el-select v-model="query.college_id" aria-label="所属学院" clearable placeholder="全部学院" @change="query.major_id = null; onSearch()">
          <el-option v-for="c in collegeOptions" :key="c.id" :label="c.name" :value="c.id" />
        </el-select>
        <el-select v-model="query.major_id" aria-label="所属专业" clearable placeholder="全部专业" @change="onSearch">
          <el-option v-for="m in filteredMajors" :key="m.id" :label="m.name" :value="m.id" />
        </el-select>
        <el-select v-model="query.status" aria-label="题目状态" clearable placeholder="全部状态" @change="onSearch">
          <el-option v-for="(label, value) in statusLabels" :key="value" :label="label" :value="value" />
        </el-select>
        <el-button :aria-expanded="advanced" :plain="!!moreFilters" :type="moreFilters ? 'primary' : 'default'" @click="advanced = !advanced">
          {{ advanced ? '收起筛选' : '更多条件' }}{{ moreFilters ? ' · ' + moreFilters : '' }}
        </el-button>
        <el-button type="primary" @click="onSearch">查询</el-button>
        <el-button link @click="onReset">重置</el-button>
      </div>
      <div v-show="advanced" class="record-tools advanced">
        <el-input v-model="query.teacher_name" placeholder="指导教师姓名" aria-label="指导教师" clearable @keyup.enter="onSearch" @clear="onSearch" />
        <el-select v-model="query.topic_type" clearable placeholder="全部类型" aria-label="题目类型" @change="onSearch">
          <el-option v-for="t in typeOptions" :key="t" :label="t" :value="t" />
        </el-select>
        <ResponsiveDateRangePicker
          v-model="query.dateRange" type="daterange" range-separator="至"
          start-placeholder="发布起始日期" end-placeholder="发布结束日期"
          value-format="YYYY-MM-DD" class="filter-date" @change="onSearch"
        />
      </div>
      <div class="record-tools">
        <PageSelection v-model="selected" :rows="pagedRows" :disabled="publishing || deleting || loading" />
        <el-button :disabled="!selected.length || loading || deleting" :loading="publishing" plain type="primary" @click="onBatchPublish">批量发布</el-button>
        <el-button :disabled="!selected.length || loading || publishing" :loading="deleting" plain type="danger" @click="onBatchDelete">批量删除</el-button>
      </div>

      <el-alert v-if="publishErrors.length" type="warning" :title="`上次有 ${publishErrors.length} 个题目未发布`" @close="publishErrors = []">
        <p v-for="item in publishErrors" :key="item.id">《{{ item.title }}》 · {{ item.reason }}</p>
      </el-alert>
      <RecordTable label="毕业设计题目" :rows="pagedRows" row-key="id" :loading="loading" empty="暂无符合条件的题目"
        :columns="[
          { field: 'title', label: '题目与类型', placement: 'title' },
          { field: 'teacher', label: '指导教师', width: '9%' },
          { field: 'school', label: '学院 / 专业', width: '14%' },
          { field: 'quota', label: '已选 / 上限', width: '10%' },
          { field: 'status', label: '状态', width: '10%', placement: 'status' },
          { field: 'date', label: '发布时间', width: '12%' },
          { field: 'actions', label: '操作', width: '15%', placement: 'actions' },
        ]">
        <template #title="{ row }">
          <div class="topic-name">
            <input type="checkbox" v-model="selected" :value="row" :aria-label="'选择' + row.title" :disabled="publishing || deleting || loading" />
            <div>
              <button class="topic-title" type="button" @click="viewDetail(row)">{{ row.title }}</button>
              <small>{{ row.type }} · {{ row.origin === 'STUDENT' ? '学生自拟' : '教师出题' }}</small>
            </div>
          </div>
        </template>
        <template #school="{ row }">
          <div class="org-cell">
            <span class="org-main">{{ row.major || '—' }}</span>
            <span class="org-sub">{{ row.college || '—' }}</span>
          </div>
        </template>
        <template #quota="{ row }">
          <span class="quota">{{ row.chosen }} / {{ row.expect }}</span>
        </template>
        <template #status="{ row }">
          <span class="status-tag" :class="row.statusClass">{{ row.status }}</span>
        </template>
        <template #date="{ row }">
          <span class="date-cell" :title="row.publishTime">{{ (row.publishTime || '').slice(0, 10) || '—' }}</span>
        </template>
        <template #actions="{ row }">
          <el-button v-if="row.origin !== 'STUDENT' && row.rawStatus !== 'CLOSED'" link type="primary" size="small" @click="openEdit(row)">编辑</el-button>
          <el-button link type="primary" size="small" @click="viewDetail(row)">查看</el-button>
          <el-button v-if="row.origin !== 'STUDENT'" link type="danger" size="small" @click="onDelete(row)">删除</el-button>
        </template>
      </RecordTable>

      <div class="pagination-bar">
        <span class="page-total">共 {{ total }} 条数据</span>
        <el-select v-model="pageSize" size="small" class="page-size" @change="onSearch">
          <el-option label="10条/页" :value="10" />
          <el-option label="20条/页" :value="20" />
        </el-select>
        <el-pagination
          v-model:current-page="page" :page-size="pageSize" :total="total"
          layout="prev, pager, next" :pager-count="5" class="pager" @current-change="load"
        />
      </div>
    </div>

    <!-- 新增/编辑弹窗 -->
    <el-dialog v-model="dialogVisible" :title="editing ? '编辑题目' : '新增题目'" width="min(590px, 94vw)">
      <el-form :model="form" label-position="top">
        <el-form-item label="题目名称" required>
          <el-input v-model="form.title" placeholder="请输入题目名称" />
        </el-form-item>
        <el-form-item label="题目描述">
          <el-input v-model="form.description" type="textarea" :rows="3" placeholder="请输入题目描述" />
        </el-form-item>
        <el-form-item label="选题要求">
          <el-input v-model="form.requirements" type="textarea" :rows="2" placeholder="请输入选题要求" />
        </el-form-item>
        <el-form-item label="所属学院">
          <el-select v-model="form.college_id" style="width: 100%" placeholder="请选择学院" @change="form.major_id = null">
            <el-option v-for="c in collegeOptions" :key="c.id" :label="c.name" :value="c.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="所属专业">
          <el-select v-model="form.major_id" style="width: 100%" placeholder="请选择专业">
            <el-option v-for="m in formMajors" :key="m.id" :label="m.name" :value="m.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="题目类型" required>
          <el-select v-model="form.type" style="width: 100%">
            <el-option v-for="t in typeOptions" :key="t" :label="t" :value="t" />
          </el-select>
        </el-form-item>
        <el-form-item label="指导教师" required>
          <el-select v-model="form.teacher_id" style="width: 100%" placeholder="请选择教师">
            <el-option v-for="t in teacherOptions" :key="t.profile_id" :label="t.real_name" :value="t.profile_id" />
          </el-select>
        </el-form-item>
        <el-form-item label="预计人数">
          <el-input-number v-model="form.expect" :min="1" :max="5" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveForm">确定</el-button>
      </template>
    </el-dialog>

    <!-- 查看详情 -->
    <el-dialog v-model="detailVisible" :title="detail?.title" width="min(640px, 94vw)">
      <el-descriptions :column="2" border>
        <el-descriptions-item label="所属学院">{{ detail?.college }}</el-descriptions-item>
        <el-descriptions-item label="所属专业">{{ detail?.major }}</el-descriptions-item>
        <el-descriptions-item label="题目类型">{{ detail?.type }}</el-descriptions-item>
        <el-descriptions-item label="指导教师">{{ detail?.teacher }}</el-descriptions-item>
        <el-descriptions-item label="预计人数">{{ detail?.expect }}</el-descriptions-item>
        <el-descriptions-item label="已选人数">{{ detail?.chosen }}</el-descriptions-item>
        <el-descriptions-item label="题目状态">{{ detail?.status }}</el-descriptions-item>
        <el-descriptions-item label="发布时间">{{ detail?.publishTime }}</el-descriptions-item>
      </el-descriptions>
      <h4 style="margin: 16px 0 8px">题目描述</h4>
      <p class="detail-text">{{ detail?.description || '暂无描述' }}</p>
      <h4 style="margin: 16px 0 8px">选题要求</h4>
      <p class="detail-text">{{ detail?.requirements || '暂无要求' }}</p>
      <template #footer>
        <el-button :disabled="publishing" @click="detailVisible = false">关闭</el-button>
        <el-button v-if="detail?.rawStatus === 'DRAFT'" type="primary" :loading="publishing" @click="publishDraft">发布题目</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import RecordTable from '@/components/RecordTable.vue'
import PageSelection from '@/components/PageSelection.vue'
import { csvCell } from '@/utils/csv'
import MetricStrip from '@/components/MetricStrip.vue'
import { Files, CircleCheck, EditPen, User, School, Download, Search } from '@element-plus/icons-vue'
import ResponsiveDateRangePicker from '@/components/ResponsiveDateRangePicker.vue'
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { topicApi } from '@/api/business'
import { useReviewTarget } from '@/utils/useReviewTarget'
import { usePagedList } from '@/utils/usePagedList'
import { userAdminApi } from '@/api/common'
import { downloadBlob } from '@/utils/download'

interface CollegeOption { id: number; name: string }
interface MajorOption { id: number; name: string; college_id: number }
interface TeacherOption { profile_id: number; real_name: string }
interface TopicItem {
  origin: string
  id: number; title: string; description: string | null; requirements: string | null
  topic_type: string | null; major_id: number | null; major_name: string | null
  college_name: string | null; teacher_id: number; teacher_name: string | null
  max_students: number; approved_count: number; status: string; publish_time: string | null
}
interface TopicRow extends TopicItem {
  college: string; major: string; type: string; teacher: string
  expect: number; chosen: number; publishTime: string; statusClass: string; rawStatus: string
}
const topicTypes = ['软件开发', '硬件设计', '算法研究', '应用研究', '其他']
const typeOptions = computed(() => [...new Set([...topicTypes, ...rows.value.map(r => r.topic_type).filter((v): v is string => Boolean(v))])])
const collegeOptions = ref<CollegeOption[]>([])
const majorOptions = ref<MajorOption[]>([])
const teacherOptions = ref<TeacherOption[]>([])
const summary = reactive({ total: 0, published: 0, draft: 0, teacher_count: 0, major_count: 0 })
const saving = ref(false)
const selected = ref<TopicRow[]>([])
const query = reactive({
  keyword: '', college_id: null as number | null, major_id: null as number | null,
  teacher_name: '', topic_type: '', status: '', dateRange: null as [string, string] | null,
})
const { page, pageSize, rows, total, loading, load, reload, search: onSearch } =
  usePagedList<TopicItem>(topicApi.adminList, filterParams, 10)
const filteredMajors = computed(() => majorOptions.value.filter(m => !query.college_id || m.college_id === query.college_id))
const statCards = computed(() => [
  { label: '题目总数', value: summary.total, icon: Files },
  { label: '已发布题目', value: summary.published, icon: CircleCheck, tone: 'ok' },
  { label: '待发布题目', value: summary.draft, icon: EditPen, tone: 'warn' },
  { label: '关联教师数', value: summary.teacher_count, icon: User, tone: 'violet' },
  { label: '涉及专业数', value: summary.major_count, icon: School },
])
const statusLabels: Record<string, string> = {
  PUBLISHED: '已发布', DRAFT: '待发布', CLOSED: '已关闭', PROPOSED: '待导师审批',
  PROPOSAL_REJECTED: '已退回', PROPOSAL_WITHDRAWN: '已撤回',
}
function displayRow(r: TopicItem): TopicRow {
  return {
    ...r,
    college: r.college_name || '—', major: r.major_name || '—',
    type: r.topic_type || '其他', teacher: r.teacher_name || '—',
    expect: r.max_students, chosen: r.approved_count,
    rawStatus: r.status,
    status: statusLabels[r.status] || r.status,
    publishTime: r.publish_time?.slice(0, 10) || '—',
    statusClass: ['DRAFT', 'PROPOSED'].includes(r.status) ? 's-pending' : r.status === 'PUBLISHED' ? 's-published' : 's-closed',
  }
}
const pagedRows = computed(() => rows.value.map(displayRow))

function filterParams() {
    const end = query.dateRange?.[1] ? new Date(query.dateRange[1] + 'T00:00:00Z') : null
    if (end) end.setUTCDate(end.getUTCDate() + 1)
    return {
      keyword: query.keyword || undefined, college_id: query.college_id || undefined,
      major_id: query.major_id || undefined, teacher_name: query.teacher_name || undefined,
      topic_type: query.topic_type || undefined, status: query.status || undefined,
      published_from: query.dateRange?.[0] || undefined,
      published_to: end ? end.toISOString().slice(0, 10) : undefined,
    }
}
async function loadSummary() {
  const res = await topicApi.adminSummary()
  Object.assign(summary, res.data)
}
async function refresh() { await Promise.all([reload(), loadSummary()]) }
function onReset() {
  Object.assign(query, { keyword: '', college_id: null, major_id: null, teacher_name: '',
                         topic_type: '', status: '', dateRange: null })
  onSearch()
}
const advanced = ref(false)
const moreFilters = computed(() => [query.teacher_name, query.topic_type, query.dateRange?.length].filter(Boolean).length)
const exporting = ref(false)
const deleting = ref(false)

const dialogVisible = ref(false)
const editing = ref(false)
const form = reactive({
  id: 0, title: '', description: '', requirements: '', college_id: null as number | null,
  major_id: null as number | null, type: '软件开发', teacher_id: null as number | null, expect: 1,
})
const formMajors = computed(() => majorOptions.value.filter(m => !form.college_id || m.college_id === form.college_id))
async function ensureTeachers() {
  if (!teacherOptions.value.length) teacherOptions.value = await loadTeachers()
}
async function openCreate() {
  editing.value = false
  Object.assign(form, { id: 0, title: '', description: '', requirements: '', college_id: null,
                        major_id: null, type: '软件开发', teacher_id: null, expect: 1 })
  dialogVisible.value = true
  await ensureTeachers()
}
async function openEdit(row: TopicRow) {
  editing.value = true
  const major = majorOptions.value.find(m => m.id === row.major_id)
  Object.assign(form, { id: row.id, title: row.title, description: row.description || '',
    requirements: row.requirements || '', college_id: major?.college_id || null,
    major_id: row.major_id, type: row.type, teacher_id: row.teacher_id, expect: row.expect })
  dialogVisible.value = true
  await ensureTeachers()
}
async function saveForm() {
  if (!form.title.trim() || !form.teacher_id) { ElMessage.warning('请填写题目名称并选择指导教师'); return }
  saving.value = true
  try {
    const body = { title: form.title.trim(), description: form.description, requirements: form.requirements,
      topic_type: form.type, major_id: form.major_id, teacher_id: form.teacher_id, max_students: form.expect }
    if (editing.value) await topicApi.adminUpdate(form.id, body)
    else await topicApi.adminCreate(body)
    ElMessage.success(editing.value ? '题目已更新' : '题目草稿已创建')
    dialogVisible.value = false
    await refresh()
  } finally { saving.value = false }
}
const detailVisible = ref(false)
const detail = ref<TopicRow | null>(null)
function viewDetail(row: TopicRow) { detail.value = row; detailVisible.value = true }
async function onDelete(row: TopicRow) {
  await ElMessageBox.confirm(`确定删除题目「${row.title}」吗？`, '提示', { type: 'warning' })
  await topicApi.adminRemove(row.id)
  ElMessage.success('删除成功')
  await refresh()
}
const publishing = ref(false)
useReviewTarget(() => detailVisible.value || dialogVisible.value || publishing.value || selected.value.length > 0,
  row => viewDetail(displayRow(row as TopicItem)), topicApi.adminList)
async function publishDraft() {
  if (!detail.value || publishing.value || detail.value.rawStatus !== 'DRAFT') return
  publishing.value = true
  try {
    await topicApi.adminPublish(detail.value.id)
    detailVisible.value = false
    ElMessage.success('题目已发布，学生可以申请')
    await refresh()
  } finally { publishing.value = false }
}
const publishErrors = ref<{ id: number; title: string; reason: string }[]>([])
async function onBatchPublish() {
  if (publishing.value) return
  const drafts = selected.value.filter(s => s.rawStatus === 'DRAFT')
  if (!drafts.length) { ElMessage.warning('请先勾选待发布题目'); return }
  publishing.value = true
  try {
    await ElMessageBox.confirm(`确定批量发布选中的 ${drafts.length} 个草稿题目吗？`, '批量发布', { type: 'info' })
    const res = await topicApi.adminBatchPublish(drafts.map(s => s.id))
    const names = new Map(drafts.map(r => [r.id, r.title]))
    publishErrors.value = (res.data?.errors || []).map((e: { id: number; reason: string }) =>
      ({ ...e, title: names.get(e.id) || '题目' }))
    ElMessage[publishErrors.value.length ? 'warning' : 'success'](
      `已发布 ${res.data?.succeeded?.length ?? 0} 个题目，未发布 ${publishErrors.value.length} 个`)
    await refresh()
  } catch { /* 已取消或请求层已提示 */ }
  finally { publishing.value = false }
}
async function onBatchDelete() {
  if (!selected.value.length) { ElMessage.warning('请先勾选要删除的题目'); return }
  if (selected.value.some(s => s.origin === 'STUDENT')) { ElMessage.warning('请取消勾选需要保留审批记录的自拟题目'); return }
  if (deleting.value || publishing.value) return
  const targets = selected.value.slice()
  deleting.value = true
  try {
    await ElMessageBox.confirm(`确定删除选中的 ${targets.length} 个题目吗？`, '批量删除', { type: 'warning' })
    const results = await Promise.allSettled(targets.map(s => topicApi.adminRemove(s.id)))
    const success = results.filter(r => r.status === 'fulfilled').length
    ElMessage[success === targets.length ? 'success' : 'warning'](`成功删除 ${success}/${targets.length} 个题目`)
    await refresh()
  } catch { /* 已取消或请求层已提示 */ }
  finally { deleting.value = false }
}
async function onExport() {
  if (exporting.value) return
  const filters = filterParams()
  const all: TopicItem[] = []
  exporting.value = true
  try {
    for (let current = 1; ; current++) {
      const { data } = await topicApi.adminList({ page: current, page_size: 100, ...filters })
      all.push(...data.items)
      if (!data.items.length || all.length >= data.total) break
    }
    const csv = [
      ['题目名称', '学院', '专业', '类型', '教师', '人数上限', '已选人数', '状态', '发布时间'],
      ...all.map(r => [r.title, r.college_name, r.major_name, r.topic_type, r.teacher_name,
        r.max_students, r.approved_count, statusLabels[r.status] || r.status, r.publish_time]),
    ].map(line => line.map(csvCell).join(',')).join('\r\n')
    downloadBlob(new Blob(['\uFEFF' + csv], { type: 'text/csv;charset=utf-8' }), 'topics.csv')
  } finally { exporting.value = false }
}
async function loadTeachers() {
  const teachers: TeacherOption[] = []
  for (let current = 1; ; current++) {
    const res = await userAdminApi.list('TEACHER', { page: current, page_size: 100, status: 1 })
    teachers.push(...res.data.items.filter((t: TeacherOption) => t.profile_id))
    if (current * 100 >= res.data.total) break
  }
  return teachers
}
onMounted(() => Promise.all([
  refresh(),
  userAdminApi.colleges().then(({ data }) => { collegeOptions.value = data }),
  userAdminApi.majors().then(({ data }) => { majorOptions.value = data }),
]))
</script>

<style scoped>
.advanced { padding: 12px; border-radius: 10px; background: var(--gx-surface-subtle); }
.filter-date { min-width: 0; max-width: 100%; }
.topic-name { display: flex; gap: 12px; align-items: flex-start; }
.topic-name input { width: 16px; height: 16px; flex: none; margin: 3px 0; accent-color: var(--gx-primary); cursor: pointer; }
.topic-title { padding: 0; background: none; border: none; color: var(--gx-text-main); text-align: left; font: inherit; overflow-wrap: anywhere; cursor: pointer; }
.topic-title:hover { color: var(--gx-link); }
.org-cell { display: grid; gap: 3px; }
.org-sub, .date-cell, .page-total { font-size: 12px; color: var(--gx-text-sub); }
.date-cell, .quota { font-family: var(--gx-mono); }
.status-tag { display: inline-block; padding: 2px 8px; border-radius: 7px; font-size: 12px; line-height: 18px; }
.s-pending { color: var(--gx-warning); background: var(--gx-warning-bg); }
.s-published { color: var(--gx-success); background: var(--gx-success-bg); }
.s-closed { color: var(--gx-text-body); background: var(--gx-page-bg); }
.pagination-bar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; padding-top: 12px; }
.page-size { width: 100px; }
.pager { margin: 0 0 0 auto; }
.detail-text { white-space: pre-wrap; overflow-wrap: anywhere; color: var(--gx-text-body); background: var(--gx-surface-subtle); border-radius: 9px; padding: 12px; margin: 0; line-height: 1.7; }
</style>
