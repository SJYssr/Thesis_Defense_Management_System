<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { aiApi, listKnowledgeMaterials, uploadApi } from '@/api/common'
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

const docs = shallowRef<AiDocument[] | null>(null)
const documentsFailed = ref(false)
const config = ref<any>(null)
const configFailed = ref(false)
const indexing = ref<number | 'all' | null>(null)
const deletingId = ref<number | null>(null)
const busy = computed(() => indexing.value !== null || deletingId.value !== null)
const chunkDrawerVisible = ref(false)
const chunkLoading = ref(false)
const chunkDoc = ref<AiDocument | null>(null)
const chunkItems = ref<any[]>([])
const chunkTotal = ref(0)
const chunkPage = ref(1)
const chunkKeyword = ref('')

async function loadChunks() {
  if (!chunkDoc.value) return
  chunkLoading.value = true
  try {
    const res: any = await aiApi.documentChunks(chunkDoc.value.id, {
      page: chunkPage.value,
      size: 15,
      keyword: chunkKeyword.value.trim() || undefined,
    })
    chunkItems.value = res.data?.items || []
    chunkTotal.value = res.data?.total || 0
  } catch { /* 已提示 */ }
  finally { chunkLoading.value = false }
}

function openChunks(row: AiDocument) {
  chunkDoc.value = row
  chunkPage.value = 1
  chunkKeyword.value = ''
  chunkDrawerVisible.value = true
  void loadChunks()
}
let timer: ReturnType<typeof setTimeout> | undefined
let documentRequest: AbortController | undefined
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

async function loadDocuments() {
  if (disposed) return
  clearTimeout(timer)
  documentRequest?.abort()
  const controller = new AbortController()
  documentRequest = controller
  documentsFailed.value = false
  try {
    const items = await listKnowledgeMaterials(controller.signal)
    if (controller.signal.aborted) return
    docs.value = items
    if (items.some(d => ['WAITING', 'PROCESSING', 'PARTIAL'].includes(d.index_status) || d.index_retry_at)) {
      timer = setTimeout(loadDocuments, 5000)
    }
  } catch {
    if (!controller.signal.aborted) documentsFailed.value = true
  } finally {
    if (documentRequest === controller) documentRequest = undefined
  }
}
async function index(id?: number) {
  if (busy.value) return
  indexing.value = id ?? 'all'
  try {
    if (id != null) {
      const res = await aiApi.indexDocument(id)
      if (res.data?.status === 'PARTIAL') ElMessage.warning('材料已保存，向量索引等待后台补建')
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
  void loadDocuments()
})
onBeforeUnmount(() => {
  disposed = true
  clearTimeout(timer)
  documentRequest?.abort()
})
</script>
<template>
  <header class="student-heading"><h1>AI 知识准备</h1><p>查看毕业论文、阶段报告和源码的索引。已有材料可在此补建索引。</p></header>
  <section class="page-card knowledge-panel">
    <h3 class="block-title">答辩材料</h3>
    <p>上传本人的报告或源码后，系统会为当前毕业课题建立索引，供视频答辩自动取用。</p>
    <div class="practice-uploads">
      <el-upload v-for="item in kinds" :key="item.kind" :show-file-list="false"
                 :accept="policy?.practice?.[item.kind]?.join(',')" :disabled="!policy?.practice?.[item.kind]?.length || !!uploading"
                 :before-upload="(file: File) => upload(item.kind, file)">
        <el-button :loading="uploading === item.kind" :disabled="!policy?.practice?.[item.kind]?.length || !!uploading">{{ item.label }}</el-button>
      </el-upload>
      <el-button v-if="policyFailed" link type="primary" @click="loadPolicy">重新读取上传设置</el-button>
      <span v-else-if="!policy" role="status">正在读取上传设置…</span>
    </div>
    <div v-if="documentsFailed" class="load-status" role="status">
      {{ docs ? '材料列表刷新失败，当前显示上次读取的结果。' : '材料列表读取失败。' }}
      <el-button link type="primary" @click="loadDocuments">重新读取材料</el-button>
    </div>
    <el-table v-if="docs" :data="docs" row-key="id" empty-text="暂无材料">
      <el-table-column prop="document_name" label="文档" min-width="220" />
      <el-table-column label="类型" width="110">
        <template #default="{ row }">{{ TYPE_CN[row.document_type] || row.document_type }}</template>
      </el-table-column>
      <el-table-column label="大小" width="90">
        <template #default="{ row }">{{ fmtSize(row.file_size) }}</template>
      </el-table-column>
      <el-table-column prop="chunk_count" label="片段数" width="85" />
      <el-table-column label="索引状态" width="110"><template #default="{ row }"><StatusTag :status="row.index_retry_at ? 'RETRY_WAIT' : row.index_status" /></template></el-table-column>
      <el-table-column label="最近更新" width="170"><template #default="{ row }">{{ (row.indexed_at || row.created_at || '—').replace('T', ' ').slice(0, 19) }}</template></el-table-column>
      <el-table-column label="操作" width="210">
        <template #default="{ row }">
          <el-button link type="primary" :disabled="!row.chunk_count" @click="openChunks(row)">查看切片</el-button>
          <el-button link type="primary" :loading="indexing === row.id" :disabled="busy" @click="index(row.id)">重建索引</el-button>
          <el-button
            link
            type="danger"
            :loading="deletingId === row.id"
            :disabled="busy || row.index_status === 'PROCESSING'"
            @click="removeDoc(row)"
          >
            删除
          </el-button>
        </template>
      </el-table-column>
    </el-table>
    <el-skeleton v-else-if="!documentsFailed" :rows="3" aria-label="正在读取材料列表" aria-busy="true" />
    <el-alert v-for="d in docs?.filter(d => d.error_message)" :key="d.id" type="error" :title="`${d.document_name}：${d.error_message}`" :closable="false" style="margin-top:12px" />
    <div class="knowledge-info">
      <h3 class="block-title">RAG 检索配置</h3>
      <div v-if="configFailed" class="load-status" role="status">
        检索配置读取失败。<el-button link type="primary" @click="loadConfig">重新读取配置</el-button>
      </div>
      <div class="knowledge-grid">
        <template v-if="config">
          <div><span>个人知识范围</span><strong>{{ config.personal_scope?.join(' / ') || '—' }}</strong></div>
          <div><span>全局知识范围</span><strong>{{ config.global_scope?.join(' / ') || '—' }}</strong></div>
          <div><span>Top K</span><strong>{{ config.default_top_k ?? '—' }}</strong></div>
          <div><span>检索策略</span><strong>{{ config.retrieval || '—' }}</strong></div>
          <div><span>多轮问题重写</span><strong>{{ config.query_rewrite || '—' }}</strong></div>
        </template>
        <el-skeleton v-else-if="!configFailed" :rows="1" aria-label="正在读取检索配置" aria-busy="true" />
        <div><span>索引完成</span><strong>{{ docs ? indexedCount + ' / ' + docs.length + ' 份' : '—' }}</strong></div>
      </div>
      <p class="knowledge-note">AI 功能仅用于练习与知识准备，结果不计入正式成绩；个人知识库与其它学生完全隔离。</p>
    </div>
    <div class="knowledge-actions">
      <el-button @click="$router.push('/student/material')">上传材料</el-button>
      <el-button :loading="indexing === 'all'" :disabled="busy" @click="index()">同步并索引本期材料</el-button>
      <el-button type="primary" @click="$router.push('/student/ai-defense')">开始模拟答辩</el-button>
    </div>
  </section>

  <el-drawer v-model="chunkDrawerVisible" :title="`文档检索切片 · ${chunkDoc?.document_name || ''}`" size="min(680px, 94vw)" append-to-body>
    <div style="display:flex;gap:8px;margin-bottom:14px">
      <el-input v-model="chunkKeyword" clearable placeholder="搜索章节标题或切片正文关键词…" @keyup.enter="chunkPage = 1; loadChunks()" @clear="chunkPage = 1; loadChunks()" />
      <el-button type="primary" @click="chunkPage = 1; loadChunks()">筛选</el-button>
    </div>
    <div v-loading="chunkLoading" style="display:flex;flex-direction:column;gap:10px">
      <el-empty v-if="!chunkLoading && !chunkItems.length" description="暂无匹配的知识切片" :image-size="56" />
      <article v-for="c in chunkItems" :key="c.id" style="padding:12px 14px;border:1px solid #e6e6e1;border-radius:8px;background:#fafaf8">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:6px;font-size:12px">
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">
            <el-tag size="small" effect="plain">#{{ c.chunk_index + 1 }}</el-tag>
            <strong style="color:#18181b">{{ c.section_title || '未分节正文' }}</strong>
          </div>
          <div style="display:flex;align-items:center;gap:6px">
            <span style="color:#71717a">约 {{ c.token_count }} tokens</span>
            <el-tag size="small" :type="c.vector_indexed ? 'success' : 'warning'" effect="light">
              {{ c.vector_indexed ? '已入向量索引' : '待补建向量' }}
            </el-tag>
          </div>
        </div>
        <div style="font-size:13px;line-height:1.68;color:#3f3f46;white-space:pre-wrap;word-break:break-word">{{ c.content }}</div>
      </article>
    </div>
    <div v-if="chunkTotal > 15" style="margin-top:14px;display:flex;justify-content:flex-end">
      <el-pagination v-model:current-page="chunkPage" :page-size="15" :total="chunkTotal" layout="prev, pager, next, total" @current-change="loadChunks" />
    </div>
  </el-drawer>
</template>
<style scoped>
.practice-uploads { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; margin: 12px 0 18px; }
.load-status { display: flex; align-items: center; gap: 8px; margin: 12px 0; }
.knowledge-panel { min-height: 620px; }
.knowledge-info { margin-top: 36px; }
.knowledge-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.knowledge-grid > div { background: #fafaf8; border: 1px solid #e6e6e1; padding: 14px 16px; border-radius: 8px; }
.knowledge-grid span { display: block; color: #71717a; font-size: 12px; margin-bottom: 6px; }
.knowledge-grid strong { font-size: 13.5px; font-weight: 600; color: #18181b; }
.knowledge-note { color: #71717a; font-size: 12px; margin-top: 16px; }
.knowledge-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 26px; }
@media (max-width: 800px) { .knowledge-grid { grid-template-columns: 1fr; } .knowledge-actions { flex-wrap: wrap; } }
</style>
