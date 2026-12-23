<script setup lang="ts">
import StatusFilters from '@/components/StatusFilters.vue'
import RecordTable from '@/components/RecordTable.vue'
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useCreateIntent } from '@/utils/useCreateIntent'
import { usePagedList } from '@/utils/usePagedList'
import { taskApi } from '@/api/defense'
import { academicYearApi, userAdminApi } from '@/api/common'
import type { StageTask, StageTaskAction, StageTaskVersion } from '@/types/api'

const createFromHome = useCreateIntent()
const versions = ref<StageTaskVersion[]>([])
const versionsVisible = ref(false)
const query = reactive({ academic_year: '', stage: '', status: '' })
const years = ref<string[]>([])
const activeYear = ref('')
const dialogVisible = ref(false)
const editing = ref<any | null>(null)
const form = reactive({
  academic_year: '', stage: 'OPENING', title: '', description: '',
  requirements: '', opens_at: '', due_at: '', late_policy: 'ALLOW', status: 'PUBLISHED',
  college_id: null as number | null, major_id: null as number | null, class_id: null as number | null,
})

interface SchoolUnit { id: number; name: string }
const colleges = ref<SchoolUnit[]>([])
const majors = ref<(SchoolUnit & { college_id: number })[]>([])
const classes = ref<(SchoolUnit & { major_id: number })[]>([])
const majorOptions = computed(() => majors.value.filter(m => !form.college_id || m.college_id === form.college_id))
const classOptions = computed(() => classes.value.filter(c => form.major_id
  ? c.major_id === form.major_id
  : majorOptions.value.some(m => m.id === c.major_id)))

function changeCollege() {
  form.major_id = null
  form.class_id = null
}

const STAGE_OPTIONS = [
  { value: 'SELECTION', label: '选题' },
  { value: 'OPENING', label: '开题报告' },
  { value: 'MIDTERM', label: '中期材料' },
  { value: 'FINAL', label: '终期材料' },
  { value: 'MATERIAL', label: '毕业材料' },
]
const STAGE_LABEL_MAP: Record<string, string> = Object.fromEntries(STAGE_OPTIONS.map((s) => [s.value, s.label]))
const saving = ref(false)
const { rows: tasks, loading, total, page, pageSize, reload: load, search: searchTasks } =
  usePagedList<StageTask>(taskApi.list, () => ({ ...query }), 20)

function openCreate() {
  editing.value = null
  Object.assign(form, { academic_year: query.academic_year || activeYear.value,
    stage: 'OPENING', title: '', description: '', requirements: '', opens_at: '', due_at: '',
    late_policy: 'ALLOW', status: 'PUBLISHED', college_id: null, major_id: null, class_id: null })
  dialogVisible.value = true
}

function openEdit(t: any) {
  editing.value = t
  Object.assign(form, {
    academic_year: t.academic_year, stage: t.stage, title: t.title, description: t.description || '',
    requirements: (t.requirements || []).join('、'), opens_at: t.opens_at || '', due_at: t.due_at || '',
    late_policy: t.late_policy, status: t.status,
    college_id: t.college_id, major_id: t.major_id, class_id: t.class_id,
  })
  dialogVisible.value = true
}

async function save() {
  if (saving.value) return
  if (!String(form.academic_year || '').trim()) { ElMessage.warning('请填写学年'); return }
  if (String(form.title || '').trim().length < 2) { ElMessage.warning('任务名称至少 2 个字'); return }
  saving.value = true
  try {
    const base = {
      academic_year: form.academic_year.trim(), stage: form.stage, title: form.title.trim(), description: form.description,
      requirements: form.requirements.split(/[、,，]/).map((s: string) => s.trim()).filter(Boolean),
      opens_at: form.opens_at || null, due_at: form.due_at || null,
      late_policy: form.late_policy,
      college_id: form.college_id, major_id: form.major_id, class_id: form.class_id,
    }
    if (editing.value) {
      // P7-A(D59): PUT /stage-tasks/{id} 不再接受 status, 状态流转一律走 publish/close
      await taskApi.update(editing.value.id, base)
      ElMessage.success('任务已更新并留痕')
    } else {
      // P7-A: POST 的 status 缺省已由 PUBLISHED 改为 DRAFT, 必须显式传, 否则「直接发布」会静默变草稿
      await taskApi.create({ ...base, status: form.status })
      ElMessage.success(form.status === 'PUBLISHED' ? '任务已创建并发布' : '任务已保存为草稿')
    }
    dialogVisible.value = false
    await load()
  } catch {
    /* 已提示 */
  } finally {
    saving.value = false
  }
}

/** 按钮渲染唯一依据: 后端 allowed_actions(DRAFT→publish, PUBLISHED→close, CLOSED→[]) */
function canDo(row: StageTask, action: StageTaskAction) {
  return Array.isArray(row.allowed_actions) && row.allowed_actions.includes(action)
}

const STATUS_LABEL: Record<string, string> = { DRAFT: '草稿', PUBLISHED: '已发布', CLOSED: '已关闭' }
function statusLabel(status: string) { return STATUS_LABEL[status] || status }

async function publishTask(row: StageTask) {
  await ElMessageBox.confirm(`发布后学生端立即可见「${row.title}」并开始计时。`, '发布阶段任务',
    { confirmButtonText: '发布', cancelButtonText: '取消', type: 'warning' })
  await taskApi.publish(row.id)
  ElMessage.success('任务已发布')
  await load()
}

async function closeTask(row: StageTask) {
  await ElMessageBox.confirm(`关闭后「${row.title}」不再接收学生提交(已提交内容保留)。`, '关闭阶段任务',
    { confirmButtonText: '关闭', cancelButtonText: '取消', type: 'warning' })
  await taskApi.close(row.id)
  ElMessage.success('任务已关闭')
  await load()
}

async function showVersions(t: StageTask) {
  // P7-A: 该接口已返回 { items, page, page_size, total }, 不能再当数组用
  const res = await taskApi.versions(t.id, { page: 1, page_size: 20 })
  versions.value = res.data?.items ?? []
  versionsVisible.value = true
}

async function remind(t: StageTask) {
  const { value } = await ElMessageBox.prompt('提醒仍需提交的学生；教师仅提醒本人指导学生。', '提醒学生', {
    inputValue: `请于截止时间前完成「${t.title}」`,
    inputPattern: /\S[\s\S]+/, inputErrorMessage: '提醒内容至少 2 个字',
  })
  const { data } = await taskApi.remind(t.id, value)
  ElMessage.success(`已向 ${data.sent} 名学生发送提醒`)
}

onMounted(async () => {
  const { data } = await academicYearApi.list()
  years.value = data.years
  activeYear.value = data.active_year
  query.academic_year = data.active_year
  form.academic_year = data.active_year
  const [collegeRes, majorRes, classRes] = await Promise.all([
    userAdminApi.colleges(), userAdminApi.majors(), userAdminApi.classes(), load(),
  ])
  colleges.value = collegeRes.data
  majors.value = majorRes.data
  classes.value = classRes.data
  if (!dialogVisible.value && !versionsVisible.value) createFromHome(openCreate)
})
</script>

<template>
  <div class="page-wrap">
    <header class="workspace-heading has-actions">
      <div>
        <h1>指导任务</h1>
        <p>向指导学生发布阶段任务，说明材料要求与截止时间。</p>
      </div>
      <el-button type="primary" @click="openCreate"><el-icon><Plus /></el-icon>&nbsp;新建指导任务</el-button>
    </header>
    <div class="table-card">
      <StatusFilters label="任务发布状态" :value="query.status" :options="[
        { value: '', label: '全部任务' }, { value: 'PUBLISHED', label: '已发布' },
        { value: 'DRAFT', label: '草稿' }, { value: 'CLOSED', label: '已关闭' },
      ]" @change="query.status = $event; searchTasks()" />
      <div class="record-tools">
        <el-select v-model="query.academic_year" aria-label="学年" @change="searchTasks">
          <el-option v-for="year in years" :key="year" :label="year" :value="year" />
        </el-select>
        <el-select v-model="query.stage" placeholder="全部阶段" aria-label="阶段" clearable @change="searchTasks">
          <el-option v-for="s in STAGE_OPTIONS" :key="s.value" :label="s.label" :value="s.value" />
        </el-select>
      </div>
      <RecordTable label="指导任务" :rows="tasks" :loading="loading" row-key="id" empty="当前条件下暂无指导任务"
        :columns="[
          { field: 'title', label: '任务名称', placement: 'title' },
          { field: 'stage', label: '阶段', width: '11%' },
          { field: 'files', label: '所需材料' },
          { field: 'time', label: '开放至截止', width: '15%' },
          { field: 'late', label: '补交', width: '8%' },
          { field: 'status', label: '状态', width: '10%', placement: 'status' },
          { field: 'actions', label: '操作', width: '19%', placement: 'actions' },
        ]">
        <template #stage="{ row }">
          {{ row.stage_cn || STAGE_LABEL_MAP[row.stage] || row.stage }}
        </template>
        <template #files="{ row }">
          <el-tag v-for="r in row.requirements" :key="r" size="small" effect="plain" style="margin:2px 4px 2px 0">{{ r }}</el-tag>
          <span v-if="!row.requirements?.length">—</span>
        </template>
        <template #time="{ row }">
          <div class="time-cell">{{ (row.opens_at || '—').replace('T', ' ').slice(5, 16) }}</div>
          <div class="time-cell">{{ (row.due_at || '—').replace('T', ' ').slice(5, 16) }}</div>
        </template>
        <template #late="{ row }">
          <el-tag size="small" :type="row.late_policy === 'ALLOW' ? 'success' : 'danger'">{{ row.late_policy === 'ALLOW' ? '允许' : '禁止' }}</el-tag>
        </template>
        <template #status="{ row }">
          <el-tag size="small" :type="row.status === 'PUBLISHED' ? 'success' : row.status === 'CLOSED' ? 'info' : 'warning'">
            {{ statusLabel(row.status) }}
          </el-tag>
        </template>
        <template #actions="{ row }">
          <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
          <el-button v-if="canDo(row, 'publish')" link type="success" @click="publishTask(row)">发布</el-button>
          <el-button v-if="canDo(row, 'close')" link type="danger" @click="closeTask(row)">关闭</el-button>
          <el-button link @click="showVersions(row)">修改历史</el-button>
          <el-button v-if="row.can_remind" link type="warning" @click="remind(row)">提醒学生</el-button>
        </template>
      </RecordTable>
      <div v-if="total || page > 1" class="pagination-bar">
        <el-pagination
          v-model:current-page="page"
          v-model:page-size="pageSize"
          :page-sizes="[10, 20, 50]"
          :total="total"
          layout="total, sizes, prev, pager, next"
          @current-change="load"
          @size-change="searchTasks"
        />
      </div>
    </div>

    <el-dialog v-model="dialogVisible" :title="editing ? '编辑指导任务' : '新建指导任务'" width="560px">
      <el-form label-width="86px" class="task-form">
        <el-form-item label="学年" required><el-input v-model="form.academic_year" style="width:100%" /></el-form-item>
        <el-form-item label="阶段" required>
          <el-select v-model="form.stage" style="width:100%">
            <el-option v-for="s in STAGE_OPTIONS" :key="s.value" :label="s.label" :value="s.value" />
          </el-select>
        </el-form-item>
        <el-form-item label="适用学生">
          <div class="scope-fields">
            <span>本人指导学生，可按学院、专业、班级进一步筛选</span>
            <el-select v-model="form.college_id" clearable placeholder="全部学院" @change="changeCollege">
              <el-option v-for="c in colleges" :key="c.id" :label="c.name" :value="c.id" />
            </el-select>
            <el-select v-model="form.major_id" clearable placeholder="全部专业" @change="form.class_id = null">
              <el-option v-for="m in majorOptions" :key="m.id" :label="m.name" :value="m.id" />
            </el-select>
            <el-select v-model="form.class_id" clearable placeholder="全部班级">
              <el-option v-for="c in classOptions" :key="c.id" :label="c.name" :value="c.id" />
            </el-select>
          </div>
        </el-form-item>
        <el-form-item label="任务名称"><el-input v-model="form.title" /></el-form-item>
        <el-form-item label="任务说明"><el-input v-model="form.description" type="textarea" :rows="2" /></el-form-item>
        <el-form-item label="所需材料"><el-input v-model="form.requirements" placeholder="用顿号分隔：开题报告、文献综述" /></el-form-item>
        <el-form-item label="开放时间"><el-date-picker v-model="form.opens_at" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" /></el-form-item>
        <el-form-item label="截止时间"><el-date-picker v-model="form.due_at" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" /></el-form-item>
        <el-form-item label="逾期补交">
          <el-radio-group v-model="form.late_policy">
            <el-radio value="ALLOW">允许补交</el-radio><el-radio value="DENY">禁止补交</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="!editing" label="状态">
          <el-radio-group v-model="form.status">
            <el-radio value="PUBLISHED">直接发布</el-radio><el-radio value="DRAFT">存为草稿</el-radio>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="versionsVisible" title="修改历史" width="560px">
      <el-empty v-if="!versions.length" description="暂无修改记录" />
      <el-timeline v-else>
        <el-timeline-item v-for="v in versions" :key="v.version_no" :timestamp="`v${v.version_no}`">
          <b>{{ v.snapshot.title }}</b>
          <div class="muted">修改前：{{ (v.snapshot.due_at || '无截止时间').replace('T', ' ').slice(0, 16) }}</div>
        </el-timeline-item>
      </el-timeline>
    </el-dialog>
  </div>
</template>

<style scoped>
.task-form :deep(.el-date-editor) { width: 100%; }
.task-form :deep(.el-form-item__content) { min-width: 0; }
.scope-fields { display: grid; gap: 6px; width: 100%; }
.time-cell { font-size: 12px; color: var(--gx-text-body); line-height: 1.6; }
.muted { color: var(--gx-text-muted); font-size: 12px; }
</style>
