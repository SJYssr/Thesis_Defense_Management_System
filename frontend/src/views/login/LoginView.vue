<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Hide, Lock, User, View } from '@element-plus/icons-vue'
import { useRoute, useRouter } from 'vue-router'
import { authApi } from '@/api/auth'
import CampusArt from '@/components/CampusArt.vue'
import { roleHome } from '@/utils/token'
import { useUserStore } from '@/stores/user'
import { academicYear, loadPublicConfig, schoolName, systemName } from '@/stores/app'

const router = useRouter()
const route = useRoute()
const userStore = useUserStore()
const loading = ref(false)
const remembered = localStorage.getItem('remember_username') || ''
const form = reactive({ username: remembered, password: '' })
const remember = ref(!!remembered)
const showPwd = ref(false)
const helpOpen = ref(false)
const accountInput = ref<HTMLInputElement>()
const passwordInput = ref<HTMLInputElement>()
const invalid = ref<'username' | 'password' | null>(null)
const cohort = computed(() => /^\d{4}-(\d{4})$/.exec(academicYear.value)?.[1])

onMounted(loadPublicConfig)

async function handleLogin() {
  if (loading.value) return
  const username = form.username.trim()
  if (!username || !form.password) {
    invalid.value = !username ? 'username' : 'password'
    const field = !username ? accountInput : passwordInput
    field.value?.focus()
    return
  }
  invalid.value = null
  if ([...username].length > 64 || [...form.password].length > 64) {
    ElMessage.warning([...username].length > 64 ? '账号最多 64 个字符' : '密码最多 64 个字符')
    return
  }
  loading.value = true
  try {
    const res = await authApi.login({ username, password: form.password })
    if (remember.value) {
      localStorage.setItem('remember_username', username)
    } else {
      localStorage.removeItem('remember_username')
    }
    userStore.setSession(res.data)

    if (res.data.user.must_change_password) {
      ElMessage.warning('当前账号仍在使用初始密码，请先修改密码')
      await router.replace({ path: '/profile', query: { tab: 'password', from: 'login' } })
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
    await router.replace(target)
  } catch {
    /* 错误提示由拦截器统一处理 */
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <main class="login-page">
    <section class="campus" :aria-label="systemName">
      <div class="identity">
        <span class="brand"><img src="/favicon.svg" alt="" /></span>
        <strong>{{ systemName }}</strong>
      </div>
      <div class="campus-scene">
        <span class="eyebrow">{{ cohort ? 'CLASS OF ' + cohort : 'THESIS DEFENSE' }}</span>
        <h1>毕业设计与答辩</h1>
        <p>选题、指导、评阅与成果归档</p>
        <div class="artwork"><CampusArt /></div>
      </div>
      <footer>
        <span>{{ schoolName || '本科教学管理' }}</span>
        <span v-if="academicYear">{{ academicYear.replace('-', ' — ') }}</span>
      </footer>
    </section>
    <section class="authentication" aria-labelledby="login-title">
      <form class="login-box" method="post" @submit.prevent="handleLogin">
        <header>
          <h2 id="login-title">欢迎登录</h2>
          <p>请使用学校分配的学号、工号或管理账号。</p>
        </header>
        <div class="field">
          <label for="account">账号</label>
          <div class="field-input">
            <el-icon :size="19"><User /></el-icon>
            <input id="account" ref="accountInput" v-model="form.username" name="username" type="text"
              autocomplete="username" autocapitalize="none" spellcheck="false" placeholder="请输入学号、工号或管理账号"
              :aria-invalid="invalid === 'username'" :aria-describedby="invalid === 'username' ? 'account-error' : undefined"
              :disabled="loading" @input="invalid = null" />
          </div>
          <small v-if="invalid === 'username'" id="account-error" role="alert">请输入账号</small>
        </div>
        <div class="field">
          <label for="password">密码</label>
          <div class="field-input">
            <el-icon :size="19"><Lock /></el-icon>
            <input id="password" ref="passwordInput" v-model="form.password" name="password" :type="showPwd ? 'text' : 'password'"
              autocomplete="current-password" placeholder="请输入登录密码" :disabled="loading"
              :aria-invalid="invalid === 'password'" :aria-describedby="invalid === 'password' ? 'password-error' : undefined"
              @input="invalid = null" />
            <button type="button" class="eye" :aria-label="showPwd ? '隐藏密码' : '显示密码'" :aria-pressed="showPwd"
              @click="showPwd = !showPwd"><el-icon :size="18"><View v-if="showPwd" /><Hide v-else /></el-icon></button>
          </div>
          <small v-if="invalid === 'password'" id="password-error" role="alert">请输入密码</small>
        </div>
        <div class="form-meta">
          <el-checkbox v-model="remember" :disabled="loading">记住账号</el-checkbox>
          <button type="button" class="forgot" @click="helpOpen = true">忘记密码</button>
        </div>
        <button class="login-submit" type="submit" :disabled="loading" :aria-busy="loading">{{ loading ? '登录中…' : '登录' }}</button>
      </form>
    </section>
    <el-dialog v-model="helpOpen" title="忘记密码" width="min(440px, 92vw)" align-center>
      <p class="help">请联系教务管理员重置账号密码。重置完成后，使用学校分配的账号登录，并及时修改初始密码。</p>
      <template #footer>
        <el-button type="primary" @click="helpOpen = false">返回登录</el-button>
      </template>
    </el-dialog>
  </main>
</template>

<style scoped>
.login-page {
  display: grid;
  grid-template-columns: 50.556% minmax(0, 1fr);
  min-height: 100dvh;
  background: #fff;
  color: #18213d;
  font-family: var(--gx-font);
}
.campus {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 32px;
  padding: clamp(32px, 5.834vh, 72px) clamp(36px, 4.445vw, 96px);
  background: var(--gx-navy);
  color: #fff;
  overflow: hidden;
}
.identity { display: flex; align-items: center; gap: 10px; font-size: 20px; line-height: 30px; overflow-wrap: anywhere; }
.brand { flex: none; display: grid; place-items: center; width: 38px; height: 38px; border-radius: 12px; background: white; }
.campus-scene { width: min(100%, 760px); margin-inline: auto; }
.eyebrow { display: flex; align-items: center; gap: 10px; color: var(--gx-butter); font: 600 11px/16px var(--gx-mono); letter-spacing: 1.2px; }
.eyebrow::before { content: ''; width: 24px; height: 2px; background: var(--gx-apricot); }
h1 { margin: 16px 0 12px; font: 700 clamp(32px, 2.78vw, 46px)/1.4 var(--gx-serif); }
.campus-scene p { margin: 0; font-size: 16px; font-weight: 500; line-height: 26px; color: var(--gx-cloud); }
.artwork { display: grid; place-items: center; aspect-ratio: 600 / 435; }
.artwork .campus-art { width: 114%; max-height: 52vh; }
footer { display: flex; gap: 12px; justify-content: space-between; padding-top: 20px; border-top: 1px solid var(--gx-slate); color: var(--gx-lavender); font-size: 13px; line-height: 20px; }
footer span + span { white-space: nowrap; font: 500 12px/18px var(--gx-mono); }
.authentication { display: grid; place-items: center; padding: 48px 36px; }
.login-box { width: min(100%, 410px); display: flex; flex-direction: column; gap: 26px; }
h2 { margin: 0; font-size: 26px; line-height: 38px; }
header p { margin: 8px 0 0; line-height: 22px; color: #66718b; }
.field { display: grid; gap: 10px; position: relative; font-weight: 500; line-height: 22px; }
.field-input {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 0 16px;
  height: 52px;
  border-radius: 10px;
  border: 1px solid #d4dae9;
  color: #66718b;
  transition: border-color .18s, box-shadow .18s;
}
.field-input:hover { border-color: #8595ff; }
.field-input:focus-within { border-color: var(--gx-iris); box-shadow: 0 0 0 3px var(--gx-wash); }
.field-input:has([aria-invalid="true"]) { border-color: #b84248; }
.field small { position: absolute; top: calc(100% + 1px); font-size: 12px; color: #b84248; }
input { flex: 1; min-width: 0; height: 100%; padding: 0; border: 0; outline: none; background: transparent; color: #18213d; font: 400 15px/26px var(--gx-font); }
input::placeholder { color: #8590a8; }
button { padding: 0; cursor: pointer; color: inherit; font: inherit; border: none; background: transparent; border-radius: 6px; }
button:focus-visible { outline: 3px solid #8595ff; outline-offset: 3px; }
.eye { display: grid; place-items: center; width: 40px; height: 40px; margin-right: -10px; }
.eye:hover { color: var(--gx-link); background: var(--gx-wash); }
.form-meta { display: flex; align-items: center; justify-content: space-between; --el-color-primary: var(--gx-iris); --el-text-color-regular: #414c67; }
.form-meta :deep(.el-checkbox__label) { font-weight: 400; }
.form-meta :deep(.el-checkbox__inner) { border-radius: 4px; }
.forgot { color: var(--gx-link); line-height: 32px; }
.forgot:hover { text-decoration: underline; }
.login-submit { height: 52px; border-radius: 10px; color: #fff; font-weight: 500; background: var(--gx-iris); letter-spacing: .18em; transition: background .18s, transform .18s; }
.login-submit:hover { background: var(--gx-link); }
.login-submit:active { background: var(--gx-deep); transform: scale(.99); }
.login-submit:disabled { opacity: .65; cursor: wait; }
.help { font-size: 15px; line-height: 1.75; margin: 0; }
@media (min-width: 821px) and (max-height: 780px) {
  .campus { padding-block: 28px; gap: 16px; }
  .artwork { aspect-ratio: auto; }
  .artwork .campus-art { max-height: 42vh; }
}
@media (max-width: 820px) {
  .login-page { grid-template-columns: minmax(0, 1fr); grid-template-rows: auto 1fr; }
  .campus { padding: max(24px, env(safe-area-inset-top)) 24px 0; gap: 20px; }
  .identity { font-size: 16px; line-height: 24px; }
  .brand { height: 34px; width: 34px; border-radius: 10px; }
  .campus-scene { max-width: 410px; }
  h1 { font-size: 28px; margin: 0; }
  .artwork { aspect-ratio: auto; }
  .artwork .campus-art { width: 100%; max-height: min(24vh, 194px); }
  footer, .eyebrow, .campus-scene p { display: none; }
  .authentication { align-items: start; padding: 32px 24px max(32px, env(safe-area-inset-bottom)); }
  .login-box { gap: 22px; }
  h2 { font-size: 23px; line-height: 32px; }
  input { font-size: 16px; }
}
@media (max-width: 820px) and (max-height: 680px) {
  .campus { padding-block: 16px; }
  .campus-scene { display: none; }
  .authentication { padding-top: 24px; }
}
</style>
