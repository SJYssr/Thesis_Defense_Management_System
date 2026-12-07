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

const CAP_ICON = '<path d="M12 3 1.5 8.2 12 13.4l8.6-4.6v5.8h2V8.2L12 3zm-6.5 9v4.2c0 1.5 2.9 3 6.5 3s6.5-1.5 6.5-3V12l-6.5 3.5L5.5 12z"/>'
const USER_ICON = '<path d="M12 12a4.2 4.2 0 1 0 0-8.4A4.2 4.2 0 0 0 12 12zm0 2.1c-4.4 0-8 2.2-8 5V21h16v-1.9c0-2.8-3.6-5-8-5z"/>'
const LOCK_ICON = '<path d="M12 2.8A4.4 4.4 0 0 0 7.6 7.2V10H6.8A1.8 1.8 0 0 0 5 11.8v7.4A1.8 1.8 0 0 0 6.8 21h10.4a1.8 1.8 0 0 0 1.8-1.8v-7.4A1.8 1.8 0 0 0 17.2 10h-.8V7.2A4.4 4.4 0 0 0 12 2.8zm0 2a2.4 2.4 0 0 1 2.4 2.4V10H9.6V7.2A2.4 2.4 0 0 1 12 4.8z"/>'
const EYE_ICON = '<path d="M12 5c-4.5 0-8.3 2.9-9.8 7 1.5 4.1 5.3 7 9.8 7s8.3-2.9 9.8-7c-1.5-4.1-5.3-7-9.8-7zm0 11.6a4.6 4.6 0 1 1 0-9.2 4.6 4.6 0 0 1 0 9.2zm0-7.4a2.8 2.8 0 1 0 0 5.6 2.8 2.8 0 0 0 0-5.6z"/>'
const EYE_OFF_ICON = '<path d="M2.1 3.5 3.5 2.1l18.4 18.4-1.4 1.4-3.3-3.3A11.4 11.4 0 0 1 12 19c-4.5 0-8.3-2.9-9.8-7a11.7 11.7 0 0 1 3.5-5L2.1 3.5zM12 5c1.2 0 2.4.2 3.5.6a5.8 5.8 0 0 1-7.6 7.9L6 11.5A9.7 9.7 0 0 1 12 5zm5.8 3.9 2.2-2.2A11.6 11.6 0 0 1 21.8 12c-1.5 4.1-5.3 7-9.8 7-1 0-2-.1-2.9-.4l2.4-2.4a5.8 5.8 0 0 0 5.3-7.7z"/>'

const ROLES = [
  { key: 'admin', label: '管理员', hint: '教务全局治理与答辩排期', username: 'admin', password: 'admin123' },
  { key: 'teacher', label: '指导教师', hint: '审题评阅、进度追踪与答辩打分', username: 'teacher01', password: '123456' },
  { key: 'student', label: '学生', hint: '论文材料、模拟答辩与知识问答', username: '20230001', password: '123456' },
]

const HIGHLIGHTS = [
  { tag: '01', title: '全流程闭环治理', desc: '覆盖选题、开题、中期、终期、正式答辩评阅与成果归档全周期。' },
  { tag: '02', title: 'Super-Agent + Agent-RAG', desc: '按三角色严格隔离只读工具箱，支持多步推理、溯源引用与后台异步流式输出。' },
  { tag: '03', title: 'PostgreSQL + RediSearch', desc: '事务级状态机保障数据一致，HNSW 向量检索与 BM25 混合召回毫秒级响应。' },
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
  <div class="login-shell">
    <!-- 左侧品牌与系统架构展板 -->
    <aside class="login-hero">
      <div class="hero-grid" aria-hidden="true" />
      <div class="hero-glow" aria-hidden="true" />
      <div class="hero-inner">
        <div class="hero-brand">
          <span class="hero-logo">
            <svg viewBox="0 0 24 24" fill="currentColor" v-html="CAP_ICON" />
          </span>
          <div>
            <div class="hero-brand-name">{{ systemName }}</div>
            <div class="hero-brand-sub">{{ schoolName || '高校毕业设计与答辩智能管理平台' }}</div>
          </div>
        </div>

        <div class="hero-copy">
          <div class="hero-eyebrow">ACADEMIC WORKSPACE</div>
          <h1>让毕业设计指导、答辩与归档井然有序</h1>
          <p>融合规范流程引擎与三角色 Super-Agent 知识检索，为教务、导师与学生提供清晰高效的数字化协同空间。</p>
        </div>

        <div class="hero-pillars">
          <div v-for="item in HIGHLIGHTS" :key="item.tag" class="pillar-item">
            <span class="pillar-no">{{ item.tag }}</span>
            <div>
              <div class="pillar-title">{{ item.title }}</div>
              <div class="pillar-desc">{{ item.desc }}</div>
            </div>
          </div>
        </div>

        <footer class="hero-footer">
          <span>{{ schoolName || '智能毕业设计管理系统' }}</span>
          <span class="dot" />
          <span>PostgreSQL · RediSearch · Agent-RAG</span>
        </footer>
      </div>
    </aside>

    <!-- 右侧登录表单区 -->
    <main class="login-stage">
      <form class="login-panel" @submit.prevent="handleLogin">
        <div class="panel-head">
          <div class="mobile-brand">
            <span class="hero-logo small">
              <svg viewBox="0 0 24 24" fill="currentColor" v-html="CAP_ICON" />
            </span>
            <span>{{ systemName }}</span>
          </div>
          <h2>账号登录</h2>
          <p>选择身份一键填入演示账号，或输入您的学工号登录</p>
        </div>

        <div class="role-segment" role="group" aria-label="快捷角色选择">
          <button
            v-for="r in ROLES"
            :key="r.key"
            type="button"
            class="seg-btn"
            :class="{ active: activeRole === r.key }"
            :disabled="loading"
            :aria-pressed="activeRole === r.key"
            @click="switchRole(r.key)"
          >
            {{ r.label }}
          </button>
        </div>
        <div class="role-hint">{{ ROLES.find((r) => r.key === activeRole)?.hint }}</div>

        <label class="field-group">
          <span class="field-label">账号 / 学工号</span>
          <div class="field-box">
            <i class="field-icon"><svg viewBox="0 0 24 24" fill="currentColor" v-html="USER_ICON" /></i>
            <input
              v-model="form.username"
              type="text"
              placeholder="请输入账号"
              autocomplete="username"
              :disabled="loading"
            />
          </div>
        </label>

        <label class="field-group">
          <span class="field-label">登录密码</span>
          <div class="field-box">
            <i class="field-icon"><svg viewBox="0 0 24 24" fill="currentColor" v-html="LOCK_ICON" /></i>
            <input
              v-model="form.password"
              :type="showPwd ? 'text' : 'password'"
              placeholder="请输入密码"
              autocomplete="current-password"
              :disabled="loading"
            />
            <button
              type="button"
              class="field-eye"
              :aria-label="showPwd ? '隐藏密码' : '显示密码'"
              :aria-pressed="showPwd"
              @click="showPwd = !showPwd"
            >
              <svg viewBox="0 0 24 24" fill="currentColor" v-html="showPwd ? EYE_ICON : EYE_OFF_ICON" />
            </button>
          </div>
        </label>

        <div class="meta-row">
          <el-checkbox v-model="remember" :disabled="loading">记住账号</el-checkbox>
          <button type="button" class="text-link" @click="forgot">忘记密码？</button>
        </div>

        <button type="submit" class="submit-btn" :disabled="loading">
          <span>{{ loading ? '正在验证登录…' : '进入工作台' }}</span>
        </button>

        <div class="demo-note">
          <span>演示账号：点击上方角色标签即可快速填充测试凭证</span>
        </div>
      </form>
    </main>
  </div>
</template>

<style scoped>
.login-shell {
  min-height: 100dvh;
  display: grid;
  grid-template-columns: minmax(420px, 1.08fr) minmax(0, 1fr);
  background: #f8fafc;
}

/* 左侧深邃 Slate 品牌区 */
.login-hero {
  position: relative;
  background: #0b1220;
  color: #f8fafc;
  overflow: hidden;
  display: flex;
  align-items: stretch;
}

.hero-grid {
  position: absolute;
  inset: 0;
  background-image:
    linear-gradient(rgba(148, 163, 184, 0.08) 1px, transparent 1px),
    linear-gradient(90deg, rgba(148, 163, 184, 0.08) 1px, transparent 1px);
  background-size: 44px 44px;
  mask-image: radial-gradient(circle at 30% 35%, black 35%, transparent 85%);
}

.hero-glow {
  position: absolute;
  inset: 0;
  background:
    radial-gradient(620px circle at 18% 18%, rgba(37, 99, 235, 0.28), transparent 60%),
    radial-gradient(480px circle at 82% 85%, rgba(14, 165, 233, 0.16), transparent 58%);
  pointer-events: none;
}

.hero-inner {
  position: relative;
  z-index: 1;
  width: 100%;
  max-width: 580px;
  margin: 0 auto;
  padding: 48px 52px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 36px;
}

.hero-brand {
  display: flex;
  align-items: center;
  gap: 14px;
}

.hero-logo {
  width: 42px;
  height: 42px;
  border-radius: 11px;
  background: linear-gradient(135deg, #2563eb, #1d4ed8);
  color: #fff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  box-shadow: 0 8px 24px -6px rgba(37, 99, 235, 0.55);
  flex-shrink: 0;
}

.hero-logo svg {
  width: 22px;
  height: 22px;
}

.hero-logo.small {
  width: 32px;
  height: 32px;
  border-radius: 8px;
}

.hero-logo.small svg {
  width: 17px;
  height: 17px;
}

.hero-brand-name {
  font-size: 16.5px;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: #f8fafc;
}

.hero-brand-sub {
  font-size: 12.5px;
  color: #94a3b8;
  margin-top: 2px;
}

.hero-eyebrow {
  font-size: 11.5px;
  font-weight: 600;
  letter-spacing: 0.14em;
  color: #60a5fa;
  margin-bottom: 14px;
}

.hero-copy h1 {
  margin: 0 0 16px;
  font-size: clamp(28px, 3vw, 38px);
  line-height: 1.22;
  letter-spacing: -0.03em;
  font-weight: 700;
  color: #ffffff;
  text-wrap: balance;
}

.hero-copy p {
  margin: 0;
  font-size: 15px;
  line-height: 1.75;
  color: #cbd5e1;
  max-width: 48ch;
}

.hero-pillars {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.pillar-item {
  display: flex;
  align-items: flex-start;
  gap: 14px;
  padding: 14px 16px;
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid rgba(148, 163, 184, 0.12);
  backdrop-filter: blur(8px);
}

.pillar-no {
  font-size: 12px;
  font-weight: 700;
  color: #60a5fa;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  padding-top: 2px;
}

.pillar-title {
  font-size: 14px;
  font-weight: 600;
  color: #f1f5f9;
  margin-bottom: 3px;
}

.pillar-desc {
  font-size: 12.5px;
  line-height: 1.6;
  color: #94a3b8;
}

.hero-footer {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12px;
  color: #64748b;
}

.hero-footer .dot {
  width: 3px;
  height: 3px;
  border-radius: 50%;
  background: #475569;
}

/* 右侧认证工作区 */
.login-stage {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 36px 24px;
}

.login-panel {
  width: 100%;
  max-width: 420px;
  background: #ffffff;
  border: 1px solid #e6ebf2;
  border-radius: 18px;
  padding: 38px 36px 32px;
  box-shadow: 0 12px 36px -12px rgba(15, 23, 42, 0.08), 0 2px 6px rgba(15, 23, 42, 0.03);
}

.mobile-brand {
  display: none;
  align-items: center;
  gap: 10px;
  font-size: 15px;
  font-weight: 600;
  color: #0f172a;
  margin-bottom: 20px;
}

.panel-head h2 {
  margin: 0 0 6px;
  font-size: 24px;
  font-weight: 700;
  letter-spacing: -0.025em;
  color: #0f172a;
}

.panel-head p {
  margin: 0 0 24px;
  font-size: 13.5px;
  color: #64748b;
}

.role-segment {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 4px;
  padding: 4px;
  background: #f1f5f9;
  border-radius: 10px;
}

.seg-btn {
  height: 36px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: #475569;
  font-size: 13.5px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color 0.16s ease, color 0.16s ease, box-shadow 0.16s ease;
}

.seg-btn:hover:not(.active) {
  color: #0f172a;
}

.seg-btn.active {
  background: #ffffff;
  color: #2563eb;
  font-weight: 600;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.08);
}

.role-hint {
  margin: 8px 2px 20px;
  font-size: 12px;
  color: #64748b;
}

.field-group {
  display: block;
  margin-bottom: 16px;
}

.field-label {
  display: block;
  font-size: 13px;
  font-weight: 500;
  color: #334155;
  margin-bottom: 6px;
}

.field-box {
  height: 44px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 13px;
  border-radius: 10px;
  background: #f8fafc;
  border: 1px solid #dce3ee;
  transition: border-color 0.16s ease, box-shadow 0.16s ease, background-color 0.16s ease;
}

.field-box:focus-within {
  background: #ffffff;
  border-color: #2563eb;
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.14);
}

.field-icon {
  width: 17px;
  height: 17px;
  color: #94a3b8;
  display: inline-flex;
  flex-shrink: 0;
}

.field-box input {
  flex: 1;
  min-width: 0;
  border: 0;
  outline: 0;
  background: transparent;
  color: #0f172a;
  font-size: 14px;
}

.field-box input::placeholder {
  color: #94a3b8;
}

.field-eye {
  width: 28px;
  height: 28px;
  border: 0;
  background: transparent;
  color: #94a3b8;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 6px;
  padding: 0;
}

.field-eye:hover {
  color: #475569;
  background: #f1f5f9;
}

.field-eye svg {
  width: 17px;
  height: 17px;
}

.meta-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: 4px 0 22px;
}

.text-link {
  border: 0;
  background: transparent;
  color: #2563eb;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  padding: 0;
}

.text-link:hover {
  color: #1d4ed8;
  text-decoration: underline;
}

.submit-btn {
  width: 100%;
  height: 44px;
  border: 0;
  border-radius: 10px;
  background: #2563eb;
  color: #ffffff;
  font-size: 15px;
  font-weight: 600;
  letter-spacing: 0.02em;
  cursor: pointer;
  box-shadow: 0 4px 14px -4px rgba(37, 99, 235, 0.55);
  transition: background-color 0.16s ease, transform 0.12s ease, box-shadow 0.16s ease;
}

.submit-btn:hover:not(:disabled) {
  background: #1d4ed8;
  transform: translateY(-1px);
  box-shadow: 0 8px 20px -6px rgba(37, 99, 235, 0.6);
}

.submit-btn:active:not(:disabled) {
  transform: translateY(0) scale(0.99);
}

.submit-btn:disabled {
  opacity: 0.65;
  cursor: not-allowed;
}

.demo-note {
  margin-top: 20px;
  padding-top: 16px;
  border-top: 1px solid #f1f5f9;
  text-align: center;
  font-size: 12px;
  color: #94a3b8;
}

@media (max-width: 960px) {
  .login-shell {
    grid-template-columns: 1fr;
  }
  .login-hero {
    display: none;
  }
  .mobile-brand {
    display: flex;
  }
  .login-panel {
    padding: 30px 24px 26px;
  }
}
</style>
