<script setup lang="ts">
import StatusFilters from '@/components/StatusFilters.vue'
import RecordTable from '@/components/RecordTable.vue'
import MetricStrip from '@/components/MetricStrip.vue'
import { User, CircleCheck, Remove, Download, Search, Plus, UploadFilled } from '@element-plus/icons-vue'
import { computed, onScopeDispose, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { orgAdminApi, userAdminApi, uploadApi } from '@/api/common'
import type { UploadPolicy } from '@/types/api'
import { csvCell } from '@/utils/csv'
import { usePagedList } from '@/utils/usePagedList'
import { useUserStore } from '@/stores/user'
import { downloadBlob } from '@/utils/download'

type RoleKey = 'ADMIN' | 'TEACHER' | 'STUDENT'

interface OrgOption {
  id: number
  name: string
  college_id?: number
  major_id?: number
}

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

const ROLE_META: Record<RoleKey, { title: string; noun: string; searchPlaceholder: string }> = {
  ADMIN: { title: '管理员信息管理', noun: '管理员', searchPlaceholder: '搜索登录名 / 姓名' },
  TEACHER: { title: '教师信息管理', noun: '教师', searchPlaceholder: '搜索登录名 / 姓名 / 工号' },
  STUDENT: { title: '学生信息管理', noun: '学生', searchPlaceholder: '搜索登录名 / 姓名 / 学号' },
}

const activeRole = ref<RoleKey>('STUDENT')
const roleMeta = computed(() => ROLE_META[activeRole.value])

const summary = ref<{ total: number; active: number; disabled: number } | null>(null)
const summaryFailed = ref(false)
let summaryRequest: AbortController | undefined
onScopeDispose(() => summaryRequest?.abort())

const query = reactive({
  keyword: '',
  status: '' as '' | number,
  college_id: '' as '' | number,
  major_id: '' as '' | number,
  class_id: '' as '' | number,
})
let applied: Record<string, unknown> = {}
const list = usePagedList<any>(
  ({ role, ...params }, signal) => userAdminApi.list(String(role), params, signal),
  () => ({ ...applied, role: activeRole.value }), 10,
)
const { page, pageSize, rows: items, total, loading } = list
const listFailed = ref(false)
const orgState = ref<'idle' | 'loading' | 'ready' | 'error'>('idle')

const colleges = ref<OrgOption[]>([])
const majors = ref<OrgOption[]>([])
const classes = ref<OrgOption[]>([])

const filteredMajors = computed(() =>
  query.college_id ? majors.value.filter((m) => m.college_id === Number(query.college_id)) : majors.value,
)
const filteredClasses = computed(() =>
  query.major_id ? classes.value.filter((c) => c.major_id === Number(query.major_id)) : classes.value,
)

const formMajors = computed(() =>
  form.college_id ? majors.value.filter((m) => m.college_id === Number(form.college_id)) : majors.value,
)
const formClasses = computed(() =>
  form.major_id ? classes.value.filter((c) => c.major_id === Number(form.major_id)) : classes.value,
)

const editing = ref(false)
const orgDrawerVisible = ref(false)
const orgTreeLoading = ref(false)
const orgTreeData = ref<any[]>([])
const selectedCollegeId = ref<number | null>(null)
const selectedMajorId = ref<number | null>(null)

const selectedCollege = computed(() => orgTreeData.value.find((c) => c.id === selectedCollegeId.value) || null)
const selectedMajor = computed(() => (selectedCollege.value?.majors || []).find((m: any) => m.id === selectedMajorId.value) || null)

async function loadOrgTree() {
  orgTreeLoading.value = true
  try {
    const res: any = await orgAdminApi.tree()
    orgTreeData.value = res.data || []
    if (!selectedCollege.value && orgTreeData.value.length) {
      selectedCollegeId.value = orgTreeData.value[0].id
    }
    const curCollege = orgTreeData.value.find((c) => c.id === selectedCollegeId.value)
    if (curCollege) {
      if (!curCollege.majors?.some((m: any) => m.id === selectedMajorId.value)) {
        selectedMajorId.value = curCollege.majors?.[0]?.id ?? null
      }
    } else {
      selectedMajorId.value = null
    }
  } finally {
    orgTreeLoading.value = false
  }
}

async function openOrgDrawer() {
  orgDrawerVisible.value = true
  await loadOrgTree()
}

async function refreshOrgDropdowns() {
  orgState.value = 'idle'
  await loadOrgOptions()
}

async function addCollege() {
  try {
    const { value } = await ElMessageBox.prompt('请输入学院名称', '新增学院', {
      inputPattern: /\S{2,}/,
      inputErrorMessage: '至少 2 个字',
    })
    await orgAdminApi.createCollege({ name: value.trim() })
    ElMessage.success('学院已创建')
    await Promise.all([loadOrgTree(), refreshOrgDropdowns()])
  } catch { /* 取消或失败 */ }
}

async function editCollege(c: any) {
  try {
    const { value } = await ElMessageBox.prompt('修改学院名称', '编辑学院', {
      inputValue: c.name,
      inputPattern: /\S{2,}/,
      inputErrorMessage: '至少 2 个字',
    })
    await orgAdminApi.updateCollege(c.id, { name: value.trim(), code: c.code })
    ElMessage.success('学院已更新')
    await Promise.all([loadOrgTree(), refreshOrgDropdowns()])
  } catch { /* 取消或失败 */ }
}

async function removeCollege(c: any) {
  try {
    await ElMessageBox.confirm(`确认删除学院「${c.name}」？`, '删除学院', { type: 'warning' })
    await orgAdminApi.deleteCollege(c.id)
    ElMessage.success('学院已删除')
    if (selectedCollegeId.value === c.id) selectedCollegeId.value = null
    await Promise.all([loadOrgTree(), refreshOrgDropdowns()])
  } catch { /* 取消或失败 */ }
}

async function addMajor() {
  if (!selectedCollege.value) { ElMessage.warning('请先选择左侧学院'); return }
  try {
    const { value } = await ElMessageBox.prompt(`在「${selectedCollege.value.name}」下新增专业`, '新增专业', {
      inputPattern: /\S{2,}/,
      inputErrorMessage: '至少 2 个字',
    })
    await orgAdminApi.createMajor({ college_id: selectedCollege.value.id, name: value.trim() })
    ElMessage.success('专业已创建')
    await Promise.all([loadOrgTree(), refreshOrgDropdowns()])
  } catch { /* 取消或失败 */ }
}

async function editMajor(m: any) {
  try {
    const { value } = await ElMessageBox.prompt('修改专业名称', '编辑专业', {
      inputValue: m.name,
      inputPattern: /\S{2,}/,
      inputErrorMessage: '至少 2 个字',
    })
    await orgAdminApi.updateMajor(m.id, { college_id: m.college_id, name: value.trim(), code: m.code })
    ElMessage.success('专业已更新')
    await Promise.all([loadOrgTree(), refreshOrgDropdowns()])
  } catch { /* 取消或失败 */ }
}

async function removeMajor(m: any) {
  try {
    await ElMessageBox.confirm(`确认删除专业「${m.name}」？`, '删除专业', { type: 'warning' })
    await orgAdminApi.deleteMajor(m.id)
    ElMessage.success('专业已删除')
    if (selectedMajorId.value === m.id) selectedMajorId.value = null
    await Promise.all([loadOrgTree(), refreshOrgDropdowns()])
  } catch { /* 取消或失败 */ }
}

async function addClass() {
  if (!selectedMajor.value) { ElMessage.warning('请先选择专业'); return }
  try {
    const { value } = await ElMessageBox.prompt(`在「${selectedMajor.value.name}」下新增班级（如 计科2301）`, '新增班级', {
      inputPattern: /\S{2,}/,
      inputErrorMessage: '至少 2 个字',
    })
    const mGrade = value.match(/(20\d{2})/)
    await orgAdminApi.createClass({
      major_id: selectedMajor.value.id,
      name: value.trim(),
      grade: mGrade ? mGrade[1] : undefined,
    })
    ElMessage.success('班级已创建')
    await Promise.all([loadOrgTree(), refreshOrgDropdowns()])
  } catch { /* 取消或失败 */ }
}

async function editClass(cl: any) {
  try {
    const { value } = await ElMessageBox.prompt('修改班级名称', '编辑班级', {
      inputValue: cl.name,
      inputPattern: /\S{2,}/,
      inputErrorMessage: '至少 2 个字',
    })
    await orgAdminApi.updateClass(cl.id, { major_id: cl.major_id, name: value.trim(), grade: cl.grade })
    ElMessage.success('班级已更新')
    await Promise.all([loadOrgTree(), refreshOrgDropdowns()])
  } catch { /* 取消或失败 */ }
}

async function removeClass(cl: any) {
  try {
    await ElMessageBox.confirm(`确认删除班级「${cl.name}」？`, '删除班级', { type: 'warning' })
    await orgAdminApi.deleteClass(cl.id)
    ElMessage.success('班级已删除')
    await Promise.all([loadOrgTree(), refreshOrgDropdowns()])
  } catch { /* 取消或失败 */ }
}

const importVisible = ref(false)
const importing = ref(false)
const importFile = ref<File | null>(null)
const importReport = ref<any>(null)

const importPolicy = ref<UploadPolicy['user_import']>()
const readingPolicy = ref(false)
let importRequest = 0

async function openBatchImport() {
  if (activeRole.value === 'ADMIN' || importing.value) return
  const request = ++importRequest
  importFile.value = null
  importReport.value = null
  importPolicy.value = undefined
  importVisible.value = true
  readingPolicy.value = true
  try {
    const { data } = await uploadApi.policy()
    if (request === importRequest) importPolicy.value = data.user_import
  } catch { /* 保留重试入口 */ }
  finally { if (request === importRequest) readingPolicy.value = false }
}

function clearImport() {
  importRequest++
  importing.value = false
  importReport.value = null
  importFile.value = null
}

async function downloadTemplate() {
  const role = activeRole.value === 'TEACHER' ? 'TEACHER' : 'STUDENT'
  try {
    const blob: any = await userAdminApi.downloadImportTemplate(role)
    downloadBlob(blob instanceof Blob ? blob : new Blob([blob]), `${role === 'STUDENT' ? '学生' : '教师'}批量导入模板.xlsx`)
  } catch { /* 已提示 */ }
}

async function handleImportFile(file: File) {
  const policy = importPolicy.value
  if (!policy || importing.value || activeRole.value === 'ADMIN') return false
  importFile.value = null
  importReport.value = null
  if (!policy.extensions.some(ext => file.name.toLowerCase().endsWith(ext))) {
    ElMessage.warning('请使用下载的 Excel 模板文件')
    return false
  }
  if (file.size > policy.max_size_mb * 1024 * 1024) {
    ElMessage.warning(`导入文件不能超过 ${policy.max_size_mb} MiB`)
    return false
  }
  const request = ++importRequest
  importFile.value = file
  importing.value = true
  try {
    const { data } = await userAdminApi.batchImport(activeRole.value, file, true)
    if (request !== importRequest || !importVisible.value) return false
    importReport.value = data
    ElMessage.success(`预检完成，可导入 ${data.valid_count} 条，异常 ${data.error_count} 条`)
  } catch { /* 已提示 */ }
  finally { if (request === importRequest) importing.value = false }
  return false
}

async function confirmBatchImport() {
  const role = activeRole.value
  if (importing.value || role === 'ADMIN' || role !== importReport.value?.role ||
      !importReport.value.dry_run || !importFile.value || !importReport.value.valid_count) return
  const request = ++importRequest
  importing.value = true
  try {
    const res = await userAdminApi.batchImport(role, importFile.value, false)
    if (request !== importRequest) return
    ElMessage.success(`批量导入完成，成功创建 ${res.data.created_count} 个账号`)
    importVisible.value = false
    await refresh()
  } catch { /* 已提示 */ }
  finally { if (request === importRequest) importing.value = false }
}
const originalStatus = ref(1)
const saving = ref(false)
const togglingId = ref<number | null>(null)
const form = reactive<Record<string, any>>({
  id: 0,
  username: '',
  password: '',
  real_name: '',
  phone: '',
  email: '',
  status: 1,
  department: '',
  teacher_no: '',
  title: '',
  research_direction: '',
  max_students: 8,
  student_no: '',
  grade: '2026',
  college_id: null as number | null,
  major_id: null as number | null,
  class_id: null as number | null,
})

function resolveRoleFromRoute(): RoleKey {
  const raw = String(route.query.role || '').toUpperCase()
  if (raw === 'ADMIN' || raw === 'TEACHER' || raw === 'STUDENT') return raw
  return 'STUDENT'
}

async function loadOrgOptions() {
  if (orgState.value === 'ready' || orgState.value === 'loading') return
  orgState.value = 'loading'
  try {
    const [cRes, mRes, clRes] = await Promise.all([
      userAdminApi.colleges(),
      userAdminApi.majors(),
      userAdminApi.classes(),
    ])
    colleges.value = cRes.data || []
    majors.value = mRes.data || []
    classes.value = clRes.data || []
    orgState.value = 'ready'
  } catch {
    orgState.value = 'error'
  }
}

async function loadSummary() {
  summaryRequest?.abort()
  const controller = new AbortController()
  summaryRequest = controller
  summaryFailed.value = false
  try {
    const { data } = await userAdminApi.summary(activeRole.value, controller.signal)
    if (!controller.signal.aborted) summary.value = data
  } catch {
    if (!controller.signal.aborted) summaryFailed.value = true
  } finally {
    if (controller === summaryRequest) summaryRequest = undefined
  }
}

async function readPage(requestPage = list.load) {
  listFailed.value = false
  try {
    await requestPage()
  } catch {
    listFailed.value = true
  }
}

async function refresh() {
  await Promise.all([readPage(list.reload), loadSummary()])
}

function onSearch() {
  applied = {
    keyword: query.keyword.trim() || undefined,
    status: query.status === '' ? undefined : query.status,
  }
  if (activeRole.value === 'STUDENT') Object.assign(applied, {
    college_id: query.college_id || undefined,
    major_id: query.major_id || undefined,
    class_id: query.class_id || undefined,
  })
  return readPage(list.search)
}

function resetFilters() {
  Object.assign(query, { keyword: '', status: '', college_id: '', major_id: '', class_id: '' })
}

function onReset() {
  resetFilters()
  return onSearch()
}

function onCollegeFilterChange() {
  query.major_id = ''
  query.class_id = ''
  onSearch()
}

function onMajorFilterChange() {
  query.class_id = ''
  onSearch()
}

const exporting = ref(false)
async function exportRoster() {
  if (exporting.value || listFailed.value || loading.value) return
  const role = activeRole.value
  const params = { ...applied }
  const columns: [string, string][] = [['real_name', '姓名'], ['username', '账号']]
  if (role === 'STUDENT') columns.push(['student_no', '学号'], ['college_name', '学院'], ['major_name', '专业'], ['class_name', '班级'], ['grade', '年级'])
  else if (role === 'TEACHER') columns.push(['teacher_no', '工号'], ['department', '院系'], ['title', '职称'], ['max_students', '指导上限'])
  else columns.push(['department', '所属部门'])
  const records = [columns.map(([, name]) => name).concat('状态')]
  exporting.value = true
  try {
    for (let current = 1; ; current++) {
      const { data } = await userAdminApi.list(role, { ...params, page: current, page_size: 100 })
      for (const row of data.items) records.push([...columns.map(([key]) => row[key]), row.status === 1 ? '启用' : '禁用'])
      if (!data.items.length || records.length - 1 >= data.total) break
    }
    const csv = records.map(line => line.map(csvCell).join(',')).join('\r\n')
    downloadBlob(new Blob(['\uFEFF' + csv], { type: 'text/csv;charset=utf-8' }), `${ROLE_META[role].noun}名单.csv`)
  } finally { exporting.value = false }
}

function switchRole(role: RoleKey) {
  if (role === activeRole.value) return
  router.replace({ path: '/admin/users', query: { role } })
}

function openCreate() {
  Object.assign(form, {
    id: 0,
    username: '',
    password: '',
    real_name: '',
    phone: '',
    email: '',
    status: 1,
    department: '',
    teacher_no: '',
    title: '',
    research_direction: '',
    max_students: 8,
    student_no: '',
    grade: String(new Date().getFullYear()),
    college_id: null,
    major_id: null,
    class_id: null,
  })
  editing.value = true
}

function openEdit(row: any) {
  originalStatus.value = row.status ?? 1
  Object.assign(form, {
    id: row.id,
    username: row.username || '',
    password: '',
    real_name: row.real_name || '',
    phone: row.phone || '',
    email: row.email || '',
    status: row.status ?? 1,
    department: row.department || '',
    teacher_no: row.teacher_no || '',
    title: row.title || '',
    research_direction: row.research_direction || '',
    max_students: row.max_students ?? 8,
    student_no: row.student_no || '',
    grade: row.grade || '',
    college_id: row.college_id ?? null,
    major_id: row.major_id ?? null,
    class_id: row.class_id ?? null,
  })
  editing.value = true
}

function validateStrongPassword(pwd: string): string | null {
  if (pwd.length < 8 || pwd.length > 64) return '密码长度需在 8~64 位之间'
  if (!/[A-Za-z]/.test(pwd) || !/\d/.test(pwd)) return '密码须同时包含字母与数字'
  return null
}

async function save() {
  if (saving.value) return
  const role = activeRole.value
  const realName = String(form.real_name || '').trim()
  const username = String(form.username || '').trim()
  const pwd = String(form.password || '').trim()

  if (!form.id && !username) return ElMessage.warning('请填写登录名')
  if (!realName) return ElMessage.warning('请填写姓名')
  if (!form.id) {
    const pwdErr = validateStrongPassword(pwd)
    if (pwdErr) return ElMessage.warning(pwdErr)
  } else if (pwd) {
    const pwdErr = validateStrongPassword(pwd)
    if (pwdErr) return ElMessage.warning(pwdErr)
  }
  if (role === 'TEACHER' && !form.id && !String(form.teacher_no || '').trim()) {
    return ElMessage.warning('请填写教师工号')
  }
  if (role === 'STUDENT' && !form.id && !String(form.student_no || '').trim()) {
    return ElMessage.warning('请填写学生学号')
  }

  saving.value = true
  try {
    if (form.id) {
      const payload: Record<string, unknown> = {
        real_name: realName,
        phone: form.phone || null,
        email: form.email || null,
      }
      if (form.status !== originalStatus.value) payload.status = form.status
      if (pwd) payload.password = pwd
      if (role === 'ADMIN') {
        payload.department = form.department || null
      } else if (role === 'TEACHER') {
        payload.title = form.title || null
        payload.department = form.department || null
        payload.research_direction = form.research_direction || null
        payload.max_students = form.max_students
      } else if (role === 'STUDENT') {
        payload.college_id = form.college_id || null
        payload.major_id = form.major_id || null
        payload.class_id = form.class_id || null
        payload.grade = form.grade || null
      }
      await userAdminApi.update(role, form.id, payload)
      ElMessage.success(pwd ? '已保存并重置密码（旧会话已失效）' : '保存成功')
    } else {
      const payload: Record<string, unknown> = {
        username,
        password: pwd,
        real_name: realName,
        role,
        phone: form.phone || null,
        email: form.email || null,
      }
      if (role === 'ADMIN') {
        payload.department = form.department || null
      } else if (role === 'TEACHER') {
        payload.teacher_no = String(form.teacher_no).trim()
        payload.title = form.title || null
        payload.department = form.department || null
        payload.research_direction = form.research_direction || null
        payload.max_students = form.max_students
      } else if (role === 'STUDENT') {
        payload.student_no = String(form.student_no).trim()
        payload.college_id = form.college_id || null
        payload.major_id = form.major_id || null
        payload.class_id = form.class_id || null
        payload.grade = form.grade || null
      }
      await userAdminApi.create(role, payload)
      ElMessage.success('新增成功（首次登录将提示修改初始密码）')
    }
    if (activeRole.value === role) {
      editing.value = false
      await refresh()
    }
  } catch {
    /* 已提示 */
  } finally {
    saving.value = false
  }
}

function lastEnabledAdmin(status: number) {
  return activeRole.value === 'ADMIN' && status === 1 && summary.value?.active === 1
}

async function toggleStatus(row: any) {
  const role = activeRole.value
  const nextStatus = row.status === 1 ? 0 : 1
  const actionLabel = nextStatus === 1 ? '启用' : '禁用'
  try {
    await ElMessageBox.confirm(`确定要${actionLabel}「${row.real_name}（${row.username}）」吗？`, `${actionLabel}账号`, {
      type: nextStatus === 1 ? 'info' : 'warning',
    })
  } catch {
    return
  }
  if (activeRole.value !== role) return
  togglingId.value = row.id
  try {
    await userAdminApi.update(role, row.id, { status: nextStatus })
    ElMessage.success(`已${actionLabel}`)
    if (activeRole.value === role) await refresh()
  } catch {
    /* 已提示 */
  } finally {
    togglingId.value = null
  }
}

async function remove(row: any) {
  const role = activeRole.value
  try {
    await ElMessageBox.confirm(`确定删除${roleMeta.value.noun}「${row.real_name}（${row.username}）」吗？删除后该账号立即失效。`, '删除用户', {
      type: 'error',
    })
  } catch {
    return
  }
  try {
    if (activeRole.value !== role) return
    await userAdminApi.remove(role, row.id)
    ElMessage.success('已删除')
    if (activeRole.value !== role) return
    if (items.value.length === 1 && page.value > 1) page.value -= 1
    await refresh()
  } catch {
    /* 已提示 */
  }
}

watch(resolveRoleFromRoute, role => {
  activeRole.value = role
  editing.value = false
  importVisible.value = false
  clearImport()
  resetFilters()
  applied = {}
  page.value = 1
  items.value = []
  total.value = 0
  summary.value = null
  if (role === 'STUDENT') void loadOrgOptions()
  void refresh()
}, { immediate: true })
</script>

<template>
  <div class="users-page">
    <header class="workspace-heading has-actions">
      <div>
        <h1>用户与组织</h1>
        <p>按身份管理账号、所属单位与基本信息。</p>
      </div>
      <div class="workspace-actions">
        <el-button v-if="activeRole !== 'ADMIN'" @click="openBatchImport">Excel 批量导入</el-button>
        <el-button type="primary" :icon="Plus" @click="openCreate">新增{{ roleMeta.noun }}</el-button>
      </div>
    </header>

    <MetricStrip :items="[
      { label: roleMeta.noun + '总数', value: summary?.total, icon: User },
      { label: '启用中', value: summary?.active, icon: CircleCheck, tone: 'ok' },
      { label: '已禁用', value: summary?.disabled, icon: Remove, tone: 'alert' },
    ]" />

    <div v-if="summaryFailed" class="user-read-error" role="status">
      账号统计读取失败。<el-button link type="primary" @click="loadSummary">重试统计</el-button>
    </div>

    <div class="table-card">
      <StatusFilters label="用户与组织" :value="activeRole" :options="[
        { label: '学生信息', value: 'STUDENT' },
        { label: '教师信息', value: 'TEACHER' },
        { label: '管理员信息', value: 'ADMIN' },
        { label: '组织架构', value: 'org' },
      ]" @change="$event === 'org' ? openOrgDrawer() : switchRole($event as RoleKey)" />
      <div v-if="activeRole === 'STUDENT' && orgState === 'error'" class="user-read-error" role="status">
        学院、专业和班级选项读取失败。<el-button link type="primary" @click="loadOrgOptions">重新读取选项</el-button>
      </div>

      <div class="record-tools">
        <el-input v-model="query.keyword" :placeholder="roleMeta.searchPlaceholder" aria-label="搜索用户" :prefix-icon="Search" clearable @keyup.enter="onSearch" @clear="onSearch" />
        <template v-if="activeRole === 'STUDENT'">
          <el-select v-model="query.college_id" aria-label="学院" placeholder="全部学院" clearable @change="onCollegeFilterChange">
            <el-option v-for="c in colleges" :key="c.id" :label="c.name" :value="c.id" />
          </el-select>
          <el-select v-model="query.major_id" aria-label="专业" placeholder="全部专业" clearable @change="onMajorFilterChange">
            <el-option v-for="m in filteredMajors" :key="m.id" :label="m.name" :value="m.id" />
          </el-select>
          <el-select v-model="query.class_id" aria-label="班级" placeholder="全部班级" clearable @change="onSearch">
            <el-option v-for="cl in filteredClasses" :key="cl.id" :label="cl.name" :value="cl.id" />
          </el-select>
        </template>
        <el-select v-model="query.status" aria-label="账号状态" placeholder="全部状态" clearable @change="onSearch">
          <el-option label="启用" :value="1" />
          <el-option label="禁用" :value="0" />
        </el-select>
        <el-button type="primary" @click="onSearch">查询</el-button>
        <el-button link @click="onReset">重置</el-button>
        <el-button class="tool-end" :icon="Download" :loading="exporting" :disabled="!total || listFailed || loading" @click="exportRoster">导出名单</el-button>
      </div>
      <div v-if="listFailed" class="user-read-error" role="status">
        用户列表读取失败。<el-button link type="primary" @click="readPage()">重新读取列表</el-button>
      </div>
      <RecordTable v-else label="用户列表" :rows="items" row-key="id" :loading="loading" empty="暂无符合条件的账号"
        :columns="[
          { field: 'name', label: '姓名 / 账号', width: '20%', placement: 'title' },
          { field: 'dept', label: activeRole === 'STUDENT' ? '专业 / 学院' : '所属单位', width: '16%' },
          ...(activeRole === 'ADMIN' ? [] : [{
            field: 'extra', label: activeRole === 'STUDENT' ? '班级 / 年级' : '职称 / 指导上限', width: '13%',
          }]),
          { field: 'contact', label: '联系方式' },
          { field: 'status', label: '状态', width: '8%', placement: 'status' },
          { field: 'last', label: '最后登录', width: '12%' },
          { field: 'actions', label: '操作', width: '16%', placement: 'actions' },
        ]">
        <template #name="{ row }">
          <div class="identity">
            <span class="initial" aria-hidden="true">{{ (row.real_name || row.username).slice(0, 1) }}</span>
            <div class="cell-stack">
              <strong class="cell-primary">{{ row.real_name || '—' }}</strong>
              <span class="cell-sub">{{ row.username }}{{ activeRole === 'STUDENT' && row.student_no && row.student_no !== row.username ? ` · ${row.student_no}` : '' }}{{ activeRole === 'TEACHER' && row.teacher_no && row.teacher_no !== row.username ? ` · ${row.teacher_no}` : '' }}</span>
            </div>
          </div>
        </template>
        <template #dept="{ row }">
          <template v-if="activeRole === 'STUDENT'">
            <div class="cell-stack">
              <span class="cell-primary">{{ row.major_name || '—' }}</span>
              <span class="cell-sub">{{ row.college_name || '—' }}</span>
            </div>
          </template>
          <template v-else>{{ row.department || '—' }}</template>
        </template>
        <template #extra="{ row }">
          <template v-if="activeRole === 'STUDENT'">
            <div class="cell-stack">
              <span class="cell-primary">{{ row.class_name || '—' }}</span>
              <span v-if="row.grade" class="cell-sub">{{ row.grade }} 级</span>
            </div>
          </template>
          <template v-else-if="activeRole === 'TEACHER'">
            {{ row.title || '未设职称' }}
            <span class="cell-sub">指导上限 {{ row.max_students ?? '—' }}</span>
          </template>
        </template>
        <template #contact="{ row }">
          <div class="cell-stack">
            <span class="cell-primary">{{ row.phone || '—' }}</span>
            <span v-if="row.email" class="cell-sub cell-break">{{ row.email }}</span>
          </div>
        </template>
        <template #status="{ row }">
          <el-tag :type="row.status === 1 ? 'success' : 'danger'" size="small">{{ row.status === 1 ? '启用' : '禁用' }}</el-tag>
        </template>
        <template #last="{ row }">
          <div v-if="row.last_login_time" class="cell-stack">
            <span class="cell-primary">{{ row.last_login_time.slice(0, 10) }}</span>
            <span class="cell-sub">{{ row.last_login_time.replace('T', ' ').slice(11, 16) }}</span>
          </div>
          <span v-else class="cell-sub">未登录</span>
        </template>
        <template #actions="{ row }">
          <el-button link type="primary" size="small" @click="openEdit(row)">编辑</el-button>
          <el-button
            link
            :type="row.status === 1 ? 'warning' : 'success'"
            size="small"
            :loading="togglingId === row.id"
            :disabled="lastEnabledAdmin(row.status)"
            :title="lastEnabledAdmin(row.status) ? '系统必须至少保留一位启用的管理员' : undefined"
            @click="toggleStatus(row)"
          >
            {{ row.status === 1 ? '禁用' : '启用' }}
          </el-button>
          <el-button link type="danger" size="small" :disabled="row.id === userStore.user?.id || lastEnabledAdmin(row.status)"
                     :title="row.id === userStore.user?.id ? '不能删除自己' : undefined" @click="remove(row)">删除</el-button>
        </template>
      </RecordTable>

      <div class="pagination-bar">
        <span v-if="!listFailed && (!loading || items.length)" class="page-total">共 {{ total }} 条数据</span>
        <el-pagination
          v-model:current-page="page"
          v-model:page-size="pageSize"
          :page-sizes="[10, 20, 50]"
          :total="total"
          :pager-count="5"
          layout="sizes, prev, pager, next"
          @current-change="readPage()"
          @size-change="readPage(list.search)"
        />
      </div>
    </div>

    <el-dialog v-model="editing" :title="form.id ? `编辑${roleMeta.noun}` : `新增${roleMeta.noun}`" width="min(600px, 95vw)" destroy-on-close>
      <el-form label-position="top">
        <el-row :gutter="12">
          <el-col :span="12" :xs="24">
            <el-form-item label="登录名" required>
              <el-input v-model="form.username" :disabled="!!form.id" placeholder="请输入登录名" />
            </el-form-item>
          </el-col>
          <el-col :span="12" :xs="24">
            <el-form-item label="姓名" required>
              <el-input v-model="form.real_name" placeholder="请输入真实姓名" />
            </el-form-item>
          </el-col>
        </el-row>

        <el-form-item :label="form.id ? '重置密码' : '初始密码'" :required="!form.id">
          <el-input
            v-model="form.password"
            type="password"
            show-password
            autocomplete="new-password"
            :placeholder="form.id ? '留空不修改；输入新密码须 8 位以上且含字母和数字' : '至少 8 位且同时包含字母与数字'"
          />
        </el-form-item>

        <el-form-item v-if="activeRole === 'ADMIN'" label="所属部门">
          <el-input v-model="form.department" placeholder="例如：教务处 / 学院办公室" />
        </el-form-item>

        <template v-if="activeRole === 'TEACHER'">
          <el-row :gutter="12">
            <el-col :span="12" :xs="24">
              <el-form-item label="工号" required>
                <el-input v-model="form.teacher_no" :disabled="!!form.id" placeholder="请输入教师工号" />
              </el-form-item>
            </el-col>
            <el-col :span="12" :xs="24">
              <el-form-item label="职称">
                <el-input v-model="form.title" placeholder="例如：教授 / 副教授 / 讲师" />
              </el-form-item>
            </el-col>
          </el-row>
          <el-row :gutter="12">
            <el-col :span="12" :xs="24">
              <el-form-item label="院系/部门">
                <el-input v-model="form.department" placeholder="请输入所属院系" />
              </el-form-item>
            </el-col>
            <el-col :span="12" :xs="24">
              <el-form-item label="指导上限">
                <el-input-number v-model="form.max_students" :min="1" :max="50" style="width: 100%" />
              </el-form-item>
            </el-col>
          </el-row>
          <el-form-item label="研究方向">
            <el-input v-model="form.research_direction" placeholder="请输入主要研究方向" />
          </el-form-item>
        </template>

        <template v-if="activeRole === 'STUDENT'">
          <el-row :gutter="12">
            <el-col :span="12" :xs="24">
              <el-form-item label="学号" required>
                <el-input v-model="form.student_no" :disabled="!!form.id" placeholder="请输入学生学号" />
              </el-form-item>
            </el-col>
            <el-col :span="12" :xs="24">
              <el-form-item label="年级">
                <el-input v-model="form.grade" placeholder="例如：2026" />
              </el-form-item>
            </el-col>
          </el-row>
          <el-row :gutter="12">
            <el-col :span="12" :xs="24">
              <el-form-item label="学院">
                <el-select v-model="form.college_id" placeholder="选择学院" clearable style="width: 100%" @change="form.major_id = null; form.class_id = null">
                  <el-option v-for="c in colleges" :key="c.id" :label="c.name" :value="c.id" />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :span="12" :xs="24">
              <el-form-item label="专业">
                <el-select v-model="form.major_id" placeholder="选择专业" clearable style="width: 100%" @change="form.class_id = null">
                  <el-option v-for="m in formMajors" :key="m.id" :label="m.name" :value="m.id" />
                </el-select>
              </el-form-item>
            </el-col>
          </el-row>
          <el-form-item label="班级">
            <el-select v-model="form.class_id" placeholder="选择班级" clearable style="width: 100%">
              <el-option v-for="cl in formClasses" :key="cl.id" :label="cl.name" :value="cl.id" />
            </el-select>
          </el-form-item>
        </template>

        <el-row :gutter="12">
          <el-col :span="12" :xs="24">
            <el-form-item label="手机号">
              <el-input v-model="form.phone" maxlength="20" placeholder="选填" />
            </el-form-item>
          </el-col>
          <el-col :span="12" :xs="24">
            <el-form-item label="邮箱">
              <el-input v-model="form.email" maxlength="128" placeholder="选填" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item v-if="form.id" label="状态">
          <el-switch v-model="form.status" :active-value="1" :inactive-value="0" active-text="启用" inactive-text="禁用"
                     :disabled="lastEnabledAdmin(originalStatus) && form.status === 1" />
          <span v-if="lastEnabledAdmin(originalStatus)">系统必须至少保留一位启用的管理员</span>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editing = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="importVisible" :title="`Excel 批量导入${roleMeta.noun}`" width="min(970px, 95vw)"
               :close-on-click-modal="false" :close-on-press-escape="!importing" :show-close="!importing"
               append-to-body destroy-on-close @closed="clearImport">
      <div class="template-guide">
        <div>
          <b>填写模板并上传预检</b>
          <p>请在「导入数据」工作表中填写账号，院系名称可查阅「院系专业参考」。</p>
        </div>
        <el-button plain type="primary" @click="downloadTemplate">下载 Excel 模板</el-button>
      </div>

      <div v-if="readingPolicy" role="status">正在读取导入要求…</div>
      <div v-else-if="!importPolicy" role="alert">无法读取导入要求。<el-button link type="primary" @click="openBatchImport">重试</el-button></div>
      <el-upload v-else drag :show-file-list="false" :accept="importPolicy.extensions.join(',')"
                 :disabled="importing" :before-upload="handleImportFile">
        <div class="import-drop">
          <el-icon><UploadFilled /></el-icon>
          <strong>{{ importing ? '正在处理文件…' : importFile ? importFile.name + ' · 重新选择' : '点击选择或拖拽 Excel 文件到此处' }}</strong>
          <span>{{ importPolicy.extensions.join('、') }} · 上限 {{ importPolicy.max_size_mb }} MiB · 表头后最多 {{ importPolicy.max_rows }} 行</span>
        </div>
      </el-upload>

      <section v-if="importReport" class="precheck">
        <div class="record-tools">
          <b>预检结果 · 共 {{ importReport.total_rows }} 行</b>
          <el-tag type="success">可导入 {{ importReport.valid_count }} 行</el-tag>
          <el-tag :type="importReport.error_count ? 'danger' : 'info'">异常 {{ importReport.error_count }} 行</el-tag>
        </div>
        <p>确认后只会创建校验通过的新账号，异常行会跳过。已有账号保持不变。</p>
        <details v-if="importReport.errors.length" open>
          <summary>异常行（显示 {{ importReport.errors.length }} 条）</summary>
          <RecordTable label="异常记录" :rows="importReport.errors" row-key="row" :columns="[
            { field: 'row', label: '行号', width: '10%' },
            { field: 'username', label: '登录名', width: '18%', placement: 'title' },
            { field: 'real_name', label: '姓名', width: '14%' },
            { field: 'reason', label: '异常原因' },
          ]" />
        </details>
        <details v-if="importReport.preview.length" :open="!importReport.errors.length">
          <summary>可导入账号预览（显示 {{ importReport.preview.length }} 条）</summary>
          <RecordTable label="合格记录" :rows="importReport.preview" row-key="row" :columns="[
            { field: 'row', label: '行号', width: '12%' },
            { field: 'username', label: '登录名', placement: 'title' },
            { field: 'real_name', label: '姓名' },
            { field: 'code_no', label: activeRole === 'TEACHER' ? '工号' : '学号' },
          ]" />
        </details>
      </section>
      <template #footer>
        <el-button :disabled="importing" @click="importVisible = false">关闭</el-button>
        <el-button type="primary" :loading="importing" :disabled="!importReport?.valid_count" @click="confirmBatchImport">
          确认正式导入（{{ importReport?.valid_count || 0 }} 条）
        </el-button>
      </template>
    </el-dialog>

    <!-- 组织架构三级管理抽屉 (G1) -->
    <el-drawer v-model="orgDrawerVisible" title="学院 / 专业 / 班级组织架构管理" size="min(1030px, 100vw)" append-to-body>
      <p style="margin:0 0 12px;font-size:13px;color:var(--gx-text-sub)">
        选择学院和专业即可查看下属班级。已有下属单位、在读学生或关联题目的组织无法删除。
      </p>
      <div v-loading="orgTreeLoading" class="org-grid">
        <section class="org-col">
          <div class="org-col-head">
            <strong>学院（{{ orgTreeData.length }}）</strong>
            <el-button size="small" type="primary" plain @click="addCollege">+ 新增</el-button>
          </div>
          <div class="org-list">
            <div
              v-for="c in orgTreeData"
              :key="c.id"
              class="org-item"
              :class="{ active: selectedCollegeId === c.id }"
              @click="selectedCollegeId = c.id; selectedMajorId = c.majors?.[0]?.id ?? null"
            >
              <button type="button" class="org-item-text" @click.stop="selectedCollegeId = c.id; selectedMajorId = c.majors?.[0]?.id ?? null">
                <b>{{ c.name }}</b>
                <small>{{ c.majors?.length || 0 }} 专业 · {{ c.student_count }} 学生</small>
              </button>
              <div class="org-item-ops" @click.stop>
                <el-button link size="small" type="primary" @click="editCollege(c)">编辑</el-button>
                <el-button link size="small" type="danger" @click="removeCollege(c)">删除</el-button>
              </div>
            </div>
            <el-empty v-if="!orgTreeData.length" description="暂无学院" :image-size="48" />
          </div>
        </section>

        <section class="org-col">
          <div class="org-col-head">
            <strong>专业（{{ selectedCollege?.majors?.length || 0 }}）</strong>
            <el-button size="small" type="primary" plain :disabled="!selectedCollege" @click="addMajor">+ 新增</el-button>
          </div>
          <div class="org-list">
            <div
              v-for="m in selectedCollege?.majors || []"
              :key="m.id"
              class="org-item"
              :class="{ active: selectedMajorId === m.id }"
              @click="selectedMajorId = m.id"
            >
              <button type="button" class="org-item-text" @click.stop="selectedMajorId = m.id">
                <b>{{ m.name }}</b>
                <small>{{ m.classes?.length || 0 }} 班 · {{ m.student_count }} 生 · {{ m.topic_count }} 题</small>
              </button>
              <div class="org-item-ops" @click.stop>
                <el-button link size="small" type="primary" @click="editMajor(m)">编辑</el-button>
                <el-button link size="small" type="danger" @click="removeMajor(m)">删除</el-button>
              </div>
            </div>
            <el-empty v-if="!(selectedCollege?.majors?.length)" description="该学院下暂无专业" :image-size="48" />
          </div>
        </section>

        <section class="org-col">
          <div class="org-col-head">
            <strong>班级（{{ selectedMajor?.classes?.length || 0 }}）</strong>
            <el-button size="small" type="primary" plain :disabled="!selectedMajor" @click="addClass">+ 新增</el-button>
          </div>
          <div class="org-list">
            <div v-for="cl in selectedMajor?.classes || []" :key="cl.id" class="org-item">
              <div class="org-item-text">
                <b>{{ cl.name }}</b>
                <small>{{ cl.grade ? `${cl.grade}级 · ` : '' }}{{ cl.student_count }} 名学生</small>
              </div>
              <div class="org-item-ops">
                <el-button link size="small" type="primary" @click="editClass(cl)">编辑</el-button>
                <el-button link size="small" type="danger" @click="removeClass(cl)">删除</el-button>
              </div>
            </div>
            <el-empty v-if="!(selectedMajor?.classes?.length)" description="该专业下暂无班级" :image-size="48" />
          </div>
        </section>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.users-page { min-width: 0; }
.user-read-error { padding: 10px 0; font-size: 14px; color: var(--gx-text-body); }

.record-tools > .el-select { width: 129px; }
.identity { display: flex; gap: 10px; align-items: center; }
.initial {
  width: 34px; height: 34px; flex: none; display: grid; place-items: center;
  border-radius: 50%; color: var(--gx-link); background: var(--gx-wash); font-size: 14px;
}
:deep(tr:nth-child(3n + 2)) .initial { background: var(--gx-success-bg); color: var(--gx-success); }
:deep(tr:nth-child(3n)) .initial { background: var(--gx-warning-bg); color: var(--gx-warning); }
.template-guide { padding: 15px; background: var(--gx-surface-subtle); color: var(--gx-text-main); border-radius: 10px; margin-bottom: 14px; }
.template-guide p, .precheck p { font-size: 13px; color: var(--gx-text-sub); margin: 6px 0 12px; line-height: 1.6; }
.import-drop { display: grid; justify-items: center; gap: 10px; color: var(--gx-text-sub); font-size: 13px; overflow-wrap: anywhere; }
.import-drop .el-icon { font-size: 30px; color: var(--gx-iris); }
.import-drop strong { color: var(--gx-text-main); font-size: 15px; }
.precheck { margin-top: 22px; }
.precheck summary { cursor: pointer; font-size: 14px; padding-block: 10px; font-weight: 550; color: var(--gx-link); }
.precheck .record-table { max-height: 260px; overflow-y: auto; }
button.org-item-text { background: none; border: 0; padding: 0; font: inherit; text-align: left; cursor: pointer; }
.cell-stack { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.cell-primary { color: var(--gx-text-main); font-size: 13px; word-break: break-word; }
.cell-sub { display: block; color: var(--gx-text-sub); font-size: 11.5px; font-variant-numeric: tabular-nums; }
.cell-break { word-break: break-all; }
.pagination-bar { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding-top: 14px; flex-wrap: wrap; }
.page-total { font-size: 13px; color: var(--gx-text-sub); }
.org-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; min-height: 460px; }
.org-col { border: 1px solid var(--gx-border); border-radius: 9px; background: var(--gx-surface-subtle); display: flex; flex-direction: column; overflow: hidden; }
.org-col-head { display: flex; align-items: center; justify-content: space-between; padding: 10px 12px; background: #fff; border-bottom: 1px solid var(--gx-border); font-size: 13.5px; }
.org-list { flex: 1; overflow-y: auto; padding: 8px; display: flex; flex-direction: column; gap: 6px; }
.org-item { display: flex; align-items: center; justify-content: space-between; gap: 6px; padding: 9px 10px; border-radius: 7px; background: #fff; border: 1px solid var(--gx-border); cursor: pointer; }
.org-item.active { border-color: var(--gx-primary); background: var(--gx-wash); }
.org-item-text { min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.org-item-text b { font-size: 13px; color: var(--gx-text-main); word-break: break-word; }
.org-item-text small { font-size: 11.5px; color: var(--gx-text-sub); }
.org-item-ops { display: flex; flex-shrink: 0; gap: 2px; }
@media (max-width: 760px) {

  .org-grid { grid-template-columns: minmax(0, 1fr); }
  .org-list { max-height: 235px; }
}
</style>
