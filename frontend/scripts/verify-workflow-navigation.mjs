// 用真实的 Vue watch 验证深链接、弹窗竞争和换账号，不依赖路由组件渲染。
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { stripTypeScriptTypes } from 'node:module'
import { runInNewContext } from 'node:vm'
import { computed, effectScope, nextTick, onScopeDispose, reactive, ref, shallowReactive, shallowRef, watch } from 'vue'

const source = readFileSync(new URL('../src/utils/useReviewTarget.ts', import.meta.url), 'utf8')
const body = source.replace(/^import .*$/gm, '').replaceAll('export function', 'function')
const route = reactive({ path: '/teacher/guidance', fullPath: '/teacher/guidance', query: {} })
const router = { replace(to) { route.query = to.query; route.fullPath = route.path } }
const notices = []
let owner = 1
const { reviewRecordId, useReviewTarget, isWorkflowNoticePath } = runInNewContext(
  stripTypeScriptTypes(body) + '\n;({reviewRecordId,useReviewTarget,isWorkflowNoticePath})', {
    useRoute: () => route, useRouter: () => router, onScopeDispose, watch, AbortController,
    currentSessionGeneration: () => owner, ElMessage: { info: message => notices.push(message) },
  },
)
for (const invalid of [null, undefined, [], ['1'], '1.5', '0', '-2', ' 9', '1e4', '12/34', '9007199254740992'])
  assert.equal(reviewRecordId(invalid), null)
assert.equal(reviewRecordId('723'), 723)
assert.ok(isWorkflowNoticePath('ADMIN', '/admin/excellence?review=2'))
assert.ok(isWorkflowNoticePath('ADMIN', '/admin/defense-schedule?candidate=3'))
assert.ok(isWorkflowNoticePath('TEACHER', '/excellence-showcase?candidate=5'))
assert.ok(isWorkflowNoticePath('TEACHER', '/teacher/review-workbench?review=8'))
assert.ok(isWorkflowNoticePath('STUDENT', '/excellence-showcase?review=7'))
assert.ok(isWorkflowNoticePath('STUDENT', '/student/my-archive'))
for (const path of ['/teacher/selections', '/admin/excellence', '/excellence-showcase?candidate=7',
                    '/excellence-showcase?review=0', '/excellence-showcase?review=7&next=x', '//example.org',
                    '/student/../admin/settings', '/student/selection?review=9007199254740992']) {
  assert.equal(isWorkflowNoticePath('STUDENT', path), false)
}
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

// 列表与卡片共用同一批结果，迟到响应、重复消息和选中数据均不能打断当前处理。
const loadHook = (file, name, extra = {}) => {
  const contents = readFileSync(new URL('../src/utils/' + file + '.ts', import.meta.url), 'utf8')
  return runInNewContext(stripTypeScriptTypes(contents).replace(/^import .*$/gm, '').replace(/^export /gm, '') +
    '\n;' + name, { computed, reactive, shallowRef, watch, ref, onScopeDispose, AbortController, ...extra })
}
const changes = ref(0)
const callbacks = new Set()
const useReviewList = loadHook('reviewList', 'useReviewList', {
  useWorkflowRefresh: loadHook('useWorkflowRefresh', 'useWorkflowRefresh', { workflowRevision: changes }),
  usePagedList: loadHook('usePagedList', 'usePagedList'),
  setTimeout(fn) { callbacks.add(fn); return fn },
  clearTimeout(fn) { callbacks.delete(fn) },
})
const queue = effectScope()
const reads = []
const editing = ref(false)
const screen = queue.run(() => useReviewList((params, signal) => new Promise(resolve => {
  reads.push({ params, signal, finish: (id, total = 1) => resolve({ data: {
    items: id ? [{ id }] : [], total, summary: { all: total, by_status: { SUBMITTED: total } },
  } }) })
}), () => editing.value))
const initial = screen.refresh()
assert.equal(reads.length, 1)
assert.ok(reads[0].params.pending_first && reads[0].params.include_summary)
screen.query.keyword = '  学生 '
screen.keywordChanged()
screen.query.keyword = ' S025 '
screen.keywordChanged()
assert.equal(callbacks.size, 1)
const narrowed = screen.chooseStatus('SUBMITTED')
assert.equal(callbacks.size, 0)
assert.equal(reads[1].params.keyword, 'S025')
assert.equal(reads[1].params.status, 'SUBMITTED')
assert.ok(reads[0].signal.aborted)
reads[1].finish(25)
await narrowed
reads[0].finish(1, 52)
await initial
assert.equal(screen.rows.value[0].id, 25)
assert.equal(screen.counts.value.pending, 1)
editing.value = true
changes.value++
await nextTick()
changes.value++
await nextTick()
assert.equal(reads.length, 2)
assert.ok(screen.deferred.value)
editing.value = false
await nextTick()
assert.equal(reads.length, 3)
assert.equal(reads[2].params.keyword, 'S025')
reads[2].finish(26, 11)
await new Promise(resolve => setImmediate(resolve))
screen.page.value = 2
const last = screen.refresh()
reads[3].finish(null, 10)
await new Promise(resolve => setImmediate(resolve))
assert.equal(reads[4].params.page, 1)
reads[4].finish(13, 10)
await last
assert.equal(screen.rows.value[0].id, 13)
screen.keywordChanged()
queue.stop()
assert.equal(callbacks.size, 0)
changes.value++
await nextTick()
assert.equal(reads.length, 5)
console.log('审核列表通过，涵盖快速筛选、消息合并、选中保护、分页收缩与迟到响应')

const validateReport = loadHook('reportFile', 'validateReport')
const policy = { stage_report: ['.pdf', '.docx'], max_upload_size_mb: 2 }
const report = { name: '开题报告.DOCX', size: 2097152 }
assert.equal(validateReport(report, policy), '')
assert.match(validateReport(report, null), /规则/)
assert.match(validateReport({ ...report, size: 0 }, policy), /为空/)
assert.match(validateReport({ ...report, size: 2097153 }, policy), /超过/)
assert.match(validateReport({ ...report, name: '开题报告.pdf.exe' }, policy), /不支持/)
assert.match(validateReport(report, { ...policy, stage_report: ['.pdf'] }), /不支持/)
const { materialWriteScope } = loadHook('materialWrites', '({ materialWriteScope })', { currentSessionGeneration: () => owner })
let resolveUpload
const write = materialWriteScope('opening').runWrite(() => new Promise(resolve => { resolveUpload = resolve }))
const same = materialWriteScope('opening')
assert.equal(same.previousWrite, write)
assert.equal(same.runWrite(() => assert.fail('不能重复上传')), write)
assert.equal(materialWriteScope('midterm').previousWrite, undefined)
owner++
assert.equal(materialWriteScope('opening').previousWrite, undefined)
owner--
resolveUpload()
await write
assert.equal(materialWriteScope('opening').previousWrite, undefined)
console.log('报告文件通过，覆盖策略变化、大小、类型、重复上传、页面切换和账号隔离')

// 后台更新失败时保留上一份，迟到响应和页面卸载都不能改写新数据。
const lifecycle = effectScope()
const arrivals = []
const usePageSection = loadHook('usePageSection', 'usePageSection', { shallowReactive, onMounted() {} })
const panel = lifecycle.run(() => usePageSection(() => new Promise((resolve, reject) => arrivals.push({ resolve, reject }))))
const opened = panel.load()
arrivals[0].resolve({ state: 'WAITING' })
await opened
const earlier = panel.refresh()
const later = panel.refresh()
assert.equal(panel.status, 'ready')
arrivals[2].resolve({ state: 'IN_REVIEW' })
await later
arrivals[1].resolve({ state: 'TODO' })
await earlier
assert.equal(panel.data.state, 'IN_REVIEW')
const outage = panel.refresh()
arrivals[3].reject(new Error('timeout'))
await outage
assert.equal(panel.data.state, 'IN_REVIEW')
assert.equal(panel.status, 'ready')
const late = panel.refresh()
lifecycle.stop()
arrivals[4].resolve({ state: 'DONE' })
await late
assert.equal(panel.data.state, 'IN_REVIEW')
console.log('学生流程后台刷新通过，覆盖无闪动、请求失败、乱序回包及卸载')

// 真实 Vue 依赖和可控定时器。只轮询正在准备的来源，答辩期间和后台标签不发请求。
{
  const lobby = effectScope()
  const tab = Object.assign(new EventTarget(), { hidden: false })
  const frame = new EventTarget()
  const openedRoom = ref(false)
  const reads = []
  const timers = new Map()
  let tick = 0
  const usePracticeMaterials = loadHook('usePracticeMaterials', 'usePracticeMaterials', {
    document: tab, window: frame, onMounted: cb => cb(),
    currentSessionGeneration: () => owner, isCurrentSession: generation => generation === owner,
    listKnowledgeMaterials: signal => new Promise((resolve, reject) => reads.push({ resolve, reject, signal })),
    setTimeout: (fn, delay) => { timers.set(++tick, { fn, delay }); return tick },
    clearTimeout: id => timers.delete(id),
  })
  const settle = () => new Promise(resolve => setImmediate(resolve))
  const control = lobby.run(() => usePracticeMaterials('lobby', () => openedRoom.value))
  const indexing = [{ id: 3, practice_eligible: false, practice_state: 'PENDING' }]
  const usable = [{ id: 3, practice_eligible: true, practice_state: 'READY' }]
  reads[0].resolve(indexing)
  await settle()
  assert.equal(control.pending.value, 1)
  assert.equal(control.ready.value.length, 0)
  assert.equal(timers.size, 1)
  assert.equal(timers.get(tick).delay, 2000)
  void timers.get(tick).fn()
  frame.dispatchEvent(new Event('focus'))
  assert.equal(reads.length, 2)
  reads[1].resolve(indexing)
  await settle()
  assert.equal(timers.get(tick).delay, 4000)
  tab.hidden = true
  tab.dispatchEvent(new Event('visibilitychange'))
  assert.equal(timers.size, 0)
  tab.hidden = false
  tab.dispatchEvent(new Event('visibilitychange'))
  assert.equal(reads.length, 3)
  reads[2].resolve(usable)
  await settle()
  assert.equal(control.pending.value, 0)
  assert.equal(control.ready.value.length, 1)
  assert.equal(timers.size, 0)
  frame.dispatchEvent(new Event('focus'))
  openedRoom.value = true
  assert.ok(reads[3].signal.aborted)
  reads[3].resolve(indexing)
  await settle()
  assert.equal(control.ready.value.length, 1)
  frame.dispatchEvent(new Event('focus'))
  assert.equal(reads.length, 4)
  openedRoom.value = false
  reads[4].reject(Error('offline'))
  await settle()
  assert.ok(control.problem.value)
  assert.equal(control.ready.value.length, 1)
  assert.equal(timers.size, 0)
  void control.load()
  void control.load()
  assert.ok(reads[5].signal.aborted)
  reads[6].resolve([{ id: 4, practice_state: 'FAILED' }, { id: 9, index_status: 'WAITING', practice_state: null }])
  reads[5].resolve(usable)
  await settle()
  assert.equal(control.failed.value, 1)
  assert.equal(control.ready.value.length, 0)
  assert.equal(timers.size, 0)
  void control.load()
  owner++
  reads[7].resolve(usable)
  await settle()
  assert.equal(control.ready.value.length, 0)
  lobby.stop()
  frame.dispatchEvent(new Event('focus'))
  assert.equal(reads.length, 8)
}
console.log('模拟答辩材料自动就绪通过，覆盖退避、可见性、进入答辩、失败、过期回包与换账号')
