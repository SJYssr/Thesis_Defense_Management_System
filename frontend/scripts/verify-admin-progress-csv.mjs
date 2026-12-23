// Run with Node 22. Exercise the admin CSV handler with controlled page responses.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { stripTypeScriptTypes } from 'node:module'
import { runInNewContext } from 'node:vm'

const source = readFileSync(new URL('../src/views/admin/AdminProgress.vue', import.meta.url), 'utf8')
const paramsSource = source.match(/^function params\([\s\S]*?^}/m)
const csvSource = readFileSync(new URL('../src/utils/csv.ts', import.meta.url), 'utf8').replace(/^export /m, '')
const exportSource = source.match(/^async function exportCsv\(\) \{[\s\S]*?^}/m)
assert.ok(paramsSource && exportSource, '应执行管理端页面的实际导出逻辑')
const handlers = stripTypeScriptTypes(csvSource + '\n' + paramsSource[0] + '\n' + exportSource[0])

const csvCell = runInNewContext(stripTypeScriptTypes(csvSource) + '\n;csvCell')
assert.equal(csvCell('=1+1'), '"\'=1+1"')
assert.equal(csvCell('甲,乙"丙'), '"甲,乙""丙"')
assert.equal(csvCell(0), '"0"')

function rows(college, offset, count) {
  return Array.from({ length: count }, (_, i) => ({
    student_no: college + (offset + i + 1),
    college_name: college === 'A' ? '甲学院' : '乙学院',
    progress_percent: 0,
  }))
}

async function verifyExport(switchFilters) {
  const filterA = { year: '2026', collegeId: 1, majorId: 11, teacherId: 101, student: '甲', status: 'NORMAL' }
  const applied = { value: filterA }
  const requests = []
  const downloads = []
  let releaseFirstPage
  const firstPageReady = new Promise(resolve => { releaseFirstPage = resolve })
  const exportCsv = runInNewContext(handlers + '\n;exportCsv', {
    page: { value: 4 },
    pageSize: { value: 20 },
    applied,
    Blob,
    statusLabel: () => '正常',
    downloadBlob: (blob, name) => downloads.push({ blob, name }),
    progressApi: {
      async adminList(query) {
        requests.push({ ...query })
        const college = query.college_id === 1 ? 'A' : 'B'
        if (query.page === 1) await firstPageReady
        return { data: { total: 101, items: rows(college, (query.page - 1) * 100, query.page === 1 ? 100 : 1) } }
      },
    },
  })

  const exporting = exportCsv()
  assert.equal(requests.length, 1)
  if (switchFilters) {
    applied.value = { year: '2027', collegeId: 2, majorId: 22, teacherId: 202, student: '乙', status: 'WARNING' }
  }
  releaseFirstPage()
  await exporting

  assert.equal(downloads.length, 1)
  assert.equal(downloads[0].name, '毕业设计进度.csv')
  const lines = (await downloads[0].blob.text()).split('\r\n')
  assert.equal(lines.length, 102, 'CSV 应有一个表头和 101 条数据')
  for (let i = 1; i <= 101; i++) {
    assert.ok(lines[i].includes(`,"A${i}","甲学院",`), `第 ${i} 条必须属于点击时选择的甲学院`)
  }

  const expectedScope = {
    page_size: 100, academic_year: '2026', college_id: 1, major_id: 11,
    teacher_id: 101, student: '甲', risk_level: 'NORMAL',
  }
  assert.deepEqual(requests, [{ ...expectedScope, page: 1 }, { ...expectedScope, page: 2 }])
}

await verifyExport(false)
await verifyExport(true)
console.log('管理端进度 CSV：导出期间修改筛选不改变请求范围或文件内容')
