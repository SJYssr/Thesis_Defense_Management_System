<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { progressApi } from '@/api/business'
import { aiEnabled } from '@/stores/app'
import { useWorkflowRefresh } from '@/utils/useWorkflowRefresh'
import ProcessTimeline from '@/components/ProcessTimeline.vue'

const router = useRouter()
const data = ref<any>(null)
const failed = ref(false)

const lifecycleSteps = computed<any[]>(() => data.value?.full_lifecycle || [])
const blockers = computed<string[]>(() => data.value?.blockers || [])
const nextAction = computed(() => data.value?.next_action || null)

let revision = 0
async function load() {
  const id = ++revision
  failed.value = false
  try {
    const res = await progressApi.mine()
    if (id === revision) data.value = res.data
  } catch {
    if (id === revision && !data.value) failed.value = true
  }
}

function stepTagClass(s: any) {
  if (s.done) return 's-passed'
  if (s.status === 'REJECTED' || s.status === 'RESUBMIT_REQUIRED' || s.overdue) return 's-high'
  if (s.status === 'SUBMITTED' || s.status === 'PENDING' || s.status === 'SCHEDULED') return 's-warn'
  if (s.locked) return 's-withdraw'
  return 's-info'
}

function fmtDate(raw?: string | null) {
  if (!raw) return '—'
  return raw.slice(0, 10)
}

onMounted(load)
useWorkflowRefresh(load)
</script>

<template>
  <div class="my-progress">
    <header class="editorial-head">
      <div>
        <h1>全流程进度档案</h1>
        <p>从双向选题到正式答辩与成果归档的 7 阶段闭环总览，点击任意阶段可直接进入处理。</p>
      </div>
      <div class="head-meta" v-if="data">
        <span class="meta-pill">{{ data.academic_year || '当前学年' }}</span>
        <span v-if="data.teacher_name" class="meta-pill">导师：{{ data.teacher_name }}</span>
      </div>
    </header>

    <!-- 当前下一步引导卡片 -->
    <section v-if="nextAction && !failed" class="page-card next-action-card" :class="`u-${nextAction.urgency}`">
      <div class="na-body">
        <div class="na-kicker">{{ data?.completed ? '流程已闭环' : '当前建议行动' }}</div>
        <h2>{{ nextAction.title }}</h2>
        <p>{{ nextAction.description }}</p>
      </div>
      <div class="na-cta">
        <el-button type="primary" @click="router.push(nextAction.route)">{{ nextAction.cta_label }} →</el-button>
      </div>
    </section>

    <!-- 总体进度 + 7 阶段可点击轨道 + 毕业达成条件 -->
    <section class="page-card overall-card">
      <div class="oc-head">
        <div>
          <h3>总体完成度</h3>
          <span class="topic-sub">{{ data?.topic_title || data?.selection?.topic_title || '尚未选定毕业设计课题' }}</span>
        </div>
        <strong v-if="data">{{ data.progress_percent }}%</strong>
      </div>

      <div v-if="failed" class="load-error" role="status">
        毕设进度读取失败。<el-button link type="primary" @click="load">重试</el-button>
      </div>
      <el-skeleton v-else-if="!data" :rows="2" aria-label="正在加载毕设进度" aria-busy="true" />
      <template v-else>
        <el-progress :percentage="data.progress_percent" :show-text="false" :stroke-width="10" color="#1b5e4a" />
        <div class="track-wrap">
          <ProcessTimeline :steps="lifecycleSteps" :timeline="data.timeline" />
        </div>

        <div class="blockers-box">
          <span class="blockers-label">{{ data.completed ? '毕业判定' : '距离 100% 毕业判定尚需完成' }}</span>
          <div v-if="data.completed" class="blocker-ok">全部阶段材料、正式答辩与归档审批已达成</div>
          <div v-else class="blocker-tags">
            <span v-for="b in blockers" :key="b" class="blocker-chip">{{ b }}</span>
          </div>
        </div>
      </template>
    </section>

    <div v-if="!failed" class="progress-split">
      <!-- 7 阶段明细清单（单课题主档案） -->
      <section class="page-card">
        <div class="section-head">
          <h3 class="block-title">7 阶段生命周期明细</h3>
          <span class="muted-tip">点击条目直接进入对应操作页</span>
        </div>
        <el-skeleton v-if="!data" :rows="6" aria-label="正在加载流程明细" aria-busy="true" />
        <div v-else-if="lifecycleSteps.length" class="stage-dossier">
          <button
            v-for="s in lifecycleSteps"
            :key="s.key"
            type="button"
            class="dossier-row"
            :class="{ current: s.current, done: s.done, locked: s.locked }"
            @click="router.push(s.route)"
          >
            <span class="dr-no">{{ s.done ? '✓' : s.step_no }}</span>
            <div class="dr-main">
              <div class="dr-top">
                <strong>{{ s.label }}</strong>
                <span class="status-tag" :class="stepTagClass(s)">{{ s.status_cn }}</span>
              </div>
              <p class="dr-note">{{ s.detail_note }}</p>
              <div class="dr-meta">
                <span v-if="s.deadline">截止：{{ fmtDate(s.deadline) }}</span>
                <span v-if="s.submitted_at">提交：{{ fmtDate(s.submitted_at) }}</span>
                <span v-if="s.reviewed_at">审核/发布：{{ fmtDate(s.reviewed_at) }}</span>
              </div>
            </div>
            <span class="dr-go">{{ s.locked ? '查看' : '进入 →' }}</span>
          </button>
        </div>
      </section>

      <!-- 右侧：正式答辩快照 + 风险与教师提醒 -->
      <div class="side-stack">
        <section class="page-card">
          <div class="section-head">
            <h3 class="block-title">正式答辩结论</h3>
            <el-button link type="primary" @click="router.push('/student/my-defense')">查看详情</el-button>
          </div>
          <el-skeleton-item v-if="!data" variant="text" class="defense-placeholder" />
          <p v-else-if="data.formal_defense?.status === 'PUBLISHED'" class="defense-published">
            {{ data.formal_defense.decision === 'PASS' ? '正式答辩通过' : data.formal_defense.decision === 'FAIL' ? '未通过' : '待修改或延期' }}
            <span v-if="data.formal_defense.score != null" class="defense-score">{{ data.formal_defense.score }} 分</span>
          </p>
          <p v-else-if="data?.formal_defense?.status === 'NOT_SCHEDULED'" class="defense-muted">
            尚未安排正式答辩。阶段材料审核与 AI 模拟答辩均不替代正式答辩结论。
          </p>
          <p v-else-if="data?.formal_defense?.status === 'WITHDRAWN'" class="defense-muted">
            正式答辩结论正在复核，重新发布后自动更新。
          </p>
          <p v-else-if="data?.formal_defense?.status === 'SCHEDULED'" class="defense-muted">
            已安排正式答辩场次，请尽快在「我的答辩」中确认时间与地点。
          </p>
          <p v-else class="defense-muted">正式答辩结果尚未发布。</p>
        </section>

        <section class="page-card risk-card">
          <div class="section-head">
            <h3 class="block-title">风险状态与教师提醒</h3>
            <span
              v-if="data?.risk_level"
              class="status-tag"
              :class="data.risk_level === 'NORMAL' ? 's-passed' : data.risk_level === 'WARNING' ? 's-warn' : 's-high'"
            >
              {{ data.risk_level === 'NORMAL' ? '进度正常' : data.risk_level === 'WARNING' ? '存在滞后' : '逾期预警' }}
            </span>
          </div>
          <el-skeleton v-if="!data" :rows="3" />
          <template v-else>
            <div class="risk-callout">
              <strong>{{ data?.risk_reason || '当前按计划推进，无逾期风险' }}</strong>
              <p v-if="data?.deadline_info?.days_left != null">
                {{ data.deadline_info.days_left < 0
                  ? `当前阶段已逾期 ${Math.abs(data.deadline_info.days_left)} 天，请尽快处理`
                  : `距离当前阶段截止还剩 ${data.deadline_info.days_left} 天` }}
              </p>
              <el-button v-if="aiEnabled" size="small" @click="router.push('/student/ai-defense')">模拟答辩练习</el-button>
            </div>

            <h4>教师提醒</h4>
            <div v-if="data?.reminders?.length" class="reminder-list">
              <div v-for="r in data.reminders" :key="r.id" class="reminder-row">
                <span class="r-date">{{ (r.created_at || '').slice(5, 10).replace('-', '/') }}</span>
                <span class="r-text" :title="r.content">{{ r.title }}</span>
              </div>
            </div>
            <p v-else class="reminder-empty">暂无教师提醒</p>
          </template>
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
.editorial-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
  padding-bottom: 14px;
  margin-bottom: 16px;
  border-bottom: 1px solid #e6e6e1;
}
.editorial-head h1 { margin: 0; font-size: 22px; font-weight: 600; color: #18181b; letter-spacing: -0.02em; }
.editorial-head p { margin: 5px 0 0; font-size: 13.5px; color: #71717a; }
.head-meta { display: flex; gap: 8px; flex-wrap: wrap; }
.meta-pill {
  padding: 4px 10px;
  border-radius: 6px;
  background: #ffffff;
  border: 1px solid #e6e6e1;
  font-size: 12.5px;
  color: #52525b;
}

.next-action-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  margin-bottom: 16px;
  border-left: 3px solid #18181b;
}
.next-action-card.u-done { border-left-color: #1b5e4a; background: #f6faf8; }
.next-action-card.u-warning { border-left-color: #c08a34; }
.next-action-card.u-danger { border-left-color: #b43c44; background: #fdf7f7; }
.na-kicker { font-size: 11.5px; font-weight: 600; color: #71717a; margin-bottom: 4px; }
.na-body h2 { margin: 0; font-size: 16.5px; font-weight: 600; color: #18181b; }
.na-body p { margin: 5px 0 0; font-size: 13px; color: #52525b; }

.overall-card { margin-bottom: 16px; }
.oc-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 12px; margin-bottom: 14px; }
.oc-head h3 { font-size: 15px; font-weight: 600; color: #18181b; margin: 0; }
.topic-sub { display: block; margin-top: 3px; font-size: 13px; color: #71717a; }
.oc-head strong { font-size: 30px; font-weight: 600; color: #1b5e4a; font-variant-numeric: tabular-nums; line-height: 1; }
.track-wrap { padding-top: 18px; }

.blockers-box {
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px solid #efefe9;
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.blockers-label { font-size: 12.5px; color: #71717a; font-weight: 500; }
.blocker-ok { font-size: 12.5px; color: #1b5e4a; font-weight: 500; }
.blocker-tags { display: flex; gap: 6px; flex-wrap: wrap; }
.blocker-chip {
  padding: 2px 9px;
  border-radius: 6px;
  font-size: 12px;
  color: #52525b;
  background: #f3f3ef;
  border: 1px solid #e6e6e1;
}

.progress-split {
  display: grid;
  grid-template-columns: minmax(0, 1.55fr) minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}
.side-stack { display: flex; flex-direction: column; gap: 16px; }
.section-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 12px; }
.section-head .block-title { margin: 0; }
.muted-tip { font-size: 12px; color: #a1a1aa; }

.stage-dossier { display: flex; flex-direction: column; gap: 8px; }
.dossier-row {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 14px;
  border: 1px solid #efefe9;
  border-radius: 9px;
  background: #fafaf8;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}
.dossier-row:hover { border-color: #d4d4cd; background: #ffffff; }
.dossier-row.current { border-color: #18181b; background: #ffffff; }
.dossier-row.done { background: #ffffff; }
.dossier-row.locked { opacity: 0.72; }

.dr-no {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 600;
  flex-shrink: 0;
  background: #ecece6;
  color: #52525b;
}
.dossier-row.done .dr-no { background: #edf5f1; color: #1b5e4a; }
.dossier-row.current .dr-no { background: #18181b; color: #ffffff; }

.dr-main { flex: 1; min-width: 0; }
.dr-top { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.dr-top strong { font-size: 13.5px; color: #18181b; }
.dr-note { margin: 4px 0 0; font-size: 12.5px; color: #52525b; line-height: 1.5; }
.dr-meta { display: flex; gap: 12px; flex-wrap: wrap; margin-top: 4px; font-size: 11.5px; color: #a1a1aa; font-variant-numeric: tabular-nums; }
.dr-go { font-size: 12.5px; color: #1b5e4a; flex-shrink: 0; font-weight: 500; }

.defense-published { margin: 0; color: #1b5e4a; font-weight: 600; font-size: 14px; }
.defense-score { margin-left: 10px; color: #18181b; font-variant-numeric: tabular-nums; }
.defense-muted { margin: 0; color: #71717a; font-size: 13px; line-height: 1.65; }

.status-tag {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 6px;
  font-size: 11.5px;
  line-height: 18px;
  font-weight: 500;
  flex-shrink: 0;
}
.s-passed { color: #1b5e4a; background: #edf5f1; }
.s-info { color: #3b5e73; background: #eef2f4; }
.s-warn { color: #925b0a; background: #fdf6e7; }
.s-high { color: #9f2831; background: #fceef0; }
.s-withdraw { color: #71717a; background: #f3f3ef; }

.risk-callout {
  background: #fafaf8;
  border: 1px solid #efefe9;
  border-radius: 8px;
  padding: 14px 16px;
}
.risk-callout strong { display: block; font-size: 13.5px; color: #18181b; line-height: 1.55; }
.risk-callout p { margin: 6px 0 10px; font-size: 12.5px; color: #71717a; }
h4 { font-size: 13.5px; font-weight: 600; color: #18181b; margin: 20px 0 10px; }
.reminder-list { display: flex; flex-direction: column; gap: 8px; }
.reminder-row {
  display: flex;
  gap: 10px;
  align-items: baseline;
  background: #fafaf8;
  border: 1px solid #efefe9;
  border-radius: 7px;
  padding: 9px 12px;
  font-size: 12.5px;
}
.r-date { color: #a1a1aa; flex-shrink: 0; font-variant-numeric: tabular-nums; white-space: nowrap; }
.r-text { color: #3f3f46; line-height: 1.55; word-break: break-word; }
.reminder-empty { color: #a1a1aa; font-size: 12.5px; margin: 0; }
.load-error { color: #71717a; font-size: 13.5px; }

@media (max-width: 1000px) {
  .progress-split { grid-template-columns: 1fr; }
}
</style>
