<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter, type RouteLocationNormalized } from 'vue-router'
import { Loading } from '@element-plus/icons-vue'
import { useUserStore } from '@/stores/user'
import { useAiTasksStore, type BackgroundTaskItem } from '@/stores/aiTasks'
import { aiEnabled, loadPublicConfig, schoolName, systemName, workflowRevision } from '@/stores/app'
import { notificationApi } from '@/api/common'
import { prefetchRoute, prefetchRoleRoutes } from '@/router'
import { isWorkflowNoticePath } from '@/utils/useReviewTarget'
import { useMainScroll } from './useMainScroll'
import AiCopilotDrawer from '@/components/AiCopilotDrawer.vue'

const copilotOpen = ref(false)
function onGlobalKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape') noticePanel.value?.hide()
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    if (!aiEnabled.value) return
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

const isStudent = computed(() => userStore.role === 'STUDENT')
const sidebarWidth = computed(() => isStudent.value ? '220px' : '264px')
const ROLE_CN: Record<string, string> = { ADMIN: '管理员', TEACHER: '教师', STUDENT: '学生' }

/* ---------- 侧栏填充风格图标(与设计图一致的实底图标) ---------- */
const ICONS: Record<string, string> = {
  home: '<path d="M11.4 2.9a.9.9 0 0 1 1.2 0l9 7.6c.4.4.5 1 .1 1.4-.3.4-.9.4-1.3.1l-.7-.6V20a1 1 0 0 1-1 1h-4.6a1 1 0 0 1-1-1v-5.1h-2.2V20a1 1 0 0 1-1 1H5.3a1 1 0 0 1-1-1v-8.6l-.7.6c-.4.3-1 .3-1.3-.1-.4-.4-.3-1 .1-1.4l9-7.6z"/>',
  chart: '<path d="M3.5 20.2a1 1 0 0 1 1-1h15a1 1 0 1 1 0 2h-15a1 1 0 0 1-1-1zM5.2 10.4h2.6a1 1 0 0 1 1 1v6H4.2v-6a1 1 0 0 1 1-1zM10.7 3.7h2.6a1 1 0 0 1 1 1v12.7H9.7V4.7a1 1 0 0 1 1-1zM16.2 7.4h2.6a1 1 0 0 1 1 1v9H15.2v-9a1 1 0 0 1 1-1z"/>',
  cap: '<path d="M12 2.7 1.6 7.9a.9.9 0 0 0 0 1.6l2 1v4.3a1 1 0 1 0 2 0v-3.3l1.6.8v3.9c0 1.7 2.6 3.1 4.8 3.1s4.8-1.4 4.8-3.1v-3.9l4.6-2.3a.9.9 0 0 0 0-1.6L12 2.7z"/><path d="M18.3 12.2a.85.85 0 0 1 .85.85v2.6a.85.85 0 0 1-1.7 0V13a.85.85 0 0 1 .85-.8z"/>',
  horn: '<path d="M20.5 4.6c0-.9-1-1.5-1.8-1L8.9 8.2H5.2A2.7 2.7 0 0 0 2.5 11v2.3a2.7 2.7 0 0 0 2.7 2.7h.9l1.1 4.4a1 1 0 0 0 1 .7h1a1 1 0 0 0 .96-1.24L9.4 16l9.3 4.7c.8.4 1.8-.1 1.8-1V4.6z"/>',
  userbox: '<path fill-rule="evenodd" d="M5.5 2.5h13a3 3 0 0 1 3 3v13a3 3 0 0 1-3 3h-13a3 3 0 0 1-3-3v-13a3 3 0 0 1 3-3zm6.5 6.2a2.6 2.6 0 1 0 0-5.2 2.6 2.6 0 0 0 0 5.2zm-5.2 7.5h10.4a.9.9 0 0 0 .9-1c-.4-2.8-3.1-4.6-6.1-4.6s-5.7 1.8-6.1 4.6a.9.9 0 0 0 .9 1z"/>',
  gear: '<path d="M19.14 12.94c.04-.3.06-.61.06-.94 0-.32-.02-.64-.07-.94l2.03-1.58a.49.49 0 0 0 .12-.61l-1.92-3.32a.49.49 0 0 0-.59-.22l-2.39.96c-.5-.38-1.03-.7-1.62-.94l-.36-2.54a.48.49 0 0 0-.48-.41h-3.84c-.24 0-.43.17-.47.41l-.36 2.54c-.59.24-1.13.57-1.62.94l-2.39-.96a.49.49 0 0 0-.59.22L2.65 8.87c-.12.22-.07.47.12.61l2.03 1.58c-.05.3-.07.63-.07.94s.02.64.07.94l-2.03 1.58a.5.5 0 0 0-.12.62l1.9 3.31c.12.22.38.31.6.22l2.39-.96c.5.38 1.03.7 1.62.94l.36 2.54c.04.24.23.42.47.42h3.84c.24 0 .44-.18.47-.42l.36-2.54c.59-.24 1.13-.56 1.62-.94l2.39.96c.22.09.48 0 .6-.22l1.92-3.32a.5.5 0 0 0-.12-.62l-2.06-1.56zM12 15.68a3.68 3.68 0 1 1 0-7.36 3.68 3.68 0 0 1 0 7.36z"/>',
  doc: '<path d="M6.5 2h7.1l5.9 5.9V20a2 2 0 0 1-2 2H6.5a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2zm6.6 1.8V9h5.2L13.1 3.8zM7.8 12.2h8.4a1 1 0 1 1 0 2H7.8a1 1 0 1 1 0-2zm0 4h8.4a1 1 0 1 1 0 2H7.8a1 1 0 1 1 0-2z"/>',
  spark: '<path d="M12 2.5l1.9 5.2 5.2 1.9-5.2 1.9L12 16.7l-1.9-5.2-5.2-1.9 5.2-1.9L12 2.5zM18.5 15l.9 2.4 2.4.9-2.4.9-.9 2.4-.9-2.4-2.4-.9 2.4-.9.9-2.4z"/>',
}

/* ---------- 菜单数据: 管理员结构与设计图严格一致 ---------- */
interface MenuLeaf {
  title: string
  path: string
  query?: Record<string, string>
}
interface MenuNode {
  title: string
  icon: string
  path?: string
  query?: Record<string, string>
  chevron?: boolean
  section?: string
  children?: MenuLeaf[]
}

/**
 * 关闭 AI 后要隐藏的入口: 只收录"点进去就会真正调模型"的页面。
 * 「答辩报告」(/student/ai-report)读的是历史记录、「AI 调用日志」是运维审计,
 * 关掉 AI 后仍应有据可查, 所以不在这张表里。
 */
const AI_ONLY_PATHS = new Set([
  '/admin/ai-assistant',
  '/teacher/ai-progress',
  '/teacher/ai-assistant',
  '/student/ai-defense',
  '/student/ai-knowledge',
  '/student/ai-chat',
])

/** 系统设置里关掉 AI 时, 把菜单里的 AI 入口收敛掉, 避免"看得见、点进去 40300"。 */
function withoutAiEntries(nodes: MenuNode[]): MenuNode[] {
  if (aiEnabled.value) return nodes
  return nodes
    .map((node) => (node.children
      ? { ...node, children: node.children.filter((leaf) => !AI_ONLY_PATHS.has(leaf.path)) }
      : node))
    .filter((node) => !node.path || !AI_ONLY_PATHS.has(node.path))
    .filter((node) => !node.children || node.children.length > 0)
}

const menus = computed<MenuNode[]>(() => {
  if (userStore.role === 'ADMIN') {
    return withoutAiEntries([
      { title: '系统首页', icon: 'home', path: '/admin/home', section: '总览' },
      { title: '数据统计', icon: 'chart', path: '/admin/statistics' },
      {
        title: '毕业设计管理',
        icon: 'cap',
        section: '教务核心',
        children: [
          { title: '题目信息', path: '/admin/topics' },
          { title: '选题审核', path: '/admin/selections' },
          { title: '开题报告', path: '/admin/opening' },
          { title: '中期答辩', path: '/admin/midterm' },
          { title: '终期材料', path: '/admin/final' },
          { title: '毕业材料', path: '/admin/materials' },
          { title: '毕设进度', path: '/admin/progress' },
          { title: '成果归档', path: '/admin/archive' },
        ],
      },
      {
        title: '答辩与成绩',
        icon: 'chart',
        children: [
          { title: '答辩排期', path: '/admin/defense-schedule' },
          { title: '成绩复核', path: '/admin/score-review' },
          { title: '优秀论文评选', path: '/admin/excellence' },
          { title: '优秀毕设展馆', path: '/excellence-showcase' },
        ],
      },
      { title: '公告管理', icon: 'horn', path: '/admin/announcements' },
      { title: '用户管理', icon: 'userbox', children: [
        { title: '管理员信息', path: '/admin/users', query: { role: 'ADMIN' } },
        { title: '教师信息', path: '/admin/users', query: { role: 'TEACHER' } },
        { title: '学生信息', path: '/admin/users', query: { role: 'STUDENT' } },
      ] },
      { title: 'Super-Agent 助手', icon: 'spark', path: '/admin/ai-assistant', section: 'AI 与运维' },
      { title: 'Prompt 配置', icon: 'doc', path: '/admin/prompts' },
      { title: 'AI 调用日志', icon: 'chart', path: '/admin/ai-logs' },
      { title: '系统设置', icon: 'gear', path: '/admin/settings', section: '系统配置' },
      { title: '学年配置', icon: 'gear', path: '/admin/academic-schedule' },
      { title: '操作日志', icon: 'doc', path: '/admin/logs' },
      { title: '个人中心', icon: 'userbox', path: '/profile' },
    ])
  }
  if (userStore.role === 'TEACHER') {
    return withoutAiEntries([
      { title: '导师工作台', icon: 'home', path: '/teacher/home', section: '工作台' },
      { title: '学生全流程进度', icon: 'userbox', path: '/teacher/students' },
      { title: '过程指导记录', icon: 'doc', path: '/teacher/guidance' },
      { title: '指导任务', icon: 'doc', path: '/teacher/tasks' },
      { title: '1. 我的题目', icon: 'doc', path: '/teacher/topics', section: '阶段审核' },
      { title: '2. 选题审核', icon: 'userbox', path: '/teacher/selections' },
      { title: '任务书下发', icon: 'doc', path: '/teacher/task-books' },
      { title: '3. 开题审核', icon: 'doc', path: '/teacher/opening' },
      { title: '4. 中期审核', icon: 'doc', path: '/teacher/midterm' },
      { title: '5. 终期审核', icon: 'doc', path: '/teacher/final' },
      { title: '6. 毕业材料审核', icon: 'doc', path: '/teacher/materials' },
      { title: '7. 评阅与答辩', icon: 'userbox', path: '/teacher/review-workbench' },
      { title: 'AI 进度分析', icon: 'spark', path: '/teacher/ai-progress', section: 'AI 辅助' },
      { title: '智能指导助手', icon: 'spark', path: '/teacher/ai-assistant' },
      { title: '公告信息', icon: 'horn', path: '/announcements', section: '其他' },
      { title: '优秀毕设展馆', icon: 'cap', path: '/excellence-showcase' },
      { title: '个人中心', icon: 'userbox', path: '/profile' },
    ])
  }
  return withoutAiEntries([
    { title: '工作台首页', icon: 'home', path: '/student/home', section: '我的毕业设计' },
    { title: '全流程进度', icon: 'chart', path: '/student/progress' },
    { title: '过程指导周报', icon: 'doc', path: '/student/guidance' },
    { title: '我的任务', icon: 'doc', path: '/student/my-tasks' },
    { title: '1. 题目中心', icon: 'doc', path: '/student/topics', section: '毕业主线 (1→7)' },
    { title: '我的选题', icon: 'doc', path: '/student/selection' },
    { title: '任务书签收', icon: 'doc', path: '/student/task-book' },
    { title: '2. 开题报告', icon: 'doc', path: '/student/opening' },
    { title: '3. 中期检查', icon: 'doc', path: '/student/midterm' },
    { title: '4. 终期材料', icon: 'doc', path: '/student/final' },
    { title: '5. 毕业材料', icon: 'doc', path: '/student/material' },
    { title: '6. 正式答辩', icon: 'userbox', path: '/student/my-defense' },
    { title: '7. 成果归档', icon: 'cap', path: '/student/my-archive' },
    { title: '知识问答', icon: 'spark', path: '/student/ai-chat', section: 'AI 辅助工具' },
    { title: 'AI 知识准备', icon: 'spark', path: '/student/ai-knowledge' },
    { title: '模拟答辩练习', icon: 'spark', path: '/student/ai-defense' },
    { title: '答辩报告', icon: 'doc', path: '/student/ai-report' },
    { title: '公告信息', icon: 'horn', path: '/announcements', section: '系统' },
    { title: '优秀毕设展馆', icon: 'cap', path: '/excellence-showcase' },
    { title: '个人中心', icon: 'userbox', path: '/profile' },
  ])
})

/* ---------- 展开/折叠 ---------- */
const mobileQuery = window.matchMedia('(max-width: 900px)')
const isNarrow = ref(mobileQuery.matches)
const collapsed = ref(isNarrow.value)
const compact = computed(() => collapsed.value && !isNarrow.value)
const expanded = ref<Set<string>>(new Set())
function syncViewport() {
  isNarrow.value = mobileQuery.matches
  collapsed.value = isNarrow.value
}

function isLeafActive(leaf: MenuLeaf) {
  if (route.path !== leaf.path) return false
  if (leaf.query?.role) return route.query.role === leaf.query.role
  return !route.query.role
}

function containingGroup(node: MenuNode) {
  return node.children?.some(isLeafActive)
}

/* 顶层直链项需同时匹配 path 与 query（管理员/教师/学生信息共用一个路由） */
function isExactActive(node: MenuNode) {
  if (route.path !== node.path) return false
  const want = node.query?.role
  return want ? route.query.role === want : !route.query.role
}

// 首次加载展开所有分组(与设计图一致); 之后仅保证包含当前页面的分组展开
let menusInitialized = false
watch(
  () => route.path,
  () => {
    if (!menusInitialized) {
      menusInitialized = true
      for (const node of menus.value) {
        if (node.children) expanded.value.add(node.title)
      }
    }
    for (const node of menus.value) {
      if (node.children && containingGroup(node)) expanded.value.add(node.title)
    }
  },
  { immediate: true },
)

function toggleGroup(node: MenuNode) {
  if (collapsed.value) {
    collapsed.value = false
    const next = new Set(expanded.value)
    next.add(node.title)
    expanded.value = next
    return
  }
  const next = new Set(expanded.value)
  next.has(node.title) ? next.delete(node.title) : next.add(node.title)
  expanded.value = next
}

function go(path: string, query?: Record<string, string>) {
  if (isNarrow.value) collapsed.value = true
  router.push({ path, query })
}

const roleHomePath = computed(() =>
  userStore.role === 'ADMIN' ? '/admin/home' : userStore.role === 'TEACHER' ? '/teacher/home' : '/student/home',
)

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

/* ---------- 顶栏: 快捷功能跳转 ---------- */
const quickSearch = ref('')
interface QuickNavItem { value: string; group: string; path: string; query?: Record<string, string> }
const navEntries = computed<QuickNavItem[]>(() => {
  const out: QuickNavItem[] = []
  for (const node of menus.value) {
    if (node.path) {
      out.push({ value: node.title, group: '', path: node.path, query: node.query })
    } else if (node.children) {
      for (const leaf of node.children) {
        out.push({ value: leaf.title, group: node.title, path: leaf.path, query: leaf.query })
      }
    }
  }
  return out
})

function searchMenus(queryString: string, cb: (items: QuickNavItem[]) => void) {
  const kw = queryString.trim().toLowerCase()
  const matched = kw
    ? navEntries.value.filter((item) => item.value.toLowerCase().includes(kw) || item.group.toLowerCase().includes(kw))
    : navEntries.value.slice(0, 8)
  cb(matched)
}

function onQuickSelect(item: Record<string, any>) {
  if (item?.path) {
    go(item.path, item.query)
    quickSearch.value = ''
  }
}

/* ---------- 顶栏: 页面标题 ---------- */
const pageTitle = computed(() => {
  if (route.path === '/admin/users') {
    const r = String(route.query.role || '').toUpperCase()
    const n = r === 'ADMIN' ? '管理员信息管理' : r === 'TEACHER' ? '教师信息管理' : '学生信息管理'
    return `用户管理 / ${n}`
  }
  if (route.meta.title) return String(route.meta.title)
  for (const node of menus.value) {
    if (node.path === route.path) return node.title
    if (node.children) {
      const leaf = node.children.find(isLeafActive)
      if (leaf) return leaf.title
    }
  }
  if (route.path === '/announcements') return '系统公告'
  return systemName.value
})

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

function handleCommand(cmd: string) {
  if (cmd === 'profile') {
    router.push('/profile')
  } else if (cmd === 'logout') {
    userStore.logout()
    router.push('/login')
  }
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
  <el-container class="app-shell" :class="{ 'student-shell': isStudent, 'teacher-shell': userStore.role === 'TEACHER', 'admin-shell': userStore.role === 'ADMIN' }">
    <Transition name="backdrop">
      <div v-if="isNarrow && !collapsed" class="sidebar-backdrop" @click="collapsed = true" />
    </Transition>
    <!-- 深蓝侧栏 -->
    <el-aside id="app-sidebar" :width="compact ? '64px' : sidebarWidth" :inert="isNarrow && collapsed" class="sidebar" :class="{ 'sidebar-mobile': isNarrow, 'sidebar-mobile-closed': isNarrow && collapsed }">
      <div class="logo" @click="go(roleHomePath)">
        <span class="logo-badge">
          <svg class="logo-cap" viewBox="0 0 24 24" fill="none">
            <path d="M12 3 2 8l10 5 10-5-10-5z" fill="#fff" />
            <path d="M6.5 10.8v3.4c0 1.4 2.5 2.8 5.5 2.8s5.5-1.4 5.5-2.8v-3.4L12 13.6l-5.5-2.8z" fill="#fff" />
            <path d="M20.4 8.6v5.2" stroke="#fff" stroke-width="1.6" stroke-linecap="round" />
            <circle cx="20.4" cy="14.6" r="1.1" fill="#fff" />
          </svg>
        </span>
        <div v-if="!compact" class="logo-meta">
          <span class="logo-text" :title="schoolName ? `${systemName} · ${schoolName}` : systemName">{{ systemName }}</span>
          <span class="logo-role">{{ ROLE_CN[userStore.role] || '工作台' }}</span>
        </div>
      </div>
      <el-scrollbar>
        <div class="menu-wrap" :class="{ collapsed: compact }">
          <template v-for="node in menus" :key="node.title">
            <div v-if="node.section && !compact" class="menu-section">{{ node.section }}</div>
            <!-- 一级: 直接链接 -->
            <div
              v-if="!node.children"
              class="menu-item"
              :class="{ active: isExactActive(node) }"
              :title="compact ? node.title : undefined"
              @mouseenter="prefetchRoute(node.path)"
              @focus="prefetchRoute(node.path)"
              @click="go(node.path!, node.query)"
            >
              <svg class="m-icon" viewBox="0 0 24 24" fill="currentColor" v-html="ICONS[node.icon]" />
              <span v-if="!compact" class="m-label">{{ node.title }}</span>
            </div>
            <!-- 一级: 可展开分组 -->
            <template v-else>
              <div
                class="menu-item group-header"
                :class="{ 'has-active': containingGroup(node) && !compact }"
                :title="compact ? node.title : undefined"
                @click="toggleGroup(node)"
              >
                <svg class="m-icon" viewBox="0 0 24 24" fill="currentColor" v-html="ICONS[node.icon]" />
                <span v-if="!compact" class="m-label">{{ node.title }}</span>
                <svg
                  v-if="!compact"
                  class="m-arrow"
                  :class="{ open: expanded.has(node.title) }"
                  viewBox="0 0 12 12"
                >
                  <path d="M2.5 4.2 6 7.7l3.5-3.5" stroke="currentColor" stroke-width="1.6" fill="none" stroke-linecap="round" stroke-linejoin="round" />
                </svg>
              </div>
              <Transition name="submenu-fade">
                <div v-if="expanded.has(node.title) && !compact" class="sub-menu">
                  <div
                    v-for="leaf in node.children"
                    :key="leaf.title"
                    class="menu-sub-item"
                    :class="{ active: isLeafActive(leaf) }"
                    @mouseenter="prefetchRoute(leaf.path)"
                    @focus="prefetchRoute(leaf.path)"
                    @click="go(leaf.path, leaf.query)"
                  >
                    <svg class="sub-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><rect x="5" y="3" width="14" height="18" rx="2"/><path d="M8 7h8M8 11h8M8 15h6"/></svg><span class="sub-title">{{ leaf.title }}</span>
                  </div>
                </div>
              </Transition>
            </template>
          </template>
        </div>
      </el-scrollbar>
    </el-aside>

    <el-container>
      <!-- 顶部栏 -->
      <el-header class="topbar">
        <div class="topbar-left">
          <button type="button" class="tb-btn sidebar-toggle" aria-controls="app-sidebar" :aria-expanded="!collapsed"
            :aria-label="collapsed ? '展开导航' : '收起导航'" @click="collapsed = !collapsed">
            <el-icon :size="18">
              <Expand v-if="collapsed" />
              <Fold v-else />
            </el-icon>
          </button>
          <el-icon :size="17" class="home-icon"><HomeFilled /></el-icon>
          <span class="page-title">{{ pageTitle }}</span>
        </div>

        <div class="topbar-search">
          <el-autocomplete
            v-model="quickSearch"
            :fetch-suggestions="searchMenus"
            placeholder="快速跳转功能页面..."
            prefix-icon="Search"
            clearable
            @select="onQuickSelect"
          >
            <template #default="{ item }">
              <div class="quick-nav-option">
                <span>{{ item.value }}</span>
                <small v-if="item.group">{{ item.group }}</small>
              </div>
            </template>
          </el-autocomplete>
        </div>

        <div class="topbar-right">
          <button
            v-if="aiEnabled"
            type="button"
            class="copilot-trigger"
            title="打开 AI 流程副驾驶（Ctrl/Cmd + K）"
            @click="copilotOpen = true"
          >
            <svg viewBox="0 0 24 24" fill="currentColor" class="copilot-ic" v-html="ICONS.spark" />
            <span>AI 副驾驶</span>
            <kbd class="copilot-kbd">⌘K</kbd>
          </button>

          <el-popover
            v-if="aiTasks.backgroundTasks.length"
            placement="bottom-end"
            trigger="click"
            :width="340"
            popper-style="max-width: calc(100vw - 24px)"
          >
            <template #reference>
              <button type="button" class="ai-bg-pill" :class="{ running: aiTasks.runningCount > 0 }">
                <el-icon v-if="aiTasks.runningCount > 0" class="is-loading"><Loading /></el-icon>
                <span>{{ aiTasks.runningCount > 0 ? `AI 后台生成中 (${aiTasks.runningCount})` : 'AI 任务已完成' }}</span>
              </button>
            </template>
            <div class="notif-header">
              <span>后台 AI 流式任务</span>
              <small style="color: #909399">切换页面不会中断</small>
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
                  <el-icon :size="18"><Bell /></el-icon>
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

          <el-icon :size="17" class="tb-btn" @click="toggleFullscreen"><FullScreen /></el-icon>

          <el-dropdown @command="handleCommand">
            <span class="user-chip">
              <span class="user-avatar">
                {{ (userStore.user?.real_name || ROLE_CN[userStore.role] || '管').slice(0, 1) }}
              </span>
              <span class="user-name">{{ userStore.user?.real_name || ROLE_CN[userStore.role] || '管理员' }}</span>
              <el-icon :size="12" color="#94a3b8"><ArrowDown /></el-icon>
            </span>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="profile">个人中心</el-dropdown-item>
                <el-dropdown-item divided command="logout">退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
        <div v-if="routePending" class="route-loading" role="status" aria-label="正在打开页面" />
      </el-header>

      <el-main class="main-area" :style="route.meta.pageBg ? { background: String(route.meta.pageBg) } : undefined">
        <div ref="mainContent" class="route-content">
          <router-view v-slot="{ Component, route: viewRoute }">
            <Transition name="route-slide" mode="out-in">
              <div :key="viewRoute.path" class="route-stage">
                <component :is="Component" />
              </div>
            </Transition>
          </router-view>
        </div>
      </el-main>
    </el-container>
    <AiCopilotDrawer v-if="aiEnabled" v-model="copilotOpen" :page-title="pageTitle" />
  </el-container>
</template>

<style scoped>
.app-shell { height: 100dvh; min-width: 0; }
.copilot-trigger {
  display: inline-flex; align-items: center; gap: 6px; height: 32px; padding: 0 11px;
  border-radius: 8px; border: 1px solid #d7e5de; background: #f4faf7; color: #1b5e4a;
  font-size: 12.5px; font-weight: 500; cursor: pointer; transition: background .15s, border-color .15s;
}
.copilot-trigger:hover { background: #e6f4ec; border-color: #1b5e4a; }
.copilot-ic { width: 14px; height: 14px; flex: none; }
.copilot-kbd {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 10.5px;
  color: #52525b; background: #fff; border: 1px solid #d4d4cd; border-radius: 4px; padding: 0 4px; line-height: 1.5;
}
@media (max-width: 760px) { .copilot-kbd { display: none; } }
.app-shell > .el-container { min-width: 0; }
.sidebar-backdrop { position: fixed; inset: 0; z-index: 20; background: rgba(15, 33, 68, .42); }
.sidebar {
  background: #fbfbf9;
  border-right: 1px solid #e6e6e1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  flex-shrink: 0;
}
.sidebar-mobile {
  position: fixed; top: 0; bottom: 0; left: 0; z-index: 21;
  transform: translateX(0);
  transition: transform 180ms ease-out, visibility 0s;
}
.sidebar-mobile-closed {
  transform: translateX(-100%); visibility: hidden; pointer-events: none;
  transition: transform 180ms ease-in, visibility 0s 180ms;
}
.backdrop-enter-active, .backdrop-leave-active { transition: opacity 180ms; }
.backdrop-enter-from, .backdrop-leave-to { opacity: 0; }
.sidebar-toggle, .notification-button { display: inline-flex; padding: 4px; border: 0; background: transparent; }
.route-loading {
  position: absolute; inset: auto 0 0; height: 2px; overflow: hidden; pointer-events: none;
  background: #e6e6e1;
}
.route-loading::after {
  content: ''; display: block; width: 40%; height: 100%; background: #1b5e4a;
  animation: route-loading 1.1s ease-in-out infinite;
}
@keyframes route-loading { from { transform: translateX(-100%); } to { transform: translateX(250%); } }
@media (prefers-reduced-motion: reduce) {
  .sidebar-mobile, .sidebar-mobile-closed, .backdrop-enter-active, .backdrop-leave-active { transition: none; }
  .route-loading::after { animation: none; width: 100%; }
}

.logo {
  height: 56px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 16px;
  border-bottom: 1px solid #ededeb;
  flex-shrink: 0;
  cursor: pointer;
}

.logo-badge {
  width: 30px;
  height: 30px;
  border-radius: 7px;
  background: #18181b;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.logo-cap {
  width: 17px;
  height: 17px;
  flex-shrink: 0;
}

.logo-meta {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 0;
}

.logo-text {
  color: #18181b;
  font-size: 14px;
  font-weight: 600;
  letter-spacing: -0.015em;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.logo-role {
  color: #71717a;
  font-size: 11px;
  font-weight: 500;
}

.menu-wrap {
  padding: 10px 10px 24px;
}

.menu-wrap.collapsed {
  padding: 10px 8px 24px;
}

.menu-section {
  padding: 14px 10px 5px;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.04em;
  color: #a1a1aa;
  user-select: none;
}

.menu-section:first-child {
  padding-top: 4px;
}

.menu-item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  height: 36px;
  padding: 0 10px;
  border-radius: 6px;
  color: #52525b;
  cursor: pointer;
  font-size: 13.5px;
  font-weight: 500;
  margin-bottom: 2px;
  transition: background-color 0.14s ease, color 0.14s ease;
}

.menu-wrap.collapsed .menu-item {
  justify-content: center;
  padding: 0;
}

.menu-item:hover {
  background: #f1f1ec;
  color: #18181b;
}

.menu-item.active {
  background: #ecece6;
  color: #18181b;
  font-weight: 600;
}

.menu-item.active::before {
  content: '';
  position: absolute;
  left: 0;
  top: 7px;
  bottom: 7px;
  width: 2.5px;
  border-radius: 0 2px 2px 0;
  background: #1b5e4a;
}

.menu-item.active .m-icon {
  color: #1b5e4a;
}

.m-icon {
  width: 16px;
  height: 16px;
  flex-shrink: 0;
  opacity: 0.85;
}

.m-label {
  flex: 1;
  white-space: nowrap;
}

.m-arrow {
  width: 12px;
  height: 12px;
  color: #7c8aa5;
  transform: rotate(0deg);
  transition: transform 0.2s;
}

.m-arrow.open {
  transform: rotate(180deg);
}

.menu-item.active .m-arrow {
  color: rgba(255, 255, 255, 0.85);
}

.sub-menu {
  margin-bottom: 4px;
}

.menu-sub-item {
  height: 34px;
  display: flex;
  align-items: center;
  padding: 0 10px 0 30px;
  border-radius: 6px;
  color: #71717a;
  font-size: 13px;
  cursor: pointer;
  margin-bottom: 2px;
  transition: background-color 0.14s ease, color 0.14s ease;
}

.menu-sub-item:hover {
  color: #18181b;
  background: #f1f1ec;
}

.menu-sub-item.active {
  background: #ecece6;
  color: #1b5e4a;
  font-weight: 600;
}

/* ---------- 顶栏 ---------- */
.topbar {
  position: relative;
  height: 56px;
  padding: 0 22px;
  background: #ffffff;
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid #e6e6e1;
  gap: 16px;
}

.topbar-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  flex: 1 1 auto;
}

.tb-btn {
  cursor: pointer;
  color: #71717a;
  width: 32px;
  height: 32px;
  border-radius: 6px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  transition: background-color 0.14s ease, color 0.14s ease;
}

.tb-btn:hover {
  color: #18181b;
  background: #f3f3ef;
}

.home-icon {
  color: #71717a;
}

.page-title {
  font-size: 15px;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: #18181b;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.topbar-search {
  flex: 0 1 260px;
  min-width: 180px;
  display: flex;
  justify-content: center;
}

.topbar-search :deep(.el-autocomplete),
.topbar-search :deep(.el-input) {
  width: 100%;
  max-width: 260px;
}

.topbar-search :deep(.el-input__wrapper) {
  border-radius: 6px !important;
  background: #f6f6f3;
  box-shadow: 0 0 0 1px #e6e6e1 inset;
  height: 32px;
}

.topbar-search :deep(.el-input__wrapper.is-focus) {
  background: #ffffff;
  box-shadow: 0 0 0 1px #18181b inset !important;
}

.topbar-right {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-shrink: 0;
  justify-content: flex-end;
}

.user-chip {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 3px 9px 3px 4px;
  border-radius: 7px;
  cursor: pointer;
  outline: none;
  transition: background-color 0.14s ease;
}

.user-chip:hover {
  background: #f3f3ef;
}

.user-avatar {
  width: 28px;
  height: 28px;
  border-radius: 6px;
  background: #ecece6;
  border: 1px solid #dcdcd5;
  color: #18181b;
  font-size: 12.5px;
  font-weight: 600;
  display: flex;
  align-items: center;
  justify-content: center;
}

.user-name {
  font-size: 13.5px;
  font-weight: 500;
  color: #18181b;
}

.route-content { display: flow-root; }
.route-slide-enter-active {
  will-change: opacity, transform;
  transition: opacity 180ms cubic-bezier(0.22, 1, 0.36, 1), transform 200ms cubic-bezier(0.22, 1, 0.36, 1);
}
.route-slide-leave-active {
  will-change: opacity, transform;
  transition: opacity 105ms cubic-bezier(0.4, 0, 1, 1), transform 105ms cubic-bezier(0.4, 0, 1, 1);
}
.route-slide-enter-from {
  opacity: 0;
  transform: translateY(6px);
}
.route-slide-leave-to {
  opacity: 0;
  transform: translateY(-3px);
}
.submenu-fade-enter-active {
  transition: opacity 160ms ease-out, transform 160ms cubic-bezier(0.22, 1, 0.36, 1);
}
.submenu-fade-leave-active {
  transition: opacity 110ms ease-in, transform 110ms ease-in;
}
.submenu-fade-enter-from,
.submenu-fade-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}
@media (prefers-reduced-motion: reduce) {
  .route-slide-enter-active,
  .route-slide-leave-active,
  .submenu-fade-enter-active,
  .submenu-fade-leave-active {
    transition: none;
  }
}
.main-area {
  padding: 22px 26px;
  overflow-y: auto;
  min-width: 0;
  scroll-behavior: smooth;
}
@media (max-width: 1100px) {
  .topbar-search { display: none; }
  .topbar-right { gap: 14px; }
}
@media (max-width: 600px) {
  .topbar { padding: 0 14px; gap: 10px; }
  .topbar-left { gap: 8px; }
  .home-icon, .user-name { display: none; }
  .topbar-right { gap: 12px; }
  .main-area { padding: 12px; }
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
  background: #f3f3ef;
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
  color: #606266;
  line-height: 1.5;
  white-space: normal;
  word-break: break-word;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.quick-nav-option {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.quick-nav-option small {
  color: #909399;
  font-size: 11px;
}

.notif-item[aria-expanded="true"] .notif-content { display: block; white-space: pre-wrap; }

.notif-time {
  display: block;
  font-size: 11px;
  color: #c0c4cc;
  margin-top: 2px;
}

.ai-bg-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 11px;
  border-radius: 6px;
  border: 1px solid #cfe3d9;
  background: #edf5f1;
  color: #1b5e4a;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
  transition: background-color 0.14s ease, border-color 0.14s ease;
}
.ai-bg-pill:hover { background: #e1efe8; }
.ai-bg-pill:not(.running) {
  border-color: #dcdcd6;
  background: #f6f6f3;
  color: #18181b;
}
.bg-task-list { max-height: 320px; overflow-y: auto; display: flex; flex-direction: column; gap: 8px; }
.bg-task-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 6px;
  background: #fafaf8;
  border: 1px solid #e6e6e1;
}
.bg-task-main { flex: 1; min-width: 0; cursor: pointer; }
.bg-task-head { display: flex; align-items: center; gap: 6px; margin-bottom: 4px; }
.bg-task-title { font-size: 13px; font-weight: 500; color: #18181b; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bg-task-detail { font-size: 12px; color: #71717a; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bg-task-actions { display: flex; align-items: center; gap: 4px; flex-shrink: 0; }

.student-shell .sidebar { background: #fbfbf9; }
.student-shell .home-icon { display: none; }
.student-shell .main-area { background: #f6f6f3; padding: 24px 28px; }
.student-shell .topbar-search { justify-content: flex-end; }
.student-shell .topbar-search :deep(.el-input) { width: 250px; }
@media (max-width: 700px) { .student-shell .main-area { padding: 14px; } }
.sub-icon { width: 14px; height: 14px; margin-right: 9px; flex-shrink: 0; opacity: 0.65; }
</style>
