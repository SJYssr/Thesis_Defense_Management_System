<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter, type RouteLocationNormalized } from 'vue-router'
import { Bell, Expand, Fold, FullScreen, Loading, MessageBox, Search, SwitchButton, Trophy, ArrowRight, Close } from '@element-plus/icons-vue'
import { useUserStore } from '@/stores/user'
import { useAiTasksStore, type BackgroundTaskItem } from '@/stores/aiTasks'
import { aiEnabled, loadPublicConfig, schoolName, systemName, workflowRevision } from '@/stores/app'
import { notificationApi } from '@/api/common'
import { prefetchRoute, prefetchRoleRoutes } from '@/router'
import { isWorkflowNoticePath } from '@/utils/useReviewTarget'
import { navigation } from './navigation'
import { roleHome } from '@/utils/token'
import { useMainScroll } from './useMainScroll'
import AiCopilotDrawer from '@/components/AiCopilotDrawer.vue'

const copilotOpen = ref(false)
function onGlobalKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape') {
    noticePanel.value?.hide()
    if (drawerOpen.value) toggleSidebar()
  }
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    if (!aiEnabled.value || drawerOpen.value) return
    e.preventDefault()
    copilotOpen.value = !copilotOpen.value
  }
}

const router = useRouter()
const route = useRoute()
useMainScroll()
const userStore = useUserStore()
const aiTasks = useAiTasksStore()

watch(() => userStore.user?.id, (id) => aiTasks.syncOwner(id), { immediate: true })
watch(() => route.path, (path) => aiTasks.setCurrentRoute(path), { immediate: true })

function openBackgroundTask(task: BackgroundTaskItem) {
  if (task.kind === 'progress' && task.studentId) {
    aiTasks.selectedProgressStudentId = task.studentId
  }
  router.push(task.path)
}

function stopBackgroundTask(task: BackgroundTaskItem) {
  if (task.kind === 'chat') aiTasks.stopChatStream()
  else if (task.kind === 'progress' && task.studentId) aiTasks.stopProgressStream(task.studentId)
}

const mobileQuery = window.matchMedia('(max-width: 900px)')
const isNarrow = ref(mobileQuery.matches)
const collapsed = ref(isNarrow.value)
const compact = computed(() => collapsed.value && !isNarrow.value)
const drawerOpen = computed(() => isNarrow.value && !collapsed.value)
const menuButton = ref<HTMLButtonElement>()
const closeButton = ref<HTMLButtonElement>()
const roleHomePath = computed(() => roleHome(userStore.role))
const roleNames: Record<string, string> = { STUDENT: '学生', TEACHER: '教师', ADMIN: '教务管理员' }
const displayName = computed(() => userStore.user?.real_name || roleNames[userStore.role])
const identity = computed(() => {
  const u = userStore.user
  return [u?.department, u?.title || u?.student_no || roleNames[userStore.role]].filter(Boolean).join(' · ')
})
const profileLink = { title: '个人中心', icon: 'userbox', path: '/profile' }
const campusLinks = [
  { title: '优秀展馆', path: '/excellence-showcase', icon: Trophy },
  { title: '系统公告', path: '/announcements', icon: Bell },
]
const sections = computed(() => (navigation[userStore.role] || []).map(section => ({
  title: section.title,
  // 练习报告与 AI 调用日志仅查历史，即使停用 AI 也仍然可访问。
  items: section.items.filter(item => aiEnabled.value || !item.requiresAi),
})).filter(section => section.items.length))
const menu = computed(() => sections.value.flatMap(section =>
  section.items.map(item => ({ ...item, group: section.title })),
))
const mobileItems = computed(() => menu.value.filter(item => item.mobile))
const currentItem = computed(() => menu.value.find(item => item.path === route.path))
const pageTitle = computed(() =>
  currentItem.value?.title || [...campusLinks, profileLink].find(item => item.path === route.path)?.title || systemName.value,
)
function syncViewport() {
  isNarrow.value = mobileQuery.matches
  collapsed.value = isNarrow.value
}
function toggleSidebar() {
  collapsed.value = !collapsed.value
  if (isNarrow.value) void nextTick(() => (drawerOpen.value ? closeButton : menuButton).value?.focus())
}
function closeSidebar() {
  if (drawerOpen.value) toggleSidebar()
}
watch(() => route.path, closeSidebar)

// 慢速网络上保留当前页面，仅在目标路由仍在加载时提示。
const routePending = ref(false)
let pendingRoute: RouteLocationNormalized | undefined
let pendingTimer: number | undefined
function clearPendingRoute() {
  window.clearTimeout(pendingTimer)
  pendingRoute = undefined
  routePending.value = false
}
const removeBefore = router.beforeEach(to => {
  clearPendingRoute()
  pendingRoute = to
  pendingTimer = window.setTimeout(() => { routePending.value = true }, 150)
})
function finishNavigation(to: RouteLocationNormalized) {
  if (to === pendingRoute) clearPendingRoute()
}
const removeAfter = router.afterEach(finishNavigation)
const removeError = router.onError((_error, to) => finishNavigation(to))

const searchOpen = ref(false)
const quickSearch = ref('')
const searchInput = ref<HTMLInputElement>()
const matches = computed(() => {
  const entries = [
    ...menu.value,
    ...[...campusLinks, profileLink].map(item => ({ ...item, group: '校园服务' })),
  ]
  const keyword = quickSearch.value.trim().toLowerCase()
  return entries.filter(item => (item.title + ' ' + item.group).toLowerCase().includes(keyword))
})
function visit(path: string) {
  searchOpen.value = false
  void router.push(path)
}

/* ---------- 全屏 ---------- */
function toggleFullscreen() {
  if (!document.fullscreenElement) {
    document.documentElement.requestFullscreen?.()
  } else {
    document.exitFullscreen?.()
  }
}

/* ---------- 通知中心 ---------- */
const noticePanel = ref<{ hide: () => void }>()
interface Notice {
  path?: string | null
  id: number
  title: string
  content: string
  type: string
  is_read: number
  created_at: string | null
}
const notifications = ref<Notice[] | null>(null)
const notificationFailed = ref(false)
const expandedNotice = ref<number | null>(null)
const markingIds = new Set<number>()
let notificationRequest: AbortController | undefined
let notificationsActive = true
const unreadCount = ref(0)
const markingAll = ref(false)
let timer: number | undefined

async function loadNotifications(replace = false) {
  if (!notificationsActive || (notificationRequest && !replace)) return
  notificationRequest?.abort()
  const controller = new AbortController()
  notificationRequest = controller
  notificationFailed.value = false
  try {
    const res = await notificationApi.list({ page: 1, page_size: 10 }, controller.signal)
    if (controller.signal.aborted) return
    const previous = notifications.value?.[0]?.id
    const latest = res.data.items[0]?.id
    // 首次读取、展开和已读标记都不触发额外模型请求。
    if (notifications.value && latest && latest > (previous ?? 0)) workflowRevision.value++
    notifications.value = res.data.items
    unreadCount.value = res.data.unread || 0
  } catch {
    if (!controller.signal.aborted) notificationFailed.value = true
  } finally {
    if (notificationRequest === controller) notificationRequest = undefined
  }
}

async function openNotice(n: Notice) {
  expandedNotice.value = expandedNotice.value === n.id ? null : n.id
  await markNoticeRead(n)
}

function followNotice(n: Notice) {
  if (!isWorkflowNoticePath(userStore.role, n.path)) return
  noticePanel.value?.hide()
  void markNoticeRead(n)
  void router.push(n.path)
}

async function markNoticeRead(n: Notice) {
  if (n.is_read || markingAll.value || markingIds.has(n.id)) return
  markingIds.add(n.id)
  try {
    await notificationApi.markRead(n.id)
    await loadNotifications(true)
  } catch {
    /* 请求层提示写入失败 */
  } finally {
    markingIds.delete(n.id)
  }
}

async function markAllRead() {
  if (!unreadCount.value || markingAll.value) return
  markingAll.value = true
  try {
    await notificationApi.markAllRead()
    await loadNotifications(true)
  } catch {
    /* 已提示 */
  } finally {
    markingAll.value = false
  }
}

function logout() {
  userStore.logout()
  void router.replace('/login')
}

function checkVisibleNotifications() {
  if (!document.hidden) void loadNotifications()
}

onMounted(() => {
  document.addEventListener('visibilitychange', checkVisibleNotifications)
  mobileQuery.addEventListener('change', syncViewport)
  window.addEventListener('keydown', onGlobalKeydown)
  loadPublicConfig()
  loadNotifications()
  prefetchRoleRoutes(userStore.role)
  timer = window.setInterval(checkVisibleNotifications, 30000)
})
onUnmounted(() => {
  document.removeEventListener('visibilitychange', checkVisibleNotifications)
  mobileQuery.removeEventListener('change', syncViewport)
  window.removeEventListener('keydown', onGlobalKeydown)
  removeBefore()
  removeAfter()
  removeError()
  clearPendingRoute()
  notificationsActive = false
  notificationRequest?.abort()
  if (timer) window.clearInterval(timer)
})
</script>

<template>
  <el-container class="app-shell" :class="userStore.role.toLowerCase() + '-shell'">
    <a class="skip" href="#workspace">跳到主要内容</a>
    <Transition name="backdrop">
      <div v-if="drawerOpen" class="sidebar-backdrop" @click="closeSidebar" />
    </Transition>
    <el-aside id="app-sidebar" :width="compact ? '76px' : '233px'" :inert="isNarrow && collapsed"
      class="sidebar" :class="{ compact, mobile: isNarrow, hidden: isNarrow && collapsed }">
      <div class="brand-row">
        <RouterLink class="logo" :to="roleHomePath" :title="schoolName ? systemName + ' · ' + schoolName : systemName"
          :aria-label="systemName + '首页'" @click="closeSidebar">
          <span><img src="/art/brand.svg" alt="" /></span>
          <strong v-if="!compact">{{ systemName }}</strong>
        </RouterLink>
        <button v-if="isNarrow" ref="closeButton" class="tb-btn" type="button" aria-label="关闭导航" @click="closeSidebar">
          <el-icon><Close /></el-icon>
        </button>
      </div>
      <nav aria-label="主导航" class="menu-wrap">
        <section v-for="section in sections" :key="section.title" :aria-label="section.title">
          <h2 v-if="!compact">{{ section.title }}</h2>
          <RouterLink v-for="node in section.items" :key="node.path" :to="node.path" class="menu-item"
            active-class="active" :title="compact ? node.title : undefined" :aria-label="node.title"
            @mouseenter="prefetchRoute(node.path)" @focus="prefetchRoute(node.path)" @click="closeSidebar">
            <span v-if="node.icon === 'spark'" class="spark" aria-hidden="true" />
            <el-icon v-else><component :is="node.icon" /></el-icon>
            <span v-if="!compact">{{ node.title }}</span>
          </RouterLink>
        </section>
        <section v-if="isNarrow" aria-label="校园服务">
          <h2>校园服务</h2>
          <RouterLink v-for="link in campusLinks" :key="link.path" class="menu-item" active-class="active"
            :to="link.path" @click="closeSidebar">
            <el-icon><component :is="link.icon" /></el-icon>{{ link.title }}
          </RouterLink>
          <button type="button" class="menu-item" @click="logout"><el-icon><SwitchButton /></el-icon>退出登录</button>
        </section>
      </nav>
      <RouterLink :class="profileLink.icon" :to="profileLink.path" :aria-label="profileLink.title" :title="profileLink.title"
        active-class="active" @click="closeSidebar">
        <span class="avatar">{{ displayName?.slice(0, 1) }}</span>
        <span v-if="!compact" class="user-meta"><b>{{ displayName }}</b><small>{{ identity }}</small></span>
        <el-icon v-if="!compact"><ArrowRight /></el-icon>
      </RouterLink>
    </el-aside>

    <el-container direction="vertical" class="page-container" :inert="drawerOpen">
      <el-header class="topbar">
        <button ref="menuButton" type="button" class="tb-btn" aria-controls="app-sidebar" :aria-expanded="!collapsed"
          :aria-label="collapsed ? '展开导航' : '收起导航'" @click="toggleSidebar">
          <el-icon><Expand v-if="collapsed" /><Fold v-else /></el-icon>
        </button>
        <div class="crumbs">
          <span>{{ currentItem?.group || '校园服务' }}</span><el-icon><ArrowRight /></el-icon><strong>{{ pageTitle }}</strong>
        </div>
        <div class="topbar-right">
          <button type="button" class="tb-btn" title="快速跳转" aria-label="搜索功能" @click="searchOpen = true"><el-icon><Search /></el-icon></button>
          <RouterLink v-for="link in campusLinks" :key="link.path" class="campus-link" :to="link.path">
            <el-icon><component :is="link.icon" /></el-icon>{{ link.title }}
          </RouterLink>
          <button v-if="aiEnabled" type="button" class="copilot-trigger" title="打开 AI 助手（Ctrl/Cmd + K）"
            aria-label="打开 AI 助手" @click="copilotOpen = true">
            <img src="/art/spark.svg" alt="" /><span>AI 助手</span>
          </button>
          <el-popover
            v-if="aiTasks.backgroundTasks.length"
            placement="bottom-end"
            trigger="click"
            :width="340"
            popper-style="max-width: calc(100vw - 24px)"
          >
            <template #reference>
              <button type="button" class="ai-bg-pill" aria-label="后台任务" :class="{ running: aiTasks.runningCount > 0 }">
                <el-icon v-if="aiTasks.runningCount > 0" class="is-loading"><Loading /></el-icon><span v-else class="task-count">{{ aiTasks.backgroundTasks.length }}</span>
                <span class="task-summary">{{ aiTasks.runningCount > 0 ? `AI 后台生成中 (${aiTasks.runningCount})` : 'AI 任务已完成' }}</span>
              </button>
            </template>
            <div class="notif-header">
              <span>后台 AI 流式任务</span>
              <small class="background-hint">切换页面不会中断</small>
            </div>
            <div class="bg-task-list">
              <div v-for="t in aiTasks.backgroundTasks" :key="t.id" class="bg-task-item">
                <div class="bg-task-main" @click="openBackgroundTask(t)">
                  <div class="bg-task-head">
                    <el-tag size="small" :type="t.status === 'running' ? 'primary' : t.status === 'error' ? 'danger' : 'success'">
                      {{ t.status === 'running' ? '生成中' : t.status === 'error' ? '异常' : '已完成' }}
                    </el-tag>
                    <span class="bg-task-title">{{ t.title }}</span>
                  </div>
                  <div class="bg-task-detail">{{ t.detail }}</div>
                </div>
                <div class="bg-task-actions">
                  <el-button link type="primary" size="small" @click="openBackgroundTask(t)">查看</el-button>
                  <el-button v-if="t.status === 'running'" link type="danger" size="small" @click="stopBackgroundTask(t)">停止</el-button>
                </div>
              </div>
            </div>
          </el-popover>

          <el-popover
            placement="bottom-end"
            trigger="click"
            :width="360"
            popper-style="max-width: calc(100vw - 24px)"
            ref="noticePanel"
            @show="loadNotifications()"
          >
            <template #reference>
              <button type="button" class="tb-btn notification-button" aria-label="通知中心">
                <el-badge :value="unreadCount" :hidden="!unreadCount" :max="99">
                  <el-icon :size="21"><MessageBox /></el-icon>
                </el-badge>
              </button>
            </template>
            <div class="notif-header">
              <span>通知中心</span>
              <el-button link type="primary" size="small" :disabled="!unreadCount" :loading="markingAll" @click="markAllRead">全部已读</el-button>
            </div>
            <div v-if="notificationFailed" class="notif-status" role="status">
              通知读取失败。<el-button link type="primary" @click="loadNotifications()">重试</el-button>
            </div>
            <el-skeleton v-else-if="!notifications" :rows="2" aria-label="正在读取通知" aria-busy="true" />
            <el-empty v-else-if="!notifications.length" description="暂无通知" :image-size="60" />
            <div v-if="notifications?.length" class="notif-list">
              <div v-for="n in notifications" :key="n.id" class="notif-row">
                <button type="button" class="notif-item"
                :class="{ unread: !n.is_read }" :aria-expanded="expandedNotice === n.id" @click="openNotice(n)">
                <span class="notif-title">
                  <el-tag size="small" :type="n.type === 'REVIEW_RESULT' ? 'success' : n.type === 'REMINDER' ? 'warning' : 'info'">
                    {{ n.type === 'REVIEW_RESULT' ? '审核' : n.type === 'REMINDER' ? '提醒' : '通知' }}
                  </el-tag>
                  {{ n.title }}
                </span>
                <span class="notif-content">{{ n.content }}</span>
                <span class="notif-time">{{ (n.created_at || '').replace('T', ' ').slice(0, 16) }}</span>
                </button>
                <el-button v-if="isWorkflowNoticePath(userStore.role, n.path)" link type="primary" size="small" class="notice-link"
                  :aria-label="'查看相关记录 ' + n.title" @click="followNotice(n)">查看相关记录 →</el-button>
              </div>
            </div>
          </el-popover>

          <button type="button" class="tb-btn fullscreen" title="切换全屏" aria-label="切换全屏" @click="toggleFullscreen">
            <el-icon><FullScreen /></el-icon>
          </button>
          <button type="button" class="tb-btn signout" aria-label="退出登录" title="退出登录" @click="logout">
            <el-icon><SwitchButton /></el-icon>
          </button>
          <RouterLink v-if="isNarrow" to="/profile" class="avatar" aria-label="账户资料">{{ displayName?.slice(0, 1) }}</RouterLink>
        </div>
        <div v-if="routePending" class="route-loading" role="status" aria-label="正在打开页面" />
      </el-header>

      <el-main id="workspace" class="main-area" tabindex="-1">
        <div ref="mainContent" class="route-content">
          <router-view v-slot="{ Component, route: viewRoute }">
            <div :key="viewRoute.path" class="route-stage">
              <header v-if="currentItem?.description" class="workspace-heading">
                <h1>{{ currentItem.heading || currentItem.title }}</h1>
                <p>{{ currentItem.description }}</p>
              </header>
              <component :is="Component" />
            </div>
          </router-view>
        </div>
      </el-main>
      <nav v-if="isNarrow" class="bottom-nav" aria-label="常用功能">
        <RouterLink v-for="node in mobileItems" :key="node.path" :to="node.path" active-class="active">
          <el-icon><component :is="node.icon" /></el-icon>{{ node.mobile }}
        </RouterLink>
      </nav>
    </el-container>

    <el-dialog v-model="searchOpen" width="min(520px, 94vw)" title="快速跳转" align-center
      @open="quickSearch = ''" @open-auto-focus="searchInput?.focus()">
      <div class="finder">
        <input ref="searchInput" v-model="quickSearch" placeholder="搜索功能名称或分组" aria-label="搜索功能名称或分组"
          @keydown.enter.prevent="!$event.isComposing && matches[0] && visit(matches[0].path)" />
        <div class="results">
          <button v-for="entry in matches" :key="entry.path" type="button" @click="visit(entry.path)">
            {{ entry.title }}<small>{{ entry.group }}</small>
          </button>
          <p v-if="!matches.length">没有匹配的功能，请换个关键词。</p>
        </div>
      </div>
    </el-dialog>
    <AiCopilotDrawer v-if="aiEnabled" v-model="copilotOpen" :page-title="pageTitle" />
  </el-container>
</template>

<style scoped>
.app-shell {
  height: 100dvh;
  min-width: 0;
  --nav-height: 37px;
  --section-height: 38px;
  --avatar-bg: var(--gx-wash);
  --avatar-text: var(--gx-link);
}
.teacher-shell { --nav-height: 42px; --avatar-bg: var(--gx-success-bg); --avatar-text: var(--gx-success); }
.admin-shell { --nav-height: 31px; --section-height: 30px; --avatar-bg: var(--gx-warning-bg); --avatar-text: var(--gx-warning); }
.page-container { min-width: 0; }
.app-shell a { text-decoration: none; }
.app-shell button, .finder button { cursor: pointer; font-family: inherit; }
.skip { position: fixed; left: 10px; top: -120px; padding: 10px; background: white; color: var(--gx-link); z-index: 25; }
.skip:focus { top: 10px; }
.sidebar {
  display: flex;
  flex-direction: column;
  padding: 0 14px 12px;
  background: var(--gx-surface);
  border-right: 1px solid var(--gx-border);
  overflow: hidden;
}
.brand-row, .logo, .logo span, .menu-item, .userbox, .avatar,
.topbar, .crumbs, .topbar-right, .tb-btn, .campus-link, .copilot-trigger {
  display: flex;
  align-items: center;
}
.brand-row { flex: 0 0 78px; padding: 0 6px; justify-content: space-between; }
.logo { min-width: 0; gap: 10px; color: var(--gx-text-main); font-size: 15px; line-height: 21px; }
.logo strong { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; }
.logo span { background: var(--gx-primary); width: 38px; height: 38px; border-radius: 12px; flex-shrink: 0; justify-content: center; }
.menu-wrap { flex: 1; min-height: 0; overflow: auto; overscroll-behavior: contain; scrollbar-width: thin; }
.menu-wrap h2 { display: flex; align-items: center; height: var(--section-height); padding: 0 14px; margin: 0; font-size: 12px; font-weight: 500; color: var(--gx-text-sub); }
.menu-item, .userbox, .tb-btn, .campus-link, .copilot-trigger {
  background: transparent;
  border: 0;
  color: var(--gx-text-body);
  border-radius: 10px;
  transition: color .18s, background-color .18s;
}
.menu-item { width: 100%; height: var(--nav-height); padding: 0 14px; gap: 12px; font-size: 14px; font-weight: 500; }
.menu-item .el-icon { font-size: 18px; }
.spark { width: 18px; height: 18px; background: currentColor; mask: url('/art/spark.svg') no-repeat center; }
.menu-item:hover, .userbox:hover, .tb-btn:hover, .campus-link:hover { background: var(--gx-page-bg); color: var(--gx-link); }
.menu-item.active, .campus-link.router-link-active, .copilot-trigger { background: var(--gx-wash); color: var(--gx-link); }
.menu-item:focus-visible { outline-offset: -2px; }
.userbox { flex: 0 0 66px; padding: 0 6px; gap: 10px; margin-top: 1px; border-top: 1px solid var(--gx-border); border-radius: 0; }
.userbox.active { color: var(--gx-link); }
.avatar {
  width: 36px; height: 36px; flex: none; border-radius: 50%; justify-content: center;
  background: var(--avatar-bg); color: var(--avatar-text); font-size: 14px; font-weight: 500;
}
.user-meta { display: grid; flex: 1; min-width: 0; gap: 2px; }
.user-meta b, .user-meta small, .crumbs strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.user-meta b, .crumbs strong { font-weight: 500; color: var(--gx-text-main); }
.user-meta small { font-size: 12px; color: var(--gx-text-sub); }
.compact .menu-item, .compact .brand-row, .compact .userbox { justify-content: center; padding: 0; }
.compact .menu-item { height: 40px; }
.compact section + section { margin-top: 6px; border-top: 1px solid var(--gx-border); padding-top: 6px; }
.topbar {
  flex: 0 0 68px; position: relative; padding: 0 26px; gap: 10px;
  background: var(--gx-surface); border-bottom: 1px solid var(--gx-border);
}
.crumbs { min-width: 0; gap: 12px; white-space: nowrap; color: var(--gx-text-sub); font-size: 13px; }
.crumbs strong { font-size: 14px; }
.crumbs .el-icon { font-size: 12px; }
.topbar-right { flex: none; margin-left: auto; gap: 8px; }
.tb-btn { flex: none; width: 34px; height: 36px; justify-content: center; padding: 0; font-size: 18px; }
.tb-btn :deep(.el-badge) { display: flex; }
.tb-btn :deep(.el-badge__content) { height: 15px; font-size: 10px; padding-inline: 4px; line-height: 13px; }
.campus-link, .copilot-trigger { white-space: nowrap; font-size: 13px; font-weight: 500; padding: 0 10px; height: 34px; gap: 7px; }
.campus-link .el-icon { font-size: 17px; }
.copilot-trigger { padding: 0 12px; }
.copilot-trigger:hover { background: var(--gx-cloud); }
.signout { color: var(--gx-text-sub); }
.signout:hover { color: var(--gx-danger); background: var(--gx-danger-bg); }
.main-area { --el-main-padding: 24px 32px 28px; min-width: 0; overscroll-behavior: contain; outline: 0; }
.route-content { display: flow-root; max-width: 1600px; margin-inline: auto; }
.route-content:has(.chat-space), .route-stage:has(.chat-space) { height: 100%; }
.backdrop-enter-active, .backdrop-leave-active { transition: opacity .12s; }
@media (prefers-reduced-motion: no-preference) {
  .route-stage { animation: content-in .16s ease-out; }
}
@keyframes content-in { from { opacity: .8; transform: translateY(2px); } }
.backdrop-enter-from, .backdrop-leave-to { opacity: 0; }
.route-loading { position: absolute; bottom: 0; left: 0; width: 100%; height: 2px; overflow: hidden; }
.route-loading::after { content: ''; display: block; height: 100%; width: 40%; background: var(--gx-primary); animation: route-loading .9s ease-in-out infinite; }
@keyframes route-loading { from { transform: translateX(-100%); } to { transform: translateX(250%); } }
.finder input { width: 100%; border: 1px solid var(--gx-border-strong); padding: 10px 12px; border-radius: 10px; font: inherit; }
.finder .results { margin-top: 12px; max-height: min(48dvh, 380px); overflow: auto; }
.finder button { display: flex; justify-content: space-between; width: 100%; border: none; border-radius: 8px; background: transparent; padding: 12px; color: var(--gx-text-main); }
.finder button:hover, .finder button:focus-visible { background: var(--gx-wash); color: var(--gx-link); }
.finder small, .background-hint { color: var(--gx-text-sub); }
.sidebar-backdrop { position: fixed; inset: 0; z-index: 20; background: rgb(17 30 67 / 42%); }
.sidebar.mobile {
  position: fixed; inset: 0 auto 0 0; z-index: 21; width: min(310px, 90vw);
  transform: translateX(0); transition: transform .18s ease, visibility 0s;
  padding-bottom: max(12px, env(safe-area-inset-bottom)); --nav-height: 44px;
}
.sidebar.mobile.hidden { visibility: hidden; transform: translateX(-100%); transition-delay: 0s, .18s; }
.bottom-nav {
  display: flex; flex-shrink: 0; background: var(--gx-surface); border-top: 1px solid var(--gx-border);
  padding: 6px 8px max(6px, env(safe-area-inset-bottom));
}
.bottom-nav a {
  flex: 1; min-width: 0; height: 56px; display: flex; align-items: center; justify-content: center; flex-direction: column;
  gap: 4px; font-size: 12px; font-weight: 500; color: var(--gx-text-sub);
}
.bottom-nav .el-icon { font-size: 21px; }
.bottom-nav a.active { color: var(--gx-primary); }
@media (max-width: 1200px) {
  .topbar { padding-inline: 14px; }
  .topbar-right { gap: 4px; }
  .crumbs > span, .crumbs .el-icon { display: none; }
  .main-area { --el-main-padding: 22px; }
}
@media (max-width: 900px) {
  .brand-row { height: 66px; flex-basis: 66px; }
  .topbar { flex-basis: 66px; gap: 6px; padding-inline: 10px 16px; }
  .crumbs strong { font-size: 17px; font-weight: 650; }
  .fullscreen, .signout, .campus-link { display: none; }
  .topbar .avatar { width: 30px; height: 30px; font-size: 12px; margin-left: 6px; }
  .main-area { --el-main-padding: 16px; }
}
@media (max-width: 620px) {
  .copilot-trigger span { display: none; }
  .copilot-trigger { height: 34px; width: 34px; justify-content: center; }
  .topbar-right { gap: 2px; }
}
@media (max-width: 400px) {
  .main-area { --el-main-padding: 14px; }
  .topbar-right .avatar { display: none; }
}
@media (prefers-reduced-motion: reduce) {
  .route-loading::after { animation: none; width: 100%; }
}
.notif-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-weight: 600;
  margin-bottom: 8px;
}

.notif-list {
  max-height: min(360px, calc(100dvh - 145px));
  overflow-y: auto;
}

.notif-status { margin: 8px 0; }
.notif-row { position: relative; }
.notice-link { position: absolute; right: 8px; bottom: 6px; }
.notif-item {
  color: var(--gx-text-main);
  display: block;
  width: 100%;
  border: 0;
  background: transparent;
  text-align: start;
  font: inherit;
  overflow-wrap: anywhere;
  padding: 8px;
  border-radius: 6px;
  cursor: pointer;
}

.notif-item:hover {
  background: var(--gx-page-bg);
}

.notif-item.unread .notif-title {
  display: block;
  font-weight: 600;
}

.notif-title {
  display: block;
  font-size: 13px;
  margin-bottom: 4px;
}

.notif-content {
  font-size: 12px;
  color: var(--gx-text-sub);
  line-height: 1.5;
  white-space: normal;
  word-break: break-word;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}



.notif-item[aria-expanded="true"] .notif-content { display: block; white-space: pre-wrap; }

.notif-time {
  padding-right: 108px;
  display: block;
  font-size: 11px;
  color: var(--gx-text-sub);
  margin-top: 2px;
}

.ai-bg-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 11px;
  border-radius: 6px;
  border: 1px solid var(--gx-border);
  background: var(--gx-wash);
  color: var(--gx-link);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
  transition: background-color 0.14s ease, border-color 0.14s ease;
}
.ai-bg-pill:hover { background: var(--gx-cloud); }
.ai-bg-pill:not(.running) {
  border-color: var(--gx-border);
  background: var(--gx-page-bg);
  color: var(--gx-text-main);
}
.bg-task-list { max-height: 320px; overflow-y: auto; display: flex; flex-direction: column; gap: 8px; }
.bg-task-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 6px;
  background: var(--gx-surface-subtle);
  border: 1px solid var(--gx-border);
}
.bg-task-main { flex: 1; min-width: 0; cursor: pointer; }
.bg-task-head { display: flex; align-items: center; gap: 6px; margin-bottom: 4px; }
.bg-task-title { font-size: 13px; font-weight: 500; color: var(--gx-text-main); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bg-task-detail { font-size: 12px; color: var(--gx-text-sub); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bg-task-actions { display: flex; align-items: center; gap: 4px; flex-shrink: 0; }

.task-count { display: none; }
@media (max-width: 1320px) {
  .task-summary { display: none; }
  .task-count { display: inline; }
  .ai-bg-pill { padding-inline: 8px; }
}
</style>
