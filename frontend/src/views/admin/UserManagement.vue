<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { userAdminApi } from '@/api/common'
import { STAT_ICONS } from '@/components/statIcons'

type RoleKey = 'ADMIN' | 'TEACHER' | 'STUDENT'

interface OrgOption {
  id: number
  name: string
  college_id?: number
  major_id?: number
}

const route = useRoute()
const router = useRouter()

const ROLE_META: Record<RoleKey, { title: string; noun: string; searchPlaceholder: string }> = {
  ADMIN: { title: '管理员信息管理', noun: '管理员', searchPlaceholder: '搜索登录名 / 姓名' },
  TEACHER: { title: '教师信息管理', noun: '教师', searchPlaceholder: '搜索登录名 / 姓名 / 工号' },
  STUDENT: { title: '学生信息管理', noun: '学生', searchPlaceholder: '搜索登录名 / 姓名 / 学号' },
}

const activeRole = ref<RoleKey>('STUDENT')
const roleMeta = computed(() => ROLE_META[activeRole.value])

const loading = ref(false)
const items = ref<any[]>([])
const total = ref(0)
const summary = reactive({ total: 0, active: 0, disabled: 0 })

const query = reactive({
  page: 1,
  page_size: 10,
  keyword: '',
  status: '' as '' | number,
  college_id: '' as '' | number,
  major_id: '' as '' | number,
  class_id: '' as '' | number,
})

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
  if (colleges.value.length) return
  try {
    const [cRes, mRes, clRes] = await Promise.all([
      userAdminApi.colleges(),
      userAdminApi.majors(),
      userAdminApi.classes(),
    ])
    colleges.value = cRes.data || []
    majors.value = mRes.data || []
    classes.value = clRes.data || []
  } catch {
    /* 已提示 */
  }
}

async function loadSummary() {
  try {
    const [allRes, activeRes, disabledRes] = await Promise.all([
      userAdminApi.list(activeRole.value, { page: 1, page_size: 1 }),
      userAdminApi.list(activeRole.value, { page: 1, page_size: 1, status: 1 }),
      userAdminApi.list(activeRole.value, { page: 1, page_size: 1, status: 0 }),
    ])
    summary.total = allRes.data?.total ?? 0
    summary.active = activeRes.data?.total ?? 0
    summary.disabled = disabledRes.data?.total ?? 0
  } catch {
    /* 已提示 */
  }
}

async function load() {
  loading.value = true
  try {
    const params: Record<string, unknown> = {
      page: query.page,
      page_size: query.page_size,
      keyword: query.keyword.trim() || undefined,
      status: query.status === '' ? undefined : query.status,
    }
    if (activeRole.value === 'STUDENT') {
      params.college_id = query.college_id || undefined
      params.major_id = query.major_id || undefined
      params.class_id = query.class_id || undefined
    }
    const res = await userAdminApi.list(activeRole.value, params)
    items.value = (res.data?.items || []).map((row: any, idx: number) => ({
      ...row,
      index: (query.page - 1) * query.page_size + idx + 1,
    }))
    total.value = res.data?.total ?? 0
  } catch {
    /* 已提示 */
  } finally {
    loading.value = false
  }
}

async function refresh() {
  await Promise.all([load(), loadSummary()])
}

function onSearch() {
  query.page = 1
  load()
}

function onReset() {
  query.keyword = ''
  query.status = ''
  query.college_id = ''
  query.major_id = ''
  query.class_id = ''
  query.page = 1
  load()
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
  if (activeRole.value === 'TEACHER' && !form.id && !String(form.teacher_no || '').trim()) {
    return ElMessage.warning('请填写教师工号')
  }
  if (activeRole.value === 'STUDENT' && !form.id && !String(form.student_no || '').trim()) {
    return ElMessage.warning('请填写学生学号')
  }

  saving.value = true
  try {
    if (form.id) {
      const payload: Record<string, unknown> = {
        real_name: realName,
        phone: form.phone || null,
        email: form.email || null,
        status: form.status,
      }
      if (pwd) payload.password = pwd
      if (activeRole.value === 'TEACHER') {
        payload.title = form.title || null
        payload.department = form.department || null
        payload.research_direction = form.research_direction || null
        payload.max_students = form.max_students
      } else if (activeRole.value === 'STUDENT') {
        payload.college_id = form.college_id || null
        payload.major_id = form.major_id || null
        payload.class_id = form.class_id || null
        payload.grade = form.grade || null
      }
      await userAdminApi.update(activeRole.value, form.id, payload)
      ElMessage.success(pwd ? '已保存并重置密码（旧会话已失效）' : '保存成功')
    } else {
      const payload: Record<string, unknown> = {
        username,
        password: pwd,
        real_name: realName,
        role: activeRole.value,
        phone: form.phone || null,
        email: form.email || null,
      }
      if (activeRole.value === 'ADMIN') {
        payload.department = form.department || null
      } else if (activeRole.value === 'TEACHER') {
        payload.teacher_no = String(form.teacher_no).trim()
        payload.title = form.title || null
        payload.department = form.department || null
        payload.research_direction = form.research_direction || null
        payload.max_students = form.max_students
      } else if (activeRole.value === 'STUDENT') {
        payload.student_no = String(form.student_no).trim()
        payload.college_id = form.college_id || null
        payload.major_id = form.major_id || null
        payload.class_id = form.class_id || null
        payload.grade = form.grade || null
      }
      await userAdminApi.create(activeRole.value, payload)
      ElMessage.success('新增成功（首次登录将提示修改初始密码）')
    }
    editing.value = false
    await refresh()
  } catch {
    /* 已提示 */
  } finally {
    saving.value = false
  }
}

async function toggleStatus(row: any) {
  const nextStatus = row.status === 1 ? 0 : 1
  const actionLabel = nextStatus === 1 ? '启用' : '禁用'
  try {
    await ElMessageBox.confirm(`确定要${actionLabel}「${row.real_name}（${row.username}）」吗？`, `${actionLabel}账号`, {
      type: nextStatus === 1 ? 'info' : 'warning',
    })
  } catch {
    return
  }
  togglingId.value = row.id
  try {
    await userAdminApi.update(activeRole.value, row.id, { status: nextStatus })
    ElMessage.success(`已${actionLabel}`)
    await refresh()
  } catch {
    /* 已提示 */
  } finally {
    togglingId.value = null
  }
}

async function remove(row: any) {
  try {
    await ElMessageBox.confirm(`确定删除${roleMeta.value.noun}「${row.real_name}（${row.username}）」吗？删除后该账号立即失效。`, '删除用户', {
      type: 'error',
    })
  } catch {
    return
  }
  try {
    await userAdminApi.remove(activeRole.value, row.id)
    ElMessage.success('已删除')
    if (items.value.length === 1 && query.page > 1) query.page -= 1
    await refresh()
  } catch {
    /* 已提示 */
  }
}

watch(
  () => route.query.role,
  async () => {
    const next = resolveRoleFromRoute()
    activeRole.value = next
    query.page = 1
    query.keyword = ''
    query.status = ''
    query.college_id = ''
    query.major_id = ''
    query.class_id = ''
    if (next === 'STUDENT') await loadOrgOptions()
    await refresh()
  },
)

onMounted(async () => {
  activeRole.value = resolveRoleFromRoute()
  if (activeRole.value === 'STUDENT') await loadOrgOptions()
  await refresh()
})
</script>

<template>
  <div class="users-page">
    <div class="stat-cards">
      <div class="stat-card">
        <div class="stat-icon" style="background: #e6f2ff; color: #087cff">
          <svg viewBox="0 0 24 24" fill="currentColor" v-html="STAT_ICONS.users" />
        </div>
        <div class="stat-info">
          <div class="stat-label">{{ roleMeta.noun }}总数</div>
          <div class="stat-num">{{ summary.total }}</div>
        </div>
      </div>
      <div class="stat-card">
        <div class="stat-icon" style="background: #e6f9f0; color: #00bf8b">
          <svg viewBox="0 0 24 24" fill="currentColor" v-html="STAT_ICONS.person" />
        </div>
        <div class="stat-info">
          <div class="stat-label">启用中</div>
          <div class="stat-num">{{ summary.active }}</div>
        </div>
      </div>
      <div class="stat-card">
        <div class="stat-icon" style="background: #fff0f2; color: #ff4965">
          <svg viewBox="0 0 24 24" fill="currentColor" v-html="STAT_ICONS.case" />
        </div>
        <div class="stat-info">
          <div class="stat-label">已禁用</div>
          <div class="stat-num">{{ summary.disabled }}</div>
        </div>
      </div>
    </div>

    <div class="filter-card">
      <div class="filter-grid">
        <label>
          <span>关键词</span>
          <el-input
            v-model="query.keyword"
            :placeholder="roleMeta.searchPlaceholder"
            clearable
            @keyup.enter="onSearch"
            @clear="onSearch"
          />
        </label>
        <label>
          <span>账号状态</span>
          <el-select v-model="query.status" placeholder="全部状态" clearable @change="onSearch">
            <el-option label="全部" value="" />
            <el-option label="启用" :value="1" />
            <el-option label="禁用" :value="0" />
          </el-select>
        </label>
        <label v-if="activeRole === 'STUDENT'">
          <span>学院</span>
          <el-select v-model="query.college_id" placeholder="全部学院" clearable @change="onCollegeFilterChange">
            <el-option v-for="c in colleges" :key="c.id" :label="c.name" :value="c.id" />
          </el-select>
        </label>
        <label v-if="activeRole === 'STUDENT'">
          <span>专业</span>
          <el-select v-model="query.major_id" placeholder="全部专业" clearable @change="onMajorFilterChange">
            <el-option v-for="m in filteredMajors" :key="m.id" :label="m.name" :value="m.id" />
          </el-select>
        </label>
        <label v-if="activeRole === 'STUDENT'">
          <span>班级</span>
          <el-select v-model="query.class_id" placeholder="全部班级" clearable @change="onSearch">
            <el-option v-for="cl in filteredClasses" :key="cl.id" :label="cl.name" :value="cl.id" />
          </el-select>
        </label>
      </div>
      <div class="filter-actions">
        <el-button @click="onReset">重置</el-button>
        <el-button type="primary" @click="onSearch">查询</el-button>
      </div>
    </div>

    <div class="table-card">
      <div class="tab-bar">
        <div class="tabs">
          <button type="button" class="tab" :class="{ active: activeRole === 'STUDENT' }" @click="switchRole('STUDENT')">学生信息</button>
          <button type="button" class="tab" :class="{ active: activeRole === 'TEACHER' }" @click="switchRole('TEACHER')">教师信息</button>
          <button type="button" class="tab" :class="{ active: activeRole === 'ADMIN' }" @click="switchRole('ADMIN')">管理员信息</button>
        </div>
        <div class="tab-actions">
          <el-button type="primary" @click="openCreate">新增{{ roleMeta.noun }}</el-button>
        </div>
      </div>

      <el-table v-loading="loading" :data="items" border>
        <el-table-column prop="index" label="序号" width="60" align="center" />
        <el-table-column prop="username" label="登录名" width="130" />
        <el-table-column prop="real_name" label="姓名" width="110" />
        <el-table-column v-if="activeRole === 'ADMIN'" prop="department" label="所属部门" min-width="140">
          <template #default="{ row }">{{ row.department || '—' }}</template>
        </el-table-column>
        <el-table-column v-if="activeRole === 'TEACHER'" prop="teacher_no" label="工号" width="115" />
        <el-table-column v-if="activeRole === 'TEACHER'" prop="title" label="职称" width="100">
          <template #default="{ row }">{{ row.title || '—' }}</template>
        </el-table-column>
        <el-table-column v-if="activeRole === 'TEACHER'" prop="department" label="院系/部门" min-width="130" show-overflow-tooltip>
          <template #default="{ row }">{{ row.department || '—' }}</template>
        </el-table-column>
        <el-table-column v-if="activeRole === 'TEACHER'" prop="max_students" label="指导上限" width="90" align="center" />
        <el-table-column v-if="activeRole === 'STUDENT'" prop="student_no" label="学号" width="125" />
        <el-table-column v-if="activeRole === 'STUDENT'" prop="college_name" label="学院" min-width="130" show-overflow-tooltip>
          <template #default="{ row }">{{ row.college_name || '—' }}</template>
        </el-table-column>
        <el-table-column v-if="activeRole === 'STUDENT'" prop="major_name" label="专业" min-width="130" show-overflow-tooltip>
          <template #default="{ row }">{{ row.major_name || '—' }}</template>
        </el-table-column>
        <el-table-column v-if="activeRole === 'STUDENT'" prop="class_name" label="班级" width="115" show-overflow-tooltip>
          <template #default="{ row }">{{ row.class_name || '—' }}</template>
        </el-table-column>
        <el-table-column v-if="activeRole === 'STUDENT'" prop="grade" label="年级" width="80" align="center">
          <template #default="{ row }">{{ row.grade || '—' }}</template>
        </el-table-column>
        <el-table-column prop="phone" label="手机号" width="125">
          <template #default="{ row }">{{ row.phone || '—' }}</template>
        </el-table-column>
        <el-table-column prop="email" label="邮箱" min-width="160" show-overflow-tooltip>
          <template #default="{ row }">{{ row.email || '—' }}</template>
        </el-table-column>
        <el-table-column label="状态" width="82" align="center">
          <template #default="{ row }">
            <el-tag :type="row.status === 1 ? 'success' : 'danger'" size="small">{{ row.status === 1 ? '启用' : '禁用' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="最后登录" width="150">
          <template #default="{ row }">{{ row.last_login_time ? row.last_login_time.replace('T', ' ').slice(0, 16) : '未登录' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="175" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openEdit(row)">编辑</el-button>
            <el-button
              link
              :type="row.status === 1 ? 'warning' : 'success'"
              size="small"
              :loading="togglingId === row.id"
              @click="toggleStatus(row)"
            >
              {{ row.status === 1 ? '禁用' : '启用' }}
            </el-button>
            <el-button link type="danger" size="small" @click="remove(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pagination-bar">
        <span class="page-total">共 {{ total }} 条数据</span>
        <el-pagination
          v-model:current-page="query.page"
          v-model:page-size="query.page_size"
          :page-sizes="[10, 20, 50]"
          :total="total"
          background
          layout="sizes, prev, pager, next"
          @current-change="load"
          @size-change="onSearch"
        />
      </div>
    </div>

    <el-dialog v-model="editing" :title="form.id ? `编辑${roleMeta.noun}` : `新增${roleMeta.noun}`" width="600px" destroy-on-close>
      <el-form label-width="92px">
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="登录名" required>
              <el-input v-model="form.username" :disabled="!!form.id" placeholder="请输入登录名" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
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
            <el-col :span="12">
              <el-form-item label="工号" required>
                <el-input v-model="form.teacher_no" :disabled="!!form.id" placeholder="请输入教师工号" />
              </el-form-item>
            </el-col>
            <el-col :span="12">
              <el-form-item label="职称">
                <el-input v-model="form.title" placeholder="例如：教授 / 副教授 / 讲师" />
              </el-form-item>
            </el-col>
          </el-row>
          <el-row :gutter="12">
            <el-col :span="12">
              <el-form-item label="院系/部门">
                <el-input v-model="form.department" placeholder="请输入所属院系" />
              </el-form-item>
            </el-col>
            <el-col :span="12">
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
            <el-col :span="12">
              <el-form-item label="学号" required>
                <el-input v-model="form.student_no" :disabled="!!form.id" placeholder="请输入学生学号" />
              </el-form-item>
            </el-col>
            <el-col :span="12">
              <el-form-item label="年级">
                <el-input v-model="form.grade" placeholder="例如：2026" />
              </el-form-item>
            </el-col>
          </el-row>
          <el-row :gutter="12">
            <el-col :span="12">
              <el-form-item label="学院">
                <el-select v-model="form.college_id" placeholder="选择学院" clearable style="width: 100%" @change="form.major_id = null; form.class_id = null">
                  <el-option v-for="c in colleges" :key="c.id" :label="c.name" :value="c.id" />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :span="12">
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
          <el-col :span="12">
            <el-form-item label="手机号">
              <el-input v-model="form.phone" maxlength="20" placeholder="选填" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="邮箱">
              <el-input v-model="form.email" maxlength="128" placeholder="选填" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item v-if="form.id" label="状态">
          <el-switch v-model="form.status" :active-value="1" :inactive-value="0" active-text="启用" inactive-text="禁用" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editing = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.users-page { min-width: 0; }
.stat-cards { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; margin-bottom: 14px; }
.stat-card { display: flex; align-items: center; gap: 14px; background: #fff; border-radius: 8px; padding: 16px 20px; min-width: 0; }
.stat-icon { width: 48px; height: 48px; border-radius: 10px; flex-shrink: 0; display: grid; place-items: center; }
.stat-icon :deep(svg) { width: 26px; height: 26px; }
.stat-label { color: #52688d; font-size: 13px; margin-bottom: 4px; }
.stat-num { color: #0e1734; font-size: 26px; font-weight: 700; line-height: 1.15; }
.filter-card { background: #fff; border-radius: 8px; padding: 16px 18px; margin-bottom: 14px; }
.filter-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: 14px; }
.filter-grid label { display: grid; gap: 6px; font-size: 13px; color: #24375a; font-weight: 500; }
.filter-grid :deep(.el-select), .filter-grid :deep(.el-input) { width: 100%; }
.filter-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 14px; }
.pagination-bar { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding-top: 14px; flex-wrap: wrap; }
.page-total { font-size: 13px; color: #52688d; }
@media (max-width: 760px) {
  .stat-cards { grid-template-columns: minmax(0, 1fr); }
}
</style>
