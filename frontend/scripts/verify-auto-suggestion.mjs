// node scripts/verify-auto-suggestion.mjs，使用 Vue 响应式与可控时钟模拟慢请求和切换材料。
import assert from 'node:assert/strict'
import { mock } from 'node:test'
import { effectScope, nextTick, ref } from 'vue'
import { useAutoSuggestion } from '../src/utils/useAutoSuggestion.ts'
import { mergeTaskBook } from '../src/utils/taskBookDraft.ts'

mock.timers.enable({ apis: ['setTimeout', 'Date'] })
const scope = effectScope()
const context = ref(null)
const automatic = ref(true)
const visible = ref(true)
const requests = []
let staleCount = 0
const task = scope.run(() => useAutoSuggestion({
  context: () => context.value,
  automatic: () => automatic.value,
  visible: () => visible.value,
  stale: () => { staleCount++ },
  delay: 2000,
  cooldown: 10000,
  request: (signal, onMeta) => new Promise((resolve, reject) => {
    requests.push({ key: context.value, signal, onMeta, resolve, reject })
  }),
}))
const tick = ms => mock.timers.tick(ms)

tick(5000)
assert.equal(requests.length, 0)
context.value = 'A1'
tick(1500)
context.value = 'A2'
tick(1999)
assert.equal(requests.length, 0)
tick(1)
assert.equal(requests[0].key, 'A2')
requests[0].onMeta('A2 相似题名')
assert.equal(task.meta.value, 'A2 相似题名')
assert.equal(task.state.value, 'loading')
context.value = 'B'
assert.ok(requests[0].signal.aborted)
assert.equal(task.meta.value, null)
tick(9999)
assert.equal(requests.length, 1)
tick(1)
requests[1].onMeta('B 相似题名')
requests[0].onMeta('A2 过期题名')
assert.equal(task.meta.value, 'B 相似题名')
requests[1].resolve('仅属于 B 的建议')
await nextTick()
requests[0].resolve('过期的 A')
await nextTick()
assert.equal(task.result.value, '仅属于 B 的建议')
visible.value = false
visible.value = true
tick(30000)
assert.equal(requests.length, 2)

task.apply(() => { context.value = '已采用' })
await nextTick()
tick(30000)
assert.equal(requests.length, 2, '采纳不应触发循环生成')
assert.equal(task.result.value, null)
assert.equal(task.meta.value, null)
visible.value = false
context.value = '手动修改'
tick(30000)
assert.equal(requests.length, 2)
visible.value = true
tick(2000)
assert.equal(requests.length, 3)
automatic.value = false
assert.ok(requests[2].signal.aborted)
context.value = '暂停自动提示'
tick(30000)
assert.equal(requests.length, 3)
void task.run()
void task.run()
assert.equal(requests.length, 4)
requests[3].reject(new Error('429'))
await nextTick()
assert.equal(task.state.value, 'failed')
tick(30000)
assert.equal(requests.length, 4, '失败后不自动重试')
void task.run()
context.value = null
assert.ok(requests[4].signal.aborted)
assert.equal(task.state.value, 'idle')
automatic.value = true
context.value = '另一窗口正在批阅'
tick(10000)
const stale = Object.assign(new Error('记录已变化'), { code: 'STALE_CONTEXT' })
requests[4].reject(stale)
await nextTick()
assert.equal(staleCount, 0, '被取消的旧请求不得重载当前记录')
requests[5].onMeta('旧记录')
requests[5].reject(stale)
await nextTick()
assert.equal(staleCount, 1)
assert.equal(task.meta.value, null)
assert.equal(task.state.value, 'stale')
assert.equal(task.result.value, null)
void task.run()
tick(30000)
assert.equal(requests.length, 6, '过期记录不重复计费')
context.value = '离开页面'
tick(10000)
scope.stop()
assert.ok(requests[6].signal.aborted)
requests[6].resolve('请求完成但组件已卸载')
await nextTick()
assert.equal(task.result.value, null)
mock.timers.reset()
const initial = {
  main_tasks: '选题简介', basic_requirements: '课题要求', reference_materials: '',
  schedule_items: [{ seq: 1, date_range: '第 1 周', tasks: '学校模板' }],
}
const suggestion = {
  main_tasks: '研究任务', basic_requirements: '技术与方法', reference_materials: '官方文档',
  schedule_items: [{ ...initial.schedule_items[0], tasks: '课题任务' }],
}
assert.deepEqual(mergeTaskBook(initial, initial, suggestion, true), suggestion)
assert.deepEqual(mergeTaskBook(initial, initial, suggestion, false), { ...initial, reference_materials: '官方文档' })
const edited = {
  ...initial, main_tasks: '手写内容', basic_requirements: '',
  schedule_items: [{ ...initial.schedule_items[0], date_range: '第 3 周' }],
}
assert.deepEqual(mergeTaskBook(initial, edited, suggestion, true), { ...edited, reference_materials: '官方文档' })
assert.equal(mergeTaskBook(initial, edited, { ...suggestion, reference_materials: '' }, true), null)
console.log('自动提示通过：停笔、限频、切换、暂停、过期响应、采用、失败、卸载与任务书合并')
