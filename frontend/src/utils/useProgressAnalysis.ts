import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { currentSessionGeneration, isCurrentSession } from '@/api/session'
import { useAiTasksStore } from '@/stores/aiTasks'
import { useAiSuggestionsStore } from '@/stores/aiSuggestions'
import { useUserStore } from '@/stores/user'
import { aiEnabled, publicConfigLoaded } from '@/stores/app'

interface Subject {
  student_id: number
  student_name?: string
  cycle_id?: number
  updated_at?: string
  teacher_action?: { context?: string }
  current_stage?: string
  completed?: boolean
}

const REUSE_MS = 3 * 60_000

/** 只分析主动打开的学生。自动任务随当前视图取消，手动任务保留原有的跨页面能力。 */
export function useProgressAnalysis(subject: () => Subject | null | undefined, armed: () => boolean = () => true) {
  const tasks = useAiTasksStore()
  const preferences = useAiSuggestionsStore()
  const user = useUserStore()
  const generation = currentSessionGeneration()
  const visible = ref(!document.hidden)
  const waiting = ref(false)
  let timer: ReturnType<typeof setTimeout> | undefined
  let startedHere: number | undefined
  let nextAllowed = 0
  const enabled = computed(() => !!user.user?.id && aiEnabled.value)
  const automatic = computed(() => enabled.value && publicConfigLoaded.value && preferences.automatic && armed())
  // 详情提供 completed，精简名单只返回进度服务计算的阶段。两者均来自服务端。
  const completed = computed(() => {
    const row = subject()
    return row?.completed ?? (row?.current_stage === 'COMPLETED')
  })
  const key = computed(() => {
    const row = subject()
    return row && [user.user?.id, row.student_id, row.cycle_id, row.updated_at, row.current_stage, row.completed, row.teacher_action?.context].join('|')
  })

  const currentTask = computed(() => {
    const row = subject()
    if (!row || !enabled.value) return
    const task = tasks.progressTasks[row.student_id]
    const snapshot = task?.data?.rule_snapshot || task?.snapshot
    if (row.cycle_id && snapshot?.cycle_id && row.cycle_id !== snapshot.cycle_id) return
    return task
  })
  // 重新打开时若阶段已变化，等待新结果期间也不能短暂显示上一轮建议。
  const stale = shallowRef<unknown>(null)
  const analysis = computed(() => {
    const data = currentTask.value?.data
    return data && data !== stale.value ? data : null
  })
  const busy = computed(() => currentTask.value?.streaming === true)
  const analysisTime = computed(() => analysis.value ? (currentTask.value?.time || '') : '')
  const suggestedReminder = computed(() => {
    const text = analysis.value?.recommended_reminder
    return !analysis.value?.degraded && typeof text === 'string' ? text.trim() : ''
  })

  function fresh() {
    const row = subject()
    const task = currentTask.value
    if (!row || !task?.data || Date.now() - task.finishedAt >= REUSE_MS) return false
    const snapshot = task.data.rule_snapshot
    if (row.current_stage && row.current_stage !== snapshot?.current_stage) return false
    if (completed.value !== !!snapshot?.completed) return false
    const context = row.teacher_action?.context
    if (context) return context === task.data.teacher_action?.context
    return !row.updated_at || row.updated_at.slice(0, 19) === task.data.rule_snapshot?.updated_at
  }

  function clearWait() {
    clearTimeout(timer)
    waiting.value = false
  }
  function releaseAutomatic() {
    clearWait()
    const id = startedHere
    startedHere = undefined
    if (id && tasks.progressTasks[id]?.automatic) tasks.stopProgressStream(id)
  }
  function run(auto = false) {
    clearWait()
    const row = subject()
    if (!row || !enabled.value || !isCurrentSession(generation) || tasks.progressTasks[row.student_id]?.streaming) return
    if (auto) {
      if (!automatic.value || completed.value || !visible.value || fresh()) return
      startedHere = row.student_id
      nextAllowed = Date.now() + 3500
    }
    tasks.startProgressStream(row.student_id, row.student_name, auto)
  }
  function stop() {
    clearWait()
    const id = subject()?.student_id
    if (id) tasks.stopProgressStream(id)
  }
  function schedule() {
    clearTimeout(timer)
    if (!waiting.value || !visible.value) return
    const expected = key.value
    timer = setTimeout(() => {
      if (expected === key.value) run(true)
    }, Math.max(1200, nextAllowed - Date.now()))
  }
  watch([key, automatic], () => {
    releaseAutomatic()
    const reusable = fresh()
    stale.value = reusable ? null : currentTask.value?.data
    if (!key.value || !automatic.value || completed.value || busy.value || reusable) return
    waiting.value = true
    schedule()
  }, { immediate: true, flush: 'sync' })
  function visibilityChanged() {
    visible.value = !document.hidden
    schedule()
  }
  document.addEventListener('visibilitychange', visibilityChanged)
  onScopeDispose(() => {
    document.removeEventListener('visibilitychange', visibilityChanged)
    releaseAutomatic()
  })

  return { currentTask, analysis, busy, analysisTime, waiting, completed, enabled, preferences, suggestedReminder,
    run: () => run(false), stop }
}
