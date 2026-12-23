<script setup lang="ts">
import { computed } from 'vue'
import { DocumentChecked } from '@element-plus/icons-vue'

type Examiner = {
  score_id: number; examiner_name?: string; version: number; can_reopen: boolean; comment?: string
  scores: Record<string, number>; reason?: string; missing_items?: string[]
}
type Rubric = { version: number; weights: { name: string; weight: number }[]; pass_line: number }
interface Preview {
  student_name: string; student_no: string; status: string | null; publishable: boolean; seat_attended: boolean
  published_score?: number; recompute_match?: boolean; score: number | null; decision: string | null
  examiner_count: number; valid_count: number; min_required: number; waiting: string[]; rechecking: string[]
  detail: Examiner[]; excluded: Examiner[]; blockers: string[]; rubric_snapshot: string
  item_avg: Record<string, number | null>
  composite: {
    enabled: boolean; trimmed: boolean; weights: { supervisor: number; peer: number; defense: number }
    supervisor_score: number | null; peer_score: number | null; defense_score: number | null
  }
}
const props = defineProps<{ data: Preview; acting: boolean }>()
defineEmits<{ close: []; publish: []; withdraw: []; reopen: [item: Examiner] }>()
const published = computed(() => props.data.status === 'PUBLISHED')
const blockers = computed(() => props.data.blockers.map(code =>
  published.value && code === 'SESSION_NOT_READY' ? '当前场次状态不支持重新发布' : BLOCKER_CN[code] || code))
const rubric = computed<Rubric | null>(() => {
  try { return JSON.parse(props.data.rubric_snapshot) } catch { return null }
})
const entries = computed(() => [...props.data.detail, ...props.data.excluded])
const statusText = computed(() => {
  if (published.value) return props.data.recompute_match ? '已发布 · 复算一致' : '已发布 · 请核对差异'
  if (props.data.publishable) return '待发布 · 预览通过'
  if (props.data.rechecking.length) return '复核中 · 等待评委重交'
  return '暂未满足发布条件'
})
const BLOCKER_CN: Record<string, string> = {
  SEAT_NOT_ATTENDED: '未标记到场', NO_SAMPLE: '暂时无法计算总分', EXCLUDED_SAMPLES: '存在未计入的评分',
  RECHECK_PENDING: '指定复核的评委尚未重交', SESSION_NOT_READY: '场次尚未开始或已取消',
  NO_RUBRIC: '未配置启用的评分表', INSUFFICIENT_EXAMINERS: '有效评分份数不足',
  MISSING_SUPERVISOR_SCORE: '缺少指导教师评阅分', MISSING_PEER_SCORE: '缺少交叉评阅人评分',
  EXAMINER_NOT_ASSIGNED: '评委已不在本场名单', MISSING_ITEMS: '评分项缺失',
}
</script>

<template>
  <section class="score-detail" aria-label="复核计分明细">
    <header>
      <el-icon><DocumentChecked /></el-icon>
      <div>
        <h2>{{ data.student_name }} · {{ data.student_no }}</h2>
        <p>{{ statusText }}</p>
      </div>
      <div class="total">
        <span>复算分数</span>
        <b>{{ data.score == null ? '—' : data.score.toFixed(1) }}</b> / 100
      </div>
      <button type="button" :disabled="acting" @click="$emit('close')">收起</button>
    </header>

    <div class="breakdown">
      <section class="table-card">
        <h3>评委评分明细 <small v-if="rubric">评分表 v{{ rubric.version }}</small></h3>
        <article v-for="item in entries" :key="item.score_id">
          <div class="examiner">
            <strong>{{ item.examiner_name || '未在本场名单' }}</strong>
            <small>第 {{ item.version }} 版</small>
            <el-tag size="small" :type="item.reason ? 'warning' : 'success'">{{ item.reason ? '未计入' : '已计入' }}</el-tag>
            <el-button v-if="item.can_reopen" link type="danger" :disabled="acting" @click="$emit('reopen', item)">复核重开</el-button>
          </div>
          <div class="marks">
            <span v-for="(value, name) in item.scores" :key="name">{{ name }} <b>{{ value ?? '缺项' }}</b></span>
          </div>
          <p v-if="item.reason" class="warning">{{ BLOCKER_CN[item.reason] || item.reason }} {{ item.missing_items?.join('、') }}</p>
          <p v-if="item.comment" class="comment">{{ item.comment }}</p>
        </article>
        <p v-if="!entries.length" class="empty">还没有评委提交评分</p>
        <p v-if="data.waiting.length">尚未提交 · {{ data.waiting.join('、') }}</p>
        <p v-if="data.rechecking.length" class="warning">等待复核重交 · {{ data.rechecking.join('、') }}</p>

        <h3 class="formula">计分方式</h3>
        <div class="averages">
          <span v-for="(avg, name) in data.item_avg" :key="name">
            {{ name }}均分
            <small v-if="rubric">（{{ rubric.weights.find(w => w.name === name)?.weight }}%）</small>
            <b>{{ avg ?? '缺项' }}</b>
          </span>
        </div>
        <p v-if="data.composite.trimmed">每个评分项各去掉一个最高分和一个最低分后取平均值。</p>
        <div v-if="data.composite.enabled" class="marks">
          <span>导师评阅 {{ data.composite.weights.supervisor }}% <b>{{ data.composite.supervisor_score ?? '缺分' }}</b></span>
          <span>交叉评阅 {{ data.composite.weights.peer }}% <b>{{ data.composite.peer_score ?? '缺分' }}</b></span>
          <span>答辩小组 {{ data.composite.weights.defense }}% <b>{{ data.composite.defense_score ?? '缺分' }}</b></span>
        </div>
      </section>

      <section class="table-card conditions">
        <h3>发布条件</h3>
        <dl>
          <div><dt>学生出席</dt><dd>{{ data.seat_attended ? '已到场' : '未标记到场' }}</dd></div>
          <div><dt>评委人数</dt><dd>{{ data.examiner_count }} 人</dd></div>
          <div><dt>有效评分</dt><dd>{{ data.valid_count }} 份 · 至少 {{ data.min_required }} 份</dd></div>
          <div v-if="rubric"><dt>通过线</dt><dd>{{ rubric.pass_line }} 分</dd></div>
          <div><dt>指定复核</dt><dd>{{ data.rechecking.length ? data.rechecking.length + ' 份待重交' : '无待重交' }}</dd></div>
          <div v-if="data.decision"><dt>复算结论</dt><dd>{{ data.decision === 'PASS' ? '通过' : '不通过' }}</dd></div>
          <div v-if="published"><dt>已发布成绩</dt><dd>{{ data.published_score ?? '—' }} 分</dd></div>
        </dl>
        <p v-if="published && data.recompute_match === false" class="warning">复算与发布成绩不一致。学生端仍显示原发布成绩。</p>
        <p v-if="blockers.length" class="warning">{{ blockers.join('、') }}</p>
        <p v-if="data.publishable">正式发布后会通知学生并锁定评分。</p>
        <div class="review-actions">
          <el-button v-if="published" type="warning" plain :disabled="acting" @click="$emit('withdraw')">撤回发布</el-button>
          <el-button v-if="data.publishable" type="primary" :loading="acting" @click="$emit('publish')">发布正式结论</el-button>
        </div>
      </section>
    </div>
  </section>
</template>

<style scoped>
.score-detail { font-size: 13px; line-height: 1.6; color: var(--gx-text-body); overflow-wrap: anywhere; margin-bottom: 20px; }
header, .examiner, .marks, .averages, dl div { display: flex; align-items: center; flex-wrap: wrap; }
header { gap: 14px 20px; padding: 22px 26px; border-radius: var(--gx-radius-lg); color: white; background: var(--gx-navy); margin-bottom: 18px; }
header .el-icon { font-size: 26px; color: var(--gx-lavender); background: var(--gx-slate); border-radius: 12px; padding: 14px; box-sizing: content-box; }
h2 { font-size: 18px; margin: 0; }
header p { margin-top: 4px; color: var(--gx-cloud); }
header button { font: inherit; color: white; background: var(--gx-slate); border: 0; padding: 8px 14px; border-radius: 8px; cursor: pointer; }
header button:hover { background: var(--gx-primary); }
.total { margin-left: auto; color: var(--gx-cloud); }
.total b { margin: 0 7px 0 14px; color: white; font: 600 34px var(--gx-mono); }
.breakdown { display: grid; grid-template-columns: minmax(0, 1.65fr) minmax(280px, 1fr); gap: 18px; }
.breakdown .table-card { min-width: 0; margin: 0; }
h3 { margin: 0; font-size: 16px; color: var(--gx-text-main); }
h3 small { margin-left: 10px; }
small { font-size: 12px; color: var(--gx-text-sub); font-weight: 400; }
article { padding: 15px 0; border-bottom: 1px solid var(--gx-border); }
.examiner { gap: 9px; }
.examiner strong { color: var(--gx-text-main); font-size: 14px; }
.examiner .el-button { margin-left: auto; font-size: 13px; }
.marks, .averages { gap: 7px 21px; margin-top: 10px; }
.marks b, .averages b { font-family: var(--gx-mono); margin-left: 4px; }
p { margin: 12px 0 0; color: var(--gx-text-sub); }
.comment { white-space: pre-wrap; }
.warning { color: var(--gx-warning); }
.empty { padding: 12px 0; }
.formula { margin-top: 22px; }
.averages { padding: 15px; background: var(--gx-surface-subtle); border-radius: 9px; color: var(--gx-link); }
.conditions { display: flex; flex-direction: column; }
dl { margin: 10px 0 0; }
dl div { gap: 10px; padding: 9px 0; border-bottom: 1px solid var(--gx-border); }
dd { margin-left: auto; font-weight: 550; color: var(--gx-text-main); }
.review-actions { margin-top: auto; text-align: right; }
.review-actions:not(:empty) { padding-top: 22px; }
@media (max-width: 850px) {
  .breakdown { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 640px) {
  header { padding: 18px; display: grid; grid-template-columns: 1fr auto; gap: 10px; }
  header .el-icon { display: none; }
  header button { grid-column: 2; grid-row: 1; }
  .total { grid-column: 1 / -1; margin: 0; }
  .total b { font-size: 28px; }
  h2 { font-size: 16px; }
}
</style>
