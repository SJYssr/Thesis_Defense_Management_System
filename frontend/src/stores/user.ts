import { defineStore } from 'pinia'
import { authApi } from '@/api/auth'
import { changeLoginSession, clearLoginSession, isCurrentSession, registerProfileSync } from '@/api/session'
import { clearAuthStorage, getAccessToken, writeSessionUser } from '@/utils/token'

interface UserInfo {
  id: number
  username: string
  real_name: string
  role: string
  avatar?: string
  profile_id?: number
  student_no?: string
  teacher_no?: string
  title?: string
  department?: string
  grade?: string
  /** 登录响应和 GET /auth/profile 提供初始密码标记。续期后由前端重新读取资料。 */
  must_change_password?: boolean
  [key: string]: unknown
}

export const useUserStore = defineStore('user', {
  state: () => ({
    user: JSON.parse(localStorage.getItem('user_info') || 'null') as UserInfo | null,
  }),
  getters: {
    isLoggedIn: (state) => !!state.user,
    role: (state) => state.user?.role || '',
    rolePrefix: (state) => {
      const map: Record<string, string> = { ADMIN: '/admin', TEACHER: '/teacher', STUDENT: '/student' }
      return map[state.user?.role || ''] || '/login'
    },
    /** 是否仍在使用初始密码(只做提示与引导，不做强制拦截) */
    mustChangePassword: (state) => state.user?.must_change_password === true,
  },
  actions: {
    /**
     * 把 store 注册给 api/session.ts: 401 恢复时 refresh 成功后，
     * session 会重新拉 /auth/profile 并通过该回调把最新 user 同步进内存态。
     */
    bindProfileSync() {
      registerProfileSync((user) => {
        this.user = user as UserInfo
      })
    },
    setSession(data: { access_token: string; refresh_token?: string; user: UserInfo }) {
      clearAuthStorage()
      this.bindProfileSync()
      localStorage.setItem('access_token', data.access_token)
      if (data.refresh_token) {
        localStorage.setItem('refresh_token', data.refresh_token)
      }
      this.applyProfile(data.user)
      changeLoginSession()
    },
    applyProfile(profile: UserInfo) {
      this.user = writeSessionUser(profile) as UserInfo
    },
    async refreshProfile() {
      const res = await authApi.getProfile()
      this.applyProfile(res.data as UserInfo)
    },
    clearLocalSession() {
      if (!isCurrentSession()) return false
      clearLoginSession()
      this.user = null
      return true
    },
    logout() {
      const token = getAccessToken()
      if (this.clearLocalSession() && token) void authApi.logout(token).catch(() => undefined)
    },
  },
})
