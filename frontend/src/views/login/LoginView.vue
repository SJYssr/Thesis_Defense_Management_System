<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useRoute, useRouter } from 'vue-router'
import { authApi } from '@/api/auth'
import { roleHome } from '@/utils/token'
import { useUserStore } from '@/stores/user'
import { loadPublicConfig, schoolName, systemName } from '@/stores/app'

const router = useRouter()
const route = useRoute()
const userStore = useUserStore()
const loading = ref(false)
const form = reactive({ username: '', password: '' })
const remember = ref(true)
const showPwd = ref(false)
const activeRole = ref('admin')

const EYE_ICON = '<path d="M12 5c-4.5 0-8.3 2.9-9.8 7 1.5 4.1 5.3 7 9.8 7s8.3-2.9 9.8-7c-1.5-4.1-5.3-7-9.8-7zm0 11.6a4.6 4.6 0 1 1 0-9.2 4.6 4.6 0 0 1 0 9.2zm0-7.4a2.8 2.8 0 1 0 0 5.6 2.8 2.8 0 0 0 0-5.6z"/>'
const EYE_OFF_ICON = '<path d="M2.1 3.5 3.5 2.1l18.4 18.4-1.4 1.4-3.3-3.3A11.4 11.4 0 0 1 12 19c-4.5 0-8.3-2.9-9.8-7a11.7 11.7 0 0 1 3.5-5L2.1 3.5zM12 5c1.2 0 2.4.2 3.5.6a5.8 5.8 0 0 1-7.6 7.9L6 11.5A9.7 9.7 0 0 1 12 5zm5.8 3.9 2.2-2.2A11.6 11.6 0 0 1 21.8 12c-1.5 4.1-5.3 7-9.8 7-1 0-2-.1-2.9-.4l2.4-2.4a5.8 5.8 0 0 0 5.3-7.7z"/>'

const ROLES = [
  { key: 'admin', label: '管理员', username: 'admin', password: 'admin123' },
  { key: 'teacher', label: '教师', username: 'teacher01', password: '123456' },
  { key: 'student', label: '学生', username: '20230001', password: '123456' },
]

onMounted(() => {
  loadPublicConfig()
  const saved = localStorage.getItem('remember_username')
  if (saved) {
    form.username = saved
    remember.value = true
  }
})

function switchRole(key: string) {
  if (loading.value) return
  activeRole.value = key
  const role = ROLES.find((r) => r.key === key)
  if (role) {
    form.username = role.username
    form.password = role.password
  }
}

function forgot() {
  ElMessage.info('请联系教务管理员重置账号密码')
}

async function handleLogin() {
  if (loading.value) return
  if (!form.username || !form.password) {
    ElMessage.warning('请输入账号和密码')
    return
  }
  if ([...form.username].length > 64 || [...form.password].length > 64) {
    ElMessage.warning([...form.username].length > 64 ? '账号最多 64 个字符' : '密码最多 64 个字符')
    return
  }
  loading.value = true
  try {
    const res = await authApi.login(form)
    if (remember.value) {
      localStorage.setItem('remember_username', form.username)
    } else {
      localStorage.removeItem('remember_username')
    }
    userStore.setSession(res.data)

    if (res.data.user.must_change_password) {
      ElMessage.warning('当前账号仍在使用初始密码，请先修改密码')
      await router.push({ path: '/profile', query: { tab: 'password', from: 'login' } })
      return
    }

    ElMessage.success(`欢迎回来，${res.data.user.real_name}`)
    const role = res.data.user.role
    const redirect = route.query.redirect
    let target = roleHome(role)
    if (typeof redirect === 'string' && redirect.startsWith('/') && !redirect.startsWith('//')) {
      const resolved = router.resolve(redirect)
      const record = resolved.matched.at(-1)
      const roles = resolved.meta.roles as string[] | undefined
      if (record && !record.redirect && !resolved.meta.public && (!roles || roles.includes(role))) {
        target = resolved.fullPath
      }
    }
    await router.push(target)
  } catch {
    /* 错误提示由拦截器统一处理 */
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <main class="login-page">
    <form class="login-box" @submit.prevent="handleLogin">
      <header class="box-head">
        <div class="brand-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <path d="M12 4 3 8.5 12 13l9-4.5L12 4Z" />
            <path d="M6.5 10.8v4.2c0 1.4 2.5 2.7 5.5 2.7s5.5-1.3 5.5-2.7v-4.2" />
          </svg>
        </div>
        <h1>{{ systemName }}</h1>
        <p>{{ schoolName || '请使用学工号或教务账号登录' }}</p>
      </header>

      <div class="role-tabs" role="tablist" aria-label="快捷角色填充">
        <button
          v-for="r in ROLES"
          :key="r.key"
          type="button"
          role="tab"
          class="role-tab"
          :class="{ active: activeRole === r.key }"
          :aria-selected="activeRole === r.key"
          :disabled="loading"
          @click="switchRole(r.key)"
        >
          {{ r.label }}
        </button>
      </div>

      <label class="field">
        <span class="field-label">账号</span>
        <input
          v-model="form.username"
          type="text"
          class="field-input"
          placeholder="请输入学号、工号或管理员账号"
          autocomplete="username"
          :disabled="loading"
        />
      </label>

      <label class="field">
        <span class="field-label">密码</span>
        <div class="pwd-wrap">
          <input
            v-model="form.password"
            :type="showPwd ? 'text' : 'password'"
            class="field-input"
            placeholder="请输入登录密码"
            autocomplete="current-password"
            :disabled="loading"
          />
          <button
            type="button"
            class="pwd-eye"
            :aria-label="showPwd ? '隐藏密码' : '显示密码'"
            :aria-pressed="showPwd"
            @click="showPwd = !showPwd"
          >
            <svg viewBox="0 0 24 24" fill="currentColor" v-html="showPwd ? EYE_ICON : EYE_OFF_ICON" />
          </button>
        </div>
      </label>

      <div class="form-meta">
        <el-checkbox v-model="remember" :disabled="loading">记住账号</el-checkbox>
        <button type="button" class="forgot-btn" @click="forgot">忘记密码</button>
      </div>

      <button type="submit" class="login-submit" :disabled="loading">
        {{ loading ? '登录中…' : '登 录' }}
      </button>
    </form>
  </main>
</template>

<style scoped>
.login-page {
  min-height: 100dvh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px 16px;
  background-color: #f6f6f3;
  background-image:
    linear-gradient(rgba(24, 24, 27, 0.03) 1px, transparent 1px),
    linear-gradient(90deg, rgba(24, 24, 27, 0.03) 1px, transparent 1px);
  background-size: 40px 40px;
}

.login-box {
  width: 100%;
  max-width: 396px;
  background: #ffffff;
  border: 1px solid #e4e4de;
  border-radius: 12px;
  padding: 36px 34px 32px;
  box-shadow: 0 1px 3px rgba(24, 24, 27, 0.04), 0 12px 32px -18px rgba(24, 24, 27, 0.14);
}

.box-head {
  text-align: center;
  margin-bottom: 26px;
}

.brand-mark {
  width: 40px;
  height: 40px;
  margin: 0 auto 14px;
  border-radius: 9px;
  background: #f6f6f3;
  border: 1px solid #e4e4de;
  color: #18181b;
  display: flex;
  align-items: center;
  justify-content: center;
}

.brand-mark svg {
  width: 21px;
  height: 21px;
}

.box-head h1 {
  margin: 0 0 6px;
  font-size: 20px;
  font-weight: 600;
  letter-spacing: -0.02em;
  color: #18181b;
}

.box-head p {
  margin: 0;
  font-size: 13px;
  color: #71717a;
}

.role-tabs {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  border-bottom: 1px solid #ebebea;
  margin-bottom: 22px;
}

.role-tab {
  height: 36px;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: #71717a;
  font-size: 13.5px;
  font-weight: 500;
  cursor: pointer;
  margin-bottom: -1px;
  transition: color 0.15s ease, border-color 0.15s ease;
}

.role-tab:hover {
  color: #18181b;
}

.role-tab.active {
  color: #18181b;
  border-bottom-color: #1b5e4a;
  font-weight: 600;
}

.field {
  display: block;
  margin-bottom: 16px;
}

.field-label {
  display: block;
  font-size: 13px;
  font-weight: 500;
  color: #3f3f46;
  margin-bottom: 6px;
}

.field-input {
  width: 100%;
  height: 40px;
  padding: 0 12px;
  border-radius: 6px;
  border: 1px solid #d9d9d2;
  background: #ffffff;
  color: #18181b;
  font-size: 14px;
  outline: none;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.field-input::placeholder {
  color: #a1a1aa;
}

.field-input:hover:not(:disabled) {
  border-color: #b5b5ac;
}

.field-input:focus {
  border-color: #18181b;
  box-shadow: 0 0 0 3px rgba(24, 24, 27, 0.08);
}

.pwd-wrap {
  position: relative;
}

.pwd-wrap .field-input {
  padding-right: 38px;
}

.pwd-eye {
  position: absolute;
  right: 6px;
  top: 50%;
  transform: translateY(-50%);
  width: 28px;
  height: 28px;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: #a1a1aa;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0;
}

.pwd-eye:hover {
  color: #3f3f46;
  background: #f4f4f0;
}

.pwd-eye svg {
  width: 16px;
  height: 16px;
}

.form-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: 2px 0 22px;
}

.forgot-btn {
  border: 0;
  background: transparent;
  padding: 0;
  color: #71717a;
  font-size: 13px;
  cursor: pointer;
}

.forgot-btn:hover {
  color: #18181b;
  text-decoration: underline;
}

.login-submit {
  width: 100%;
  height: 41px;
  border: 0;
  border-radius: 6px;
  background: #18181b;
  color: #ffffff;
  font-size: 14.5px;
  font-weight: 500;
  letter-spacing: 0.04em;
  cursor: pointer;
  transition: background-color 0.15s ease, transform 0.12s ease;
}

.login-submit:hover:not(:disabled) {
  background: #27272a;
}

.login-submit:active:not(:disabled) {
  transform: scale(0.985);
}

.login-submit:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

@media (max-width: 480px) {
  .login-box {
    padding: 28px 22px 24px;
  }
}
</style>
