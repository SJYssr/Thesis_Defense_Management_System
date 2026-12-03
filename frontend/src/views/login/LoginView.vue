<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useRoute, useRouter } from 'vue-router'
import { authApi } from '@/api/auth'
import { roleHome } from '@/utils/token'
import { useUserStore } from '@/stores/user'
import { loadPublicConfig, schoolName, systemName } from '@/stores/app'
import { MEDIA } from '@/config/media'

const router = useRouter()
const route = useRoute()
const userStore = useUserStore()
const loading = ref(false)
const form = reactive({ username: '', password: '' })
const remember = ref(true)
const showPwd = ref(false)
const activeRole = ref('admin')

const loginBg = MEDIA.loginBg

/* ===== 图标 ===== */
const CAP_ICON = '<path d="M12 3 1.5 8.2 12 13.4l8.6-4.6v5.8h2V8.2L12 3zm-6.5 9v4.2c0 1.5 2.9 3 6.5 3s6.5-1.5 6.5-3V12l-6.5 3.5L5.5 12z"/>'
const USER_ICON = '<path d="M12 12a4.2 4.2 0 1 0 0-8.4A4.2 4.2 0 0 0 12 12zm0 2.1c-4.4 0-8 2.2-8 5V21h16v-1.9c0-2.8-3.6-5-8-5z"/>'
const LOCK_ICON = '<path d="M12 2.8A4.4 4.4 0 0 0 7.6 7.2V10H6.8A1.8 1.8 0 0 0 5 11.8v7.4A1.8 1.8 0 0 0 6.8 21h10.4a1.8 1.8 0 0 0 1.8-1.8v-7.4A1.8 1.8 0 0 0 17.2 10h-.8V7.2A4.4 4.4 0 0 0 12 2.8zm0 2a2.4 2.4 0 0 1 2.4 2.4V10H9.6V7.2A2.4 2.4 0 0 1 12 4.8z"/>'
const EYE_ICON = '<path d="M12 5c-4.5 0-8.3 2.9-9.8 7 1.5 4.1 5.3 7 9.8 7s8.3-2.9 9.8-7c-1.5-4.1-5.3-7-9.8-7zm0 11.6a4.6 4.6 0 1 1 0-9.2 4.6 4.6 0 0 1 0 9.2zm0-7.4a2.8 2.8 0 1 0 0 5.6 2.8 2.8 0 0 0 0-5.6z"/>'
const EYE_OFF_ICON = '<path d="M2.1 3.5 3.5 2.1l18.4 18.4-1.4 1.4-3.3-3.3A11.4 11.4 0 0 1 12 19c-4.5 0-8.3-2.9-9.8-7a11.7 11.7 0 0 1 3.5-5L2.1 3.5zM12 5c1.2 0 2.4.2 3.5.6a5.8 5.8 0 0 1-7.6 7.9L6 11.5A9.7 9.7 0 0 1 12 5zm5.8 3.9 2.2-2.2A11.6 11.6 0 0 1 21.8 12c-1.5 4.1-5.3 7-9.8 7-1 0-2-.1-2.9-.4l2.4-2.4a5.8 5.8 0 0 0 5.3-7.7z"/>'
const WECHAT_ICON = '<path d="M9.3 4C5.3 4 2 6.8 2 10.2c0 1.9 1 3.6 2.6 4.7l-.7 2 2.3-1.2c.7.2 1.4.4 2.2.4h.4a5.4 5.4 0 0 1-.2-1.5c0-3.2 3-5.8 6.8-5.8h.4C15.1 6 12.5 4 9.3 4zM6.9 7.4a.9.9 0 1 1 0 1.8.9.9 0 0 1 0-1.8zm4.8 0a.9.9 0 1 1 0 1.8.9.9 0 0 1 0-1.8zM16 10.2c-3.2 0-5.8 2.1-5.8 4.8 0 2.6 2.6 4.8 5.8 4.8.6 0 1.2-.1 1.8-.3l2 1-.6-1.7c1.4-.9 2.4-2.3 2.4-3.8 0-2.7-2.5-4.8-5.6-4.8zm-2 2.5a.8.8 0 1 1 0 1.6.8.8 0 0 1 0-1.6zm4 0a.8.8 0 1 1 0 1.6.8.8 0 0 1 0-1.6z"/>'
const BUILDING_ICON = '<path d="M12 2 2.5 7v2h19V7L12 2zM4.5 10.5h3V18h-3v-7.5zm6 0h3V18h-3v-7.5zm6 0h3V18h-3v-7.5zM3 19.5h18V22H3v-2.5z"/>'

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
  ElMessage.info('请联系管理员重置密码')
}

function thirdParty(name: string) {
  ElMessage.info(`${name}暂未开通`)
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

    // P1-B: 首次登录/初始密码 → 明确提示并引导到改密页(不做强制拦截)
    if (res.data.user.must_change_password) {
      ElMessage.warning('当前账号仍在使用初始密码，请先修改密码')
      await router.push({ path: '/profile', query: { tab: 'password', from: 'login' } })
      return
    }

    ElMessage.success(`欢迎回来, ${res.data.user.real_name}`)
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
  <div class="login-page" :style="{ '--login-bg': `url(${loginBg})`, backgroundImage: `url(${loginBg})` }">
    <!-- ===== 顶部栏 ===== -->
    <header class="topbar">
      <div class="brand">
        <i class="brand-cap"><svg viewBox="0 0 24 24" fill="currentColor" v-html="CAP_ICON" /></i>
        <span :title="systemName">{{ systemName }}</span>
      </div>
      <nav class="top-links">
        <button type="button" @click="ElMessage.info('帮助中心建设中')">帮助中心</button>
        <span class="sep" />
        <button type="button" @click="ElMessage.info('使用手册建设中')">使用手册</button>
        <span class="sep" />
        <button type="button" @click="ElMessage.info('联系方式：admin@school.edu.cn')">联系我们</button>
      </nav>
    </header>

    <!-- ===== 主体 ===== -->
    <main class="login-main">
      <!-- 右侧登录卡片 -->
      <form class="login-card" @submit.prevent="handleLogin">
        <div class="card-brand">
          <i class="card-cap"><svg viewBox="0 0 24 24" fill="currentColor" v-html="CAP_ICON" /></i>
          <div>
            <div class="card-title">{{ systemName }}</div>
            <!-- 学校名称来自系统设置; 未填写时退回通用文案, 不留空白行 -->
            <div class="card-sub">{{ schoolName || '欢迎登录系统' }}</div>
          </div>
        </div>

        <div class="role-tabs">
          <button type="button" :disabled="loading" :aria-pressed="activeRole === r.key"
            v-for="r in ROLES" :key="r.key"
            class="role-tab" :class="{ active: activeRole === r.key }"
            @click="switchRole(r.key)"
          >
            <svg viewBox="0 0 24 24" fill="currentColor" v-html="USER_ICON" />
            <span>{{ r.label }}</span>
          </button>
        </div>

        <div class="field">
          <i class="prefix"><svg viewBox="0 0 24 24" fill="currentColor" v-html="USER_ICON" /></i>
          <input v-model="form.username" type="text" placeholder="请输入账号" autocomplete="username" :disabled="loading" />
        </div>
        <div class="field">
          <i class="prefix"><svg viewBox="0 0 24 24" fill="currentColor" v-html="LOCK_ICON" /></i>
          <input
            v-model="form.password" :type="showPwd ? 'text' : 'password'"
            placeholder="请输入密码" autocomplete="current-password" :disabled="loading"
          />
          <button type="button" class="suffix" :aria-label="showPwd ? '隐藏密码' : '显示密码'" :aria-pressed="showPwd" @click="showPwd = !showPwd">
            <svg viewBox="0 0 24 24" fill="currentColor" v-html="showPwd ? EYE_ICON : EYE_OFF_ICON" />
          </button>
        </div>

        <div class="mid-row">
          <el-checkbox v-model="remember" :disabled="loading" class="remember">记住我</el-checkbox>
          <button type="button" class="forgot" @click="forgot">忘记密码?</button>
        </div>

        <button type="submit" class="login-btn" :disabled="loading">
          <span v-if="!loading">登 录</span>
          <span v-else>登录中…</span>
        </button>

        <div class="divider"><span>其他登录方式</span></div>

        <div class="third-row">
          <button type="button" class="third-item" @click="thirdParty('微信')">
            <i class="third-ic wechat"><svg viewBox="0 0 24 24" fill="currentColor" v-html="WECHAT_ICON" /></i>
            <span>微信登录</span>
          </button>
          <button type="button" class="third-item" @click="thirdParty('统一身份认证')">
            <i class="third-ic sso"><svg viewBox="0 0 24 24" fill="currentColor" v-html="BUILDING_ICON" /></i>
            <span>统一身份认证</span>
          </button>
        </div>
      </form>
    </main>

    <!-- ===== 底部 ===== -->
    <footer class="footer">powered by sjyssr</footer>
  </div>
</template>

<style scoped>
.login-page {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
  background: #eaf3fe no-repeat center / cover;
  position: relative;
}

/* ===== 顶部栏 ===== */
.topbar {
  height: 74px;
  padding: 0 56px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-shrink: 0;
}
.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 19px;
  font-weight: 700;
  color: #17293f;
}
.brand { min-width: 0; }
.brand > span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.brand-cap {
  flex-shrink: 0;
  width: 34px;
  height: 34px;
  border-radius: 9px;
  background: #1878fd;
  color: #fff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.brand-cap svg { width: 20px; height: 20px; }
.top-links {
  display: flex;
  align-items: center;
  gap: 22px;
  font-size: 14px;
  color: #2c3e5d;
}
.login-page button:not(.login-btn) { background: transparent; border: 0; font-family: inherit; }
.top-links button { cursor: pointer; font-size: inherit; color: inherit; padding: 0; }
.top-links button:hover { color: #1878fd; }
.top-links .sep { width: 1px; height: 14px; background: #b9c9de; }

/* ===== 主体 ===== */
.login-main {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  padding: 20px 7% 30px 56px;
}

/* ===== 登录卡片 ===== */
.login-card {
  width: 470px;
  flex-shrink: 0;
  background: #fff;
  border-radius: 16px;
  box-shadow: 0 18px 50px rgba(23, 61, 110, 0.16);
  padding: 38px 46px 34px;
}
.card-brand {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
}
.card-cap {
  width: 46px;
  height: 46px;
  color: #1878fd;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.card-cap svg { width: 44px; height: 44px; }
.card-title {
  font-size: 21px;
  font-weight: 800;
  color: #17293f;
}
.card-sub {
  margin-top: 3px;
  font-size: 12.5px;
  color: #97a3b4;
  text-align: center;
}
.card-brand > div { text-align: center; min-width: 0; overflow-wrap: anywhere; }
.card-cap { flex-shrink: 0; }

/* 角色标签 */
.role-tabs {
  margin-top: 26px;
  display: flex;
  border-bottom: 1px solid #e6ecf4;
}
.role-tab {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  padding: 11px 0;
  font-size: 15px;
  color: #6b7f99;
  cursor: pointer;
  position: relative;
}
.role-tab svg { width: 17px; height: 17px; }
.role-tab.active { color: #1878fd; font-weight: 600; }
.role-tab.active::after {
  content: '';
  position: absolute;
  left: 50%;
  transform: translateX(-50%);
  bottom: -1px;
  width: 56px;
  height: 3px;
  border-radius: 2px;
  background: #1878fd;
}

/* 输入框 */
.field {
  margin-top: 20px;
  display: flex;
  align-items: center;
  border: 1px solid #dbe3ee;
  border-radius: 10px;
  background: #fff;
  padding: 0 14px;
  height: 48px;
  transition: border-color 0.15s;
}
.field:focus-within { border-color: #1878fd; }
.prefix, .suffix {
  display: inline-flex;
  color: #9aa9bd;
  flex-shrink: 0;
}
.prefix svg, .suffix svg { width: 17px; height: 17px; }
.suffix { cursor: pointer; padding: 4px; }
.suffix:hover { color: #1878fd; }
.field input {
  flex: 1;
  border: none;
  outline: none;
  background: transparent;
  height: 100%;
  margin-left: 10px;
  font-size: 14px;
  color: #1f2d3d;
}
.field input::placeholder { color: #a8b3c5; }

.mid-row {
  margin-top: 16px;
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.remember :deep(.el-checkbox__inner) {
  width: 17px;
  height: 17px;
  border-radius: 4px;
}
.remember :deep(.el-checkbox__label) { font-size: 14px; color: #3b4a5f; }
.forgot { font-size: 13.5px; color: #1878fd; cursor: pointer; }
.forgot:hover { text-decoration: underline; }

.login-btn {
  margin-top: 18px;
  width: 100%;
  height: 48px;
  border: none;
  border-radius: 10px;
  background: #1878fd;
  color: #fff;
  font-size: 16.5px;
  letter-spacing: 6px;
  cursor: pointer;
  transition: background 0.15s;
}
.login-btn:hover { background: #166ae2; }
.login-btn:disabled { opacity: 0.72; cursor: default; }

/* 其他登录方式 */
.divider {
  margin-top: 26px;
  display: flex;
  align-items: center;
  gap: 14px;
  color: #9aa9bd;
  font-size: 12.5px;
}
.divider::before, .divider::after {
  content: '';
  flex: 1;
  height: 1px;
  background: #e6ecf4;
}
.third-row {
  margin-top: 18px;
  display: flex;
  justify-content: center;
  gap: 56px;
}
.third-item {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: #6b7f99;
  cursor: pointer;
}
.third-item:hover { color: #1878fd; }
.third-ic {
  width: 42px;
  height: 42px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: #fff;
}
.third-ic svg { width: 22px; height: 22px; }
.third-ic.wechat { background: #2aae67; }
.third-ic.sso { background: #1878fd; }

/* ===== 底部 ===== */
.footer {
  flex-shrink: 0;
  text-align: center;
  padding: 14px 0 16px;
  font-size: 12.5px;
  color: rgba(23, 41, 63, 0.55);
}

/* 窄屏简单适配 */
@media (max-width: 900px) {
  .login-main { justify-content: center; padding: 20px 16px; }
  .login-card { width: 100%; max-width: 470px; padding: 30px 24px; }
}
@media (max-width: 600px) {
  .login-page { min-height: 100dvh; height: auto; }
  .topbar { padding: 12px 16px; }
  .brand { font-size: 16px; }
  .top-links { display: none; }
  .login-main { padding: 16px; }
  .login-card { padding: 24px 20px; }
  .field input { min-width: 0; }
  .footer { padding: 12px 16px 18px; }
}

/* The supplied campus artwork is the left illustration; all login controls remain live. */
.login-page { min-height: 100dvh; background-color: #cce5ff; background-size: auto 100%; background-position: left bottom; }
.login-page::before { content: ''; position: absolute; right: 0; bottom: 0; width: 44%; height: 38%; background: var(--login-bg) right bottom / 100% auto no-repeat; pointer-events: none; }
.topbar { position: relative; z-index: 1; height: 92px; padding: 0 7%; }
.brand { visibility: hidden; }
.top-links { gap: 22px; font-size: 16px; }
.login-main { position: relative; z-index: 1; padding: 24px 6.3% 64px; align-items: flex-start; }
.login-card { width: min(34vw, 566px); padding: 46px 44px 40px; border-radius: 22px; box-shadow: 0 12px 36px #477aaf14; }
.card-brand { gap: 18px; margin: 0 0 34px; }
.card-cap, .card-cap svg { width: 76px; height: 76px; }
.card-title { font-size: 27px; color: #071d50; }
.card-sub { font-size: 17px; margin-top: 8px; }
.role-tabs { border: 1px solid #dfe7f3; border-radius: 7px; margin-top: 0; }
.role-tab { padding: 16px 0; font-size: 17px; }
.role-tab.active::after { width: 84%; }
.field { height: 53px; margin-top: 24px; border-radius: 7px; background: #f8fafd; }
.field input { font-size: 17px; }
.mid-row { margin-top: 18px; }.remember :deep(.el-checkbox__label),.forgot { font-size: 16px; }
.login-btn { height: 56px; margin-top: 24px; border-radius: 7px; }
.divider { margin-top: 32px; font-size: 15px; }
.third-row { margin-top: 26px; gap: 68px; }.third-ic { width: 48px; height: 48px; }.third-item { font-size: 14px; }
.footer { display: none; }
@media(max-width:1200px) and (min-width:901px) { .login-card { width: 38vw; padding: 30px; }.card-title { font-size: 21px; }.card-cap,.card-cap svg { width: 54px; height: 54px; }.card-brand { gap: 12px; margin-bottom: 24px; }.login-main { padding-top: 10px; }.field { margin-top: 18px; } }
@media(max-width:900px) { .login-page { background: #eaf3ff !important; }.login-page::before { display: none; }.brand { visibility: visible; }.topbar { height: 76px; padding: 0 24px; }.top-links { display: none; }.login-main { align-items: center; padding: 20px; }.login-card { width: 100%; max-width: 540px; padding: 30px; }.card-title { font-size: 23px; }.card-cap,.card-cap svg { width: 55px; height: 55px; } }
@media(max-height:800px) and (min-width:901px) { .topbar { height: 70px; }.login-main { padding-top: 14px; padding-bottom: 24px; }.login-card { padding-top: 28px; padding-bottom: 26px; }.card-brand { margin-bottom: 22px; }.field { margin-top: 16px; }.divider { margin-top: 20px; }.third-row { margin-top: 18px; } }
</style>
