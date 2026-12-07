<template>
  <div class="my-selection">
    <StageStepperBar active-key="SELECTION" />
    <header class="page-heading">
      <div>
        <h1>我的选题</h1>
        <p>查看当前选题申请及审核状态</p>
      </div>
      <el-button @click="$router.push('/student/topics')">浏览题目中心</el-button>
    </header>

    <!-- 当前选题 -->
    <section class="page-card current-card">
      <div class="cc-head">
        <h3>当前选题</h3>
        <span v-if="current" class="status-tag" :class="statusClass(current.status)">{{ statusCn(current.status) }}</span>
      </div>
      <template v-if="current">
        <h2 class="cc-title">{{ current.topic_title || '题目已删除' }}</h2>
        <div class="cc-grid">
          <div class="cc-field"><span class="k">指导教师</span><b>{{ current.teacher_name || '待确认' }}</b></div>
          <div class="cc-field"><span class="k">申请时间</span><b>{{ fmt(current.created_at) }}</b></div>
          <div class="cc-field"><span class="k">审核时间</span><b>{{ fmt(current.review_time) }}</b></div>
          <div class="cc-field"><span class="k">审核人</span><b>{{ current.reviewer_name || '—' }}</b></div>
        </div>
        <div class="cc-comment">
          <span class="k">审核意见</span>
          <p>{{ current.review_comment || '暂无审核意见' }}</p>
        </div>
        <div v-if="current.status === 'APPROVED'" class="cc-next">
          <el-button type="primary" size="small" @click="$router.push('/student/opening')">选题已通过，进入开题报告 →</el-button>
        </div>
      </template>
      <el-empty v-else :description="items.length ? '当前没有进行中的选题申请' : '尚未申请题目'" :image-size="80">
        <el-button type="primary" @click="$router.push('/student/topics')">前往题目中心</el-button>
      </el-empty>
    </section>

    <!-- 选题记录（统一 el-table 范式） -->
    <section class="table-card record-card">
      <h3 class="rc-title">选题记录</h3>
      <el-table :data="pagedRecords" empty-text="暂无选题记录">
        <el-table-column prop="time" label="时间" width="150" />
        <el-table-column prop="topic" label="题目名称" min-width="240" />
        <el-table-column prop="action" label="操作" width="126" />
        <el-table-column prop="operator" label="操作人" width="96" align="center" />
        <el-table-column label="状态" width="94" align="center">
          <template #default="{ row }">
            <span class="status-tag" :class="row.cls">{{ row.status }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="96" align="center">
          <template #default="{ row }">
            <el-button v-if="row.cancelable" link type="danger" size="small" @click="cancel(row.raw)">撤销申请</el-button>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="records.length > pageSize" class="record-pager">
        <span class="page-total">共 {{ records.length }} 条</span>
        <el-pagination
          v-model:current-page="page" :page-size="pageSize" :total="records.length"
          background layout="prev, pager, next" size="small"
        />
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { selectionApi } from '@/api/business'
import StageStepperBar from '@/components/StageStepperBar.vue'

const items = ref<any[]>([])
const page = ref(1)
const pageSize = 10

const current = computed(() =>
  items.value.find(i => i.is_current && (i.status === 'APPROVED' || i.status === 'PENDING')))

interface RecordRow {
  key: string; time: string; topic: string; action: string
  operator: string; status: string; cls: string; cancelable: boolean; raw: any
}

const records = computed<RecordRow[]>(() => {
  const rows: RecordRow[] = []
  for (const s of items.value) {
    const time = fmt(s.created_at)
    rows.push({
      key: `${s.id}-submit`, time, topic: s.topic_title || '题目已删除',
      action: '提交选题申请', operator: '学生',
      status: s.status === 'PENDING' ? '待审核' : '已提交',
      cls: s.status === 'PENDING' ? 's-pending' : 's-info',
      cancelable: s.is_current && s.status === 'PENDING', raw: s,
    })
    if (s.review_time) {
      const approved = s.status === 'APPROVED'
      rows.push({
        key: `${s.id}-review`, time: fmt(s.review_time), topic: s.topic_title || '题目已删除',
        action: approved ? '教师审核通过' : '教师审核驳回',
        operator: s.reviewer_name || '教师',
        status: approved ? '已通过' : s.status === 'REJECTED' ? '未通过' : '已撤销',
        cls: approved ? 's-passed' : s.status === 'REJECTED' ? 's-failed' : 's-withdraw',
        cancelable: false, raw: s,
      })
    }
  }
  return rows
})

const pagedRecords = computed(() =>
  records.value.slice((page.value - 1) * pageSize, page.value * pageSize))

async function load() {
  const res = await selectionApi.mine()
  items.value = res.data
}

async function cancel(row: any) {
  await ElMessageBox.confirm('确定撤销该选题申请吗？撤销后可重新申请其他题目。', '撤销申请', { type: 'warning' })
  await selectionApi.cancel(row.id)
  ElMessage.success('已撤销')
  await load()
}

function statusCn(status: string) {
  return ({ PENDING: '待审核', APPROVED: '已通过', REJECTED: '未通过', CANCELLED: '已撤销' } as Record<string, string>)[status] || status
}
function statusClass(status: string) {
  return ({ PENDING: 's-pending', APPROVED: 's-passed', REJECTED: 's-failed', CANCELLED: 's-withdraw' } as Record<string, string>)[status] || 's-withdraw'
}
function fmt(value?: string | null) { return (value || '—').replace('T', ' ').slice(0, 16) }

onMounted(load)
</script>

<style scoped>
.page-heading {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}
.page-heading h1 { font-size: 22px; font-weight: 600; color: #18181b; letter-spacing: -0.02em; margin: 0 0 4px; }
.page-heading p { color: #71717a; font-size: 13px; margin: 0; }

.current-card { margin-bottom: 16px; }
.cc-head { display: flex; align-items: center; justify-content: space-between; }
.cc-head h3 { font-size: 15px; font-weight: 600; color: #18181b; margin: 0; }
.cc-title { font-size: 20px; font-weight: 600; color: #18181b; margin: 16px 0 18px; line-height: 1.45; }
.cc-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px 36px;
  margin-bottom: 18px;
}
.cc-field { display: flex; align-items: baseline; gap: 14px; font-size: 13.5px; }
.cc-field .k { width: 64px; flex-shrink: 0; color: #71717a; font-size: 12.5px; }
.cc-field b { color: #18181b; font-weight: 600; }
.cc-comment { display: flex; gap: 14px; font-size: 13.5px; }
.cc-comment .k { width: 64px; flex-shrink: 0; color: #71717a; font-size: 12.5px; padding-top: 2px; }
.cc-comment p {
  flex: 1;
  margin: 0;
  color: #3f3f46;
  line-height: 1.7;
  background: #fafaf8;
  border: 1px solid #efefe9;
  border-radius: 8px;
  padding: 10px 14px;
}
.cc-next { margin-top: 14px; display: flex; justify-content: flex-end; }

.rc-title { font-size: 15px; font-weight: 600; color: #18181b; margin: 0 0 14px; }
.muted { color: #a1a1aa; }
.record-pager { display: flex; align-items: center; justify-content: flex-end; gap: 12px; padding-top: 14px; }
.page-total { font-size: 12.5px; color: #71717a; }

/* 统一语义标签 */
.status-tag {
  display: inline-block;
  padding: 2px 9px;
  border-radius: 5px;
  font-size: 11.5px;
  line-height: 18px;
  font-weight: 500;
  white-space: nowrap;
}
.s-passed { color: #1b5e4a; background: #edf5f1; }
.s-pending { color: #925b0a; background: #fdf6e7; }
.s-info { color: #3b5e73; background: #eef2f4; }
.s-failed { color: #9f2831; background: #fceef0; }
.s-withdraw { color: #71717a; background: #f3f3ef; }

@media (max-width: 720px) {
  .cc-grid { grid-template-columns: 1fr; gap: 12px; }
  .cc-comment { flex-direction: column; gap: 6px; }
}
</style>
