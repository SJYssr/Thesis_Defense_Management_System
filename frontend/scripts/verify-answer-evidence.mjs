// Run with Node >=22.18: node scripts/verify-answer-evidence.mjs
import assert from 'node:assert/strict'
import { aiAvailabilityNotice } from '../src/utils/chatAvailability.ts'
import { answerTopic, answerWithEvidence, citationRuns, evidenceView, markdownText } from '../src/utils/answerEvidence.ts'

const unbound = { llm: { status: 'not_configured', detail: '内部详情' }, embedding: { status: 'ok' } }
const limited = aiAvailabilityNotice(unbound)
assert.equal(limited.direct, true)
assert.match(limited.title, /可查原文/)
assert.doesNotMatch(limited.title, /问答暂不可用|内部详情/)
for (const role of ['ADMIN', 'TEACHER']) {
  assert.doesNotMatch(aiAvailabilityNotice(unbound, role).title, /成绩|进度/)
}
const noVector = { llm: { status: 'ok' }, embedding: { status: 'down' } }
assert.match(aiAvailabilityNotice(noVector, 'STUDENT', true).title, /关键词/)
assert.doesNotMatch(aiAvailabilityNotice(noVector, 'STUDENT', false).title, /关键词/)
assert.equal(aiAvailabilityNotice({ llm: { status: 'disabled' } }).paused, true)
assert.equal(aiAvailabilityNotice({ llm: { status: 'disabled', provider: 'mock' } }), null)
assert.equal(aiAvailabilityNotice({ llm: { status: 'ok' }, embedding: { status: 'ok' } }), null)

const message = {
  content: '甲组为48份 [2]。\n\n乙组为36份 [5]。',
  citations: {
    checked: true, faithfulness: 'verified', supported: 2,
    checks: [{method: 'literal', source: 2}, {method: 'literal', source: 5}],
    sources: [
      {index: 2, kind: 'document', document_name: '实验.docx', section: '第2页', quotes: ['甲组为48份。']},
      {index: 5, kind: 'record', document_name: '统计记录', section: '本学年', as_of: '2026-03-01T11:30:08', quotes: ['乙组为36份。']},
    ],
  },
}
const view = evidenceView(message)
assert.equal(view.verified, true)
assert.deepEqual(view.parts.filter(part => part.index).map(part => part.index), [2, 5])
assert.equal(view.parts.map(part => part.text).join(''), message.content)
assert.match(answerWithEvidence(message), /\[2\] 实验.docx · 第2页\n甲组为48份。/)
assert.match(answerWithEvidence(message), /\[5\] 统计记录 · 本学年 · 查询于 2026-03-01 11:30:08/)
assert.doesNotMatch(answerWithEvidence(message), /\[1\]/)
for (const content of ['甲组为48份 [2]。', message.content + '\n\n连接中断', '甲组为48份 [5]。\n\n乙组为36份 [2]。']) {
  assert.equal(evidenceView({...message, content}).verified, false)
}
for (const [faithfulness, expected] of [['partial', '仅保留有依据的结论'], ['excerpt', '仅展示原文'], ['insufficient', '依据不足']]) {
  const result = evidenceView({...message, citations: {...message.citations, faithfulness}})
  assert.equal(result.verified, false)
  assert.equal(result.label, expected)
}
const restricted = evidenceView({
  content: '这里只查校内资料。',
  citations: { checked: true, faithfulness: 'insufficient', reason: 'internal_only', sources: [], checks: [] }
})
assert.equal(restricted.label, '仅限校内查询')
assert.equal(restricted.verified, false)
assert.equal(restricted.rows.length, 0)
const versioned = structuredClone(message)
Object.assign(versioned.citations.sources[0], { document_version: 3, as_of: '2026-03-01T11:30:08' })
assert.match(answerWithEvidence(versioned), /实验.docx · 文档版本 3 · 第2页 · 查询于 2026-03-01 11:30:08/)
const layout = {
  content: '正文的字号为12 磅 [1]。\n\n第5段字号为14 磅，该处需调整 [2][1]。',
  citations: {
    checked: true, faithfulness: 'verified', supported: 3,
    checks: [1, 2, 1].map(source => ({ method: 'literal', source })),
    sources: [
      { index: 1, kind: 'standard', document_name: '学校文件', section: '第2条', quotes: ['正文的字号为12 磅。'] },
      { index: 2, kind: 'measurement', document_name: '原件.docx', section: '第5段', quotes: ['第5段字号为14 磅。'] },
    ],
  },
}
assert.equal(answerTopic(layout), '排版分析')
assert.equal(evidenceView(layout).label, '已核对原件与条款')
assert.equal(evidenceView(layout).rows[1].kind, '原件实测')
assert.deepEqual(evidenceView(layout).parts.filter(p => p.index).map(p => p.index), [1, 2, 1])
assert.equal(evidenceView({...layout, content: layout.content.replace('[2][1]', '[2]')}).verified, false)
for (const record of [layout, message, { ...message, content: '检索正确率达到87.5% [2]。' }]) {
  const groups = citationRuns(evidenceView(record).parts)
  assert.equal(groups.map(g => g.lead + g.tail + g.refs.map(r => r.text).join('') + g.end).join(''), record.content)
  assert.ok(groups.filter(g => g.refs.length).every(g => g.tail.trim().length > 0))
}
assert.equal(citationRuns(view.parts)[0].tail, '48份 ')
assert.equal(citationRuns(evidenceView(layout).parts)[1].refs.length, 2)
assert.equal(citationRuns([{ text: '命中率为87.5% ' }, { text: '[1]', index: 1 }])[0].tail, '87.5% ')

const legacy = {content: '仅核对了序号 [6]', citations: {checked: true, sources: [{ref: 6, content: '原文'}]}}
assert.equal(evidenceView(legacy).label, '未做逐句核对')
assert.equal(evidenceView(legacy).verified, false)
assert.equal(evidenceView(legacy).rows[0].index, 6)
assert.equal(answerTopic({specialistLabel: 'Agent-RAG 知识检索专家'}), '材料问答')
assert.doesNotMatch(markdownText('![](https://example.org) <img>'), /!\[|<img>/)
console.log('逐句引用、历史兼容、传输中断与复制导出的原始编号检查通过')
