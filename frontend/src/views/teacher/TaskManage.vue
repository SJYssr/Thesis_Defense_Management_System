<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useCreateIntent } from '@/utils/useCreateIntent'
import { taskApi } from '@/api/defense'
import { academicYearApi, userAdminApi } from '@/api/common'
import type { StageTask, StageTaskAction, StageTaskVersion } from '@/types/api'

const createFromHome = useCreateIntent()
const tasks = ref<StageTask[]>([])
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
const loading = ref(false)
const saving = ref(false)
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)

async function load() {
  loading.value = true
  try {
    const res = await taskApi.list({ ...query, page: page.value, page_size: pageSize.value })
    tasks.value = res.data.items || []
    total.value = res.data.total ?? tasks.value.length
  } finally {
    loading.value = false
  }
}

function searchTasks() {
  page.value = 1
  load()
}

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
    <header class="page-heading">
      <div>
        <h1>指导任务</h1>
        <p>按学年向所指导学生发布阶段任务、材料要求与截止时间</p>
      </div>
      <el-button type="primary" @click="openCreate">+ 新建任务</el-button>
    </header>
    <div class="table-card">
      <div class="filter-row">
        <el-select v-model="query.academic_year" style="width: 140px">
          <el-option v-for="year in years" :key="year" :label="year" :value="year" />
        </el-select>
        <el-select v-model="query.stage" placeholder="全部阶段" clearable style="width: 140px">
          <el-option v-for="s in STAGE_OPTIONS" :key="s.value" :label="s.label" :value="s.value" />
        </el-select>
        <el-select v-model="query.status" placeholder="全部状态" clearable style="width: 140px">
          <el-option label="已发布" value="PUBLISHED" /><el-option label="草稿" value="DRAFT" /><el-option label="已关闭" value="CLOSED" />
        </el-select>
        <el-button type="primary" @click="searchTasks">查询</el-button>
      </div>

      <el-empty v-if="!loading && !tasks.length" description="当前学年暂无任务，点击右上角新建" />
      <template v-else>
        <el-table v-loading="loading" :data="tasks" class="mat-table">
          <el-table-column prop="title" label="任务名称" min-width="190" />
          <el-table-column label="阶段" width="86">
            <template #default="{ row }">{{ row.stage_cn || STAGE_LABEL_MAP[row.stage] || row.stage }}</template>
          </el-table-column>
        <el-table-column label="所需材料" min-width="150">
          <template #default="{ row }">
            <el-tag v-for="r in row.requirements" :key="r" size="small" effect="plain" style="margin:2px 4px 2px 0">{{ r }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="开放/截止" width="136">
          <template #default="{ row }">
            <div class="time-cell">{{ (row.opens_at || '—').replace('T', ' ').slice(5, 16) }} ~</div>
            <div class="time-cell">{{ (row.due_at || '—').replace('T', ' ').slice(5, 16) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="补交" width="64" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="row.late_policy === 'ALLOW' ? 'success' : 'danger'">{{ row.late_policy === 'ALLOW' ? '允许' : '禁止' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="82" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === 'PUBLISHED' ? 'success' : row.status === 'CLOSED' ? 'info' : 'warning'">
              {{ statusLabel(row.status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="210">
          <template #default="{ row }">
            <el-button size="small" text type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button v-if="canDo(row, 'publish')" size="small" text type="success" @click="publishTask(row)">发布</el-button>
            <el-button v-if="canDo(row, 'close')" size="small" text type="danger" @click="closeTask(row)">关闭</el-button>
            <el-button size="small" text @click="showVersions(row)">修改历史</el-button>
            <el-button v-if="row.can_remind" size="small" text type="warning" @click="remind(row)">提醒学生</el-button>
          </template>
        </el-table-column>
        </el-table>
        <div class="pagination-bar" style="display:flex;justify-content:flex-end;margin-top:12px">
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
      </template>
    </div>

    <el-dialog v-model="dialogVisible" :title="editing ? '编辑任务(版本化留痕)' : '新建阶段任务'" width="560px">
      <el-form label-width="90px">
        <el-form-item label="学年" required><el-input v-model="form.academic_year" style="width:200px" /></el-form-item>
        <el-form-item label="阶段" required>
          <el-select v-model="form.stage" style="width:200px">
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
.page-heading {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}
.page-heading h1 { font-size: 22px; font-weight: 600; color: #18181b; letter-spacing: -0.02em; margin: 0 0 4px; }
.page-heading p { font-size: 13px; color: #71717a; margin: 0; }
.scope-fields { display: grid; gap: 6px; width: 100%; }
.filter-row { display: flex; gap: 12px; flex-wrap: wrap; margin-bottom: 16px; }
.time-cell { font-size: 12px; color: #52525b; line-height: 1.6; }
.muted { color: #a1a1aa; font-size: 12px; }
</style>
