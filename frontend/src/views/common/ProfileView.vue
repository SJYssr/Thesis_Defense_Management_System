<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { ArrowLeft, Lock, SwitchButton, User } from '@element-plus/icons-vue'
import { roleHome } from '@/utils/token'
import { authApi } from '@/api/auth'
import { useUserStore } from '@/stores/user'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

/** 默认展示"个人信息"; 只有显式 tab=password 才切到改密页(登录页强制改密会用这个参数) */
const tab = computed(() => (route.query.tab === 'password' ? 'password' : 'info'))
/** 登录后按 must_change_password 引导改密，GET /auth/profile 同步标记。 */
const mustChangePassword = computed(() => userStore.mustChangePassword)

const ROLE_CN: Record<string, string> = { ADMIN: '系统管理员', TEACHER: '教师', STUDENT: '学生' }
const roleCn = computed(() => ROLE_CN[userStore.role] || userStore.role || '系统管理员')
const displayName = computed(() => userStore.user?.real_name || ROLE_CN[userStore.role] || '管理员')

function switchTab(t: string) {
  router.replace({ query: { ...route.query, tab: t } })
}

function logout() {
  userStore.logout()
  void router.replace('/login')
}

interface ContactProfile {
  username: string
  real_name: string
  phone?: string | null
  email?: string | null
  student_no?: string
  grade?: string
  organization?: {
    department?: string | null
    major?: string | null
    class_name?: string | null
    teacher_no?: string | null
    admin_no?: string | null
    title?: string | null
  }
}
const profile = ref<ContactProfile | null>(null)
const organization = computed(() => {
  const org = profile.value?.organization
  const fields = [{ label: '所属单位', value: org?.department }]
  if (userStore.role === 'STUDENT') {
    fields.push({ label: '专业班级', value: [org?.major, org?.class_name].filter(Boolean).join(' · ') })
    fields.push({ label: '学号', value: profile.value?.student_no })
  } else if (userStore.role === 'TEACHER') {
    fields.push({ label: '职称', value: org?.title }, { label: '工号', value: org?.teacher_no })
  } else {
    fields.push({ label: '工号', value: org?.admin_no })
  }
  return fields
})
const subtitle = computed(() => profile.value?.organization?.class_name || profile.value?.organization?.department || roleCn.value)
const loading = ref(true)
const loadFailed = ref(false)
const form = reactive({ real_name: '', phone: '', email: '' })
const pwdForm = reactive({ old_password: '', new_password: '', confirm: '' })
const saving = ref(false)
const changing = ref(false)

const edits = computed(() => {
  const changed: Partial<typeof form> = {}
  if (profile.value) {
    for (const field of ['real_name', 'phone', 'email'] as const) {
      if (form[field] !== (profile.value[field] ?? '')) changed[field] = form[field]
    }
  }
  return changed
})
const dirty = computed(() => Object.keys(edits.value).length > 0)

function resetProfile() {
  if (!profile.value) return
  const { real_name, phone, email } = profile.value
  Object.assign(form, { real_name, phone: phone ?? '', email: email ?? '' })
}

async function load() {
  loadFailed.value = false
  loading.value = true
  try {
    profile.value = (await authApi.getProfile()).data
    resetProfile()
  } catch {
    loadFailed.value = true
  } finally {
    loading.value = false
  }
}

async function save() {
  if (saving.value || !dirty.value) return
  if (!form.real_name.trim()) {
    ElMessage.warning('请输入姓名')
    return
  }
  saving.value = true
  try {
    const { data } = await authApi.updateProfile(edits.value)
    profile.value = data
    resetProfile()
    userStore.applyProfile(data)
    ElMessage.success('资料已更新')
  } catch {
    /* 已提示 */
  } finally {
    saving.value = false
  }
}

function resetPwd() {
  Object.assign(pwdForm, { old_password: '', new_password: '', confirm: '' })
}

async function changePwd() {
  if (changing.value) return
  if (!pwdForm.old_password) {
    ElMessage.warning('请输入原密码')
    return
  }
  if (pwdForm.new_password.length < 8 || pwdForm.new_password.length > 20) {
    ElMessage.warning('请输入 8 到 20 位新密码')
    return
  }
  if (pwdForm.new_password !== pwdForm.confirm) {
    ElMessage.warning('两次输入的新密码不一致')
    return
  }
  changing.value = true
  try {
    await authApi.changePassword({ old_password: pwdForm.old_password, new_password: pwdForm.new_password })
    ElMessage.success('密码已修改，请重新登录')
    resetPwd()
    // 改密成功后服务端已经撤销全部旧令牌，直接清除本地会话。
    userStore.clearLocalSession()
    await router.replace('/login')
  } catch {
    /* 已提示 */
  } finally {
    changing.value = false
  }
}

watch(tab, value => {
  if (value !== 'password') resetPwd()
})
onMounted(load)
</script>

<template>
  <div class="profile-page">
    <header class="workspace-heading has-actions">
      <div>
        <h1>个人中心</h1>
        <p>管理基本资料与账号信息。</p>
      </div>
      <div class="workspace-actions">
        <el-button :icon="ArrowLeft" @click="router.push(roleHome(userStore.role))">返回工作台</el-button>
      </div>
    </header>

    <div class="profile-grid">
      <aside class="identity">
        <div class="identity-main">
          <span class="avatar" aria-hidden="true">{{ displayName.slice(0, 1) }}</span>
          <strong>{{ displayName }}</strong>
          <p>{{ subtitle }}</p>
          <span class="online">在线</span>
        </div>
        <nav aria-label="个人中心">
          <button type="button" :aria-pressed="tab === 'info'" @click="switchTab('info')">
            <el-icon><User /></el-icon>个人信息
          </button>
          <button type="button" :aria-pressed="tab === 'password'" @click="switchTab('password')">
            <el-icon><Lock /></el-icon>修改密码
          </button>
        </nav>
        <el-button class="logout" :icon="SwitchButton" @click="logout">退出登录</el-button>
      </aside>

      <section v-if="tab === 'password'" class="panel-card">
        <h2>修改密码</h2>
        <el-alert v-if="mustChangePassword" type="warning" :closable="false" show-icon
          title="当前账号仍在使用初始密码" description="请先设置自己的密码，再重新登录。" />
        <el-form label-position="top" class="pwd-form" :disabled="changing" @submit.prevent="changePwd">
          <input hidden readonly autocomplete="username" :value="userStore.user?.username" />
          <el-form-item label="原密码" required>
            <el-input v-model="pwdForm.old_password" type="password" autocomplete="current-password" show-password placeholder="请输入原密码" />
          </el-form-item>
          <el-form-item label="新密码" required>
            <el-input v-model="pwdForm.new_password" type="password" autocomplete="new-password" show-password placeholder="请输入新密码" />
            <p class="hint">请输入 8 到 20 位密码，建议混合使用字母、数字和特殊字符。</p>
          </el-form-item>
          <el-form-item label="确认新密码" required>
            <el-input v-model="pwdForm.confirm" type="password" autocomplete="new-password" show-password placeholder="请再次输入新密码" />
          </el-form-item>
          <div class="panel-actions">
            <el-button @click="resetPwd">清空</el-button>
            <el-button type="primary" native-type="submit" :loading="changing">确定修改</el-button>
          </div>
        </el-form>
      </section>
      <section v-else class="panel-card">
        <h2>个人信息</h2>
        <el-skeleton v-if="loading" :rows="4" aria-label="正在读取个人资料" aria-busy="true" />
        <div v-else-if="loadFailed" role="status">
          个人资料读取失败。<el-button link type="primary" @click="load">重试</el-button>
        </div>
        <el-form v-else label-position="top" :disabled="saving" @submit.prevent="save">
          <div class="field-pair">
            <el-form-item label="登录名">
              <el-input :model-value="profile?.username || '—'" autocomplete="username" readonly />
            </el-form-item>
            <el-form-item label="当前身份">
              <el-input :model-value="roleCn" readonly />
            </el-form-item>
          </div>
          <el-form-item label="姓名" required>
            <el-input v-model="form.real_name" maxlength="64" autocomplete="name" placeholder="请输入姓名" />
          </el-form-item>
          <div class="field-pair">
            <el-form-item label="手机号码">
              <el-input v-model="form.phone" maxlength="20" type="tel" autocomplete="tel" placeholder="未填写" />
            </el-form-item>
            <el-form-item label="邮箱">
              <el-input v-model="form.email" maxlength="128" type="email" autocomplete="email" placeholder="未填写" />
            </el-form-item>
          </div>

          <h2>组织信息</h2>
          <dl>
            <div v-for="item in organization" :key="item.label">
              <dt>{{ item.label }}</dt>
              <dd>{{ item.value || '未填写' }}</dd>
            </div>
          </dl>
          <p class="hint">如需更正组织信息，请联系管理员核对后更新。</p>
          <div class="panel-actions">
            <el-button v-if="dirty" @click="resetProfile">重置</el-button>
            <el-button v-else @click="switchTab('password')">修改密码</el-button>
            <el-button type="primary" native-type="submit" :disabled="!dirty" :loading="saving">保存资料</el-button>
          </div>
        </el-form>
      </section>
    </div>
  </div>
</template>

<style scoped>
.profile-grid { display: grid; grid-template-columns: minmax(236px, 27.5%) minmax(0, 1fr); gap: 20px; }
.identity, .panel-card {
  background: var(--gx-surface); border: 1px solid var(--gx-border); border-radius: var(--gx-radius-lg);
  display: flex; flex-direction: column; min-width: 0; overflow-wrap: anywhere;
}
.identity { padding: 24px; gap: 20px; }
.identity-main { display: flex; align-items: center; flex-direction: column; justify-content: center; min-height: 260px; gap: 10px; text-align: center; }
.avatar {
  display: grid; place-items: center; width: 84px; height: 84px; border-radius: 50%;
  background: var(--gx-wash); color: var(--gx-link); font-size: 34px; font-weight: 600;
}
.identity-main strong { font-size: 20px; font-weight: 600; }
.identity-main p, .hint, dt { color: var(--gx-text-sub); font-size: 13px; margin: 0; }
.online { display: inline-flex; align-items: center; gap: 6px; color: var(--gx-success); font-size: 13px; }
.online::before { content: ''; width: 7px; height: 7px; border-radius: 50%; background: var(--gx-mint); }
.identity nav { display: grid; gap: 6px; }
nav button {
  display: flex; align-items: center; gap: 12px; border: none; padding: 0 14px; min-height: 46px;
  color: var(--gx-text-body); background: none; border-radius: 10px; cursor: pointer; font: inherit; font-size: 14px;
}
nav button:hover, nav button[aria-pressed=true] { background: var(--gx-wash); color: var(--gx-link); font-weight: 550; }
nav .el-icon { font-size: 18px; }
.logout { margin-top: auto; min-height: 40px; }
.panel-card { padding: 30px 34px; gap: 20px; --el-component-size: 44px; }
h2 { margin: 0; padding-bottom: 16px; line-height: 30px; font-size: 18px; font-weight: 600; border-bottom: 1px solid var(--gx-border); }
.field-pair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 20px; }
.panel-card .el-form { display: flex; flex-direction: column; flex: 1; }
.panel-card :deep(.el-form-item__label) { font-weight: 500; font-size: 13px; }
.panel-card :deep(.el-input__wrapper:has(input[readonly])) { background: var(--gx-surface-subtle); box-shadow: inset 0 0 0 1px var(--gx-border); }
dl { margin: 14px 0 0; }
dl div { display: flex; gap: 18px; justify-content: space-between; align-items: baseline; line-height: 2.25; }
dt { flex: none; }
dd { margin: 0; text-align: right; font-size: 14px; }
.hint { margin-top: 8px; line-height: 1.6; }
.panel-actions { margin-top: auto; padding-top: 26px; display: flex; align-items: center; justify-content: flex-end; }
.pwd-form { max-width: 560px; }
.pwd-form :deep(.el-input) { width: 100%; }
@media (max-width: 1024px) {
  .profile-grid { grid-template-columns: minmax(0, 1fr); gap: 14px; }
  .identity { padding: 14px; display: grid; grid-template-columns: 1fr auto; align-items: center; gap: 12px; }
  .identity-main { min-height: 0; display: grid; grid-template-columns: auto 1fr; gap: 3px 12px; text-align: left; }
  .identity-main strong { font-size: 16px; }
  .avatar { grid-row: 1/3; font-size: 21px; width: 50px; height: 50px; }
  .online { display: none; }
  .identity nav { grid-column: 1/-1; grid-template-columns: 1fr 1fr; }
  nav button { justify-content: center; padding: 0 3px; gap: 6px; min-height: 40px; }
  .logout { grid-area: 1/2; padding: 0 9px; margin: 0; font-size: 13px; }
  .panel-card { padding: 18px; }
}
@media (max-width: 590px) {
  .field-pair { grid-template-columns: minmax(0, 1fr); }
  .panel-card { gap: 16px; }
  h2 { font-size: 16px; padding-bottom: 10px; }
}
</style>
