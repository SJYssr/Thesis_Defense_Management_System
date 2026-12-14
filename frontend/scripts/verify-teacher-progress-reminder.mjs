// Run with Node >=22.18. Exercise the actual teacher view handlers with local API stubs.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { stripTypeScriptTypes } from 'node:module'
import { runInNewContext } from 'node:vm'
import { createPinia, defineStore } from 'pinia'
import { computed, nextTick, reactive, ref, shallowRef, watch } from 'vue'

const source = readFileSync(new URL('../src/views/teacher/AiProgress.vue', import.meta.url), 'utf8')
const setup = source.match(/<script setup lang="ts">([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, '')
const requests = []
const sends = []
const notifications = []
const studentA = { student_id: 101, student_name: '学生甲' }
const studentB = { student_id: 102, student_name: '学生乙' }

// 运行项目的 Pinia store 和 SSE 解析；仅把网络读写换为可按指定顺序到达的浏览器响应。
const storeSource = readFileSync(new URL('../src/stores/aiTasks.ts', import.meta.url), 'utf8')
const storeSetup = stripTypeScriptTypes(storeSource).replace(/^import .*$/gm, '').replace(/^export /gm, '')
const createTaskStore = runInNewContext(storeSetup + ';useAiTasksStore', {
  computed, ref, reactive, defineStore, AbortController, TextDecoder, clearTimeout, setTimeout,
  ElNotification: notification => notifications.push(notification),
  authorizedFetch: (url, options) => {
    const studentId = Number(url.match(/student\/(\d+)\//)[1])
    const body = new ReadableStream({
      start(controller) {
        requests.push({
          studentId, signal: options.signal,
          event(name, data) {
            controller.enqueue(new TextEncoder().encode(`event: ${name}\ndata: ${JSON.stringify(data)}\n\n`))
          },
          close() { controller.close() },
        })
      },
    })
    return Promise.resolve(new Response(body))
  },
})
const pinia = createPinia()
const store = createTaskStore(pinia)
store.syncOwner(1)
store.setCurrentRoute('/teacher/ai-progress')
const analysisSource = readFileSync(new URL('../src/utils/useProgressAnalysis.ts', import.meta.url), 'utf8')
const analysisSetup = stripTypeScriptTypes(analysisSource).replace(/^import .*$/gm, '').replace(/^export /gm, '')
const preferences = reactive({ automatic: true })
const config = ref(true)
const enabled = ref(true)
const disposals = []
const calls = new Map()
const listeners = new Set()
let timerId = 0
let generation = 1
const document = { hidden: false, addEventListener: (_, fn) => listeners.add(fn), removeEventListener: (_, fn) => listeners.delete(fn) }
const useProgressAnalysis = runInNewContext(analysisSetup + ';useProgressAnalysis', {
  computed, ref, shallowRef, watch, document, onScopeDispose: fn => disposals.push(fn),
  useUserStore: () => ({ user: { id: 1 } }), useAiTasksStore: () => store, useAiSuggestionsStore: () => preferences,
  publicConfigLoaded: config, aiEnabled: enabled, currentSessionGeneration: () => generation, isCurrentSession: x => x === generation,
  setTimeout(fn, delay) { assert.ok(delay >= 1200); calls.set(++timerId, fn); return timerId },
  clearTimeout(key) { calls.delete(key) },
})
function fire() {
  for (const [key, fn] of calls) {
    calls.delete(key)
    fn()
  }
}
const dialogSource = readFileSync(new URL('../src/components/ProgressReminderDialog.vue', import.meta.url), 'utf8')
const dialogSetup = dialogSource.match(/<script setup lang="ts">([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, '')
let liveAction = { context: 'current', can_remind: true, reminder: '按计划推进' }
const dialog = runInNewContext(stripTypeScriptTypes(dialogSetup) +
  ';({ open, visible, target, form, sendReminder, outdated, loading, action })', {
  ref, computed, watch, reactive, onBeforeUnmount() {}, defineExpose() {}, currentSessionGeneration: () => 1,
  progressApi: {
    teacherStudentDetail: async id => ({ data: { student_id: id, teacher_action: liveAction } }),
    sendReminder: (studentId, payload) => new Promise((resolve, reject) => sends.push({ studentId, payload, resolve, reject })),
  },
  ElMessage: { success: () => {} },
})
const view = runInNewContext(stripTypeScriptTypes(setup) + `
  ;({ students, selectedId, analyse, stopAnalyse, analysis, analysisTime, busy, suggestedReminder,
     useSuggestion, remind, reminder, chosen, completed })
`, {
  ref, computed, watch, reactive, nextTick, usePageCharts: () => () => {}, onMounted() {}, onBeforeUnmount() {},
  workflowRevision: ref(0),
  useAiTasksStore: () => store, useProgressAnalysis,
})
view.reminder.value = { open: dialog.open }
view.students.value = [studentA, studentB]

function start(studentId) {
  const count = requests.length
  view.analyse(studentId)
  assert.equal(requests.length, count + 1)
  assert.equal(requests[count].studentId, studentId)
  return requests[count]
}

function finish(request, reminder, extra = {}) {
  request.event('result', { summary: reminder, suggestions: ['模拟建议'], recommended_reminder: reminder, ...extra })
  request.event('done', { status: 'SUCCESS' })
  request.close()
}

async function settle() {
  await new Promise(resolve => setImmediate(resolve))
  await nextTick()
}

finish(start(101), '甲的上一次建议')
await settle()
assert.ok(view.analysisTime.value)
assert.equal(view.suggestedReminder.value, '甲的上一次建议')
const failed = start(101)
assert.equal(view.suggestedReminder.value, '', '重跑时上一轮建议不得继续显示')
assert.equal(view.analysisTime.value, '')
failed.event('error', { message: '模拟重新分析失败' })
failed.event('done', { status: 'FAILED' })
failed.close()
await settle()
assert.ok(store.progressTasks[101].error)
await view.useSuggestion()
assert.equal(dialog.visible.value, false, '同一学生重试失败不能继续使用旧建议')

const lateA = start(101)
const freshB = start(102)
view.analyse(102)
assert.equal(requests.at(-1), freshB)
finish(lateA, '后台保存的甲建议')
await settle()
assert.equal(view.suggestedReminder.value, '')
assert.equal(view.busy.value, true, '甲的完成不能影响乙正在加载的界面')
finish(freshB, '仅发给学生乙')
await settle()
assert.equal(view.busy.value, false)
await view.useSuggestion()
assert.equal(dialog.target.value.student_id, 102)
assert.equal(dialog.form.content, '仅发给学生乙')

view.selectedId.value = 101
assert.equal(view.suggestedReminder.value, '后台保存的甲建议')
const sending = dialog.sendReminder()
await dialog.sendReminder()
view.remind(studentA)
assert.equal(sends.length, 1)
assert.equal(sends[0].studentId, 102, '切换选中学生不改变已打开草稿的收件人')
assert.equal(sends[0].payload.content, '仅发给学生乙')
assert.equal(dialog.target.value.student_id, 102)
sends[0].resolve()
await sending
assert.equal(dialog.visible.value, false)

assert.equal(sends[0].payload.expected_context, 'current')
await dialog.open(studentB, '旧进度下的建议', 'outdated')
assert.equal(dialog.form.content, '按计划推进', '不沿用过期分析中的话术')
dialog.form.content = '老师刚刚写的内容'
const concurrent = dialog.sendReminder()
liveAction = { context: 'submitted', can_remind: false, reminder: '' }
sends.at(-1).reject({ response: { data: { code: 40900 } } })
await concurrent
assert.equal(dialog.form.content, '老师刚刚写的内容')
assert.equal(dialog.outdated.value, true)
assert.equal(dialog.action.value.context, 'submitted')
await dialog.sendReminder()
assert.equal(sends.length, 2, '进度变化自动重读后不可自动重发')
dialog.visible.value = false
await dialog.open(studentB, '请再提交一次')
assert.equal(dialog.form.content, '', '已交待审不再填入催交建议')
dialog.visible.value = false
const stopped = start(101)
view.stopAnalyse()
assert.equal(stopped.signal.aborted, true)
const retry = start(101)
finish(retry, '停止后重试的新建议')
await settle()
finish(stopped, '已取消的旧建议')
await settle()
assert.equal(view.suggestedReminder.value, '停止后重试的新建议')

store.setCurrentRoute('/teacher/home')
const interrupted = start(102)
interrupted.event('snapshot', { rule_risk: 'NORMAL' })
interrupted.close()
await settle()
assert.ok(store.progressTasks[102].error)
assert.equal(notifications.length, 0, '未收到完整结果时不能通知分析成功')
finish(start(102), '切页后完成')
await settle()
assert.equal(notifications.length, 1, '离开页面后后台任务继续完成')
const oldOwner = start(101)
store.syncOwner(2)
finish(oldOwner, '已退出账号的建议')
await settle()
assert.equal(Object.keys(store.progressTasks).length, 0)
assert.equal(notifications.length, 1)
console.log('教师 AI 进度分析：真实 Pinia 与流式响应的切换、重试、停止、换账号和提醒收件人回归通过')

const detailSource = readFileSync(new URL('../src/views/teacher/StudentProgress.vue', import.meta.url), 'utf8')
const detailSetup = detailSource.match(/<script setup lang="ts">([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, '')
const paged = readFileSync(new URL('../src/utils/usePagedList.ts', import.meta.url), 'utf8')
const usePagedList = runInNewContext(stripTypeScriptTypes(paged).replace(/^import .*$/gm, '').replace(/^export /gm, '') +
  ';usePagedList', { ref, shallowRef, onScopeDispose() {}, AbortController })
const pages = []
const changes = ref(0)
const details = []
store.setCurrentRoute('/teacher/students')
const detailPage = runInNewContext(stripTypeScriptTypes(detailSetup) +
  ';({ openDetail, analyse, detail, detailVisible, analysis, analysing, query, counts, items, toggleQueue, onSearch, load })', {
  ref, computed, watch, reactive, onMounted() {}, onBeforeUnmount() {},
  progressApi: {
    teacherStudentDetail: () => new Promise(resolve => details.push(resolve)),
    teacherStudents: (params, signal) => new Promise(resolve => pages.push({ params, signal, resolve })),
  },
  workflowRevision: changes, usePagedList, useRoute: () => ({ query: {} }), clearTimeout, setTimeout,
  useProgressAnalysis, currentSessionGeneration: () => generation,
})
const initialPage = detailPage.load()
assert.equal(pages.length, 1)
assert.equal(pages[0].params.include_summary, true)
const filteredPage = detailPage.toggleQueue()
assert.equal(pages[1].params.awaiting_feedback, true)
assert.ok(pages[0].signal.aborted)
pages[1].resolve({ data: { items: [studentB], total: 1, summary: { awaiting: 1, all: 2 } } })
await filteredPage
pages[0].resolve({ data: { items: [studentA, studentB], total: 2, summary: { awaiting: 0, all: 2 } } })
await initialPage
assert.equal(detailPage.items.value.length, 1)
assert.equal(detailPage.counts.awaiting, 1, '过期响应不能改写待办人数')
changes.value++
await nextTick()
assert.equal(pages.length, 3)
assert.equal(pages[2].params.awaiting_feedback, true, '通知刷新保留筛选范围')
pages[2].resolve({ data: { items: [], total: 0, summary: { awaiting: 0, all: 2 } } })
await settle()
assert.equal(detailPage.items.value.length, 0)
const detailA = detailPage.openDetail(studentA)
const detailB = detailPage.openDetail(studentB)
details[1]({ data: studentB })
await detailB
details[0]({ data: studentA })
await detailA
assert.equal(detailPage.detail.value.student_id, 102)
detailPage.analyse()
const analysingB = requests.at(-1)
detailPage.detailVisible.value = false
const reopenA = detailPage.openDetail(studentA)
details[2]({ data: studentA })
await reopenA
detailPage.analyse()
const analysingA = requests.at(-1)
finish(analysingB, '乙的概览')
await settle()
assert.equal(detailPage.analysing.value, true)
assert.equal(detailPage.analysis.value, null)
finish(analysingA, '甲的概览')
await settle()
assert.equal(detailPage.analysis.value.summary, '甲的概览')
console.log('教师学生详情：连续选人、关闭重开和迟到分析回包回归通过')

detailPage.detailVisible.value = false
const openWith = async (student, context) => {
  const pending = detailPage.openDetail(student)
  details.at(-1)({ data: { ...student, teacher_action: { context } } })
  await pending
}
const initialCount = requests.length
config.value = false
await openWith(studentA, 'draft')
assert.equal(detailPage.analysis.value, null, '不得先显示旧流程的建议')
fire()
assert.equal(requests.length, initialCount, '公开配置未就绪不触发')
config.value = true
assert.equal(calls.size, 1)
document.hidden = true
listeners.forEach(fn => fn())
fire()
assert.equal(requests.length, initialCount, '后台标签页不启动')
document.hidden = false
listeners.forEach(fn => fn())
await openWith(studentB, 'pending')
fire()
assert.equal(requests.length, initialCount + 1)
const automaticB = requests.at(-1)
assert.equal(automaticB.studentId, 102)
detailPage.detailVisible.value = false
assert.equal(automaticB.signal.aborted, true)
finish(automaticB, '旧学生的迟到建议')
await settle()
assert.equal(detailPage.analysis.value, null)
await openWith(studentA, 'current')
fire()
const newest = requests.at(-1)
newest.event('delta', { characters: 82 })
finish(newest, '当前流程分析', { teacher_action: { context: 'current' }, rule_snapshot: { student_id: 101 } })
await settle()
assert.equal(detailPage.analysis.value.summary, '当前流程分析')
assert.equal(store.progressTasks[101].received, 82)
assert.ok(!('streamPreview' in store.progressTasks[101]))
await openWith(studentA, 'current')
fire()
assert.equal(requests.at(-1), newest, '短时重复打开相同进度复用结果')
await openWith(studentA, 'newer')
assert.equal(detailPage.analysis.value, null)
assert.equal(calls.size, 1)
preferences.automatic = false
fire()
assert.equal(requests.at(-1), newest)
detailPage.detailVisible.value = false
preferences.automatic = true
const graduate = { student_id: 103, student_name: '学生丙', current_stage: 'COMPLETED' }
view.students.value.push(graduate)
view.selectedId.value = 103
view.chosen.value = 103
assert.equal(calls.size, 0, '精简名单只含服务端阶段，已完成的学生也不自动分析')
assert.equal(view.completed.value, true)
const revisit = start(103)
finish(revisit, '', { rule_snapshot: { student_id: 103, current_stage: 'COMPLETED', completed: true } })
await settle()
assert.ok(view.analysis.value, '已完成的学生仍可手动复盘')
view.students.value[2].current_stage = 'MATERIAL'
assert.equal(view.analysis.value, null, '同一学生的阶段变化应使旧建议失效')
assert.equal(calls.size, 1, '流程重新开放时恢复自动提示')
view.students.value[2].current_stage = 'COMPLETED'
assert.equal(calls.size, 0, '等待期间完成归档必须取消尚未发出的请求')
view.selectedId.value = 102
assert.equal(calls.size, 0, '只恢复上次选中不自动触发')
view.chosen.value = 102
fire()
const chosenB = requests.at(-1)
assert.notEqual(chosenB, newest)
assert.equal(chosenB.studentId, 102, '主动选择学生自动触发')
preferences.automatic = false
assert.equal(chosenB.signal.aborted, true)
finish(chosenB, '暂停后的内容')
await settle()
view.analyse(102)
const manual = requests.at(-1)
view.selectedId.value = 101
assert.equal(manual.signal.aborted, false, '跨学生保留手动任务')
finish(manual, '错误对象', { rule_snapshot: { student_id: 101 } })
await settle()
assert.equal(store.progressTasks[102].data, null)
assert.ok(store.progressTasks[102].error)
enabled.value = false
preferences.automatic = true
await openWith(studentB, 'changed')
assert.equal(calls.size, 0, '全局关闭时不预热')
enabled.value = true
assert.equal(calls.size, 1)
generation++
fire()
assert.equal(requests.at(-1), manual, '迟到的定时任务不能借新账号发送')
disposals.forEach(fn => fn())
assert.equal(listeners.size, 0)
assert.equal(calls.size, 0)
console.log('教师流程提示通过：停留、消抖、触发范围、自动取消、暂停、复用、失效与会话隔离')

const rosterSource = readFileSync(new URL('../src/utils/progressRoster.ts', import.meta.url), 'utf8')
const rosterPages = []
const loadProgressRoster = runInNewContext(stripTypeScriptTypes(rosterSource).replace(/^import .*$/gm, '').replace(/^export /gm, '') +
  ';loadProgressRoster', {
    progressApi: {
      async teacherStudents(params) {
        assert.equal(params.compact, true)
        rosterPages.push(params.page)
        return { data: { page_size: 100, total: 101, items: params.page === 1
          ? Array.from({ length: 100 }, (_, i) => ({ student_id: i + 1 })) : [{ student_id: 101 }] } }
      },
    },
  })
assert.equal((await loadProgressRoster(new AbortController().signal)).length, 101)
assert.deepEqual(rosterPages, [1, 2])
console.log('教师名单通过：一次读取总览、筛选竞态、保留筛选刷新与超过百人分页')
