<script setup lang="ts">
import KnowledgeSearch from '@/components/KnowledgeSearch.vue'
import LayoutCheck from '@/components/LayoutCheck.vue'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { CircleCheck, Clock, Document, FolderOpened, Refresh, Search, Upload, Warning } from '@element-plus/icons-vue'
import MetricStrip from '@/components/MetricStrip.vue'
import StatusFilters from '@/components/StatusFilters.vue'
import { usePageSection } from '@/utils/usePageSection'
import { progressApi } from '@/api/business'
import { formatDateTime } from '@/utils/datetime'
import { useRouter } from 'vue-router'
import { usePracticeMaterials } from '@/utils/usePracticeMaterials'
import { aiApi, uploadApi } from '@/api/common'
import type { AiDocument, PracticeMaterialKind, UploadPolicy } from '@/types/api'
import StatusTag from '@/components/StatusTag.vue'

const TYPE_CN: Record<string, string> = {
  PRACTICE_REPORT: '练习报告', SOURCE_CODE: '源代码', DESIGN: '设计作品', MANUAL: '说明文档', THESIS: '论文', OPENING_REPORT: '开题报告', MIDTERM_REPORT: '中期报告', FINAL_REPORT: '终期报告',
  TOPIC: '题目信息', TEACHER_COMMENT: '教师评语', DEFENSE_RULE: '答辩规范', REFERENCE: '参考资料',
}
const policy = ref<UploadPolicy | null>(null)
const policyFailed = ref(false)
const uploading = ref<PracticeMaterialKind | null>(null)
const kinds = [{ kind: 'REPORT', label: '上传报告草稿' }, { kind: 'SOURCE_CODE', label: '上传项目源码' }] as const

async function loadPolicy() {
  policyFailed.value = false
  try { policy.value = (await uploadApi.policy()).data } catch { policyFailed.value = true }
}

async function upload(kind: PracticeMaterialKind, file: File) {
  if (!policy.value || uploading.value) return false
  const extensions = policy.value.practice?.[kind] || []
  const limit = policy.value.practice_max_upload_size_mb?.[kind] ?? policy.value.max_upload_size_mb
  if (!extensions.some(ext => file.name.toLowerCase().endsWith(ext.toLowerCase()))) {
    ElMessage.warning('请选择支持的文件格式：' + extensions.join('、'))
    return false
  }
  if (limit && file.size > limit * 1024 * 1024) {
    ElMessage.warning('单文件大小上限为 ' + limit + ' MB')
    return false
  }
  uploading.value = kind
  try {
    await aiApi.uploadPracticeMaterial(kind, file)
    ElMessage.success('已添加到个人练习材料库')
  } catch { /* 请求层显示上传失败原因。 */ }
  finally {
    uploading.value = null
    await loadDocuments()
  }
  return false
}

const router = useRouter()
const { documents: docs, ready, pending, failed, problem: documentsFailed, load: loadDocuments } =
  usePracticeMaterials('knowledge')
const progress = usePageSection(async () => (await progressApi.mine()).data)
const current = computed(() => docs.value?.filter(doc => doc.practice_state || doc.practice_eligible) || [])
const filter = ref('all')
const materialTabs = computed(() => [
  { label: '全部', value: 'all', count: docs.value?.length },
  { label: '本期材料', value: 'current', count: current.value.length },
  { label: '可练习', value: 'ready', count: ready.value.length },
  { label: '索引中', value: 'pending', count: pending.value },
  { label: '需要处理', value: 'failed', count: failed.value },
])
const filtered = computed(() => {
  if (filter.value === 'current') return current.value
  if (filter.value === 'ready') return ready.value
  if (filter.value === 'all') return docs.value ?? []
  return current.value.filter(row => row.practice_state === filter.value.toUpperCase())
})

function stateLabel(row: AiDocument) {
  if (row.index_status === 'PARTIAL' && row.index_retry_at && row.practice_state) return '仅关键词'
  if (row.practice_eligible) return '可练习'
  if (row.practice_state === 'FAILED') return '需要处理'
  if (row.practice_state === 'PENDING') return row.index_retry_at ? '等待重试' : '准备中'
  return ''
}
const config = ref<any>(null)
const configFailed = ref(false)
const indexing = ref<number | 'all' | null>(null)
const deletingId = ref<number | null>(null)
const busy = computed(() => !!uploading.value || indexing.value !== null || deletingId.value !== null)
const chunkDrawerVisible = ref(false)
const chunkLoading = ref(false)
const chunkDoc = ref<AiDocument | null>(null)
const chunkItems = ref<any[]>([])
const chunkTotal = ref(0)
const chunkPage = ref(1)
const chunkKeyword = ref('')

const chunkFailed = ref(false)
let chunkRequest = 0
async function loadChunks() {
  if (!chunkDoc.value) return
  const request = ++chunkRequest
  chunkFailed.value = false
  chunkLoading.value = true
  chunkItems.value = []
  chunkTotal.value = 0
  try {
    const res: any = await aiApi.documentChunks(chunkDoc.value.id, {
      page: chunkPage.value,
      size: 15,
      keyword: chunkKeyword.value.trim() || undefined,
    })
    if (request !== chunkRequest) return
    chunkItems.value = res.data?.items || []
    chunkTotal.value = res.data?.total || 0
  } catch {
    if (request === chunkRequest) chunkFailed.value = true
  } finally {
    if (request === chunkRequest) chunkLoading.value = false
  }
}

function openChunks(row: AiDocument) {
  chunkDoc.value = row
  chunkPage.value = 1
  chunkKeyword.value = ''
  chunkDrawerVisible.value = true
  void loadChunks()
}
let disposed = false

const indexedCount = computed(() => docs.value?.filter(d => d.index_status === 'SUCCESS').length ?? 0)

function fmtSize(size: number | null | undefined) {
  if (size == null) return '—'
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(0)} KB`
  return `${(size / 1024 / 1024).toFixed(1)} MB`
}

async function loadConfig() {
  configFailed.value = false
  try { config.value = (await aiApi.ragConfig()).data } catch { configFailed.value = true }
}

async function index(id?: number) {
  if (busy.value) return
  indexing.value = id ?? 'all'
  try {
    if (id != null) {
      const res = await aiApi.indexDocument(id)
      if (res.data?.status === 'PARTIAL') ElMessage.warning(res.data.message || '材料已保存，向量索引等待后台补建')
      else ElMessage.success(res.data?.message || '文档索引已更新')
    } else {
      const res = await aiApi.indexReports()
      if (res.data?.failed_document_ids?.length || res.data?.partial_document_ids?.length) ElMessage.warning(res.message)
      else ElMessage.success(res.message)
    }
  } catch { /* 请求层已显示索引失败原因。 */ }
  finally {
    try { await loadDocuments() } finally { indexing.value = null }
  }
}

async function removeDoc(row: AiDocument) {
  if (busy.value) return
  try {
    await ElMessageBox.confirm(
      `确定删除「${row.document_name}」吗？将同步移除该文档的检索片段与向量索引（不影响已提交的正式毕业材料）。`,
      '删除知识库文档',
      { type: 'warning', confirmButtonText: '确认删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  if (disposed || busy.value) return
  deletingId.value = row.id
  try {
    await aiApi.deleteDocument(row.id)
    ElMessage.success('已删除知识库文档')
  } catch {
    /* 请求层已显示错误原因 */
  } finally {
    await loadDocuments()
    deletingId.value = null
  }
}
onMounted(() => {
  void loadPolicy()
  void loadConfig()
})
onBeforeUnmount(() => { disposed = true; chunkRequest++ })
</script>

<template>
  <div class="knowledge">
    <header class="workspace-heading has-actions">
      <div>
        <h1>知识准备</h1>
        <p>本期材料经解析并核对来源后，才会用于模拟答辩。</p>
      </div>
      <div class="workspace-actions">
        <el-button @click="router.push('/student/ai-chat')">知识问答</el-button>
        <el-button type="primary" :disabled="busy" @click="router.push('/student/ai-defense')">开始模拟答辩</el-button>
      </div>
    </header>
    <MetricStrip :active="filter" :items="[
      { key: 'current', label: '本期材料', icon: FolderOpened, value: docs ? current.length : null, unit: '份' },
      { key: 'ready', label: '可用于练习', icon: CircleCheck, tone: 'ok', value: docs ? ready.length : null, unit: '份' },
      { key: 'pending', label: '索引中', icon: Clock, tone: 'warn', value: docs ? pending : null, unit: '份' },
      { key: 'failed', label: '需要处理', icon: Warning, tone: 'alert', value: docs ? failed : null, unit: '份' },
    ]" @select="filter = $event" />

    <div class="knowledge-grid">
      <section class="table-card">
        <div class="panel-head">
          <h2>材料与索引</h2>
          <div class="file-actions">
            <KnowledgeSearch />
            <el-button link type="primary" :icon="Refresh" :disabled="busy" @click="loadDocuments">刷新状态</el-button>
          </div>
        </div>
        <StatusFilters label="材料状态" :value="filter" :options="materialTabs" @change="filter = $event" />
        <div v-if="documentsFailed" class="load-status" role="status">
          {{ docs ? '材料列表刷新失败，当前显示上次读取的结果。' : '材料列表读取失败。' }}
          <el-button link type="primary" @click="loadDocuments">重新读取材料</el-button>
        </div>
        <el-skeleton v-if="!docs && !documentsFailed" :rows="4" aria-label="正在读取材料列表" aria-busy="true" />
        <el-empty v-else-if="docs && !filtered.length" :image-size="80" :description="!docs.length ? '还没有材料，可上传报告草稿或项目源码' : '当前筛选下没有材料'" />
        <article v-for="row in filtered" :key="row.id" class="material">
          <el-icon class="file-icon"><Document /></el-icon>
          <div class="file-info">
            <h3>{{ row.document_name }}</h3>
            <p>
              {{ TYPE_CN[row.document_type] || row.document_type }} · {{ fmtSize(row.file_size) }}
              <span v-if="row.chunk_count"> · {{ row.chunk_count }} 个片段</span>
              <span v-if="!row.practice_state && !row.practice_eligible"> · 未纳入本期练习</span>
            </p>
            <p class="date">{{ formatDateTime(row.indexed_at || row.created_at) }}</p>
          </div>
          <el-tag v-if="stateLabel(row)" class="state" :type="row.practice_eligible ? 'success' : row.practice_state === 'FAILED' ? 'danger' : 'warning'">
            {{ stateLabel(row) }}
          </el-tag>
          <StatusTag v-else class="state" :status="row.index_retry_at ? 'RETRY_WAIT' : row.index_status" />
          <p v-if="row.error_message" class="index-error" :class="{ partial: row.index_status === 'PARTIAL' }">
            {{ row.error_message }}
          </p>
          <div class="file-actions">
            <LayoutCheck v-if="row.layout_available && row.file_id" :input="{ source: 'document', document_id: row.id, file_id: row.file_id }" :disabled="busy" />
            <el-button link type="primary" :disabled="!row.chunk_count" @click="openChunks(row)">查看片段</el-button>
            <el-button link type="primary" :loading="indexing === row.id"
              :disabled="busy || row.index_status === 'PROCESSING'" @click="index(row.id)">重建索引</el-button>
            <el-button link type="danger" :loading="deletingId === row.id"
              :disabled="busy || row.index_status === 'PROCESSING'" @click="removeDoc(row)">删除</el-button>
          </div>
        </article>
        <div class="footnote" role="status" aria-live="polite">
          <p v-if="pending">正在准备 {{ pending }} 份材料，就绪后自动更新。</p>
          <p>模拟答辩只使用本期标为“可练习”的材料。练习结果不计入正式成绩。</p>
        </div>
        <details class="config">
          <summary>检索配置与索引进度</summary>
          <div v-if="configFailed" class="load-status" role="status">
            检索配置读取失败。<el-button link type="primary" @click="loadConfig">重新读取配置</el-button>
          </div>
          <dl v-if="config">
            <div><dt>个人知识范围</dt><dd>{{ config.personal_scope?.join(' / ') || '—' }}</dd></div>
            <div><dt>共享知识范围</dt><dd>{{ config.global_scope?.join(' / ') || '—' }}</dd></div>
            <div><dt>检索条数</dt><dd>{{ config.default_top_k ?? '—' }}</dd></div>
            <div><dt>检索策略</dt><dd>{{ config.retrieval || '—' }}</dd></div>
            <div><dt>多轮问题重写</dt><dd>{{ config.query_rewrite || '—' }}</dd></div>
            <div><dt>全部材料索引</dt><dd>{{ docs ? indexedCount + ' / ' + docs.length + ' 份' : '—' }}</dd></div>
          </dl>
          <el-skeleton v-else-if="!configFailed" :rows="2" aria-label="正在读取检索配置" aria-busy="true" />
        </details>
      </section>

      <aside>
        <section class="table-card practice-uploads">
          <h2>添加练习材料</h2>
          <p>练习材料仅供个人使用，不会替代正式提交的原件。</p>
          <el-upload v-for="item in kinds" :key="item.kind" :show-file-list="false"
            :accept="policy?.practice?.[item.kind]?.join(',')" :disabled="!policy?.practice?.[item.kind]?.length || busy"
            :before-upload="(file: File) => upload(item.kind, file)">
            <el-button :icon="Upload" :loading="uploading === item.kind" :disabled="!policy?.practice?.[item.kind]?.length || busy">{{ item.label }}</el-button>
            <template #tip>
              <small v-if="policy?.practice?.[item.kind]?.length">
                {{ policy.practice[item.kind]?.join('、') }} · 单个文件最大 {{ policy.practice_max_upload_size_mb?.[item.kind] ?? policy.max_upload_size_mb }} MB
              </small>
            </template>
          </el-upload>
          <el-button v-if="policyFailed" link type="primary" @click="loadPolicy">重新读取上传设置</el-button>
          <span v-else-if="!policy" role="status">正在读取上传设置…</span>
          <el-button type="primary" :loading="indexing === 'all'" :disabled="busy" @click="index()">同步并索引本期材料</el-button>
        </section>
        <section class="table-card topic">
          <h2>关联课题</h2>
          <el-skeleton v-if="progress.status === 'loading'" :rows="2" />
          <div v-else-if="progress.status === 'error'" role="status">
            课题读取失败。<el-button link type="primary" @click="progress.load">重试</el-button>
          </div>
          <template v-else>
            <h3>{{ progress.data?.selection?.topic_title || progress.data?.topic_title || '本期尚未确定课题' }}</h3>
            <dl>
              <div><dt>材料归属</dt><dd>{{ progress.data?.student_name || '—' }}</dd></div>
              <div><dt>学年</dt><dd>{{ progress.data?.academic_year || '—' }}</dd></div>
            </dl>
          </template>
          <el-button @click="router.push('/student/material')">管理毕业材料</el-button>
        </section>
        <div class="help"><el-icon><Warning /></el-icon><div><b>未能完成索引？</b><p>请检查文档是否包含可读取的文字，重新上传原件后再重建索引。</p></div></div>
      </aside>
    </div>
  </div>

  <el-drawer v-model="chunkDrawerVisible" :title="`文档检索片段 · ${chunkDoc?.document_name || ''}`"
    size="min(680px, 97vw)" append-to-body class="chunk-drawer">
    <form class="record-tools" role="search" @submit.prevent="chunkPage = 1; loadChunks()">
      <el-input v-model="chunkKeyword" :prefix-icon="Search" clearable placeholder="搜索章节或正文关键词"
        aria-label="搜索检索片段" @clear="chunkPage = 1; loadChunks()" />
      <el-button type="primary" native-type="submit">筛选</el-button>
    </form>
    <div v-loading="chunkLoading" class="chunks">
      <div v-if="chunkFailed" role="status">片段读取失败。<el-button link type="primary" @click="loadChunks">重试</el-button></div>
      <el-empty v-else-if="!chunkLoading && !chunkItems.length" description="暂无匹配的知识片段" :image-size="56" />
      <article v-for="c in chunkItems" :key="c.id">
        <div class="chunk-head">
          <el-tag size="small">#{{ c.chunk_index + 1 }}</el-tag>
          <strong>{{ c.section_title || '未分节正文' }}</strong>
          <span>约 {{ c.token_count }} tokens</span>
          <el-tag size="small" :type="c.vector_indexed ? 'success' : 'warning'">{{ c.vector_indexed ? '已入向量索引' : '待补建向量' }}</el-tag>
        </div>
        <p>{{ c.content }}</p>
      </article>
    </div>
    <el-pagination v-if="chunkTotal > 15" v-model:current-page="chunkPage" :page-size="15" :total="chunkTotal"
      :pager-count="5" class="pagination-bar" layout="prev, pager, next, total" @current-change="loadChunks" />
  </el-drawer>
</template>

<style scoped>
.knowledge-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(300px, 33%); align-items: start; gap: 20px; }
.knowledge-grid h2 { font-size: 18px; font-weight: 600; margin: 0; }
.knowledge-grid h3 { font-size: 15px; font-weight: 550; margin: 0; line-height: 1.65; overflow-wrap: anywhere; }
.panel-head, .file-actions, .load-status, dl div, .chunk-head { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.panel-head { justify-content: space-between; margin-bottom: 18px; }
.load-status, .index-error { background: var(--gx-danger-bg); border-radius: 10px; padding: 10px 14px; color: var(--gx-danger); font-size: 13px; }
.material { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: start; gap: 6px 14px; padding: 14px 0; }
.material + .material { border-top: 1px solid var(--gx-border); }
.file-icon { width: 42px; height: 42px; border-radius: 12px; font-size: 22px; color: var(--gx-link); background: var(--gx-wash); }
.file-info p, .footnote p, aside p { margin: 4px 0 0; color: var(--gx-text-sub); line-height: 1.65; font-size: 13px; }
.file-info .date { font-size: 12px; font-variant-numeric: tabular-nums; }
.file-actions, .index-error { grid-column: 2/-1; }
.index-error.partial { background: var(--gx-surface-subtle); color: var(--gx-text-body); line-height: 1.65; }
.file-actions { gap: 12px; }
.file-actions .el-button { font-size: 13px; margin: 0; min-height: 30px; }
.footnote { background: var(--gx-surface-subtle); padding: 12px 14px; border-radius: 10px; margin-top: 10px; }
.footnote p { margin: 0; }
summary { cursor: pointer; color: var(--gx-link); font-size: 13px; margin-top: 18px; }
dl { margin: 10px 0; }
dl div { justify-content: space-between; font-size: 13px; padding: 7px 0; }
dt { color: var(--gx-text-sub); }
dd { margin: 0; overflow-wrap: anywhere; }
aside { display: grid; gap: 18px; min-width: 0; }
aside .table-card { display: grid; gap: 12px; margin: 0; }
aside .el-button, aside :deep(.el-upload) { width: 100%; }
aside .el-button { margin: 0; }
aside small { display: block; margin-top: 6px; color: var(--gx-text-sub); overflow-wrap: anywhere; line-height: 1.55; }
.help { display: flex; align-items: flex-start; gap: 10px; color: var(--gx-warning); background: var(--gx-warning-bg); padding: 16px; border-radius: 12px; font-size: 14px; }
.help .el-icon { font-size: 18px; }
.help p { color: inherit; }
:global(.chunk-drawer .el-drawer__title) { overflow-wrap: anywhere; }
.chunks { display: grid; gap: 12px; min-height: 100px; }
.chunks article { border: 1px solid var(--gx-border); border-radius: 12px; background: var(--gx-surface-subtle); padding: 14px; overflow-wrap: anywhere; }
.chunk-head { color: var(--gx-text-sub); font-size: 12px; }
.chunk-head strong { color: var(--gx-text-main); margin-right: auto; }
.chunks p { white-space: pre-wrap; font-size: 13px; line-height: 1.75; margin: 8px 0 0; }
.pagination-bar { flex-wrap: wrap; }
@media (max-width: 1150px) {
  .knowledge-grid { grid-template-columns: minmax(0, 1fr); }
  aside { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .help { grid-column: 1/-1; }
}
@media (max-width: 700px) {
  aside { grid-template-columns: minmax(0, 1fr); }
  .knowledge-grid, aside { gap: 14px; }
  .material { grid-template-columns: minmax(0, 1fr) auto; }
  .file-actions, .index-error { grid-column: 1/-1; }
  .file-icon { display: none; }
  .panel-head { margin-bottom: 8px; }
  .knowledge-grid h2 { font-size: 16px; }
}
</style>
