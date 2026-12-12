// node scripts/verify-auto-suggestion.mjs，使用 Vue 响应式与可控时钟模拟慢请求和切换材料。
import assert from 'node:assert/strict'
import { mock } from 'node:test'
import { effectScope, nextTick, ref } from 'vue'
import { useAutoSuggestion } from '../src/utils/useAutoSuggestion.ts'

mock.timers.enable({ apis: ['setTimeout', 'Date'] })
const scope = effectScope()
const context = ref(null)
const automatic = ref(true)
const visible = ref(true)
const requests = []
const task = scope.run(() => useAutoSuggestion({
  context: () => context.value,
  automatic: () => automatic.value,
  visible: () => visible.value,
  delay: 2000,
  cooldown: 10000,
  request: signal => new Promise((resolve, reject) => {
    requests.push({ key: context.value, signal, resolve, reject })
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
context.value = 'B'
assert.ok(requests[0].signal.aborted)
tick(9999)
assert.equal(requests.length, 1)
tick(1)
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
context.value = '离开页面'
tick(10000)
scope.stop()
assert.ok(requests[5].signal.aborted)
requests[5].resolve('请求完成但组件已卸载')
await nextTick()
assert.equal(task.result.value, null)
mock.timers.reset()
console.log('自动提示通过：停笔、限频、切换、暂停、过期响应、采用、失败与卸载')
