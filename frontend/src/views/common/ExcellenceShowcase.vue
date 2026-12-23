<script setup lang="ts">
import RecordTable from '@/components/RecordTable.vue'
import { computed, onMounted, onScopeDispose, reactive, ref } from 'vue'
import { ArrowRight, Download, Grid, List, Lock, Medal, Search } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { excellenceApi, type ExcellenceCandidate } from '@/api/defense'
import { academicYearApi } from '@/api/common'
import { useUserStore } from '@/stores/user'
import AiSuggestion from '@/components/AiSuggestion.vue'
import { academicYear, aiEnabled } from '@/stores/app'
import ExcellenceNominationDialog from '@/components/ExcellenceNominationDialog.vue'
import { useReviewTarget } from '@/utils/useReviewTarget'
import { useWorkflowRefresh } from '@/utils/useWorkflowRefresh'
import { downloadBlob } from '@/utils/download'

interface ShowcaseWork {
  id: number
  academic_year: string
  award_level: string
  award_level_cn: string
  topic_title: string
  archive_title?: string
  student_name?: string
  teacher_name?: string
  college_name?: string
  major_name?: string
  keywords?: string
  abstract?: string
  consent_visibility?: string
  full_text_allowed: boolean
  public_file_name?: string
}

const recordId = ref<number>()
const focused = ref<number>()
const page = ref(1)
const size = 12
const total = ref(0)
let listRequest = 0

const userStore = useUserStore()
const canNominate = computed(() => userStore.role === 'TEACHER' || userStore.role === 'ADMIN')

const loading = ref(false)
const items = ref<ShowcaseWork[]>([])
const listMode = ref(false)
const failed = ref(false)
const highlights = ref(false)
const downloading = ref(false)
const years = ref<string[]>([])
const query = reactive({ academic_year: '', award_level: '', keyword: '' })

const year = computed(() => (query.academic_year || academicYear.value).split('-').at(-1))
function canRead(item: ShowcaseWork) {
  return item.consent_visibility === 'METADATA' || item.consent_visibility === 'FULL_TEXT'
}
function canDownload(item: ShowcaseWork) {
  return item.consent_visibility === 'FULL_TEXT' && item.full_text_allowed
}
function scope(item: ShowcaseWork) {
  return canDownload(item) ? '授权全文' : canRead(item) ? '公开题录' : '仅展示奖项'
}
const selected = computed(() => items.value.find(item => item.id === focused.value && canRead(item)))
const detailVisible = computed({
  get: () => !!selected.value,
  set: open => {
    if (!open) {
      focused.value = undefined
      highlights.value = false
    }
  },
})
function openWork(item: ShowcaseWork) {
  if (!canRead(item)) return
  highlights.value = false
  focused.value = item.id
}

async function load(background = false) {
  const request = ++listRequest
  if (!background) loading.value = true
  try {
    const res = await excellenceApi.showcase({
      academic_year: query.academic_year || undefined, award_level: query.award_level || undefined,
      record_id: recordId.value, keyword: query.keyword.trim() || undefined, page: page.value, page_size: size,
    })
    if (request !== listRequest) return
    failed.value = false
    const data = res.data
    total.value = data.total
    const last = Math.max(1, Math.ceil(data.total / size))
    if (page.value > last) {
      page.value = last
      return await load()
    }
    items.value = data.items
    if (!selected.value) detailVisible.value = false
  } catch {
    if (request === listRequest) {
      failed.value = true
      items.value = []
      detailVisible.value = false
      total.value = 0
    }
  } finally { if (request === listRequest) loading.value = false }
}

function search() {
  recordId.value = undefined
  page.value = 1
  focused.value = undefined
  void load()
}

function refreshConsent() {
  if (!document.hidden && !loading.value) void load(true)
}
window.addEventListener('focus', refreshConsent)
onScopeDispose(() => {
  listRequest++
  window.removeEventListener('focus', refreshConsent)
})

async function downloadFile(item: ShowcaseWork) {
  if (!canDownload(item) || downloading.value) return
  downloading.value = true
  try {
    const res: any = await excellenceApi.downloadShowcaseFile(item.id)
    downloadBlob(res instanceof Blob ? res : new Blob([res]), item.public_file_name || `${item.archive_title || '优秀论文'}.pdf`)
  } catch { await load(true) } finally { downloading.value = false }
}

// 教师/管理员快速推荐入口
const eligibleDrawer = ref(false)
const eligibleLoading = ref(false)
const eligibleList = ref<ExcellenceCandidate[]>([])
const eligiblePage = ref(1)
const eligibleTotal = ref(0)
const thresholds = ref<{ min_score: number; max_plagiarism: number }>()
const nomDialog = ref(false)
const candidate = ref<ExcellenceCandidate>()
let candidateRequest = 0

async function loadEligible() {
  if (!eligibleDrawer.value) return
  const request = ++candidateRequest
  eligibleLoading.value = true
  try {
    const { data } = await excellenceApi.eligible(query.academic_year || undefined, eligiblePage.value)
    if (request !== candidateRequest) return
    eligibleList.value = data.items
    eligibleTotal.value = data.total
    thresholds.value = data.thresholds
  } catch {
    if (request === candidateRequest) {
      eligibleList.value = []
      eligibleTotal.value = 0
    }
  } finally { if (request === candidateRequest) eligibleLoading.value = false }
}

function openEligibleDrawer() {
  eligibleDrawer.value = true
  eligiblePage.value = 1
  void loadEligible()
}

function openNominate(row: ExcellenceCandidate) {
  if (row.blocker) return ElMessage.info(row.blocker)
  if (row.nomination_status && row.nomination_status !== 'REJECTED') return ElMessage.info(row.nomination_status_cn)
  candidate.value = row
  nomDialog.value = true
}

const busy = () => nomDialog.value || eligibleDrawer.value || detailVisible.value
useReviewTarget(busy, row => {
  Object.assign(query, { academic_year: '', award_level: '', keyword: '' })
  page.value = 1
  recordId.value = row.id
  focused.value = row.id
  void load()
})
useReviewTarget(busy, row => openNominate(row as typeof row & ExcellenceCandidate), async ({ record_id }, signal) => {
  if (!canNominate.value) return { data: { items: [] } }
  const { data } = await excellenceApi.eligible(undefined, 1, Number(record_id), signal)
  return { data: { items: data.items.map((item: ExcellenceCandidate) => ({ ...item, id: item.cycle_id })) } }
}, 'candidate')
useWorkflowRefresh(async () => { await Promise.all([load(true), loadEligible()]) }, () => nomDialog.value)

onMounted(async () => {
  try {
    const { data } = await academicYearApi.list()
    years.value = data.years || []
  } catch { /* 静默 */ }
  if (!listRequest) await load()
})
</script>

<template>
  <div class="showcase">
    <header class="collection">
      <div>
        <span class="eyebrow">{{ year ? year + '　 /　 ' : '' }}SELECTED WORKS</span>
        <h1>优秀毕业设计展馆</h1>
        <p>收录校级与院级优秀作品，作者授权后可查看摘要或下载论文。</p>
      </div>
      <img src="/art/award.svg" alt="" />
    </header>

    <el-alert v-if="recordId" type="info" show-icon title="正在查看通知中的作品，关闭提示可浏览全部作品。" @close="search" />
    <form class="record-tools" role="search" @submit.prevent="search">
      <el-input v-model="query.keyword" :prefix-icon="Search" maxlength="100" clearable placeholder="搜索作品、作者、导师或关键词"
        aria-label="搜索展馆" @clear="search" />
      <el-select v-model="query.academic_year" placeholder="全部学年" clearable aria-label="学年" @change="search">
        <el-option v-for="y in years" :key="y" :label="y" :value="y" />
      </el-select>
      <el-select v-model="query.award_level" placeholder="奖项等级" clearable aria-label="奖项等级" @change="search">
        <el-option label="校级优秀" value="UNIVERSITY" />
        <el-option label="院级优秀" value="COLLEGE" />
      </el-select>
      <el-button native-type="submit">搜索</el-button>
      <el-button v-if="canNominate" type="primary" @click="openEligibleDrawer">推优候选名单</el-button>
      <span class="tool-end" aria-live="polite">共 {{ total }} 项作品</span>
      <button type="button" class="mode" :aria-label="listMode ? '切换为网格' : '切换为列表'" :title="listMode ? '切换为网格' : '切换为列表'"
        @click="listMode = !listMode">
        <el-icon><Grid v-if="!listMode" /><List v-else /></el-icon>
      </button>
    </form>

    <div v-loading="loading">
      <div v-if="!items.length" class="table-card">
        <el-empty v-if="failed" description="作品读取失败"><el-button @click="load()">重新读取</el-button></el-empty>
        <el-empty v-else-if="!loading" :description="recordId ? '这篇作品当前未展出' : '暂无符合条件的优秀作品'" />
      </div>
      <div v-else class="showcase-grid" :class="{ 'list-mode': listMode }">
        <article v-for="item in items" :key="item.id" class="work">
          <div class="card-top">
            <span class="badge" :class="{ gold: item.award_level === 'UNIVERSITY' }">
              <el-icon><Medal /></el-icon>{{ item.award_level_cn }}
            </span>
            <span class="year">{{ item.academic_year?.replace('-', ' — ') }}</span>
          </div>
          <h2>{{ item.archive_title || item.topic_title }}</h2>
          <div class="card-foot">
            <span>{{ scope(item) }}</span>
            <el-button v-if="canRead(item)" link type="primary" :aria-label="(canDownload(item) ? '查看全文' : '查看题录') + ' · ' + (item.archive_title || item.topic_title)"
              @click="openWork(item)">
              {{ canDownload(item) ? '查看全文' : '查看题录' }}<el-icon class="el-icon--right"><ArrowRight /></el-icon>
            </el-button>
            <el-icon v-else><Lock /></el-icon>
          </div>
        </article>
      </div>
      <el-pagination v-if="total > size" v-model:current-page="page" :page-size="size" :total="total" :pager-count="5"
        class="pagination-bar" layout="prev, pager, next, total" @current-change="focused = undefined; load()" />
    </div>

    <el-dialog v-model="detailVisible" title="获奖作品" width="720px" destroy-on-close>
      <article v-if="selected" class="work-detail">
        <div class="card-top">
          <span class="badge" :class="{ gold: selected.award_level === 'UNIVERSITY' }">
            <el-icon><Medal /></el-icon>{{ selected.award_level_cn }}
          </span>
          <span class="year">{{ selected.academic_year }}</span>
        </div>
        <h2>{{ selected.archive_title || selected.topic_title }}</h2>
        <p v-if="selected.consent_visibility === 'FULL_TEXT' && selected.student_name" class="byline">
          {{ [selected.student_name, selected.college_name, selected.major_name].filter(Boolean).join(' · ') }}
          <span v-if="selected.teacher_name">指导教师　{{ selected.teacher_name }}</span>
        </p>
        <h3>摘要</h3>
        <p>{{ selected.abstract || '暂无摘要' }}</p>
        <p v-if="selected.keywords"><b>关键词</b>　{{ selected.keywords }}</p>
        <p v-if="canDownload(selected)" class="file">{{ selected.public_file_name }}</p>
        <p v-else-if="selected.consent_visibility === 'FULL_TEXT'" class="file">作者已授权公开全文，暂无可下载的论文原件。</p>
        <AiSuggestion
          v-if="aiEnabled && highlights && (selected.abstract || selected.keywords)"
          :key="JSON.stringify([selected.id, selected.consent_visibility, selected.archive_title, selected.abstract, selected.keywords])"
          scene="showcase_digest" title="作品亮点" :payload="{ nomination_id: selected.id }"
          @stale="detailVisible = false; load(true)" v-slot="{ result }">
          <p>{{ result.one_liner }}</p>
          <ul><li v-for="(point, i) in result.highlights" :key="i">{{ point }}</li></ul>
        </AiSuggestion>
      </article>
      <template #footer>
        <div v-if="selected" class="workspace-actions">
          <el-button v-if="aiEnabled && (selected.abstract || selected.keywords)" @click="highlights = !highlights">
            {{ highlights ? '收起亮点' : '阅读 AI 亮点' }}
          </el-button>
          <el-button v-if="canDownload(selected)" type="primary" :icon="Download" :loading="downloading" @click="downloadFile(selected)">
            下载全文
          </el-button>
          <el-button @click="detailVisible = false">关闭</el-button>
        </div>
      </template>
    </el-dialog>

    <el-drawer v-if="canNominate" v-model="eligibleDrawer" size="min(800px, 100vw)" title="推优候选名单">
      <el-alert v-if="thresholds"
        type="info"
        :closable="false"
        show-icon
        style="margin-bottom: 12px"
        :title="`当前推优门槛：终期正式答辩成绩 ≥ ${thresholds.min_score} 分，查重率 ≤ ${thresholds.max_plagiarism}%。`"
      />
      <div>
        <RecordTable label="推优候选名单" :rows="eligibleList" row-key="cycle_id" :loading="eligibleLoading" empty="暂无已发布终期成绩达标的候选学生"
          :columns="[
            { field: 'student', label: '学生', width: '16%', placement: 'title' },
            { field: 'topic_title', label: '课题' },
            { field: 'final_score', label: '终期分', width: '10%' },
            { field: 'rate', label: '查重率', width: '11%' },
            { field: 'state', label: '状态', width: '14%', placement: 'status' },
            { field: 'actions', label: '操作', width: '22%', placement: 'actions' },
          ]">
          <template #student="{ row }">
            <strong>{{ row.student_name }}</strong>
            <div class="muted">{{ row.student_no }}</div>
          </template>
          <template #rate="{ row }">
            <el-tag v-if="row.plagiarism_rate != null" size="small" :type="row.plagiarism_ok ? 'success' : 'danger'" effect="plain">
              {{ row.plagiarism_rate }}%
            </el-tag>
            <span v-else class="muted">—</span>
          </template>
          <template #state="{ row }">
            <el-tag v-if="row.nomination_status" size="small" :type="row.nomination_status === 'APPROVED' ? 'success' : row.nomination_status === 'REJECTED' ? 'danger' : 'warning'">
              {{ row.nomination_status_cn }}
            </el-tag>
            <span v-else class="muted">未提名</span>
          </template>
          <template #actions="{ row }">
            <span v-if="row.blocker" class="muted">{{ row.blocker }}</span>
            <el-button
              v-else-if="!row.nomination_status || row.nomination_status === 'REJECTED'"
              size="small"
              type="primary"
              text
              :disabled="!row.plagiarism_ok"
              @click="openNominate(row)"
            >{{ row.previous_reason ? '修改后重报' : '提名推优' }}</el-button>
          </template>
        </RecordTable>
      </div>
      <el-pagination v-if="eligibleTotal > 20" v-model:current-page="eligiblePage" :page-size="20" :total="eligibleTotal"
                     :pager-count="5" class="pagination-bar" layout="prev, pager, next, total" @current-change="loadEligible" />
    </el-drawer>

    <ExcellenceNominationDialog v-if="nomDialog && candidate" v-model="nomDialog" :student="candidate"
                                @saved="loadEligible" @stale="loadEligible" />
  </div>
</template>

<style scoped>
.collection {
  background: var(--gx-navy); color: white; border-radius: 18px; display: flex; min-height: 192px;
  align-items: center; justify-content: space-between; padding: 24px 34px; position: relative; overflow: hidden;
}
.collection > div { position: relative; z-index: 1; }
.collection img { position: absolute; height: 100%; width: auto; right: 3%; top: 0; }
.eyebrow { display: flex; align-items: center; gap: 10px; font: 600 11px/20px var(--gx-mono); letter-spacing: .14em; color: var(--gx-butter); }
.eyebrow::before { content: ''; width: 28px; height: 2px; background: var(--gx-apricot); }
.collection h1 { font: 600 30px/1.5 var(--gx-serif); margin: 4px 0; }
.collection p { color: var(--gx-cloud); font-size: 14px; margin: 0; line-height: 1.65; }
.record-tools { margin: 22px 0; gap: 10px 12px; }
.record-tools > .el-select { width: 140px; }
.tool-end, .muted, .card-foot, .year { font-size: 13px; color: var(--gx-text-sub); }
.mode { display: grid; place-items: center; width: 34px; height: 36px; background: none; border: 0; color: var(--gx-link); font-size: 20px; cursor: pointer; }
.showcase > .el-alert { margin-top: 16px; }
.showcase-grid { display: grid; gap: 16px; grid-template-columns: repeat(3, minmax(0, 1fr)); }
.work {
  border-radius: var(--gx-radius-lg); border: 1px solid var(--gx-border); background: var(--gx-surface);
  padding: 22px 22px 18px; min-height: 268px; display: flex; flex-direction: column; gap: 16px;
}
.work:has(button):is(:hover, :focus-within) { border-color: var(--gx-lavender); box-shadow: var(--gx-shadow-sm); }
.card-top, .badge, .card-foot, .byline { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.card-top, .card-foot, .byline { justify-content: space-between; }
.badge { color: var(--gx-link); font-size: 14px; font-weight: 550; }
.badge .el-icon { width: 38px; height: 38px; background: var(--gx-wash); font-size: 20px; border-radius: 11px; }
.badge.gold { color: var(--gx-warning); }
.badge.gold .el-icon { background: var(--gx-warning-bg); }
.year { font: 12px/1.55 var(--gx-mono); }
.work h2, .work-detail h2 { margin: 0; font-size: 17px; line-height: 1.75; font-weight: 600; color: var(--gx-text-main); overflow-wrap: anywhere; }
.card-foot { margin-top: auto; border-top: 1px solid var(--gx-border); padding-top: 12px; min-height: 50px; }
.card-foot .el-button { min-height: 36px; }
.card-foot > .el-icon { font-size: 16px; }
.list-mode { grid-template-columns: 1fr; }
.list-mode .work { display: grid; grid-template-columns: 230px minmax(0, 1fr) 180px; align-items: center; min-height: 0; padding-block: 16px; gap: 28px; }
.list-mode .card-foot { padding: 0; margin: 0; border: none; }
.list-mode h2 { font-size: 15px; }
.work-detail { overflow-wrap: anywhere; }
.work-detail h2 { font-size: 20px; margin: 14px 0; }
.work-detail p { white-space: pre-wrap; margin: 12px 0; line-height: 1.9; }
.work-detail h3 { margin: 18px 0 0; color: var(--gx-text-main); font-size: 15px; border-top: 1px solid var(--gx-border); padding-top: 16px; }
.byline, .file { color: var(--gx-text-sub); font-size: 13px; }
.workspace-actions { justify-content: flex-end; }
@media (max-width: 1220px) {
  .showcase-grid:not(.list-mode) { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .collection img { right: 0; }
}
@media (max-width: 920px) {
  .collection p { max-width: 330px; }
  .list-mode .work { grid-template-columns: minmax(0, 1fr); gap: 8px; }
}
@media (max-width: 700px) {
  .collection { min-height: 180px; padding: 18px; align-items: flex-start; }
  .collection img { right: -50px; top: auto; bottom: -14px; height: 128px; opacity: .86; }
  .collection h1 { font-size: 22px; }
  .collection p { font-size: 12px; max-width: 56%; }
  .eyebrow { font-size: 10px; }
  .record-tools { margin: 16px 0; gap: 9px; }
  .record-tools > .el-input { flex-basis: 100%; }
  .record-tools > .el-select { flex: 1 1 110px; }
  .showcase-grid:not(.list-mode) { grid-template-columns: minmax(0, 1fr); }
  .work { padding: 16px 16px 10px; min-height: 188px; }
  .work h2 { font-size: 16px; }
  .card-foot { padding-top: 4px; min-height: 40px; }
  .badge .el-icon { width: 30px; height: 30px; font-size: 17px; }
}
@media (max-width: 380px) {
  .collection img { height: 103px; right: -38px; }
  .collection h1 { font-size: 20px; }
}
</style>
