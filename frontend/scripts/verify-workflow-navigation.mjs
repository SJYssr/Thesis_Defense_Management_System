// 用真实的 Vue watch 验证深链接、弹窗竞争和换账号，不依赖路由组件渲染。
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { stripTypeScriptTypes } from 'node:module'
import { runInNewContext } from 'node:vm'
import { effectScope, nextTick, onScopeDispose, reactive, ref, watch } from 'vue'

const source = readFileSync(new URL('../src/utils/useReviewTarget.ts', import.meta.url), 'utf8')
const body = source.replace(/^import .*$/gm, '').replaceAll('export function', 'function')
const route = reactive({ path: '/teacher/guidance', fullPath: '/teacher/guidance', query: {} })
const router = { replace(to) { route.query = to.query; route.fullPath = route.path } }
const notices = []
let owner = 1
const { reviewRecordId, useReviewTarget } = runInNewContext(
  stripTypeScriptTypes(body) + '\n;({reviewRecordId,useReviewTarget})', {
    useRoute: () => route, useRouter: () => router, onScopeDispose, watch, AbortController,
    currentSessionGeneration: () => owner, ElMessage: { info: message => notices.push(message) },
  },
)
for (const invalid of [null, undefined, [], ['1'], '1.5', '0', '-2', ' 9', '1e4', '12/34', '9007199254740992'])
  assert.equal(reviewRecordId(invalid), null)
assert.equal(reviewRecordId('723'), 723)
const scope = effectScope()
const opens = []
const requests = []
const busy = ref(false)
scope.run(() => useReviewTarget(
  () => busy.value,
  row => { opens.push(row.id); busy.value = true },
  (params, signal) => new Promise(resolve => requests.push({ params, signal, resolve })),
))
async function visit(id) {
  route.query = { review: id, tab: 'keep' }
  route.fullPath = route.path + '?review=' + id
  await nextTick()
}
async function respond(index, id) {
  requests[index].resolve({ data: { items: [{ id }] } })
  await new Promise(resolve => setImmediate(resolve))
}
await visit('9')
await visit('10')
assert.equal(requests[0].signal.aborted, true)
assert.equal(requests[1].params.record_id, 10)
await respond(0, 9)
assert.deepEqual(opens, [])
await respond(1, 10)
assert.deepEqual(opens, [10])
assert.equal(route.query.tab, 'keep')
assert.equal(route.query.review, undefined)
await visit('11')
assert.equal(requests.length, 2)
assert.equal(notices.length, 1)
busy.value = false
await visit('12')
busy.value = true
busy.value = false
await respond(2, 12)
await visit('13')
owner++
await respond(3, 13)
await visit('14')
await respond(4, 999)
assert.equal(notices.length, 2)
await visit('15')
scope.stop()
await respond(5, 15)
assert.deepEqual(opens, [10])
console.log('审核导航通过：链接校验、连续跳转、手动编辑、换账号、错误记录与卸载')
