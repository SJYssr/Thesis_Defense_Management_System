// node scripts/verify-document-diff.mjs
import assert from 'node:assert/strict'
import { collectRows, documentColumns, partsFor } from '../src/utils/documentDiff.ts'

const intro = Array.from({ length: 600 }, (_, i) => '保留段落 ' + i)
const changed = {
  op: 'modify', before: '📄试验两次，待删。', text: '📄试验四次。',
  edits: [[3, 4, 3, 4], [5, 8, 5, 5]],
}
const { counts, rows } = collectRows({ fields: [
  { field: 'file_name', label: '原件名称', lines: [{ op: 'equal', text: '同名.docx' }] },
  { field: 'file_text', label: '原件正文', lines: [
    ...intro.map(text => ({ op: 'equal', text })),
    { op: 'remove', text: '移除的整段' },
    changed,
    { op: 'add', text: '新增的整段' },
    { op: 'equal', text: '<b>末尾</b>' },
  ] },
] })
const [left, right] = documentColumns(rows)
const textOf = column => column.map(row => row.parts.map(part => part.text).join(''))
assert.deepEqual(textOf(left), [...intro, '移除的整段', changed.before, '<b>末尾</b>'])
assert.deepEqual(textOf(right), [...intro, changed.text, '新增的整段', '<b>末尾</b>'])
assert.equal(left.at(-2).index, right.at(-3).index)
assert.equal(left.at(-2).number, 602)
assert.equal(right.at(-3).number, 601)
assert.deepEqual(counts, { add: 1, remove: 1, modify: 1 })
assert.deepEqual(partsFor(changed, 0).filter(part => part.kind),
  [{ text: '两', kind: 'modify' }, { text: '，待删', kind: 'remove' }])
assert.deepEqual(partsFor(changed, 1).filter(part => part.kind), [{ text: '四', kind: 'modify' }])
assert.deepEqual(partsFor({ op: 'modify', before: '结束', text: '即将结束', edits: [[0, 0, 0, 2]] }, 1),
  [{ text: '即将', kind: 'add' }, { text: '结束' }])
console.log('两栏全文、独立段号、相同段落、增删改与 Unicode 字符高亮验证通过')
