<script setup lang="ts">
import { useWorkflowRefresh } from '@/utils/useWorkflowRefresh'
import FileDownload from '@/components/FileDownload.vue'
import { FolderOpened, Lock, Files, Search, DocumentAdd, Upload, Check } from '@element-plus/icons-vue'
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { archiveApi } from '@/api/defense'
import { uploadApi } from '@/api/common'
import type { ArchiveEligibility, ArchiveEligibleFile, ArchiveFileRole, UploadKind, UploadPolicy } from '@/types/api'

const packages = ref<any[]>([])
const loaded = ref(false)
const listFailed = ref(false)
const publicOnly = ref(false)
const page = ref(1)
const total = ref(0)
let packageRequest = 0
const opening = ref(false)
const target = ref<{ cycle: number; review: number; suggested: number } | null>(null)
const outdated = computed(() => !!target.value && (
  target.value.cycle !== eligibility.value?.cycle_id || target.value.review !== eligibility.value?.review_version
))
const detailVisible = ref(false)
const detail = ref<any | null>(null)

/** P9: 学生自助归档资格; null = 接口未返回, 此时不出告警也不放行提交(避免误报) */
const eligibility = ref<ArchiveEligibility | null>(null)

const submitVisible = ref(false)
const submitting = ref(false)
const uploading = ref(false)

/** 提交表单字段(题名/摘要/关键词), 全部可选 —— 只有文件是必填 */
const form = ref<{ title: string; abstract: string; keywords: string }>({ title: '', abstract: '', keywords: '' })

/** 已勾选的文件与用途; 未勾选的不进 payload(后端 files 是 min_length=1) */
const picked = ref<{ file_id: number; file_role: ArchiveFileRole; name: string; size?: number }[]>([])

const selectedSize = computed(() => picked.value.every(item => item.size != null)
  ? sizeText(picked.value.reduce((total, item) => total + (item.size || 0), 0)) : null)

function roleName(role: ArchiveFileRole) {
  return FILE_ROLES.find(item => item.value === role)?.label || '其他附件'
}

const filePage = ref(1)
const filePageSize = 20
const fileSearch = ref('')
const fileKeyword = ref('')
const loadingFiles = ref(false)
const fileLoadError = ref(false)
let fileRequest = 0

const policy = ref<UploadPolicy | null>(null)

/**
 * 归档文件可用的扩展名分组(不是扩展名清单本身)。
 * 具体扩展名由 GET /files/upload-policy 下发, 前端不另立清单 —— 与毕业材料提交同一口径。
 */
const ARCHIVE_KINDS: UploadKind[] = ['DOCUMENT', 'ARCHIVE', 'IMAGE', 'MEDIA']

/** file_role 是后端的强取值, 前端只做下拉, 不许自由输入 */
const FILE_ROLES: { value: ArchiveFileRole; label: string }[] = [
  { value: 'THESIS', label: '毕业论文' },
  { value: 'DESIGN', label: '设计作品' },
  { value: 'SOURCE_CODE', label: '源代码' },
  { value: 'MANUAL', label: '说明文档' },
  { value: 'VIDEO', label: '演示视频' },
  { value: 'OTHER', label: '其他附件' },
]

/** 由策略生成 accept; 策略未就绪时返回 undefined(交给后端兜底), 不能写 '*' */
function acceptOf(): string | undefined {
  const p = policy.value
  if (!p) return undefined
  const exts = ARCHIVE_KINDS.flatMap((k) => p.by_kind[k] ?? [])
  return exts.length ? exts.join(',') : undefined
}

const policyHint = computed(() => {
  const p = policy.value
  if (!p) return ''
  const total = Object.values(p.by_kind).reduce((n, list) => n + list.length, 0)
  const parts = ['支持 ' + total + ' 种格式(文档/压缩包/图片/音视频)']
  if (p.max_upload_size_mb > 0) parts.push('单文件 ≤ ' + p.max_upload_size_mb + 'MB')
  if (p.max_upload_daily_mb > 0) parts.push('每日合计 ≤ ' + p.max_upload_daily_mb + 'MB')
  return parts.join(', ')
})

function extensionOf(name: string): string {
  const i = name.lastIndexOf('.')
  return i >= 0 ? name.slice(i).toLowerCase() : ''
}

/** 上传前预校验: 扩展名与大小先本地拦一遍, 给出具体原因而不是等后端 40010 一行提示 */
function precheck(file: File): string | null {
  const p = policy.value
  if (!p) return null
  const ext = extensionOf(file.name)
  if (!ext || !p.allowed_extensions.includes(ext)) {
    return '不支持的文件类型: ' + (ext || '(无扩展名)')
  }
  if (p.max_upload_size_mb > 0 && file.size > p.max_upload_size_mb * 1024 * 1024) {
    return '文件超过 ' + p.max_upload_size_mb + 'MB 限制(当前 ' + (file.size / 1024 / 1024).toFixed(2) + 'MB)'
  }
  return null
}

const availableFiles = computed(() => fileLoadError.value ? [] : eligibility.value?.files || [])
const fileTotal = computed(() => eligibility.value?.file_total ?? availableFiles.value.length)

/**
 * 资格通过还要看归档包现状: PENDING 重复提交会被后端拒("归档申请审核中"),
 * ARCHIVED 再提交等于重复归档 —— 这两种情况禁用按钮, 缺口由上方 el-alert 说明。
 * REVOKED 放行: 撤回后重新提交复用同一条记录(后端按 cycle_id 唯一处理)。
 */
const canSubmitArchive = computed(() => {
  const e = eligibility.value
  if (!e || fileLoadError.value || e.eligible !== true) return false
  return e.package_status !== 'PENDING' && e.package_status !== 'ARCHIVED'
})

function sizeText(size?: number): string {
  if (!size) return '—'
  if (size < 1024) return size + ' B'
  if (size < 1024 ** 2) return (size / 1024).toFixed(1) + ' KB'
  return (size / 1024 ** 2).toFixed(2) + ' MB'
}

function isPicked(fileId: number): boolean {
  return picked.value.some((x) => x.file_id === fileId)
}

function roleOf(fileId: number): ArchiveFileRole {
  return picked.value.find((x) => x.file_id === fileId)?.file_role ?? 'OTHER'
}

function setRole(fileId: number, role: ArchiveFileRole): void {
  const item = picked.value.find((x) => x.file_id === fileId)
  if (item) item.file_role = role
}

/** 勾选/取消; 只有一个文件时默认 THESIS(论文本身), 其余默认 OTHER */
function toggleFile(file: ArchiveEligibleFile, checked?: boolean): void {
  const next = checked === undefined ? !isPicked(file.file_id) : checked
  if (!next) {
    picked.value = picked.value.filter((x) => x.file_id !== file.file_id)
    return
  }
  if (isPicked(file.file_id)) return
  picked.value.push({ file_id: file.file_id, name: file.original_name, size: file.size, file_role: picked.value.length === 0 ? 'THESIS' : 'OTHER' })
}

async function loadPolicy() {
  try {
    policy.value = (await uploadApi.policy()).data
  } catch {
    policy.value = null
  }
}

async function load() {
  const current = ++packageRequest
  listFailed.value = false
  try {
    const res = await archiveApi.search({ mine: !publicOnly.value, public_only: publicOnly.value, page: page.value })
    if (current !== packageRequest) return
    packages.value = res.data.items || []
    total.value = res.data.total
    loaded.value = true
  } catch {
    if (current !== packageRequest) return
    packages.value = []
    total.value = 0
    listFailed.value = true
  }
}

function switchScope() {
  packages.value = []
  loaded.value = false
  page.value = 1
  total.value = 0
  void load()
}

async function loadEligibility() {
  const current = ++fileRequest
  loadingFiles.value = true
  fileLoadError.value = false
  try {
    const res = await archiveApi.eligibility({ page: filePage.value, page_size: filePageSize, keyword: fileKeyword.value || undefined })
    if (current === fileRequest) eligibility.value = res.data
  } catch {
    if (current === fileRequest) fileLoadError.value = true
  } finally {
    if (current === fileRequest) loadingFiles.value = false
  }
}

function findFiles() {
  fileKeyword.value = fileSearch.value.trim()
  filePage.value = 1
  void loadEligibility()
}

function changeFilePage(page: number) {
  if (filePage.value === page) return
  filePage.value = page
  void loadEligibility()
}

async function openDetail(p: any) {
  const res = await archiveApi.detail(p.id)
  detail.value = res.data
  detailVisible.value = true
}

async function grant(p: any, visibility: string) {
  const scope = visibility === 'FULL_TEXT' ? '作者及导师信息、全文和归档包内可下载的文件' : '题目、摘要与关键词'
  try {
    await ElMessageBox.confirm(`将向系统内其他用户公开《${p.title || p.topic_title}》的${scope}。确认公开？`,
      '确认公开范围', { type: 'warning', confirmButtonText: '确认公开' })
  } catch { return }
  await archiveApi.grantConsent(p.id, visibility)
  ElMessage.success(visibility === 'FULL_TEXT' ? '已公开全文' : '已公开题目与摘要')
  load()
}

async function revoke(p: any) {
  await ElMessageBox.confirm('撤回后，其他用户无法再查看授权内容或下载文件。获奖课题名和奖项仍在校内展馆展示。确认撤回？', '撤回公开', { type: 'warning' })
  await archiveApi.revokeConsent(p.id)
  ElMessage.success('已撤回公开')
  load()
}

async function openSubmit() {
  if (opening.value || submitVisible.value) return
  opening.value = true
  try { await prepareSubmit() } finally { opening.value = false }
}

async function prepareSubmit() {
  picked.value = []
  filePage.value = 1
  fileSearch.value = ''
  fileKeyword.value = ''
  form.value = { title: '', abstract: '', keywords: '' }
  if (!policy.value) await loadPolicy()
  await loadEligibility()
  if (fileLoadError.value || !canSubmitArchive.value) return
  const application = eligibility.value
  if (!application?.cycle_id) return
  target.value = {
    cycle: application.cycle_id, review: application.review_version, suggested: application.suggested?.files.length || 0,
  }
  if (application.suggested) {
    form.value.title = application.suggested.title ?? ''
    picked.value = application.suggested.files.map(file => ({
      file_id: file.file_id, name: file.original_name, size: file.size, file_role: file.file_role,
    }))
  } else if (application.package_status === 'REVOKED' && application.package_id) {
    const { data } = await archiveApi.detail(application.package_id)
    form.value = { title: data.title || '', abstract: data.abstract || '', keywords: data.keywords || '' }
    for (const file of data.files || []) {
      if (file.reusable !== false) {
        picked.value.push({ file_id: file.file_id, name: file.original_name, size: file.size, file_role: file.file_role })
      }
    }
  }
  submitVisible.value = true
}

/** 现场上传: 先 precheck 再调 /files/upload, 成功即把返回的 id 加入可选列表并自动勾选 */
async function handleUpload(file: File): Promise<boolean> {
  if (!policy.value || uploading.value || submitting.value) return false
  const blocked = precheck(file)
  if (blocked) {
    ElMessage.error(blocked)
    return false
  }
  uploading.value = true
  try {
    // business_type 只用于孤儿文件清理口径; 配额用尽(40013)与单文件超限(40010)由请求层分别提示
    const res = await uploadApi.file(file, { business_type: 'ARCHIVE_PACKAGE' })
    const item: ArchiveEligibleFile = {
      file_id: res.data.id,
      original_name: res.data.original_name,
      size: res.data.size,
      extension: res.data.extension ?? null,
      uploaded_at: null,
    }
    toggleFile(item, true)
    filePage.value = 1
    fileKeyword.value = fileSearch.value = ''
    await loadEligibility()
    ElMessage.success('上传成功，已加入归档文件清单')
  } catch {
    /* 已提示 */
  } finally {
    uploading.value = false
  }
  return false
}

async function submitArchive() {
  if (uploading.value || submitting.value || !target.value || outdated.value || !canSubmitArchive.value) return
  if (!picked.value.length) {
    ElMessage.warning('请至少选择 1 个归档文件后再提交')
    return
  }
  submitting.value = true
  try {
    await archiveApi.submitStudent({
      expected_cycle_id: target.value.cycle,
      expected_review: target.value.review,
      title: form.value.title.trim() || undefined,
      abstract: form.value.abstract.trim() || undefined,
      keywords: form.value.keywords.trim() || undefined,
      files: picked.value.map((x) => ({ file_id: x.file_id, file_role: x.file_role })),
    })
    submitVisible.value = false
    publicOnly.value = false
    switchScope()
    ElMessage.success('已提交归档，等待学院确认')
    await loadEligibility()
  } catch (error: any) {
    if (error?.response?.status === 409) await loadEligibility()
    // 保留输入，禁止版本变化后静默重试。
  } finally {
    submitting.value = false
  }
}

onMounted(() => {
  load()
  loadEligibility()
})

useWorkflowRefresh(() => Promise.all([load(), loadEligibility()]),
  () => opening.value || detailVisible.value || submitVisible.value || uploading.value || submitting.value || loadingFiles.value)
</script>


<template>
  <header class="student-heading archive-actions">
    <div>
      <h1>成果归档</h1>
      <p>核对终稿和源文件，查看学院确认状态，管理公开范围。</p>
    </div>
    <div class="button-row">
      <el-button @click="$router.push('/student/my-defense')">正式答辩结论</el-button>
      <el-button v-if="canSubmitArchive && !publicOnly" type="primary" :icon="Upload" :loading="opening" @click="openSubmit">提交归档</el-button>
    </div>
  </header>

  <div class="switcher">
    <el-radio-group v-model="publicOnly" aria-label="成果范围" @change="switchScope">
      <el-radio-button :value="false">我的成果</el-radio-button>
      <el-radio-button :value="true">他人公开成果</el-radio-button>
    </el-radio-group>
    <small v-if="loaded">共 {{ total }} 项成果</small>
  </div>

  <template v-if="!publicOnly">
    <div v-if="fileLoadError && !submitVisible" role="status">归档资格读取失败。<el-button link type="primary" @click="loadEligibility">重试</el-button></div>
    <section v-else-if="eligibility && !eligibility.eligible" class="page-card archive-guide">
      <el-icon><Lock /></el-icon>
      <div><h2>暂不能提交归档</h2><p>{{ eligibility.reason || '通过正式答辩和毕业材料审核后，可在这里提交成果。' }}</p></div>
      <el-button @click="$router.push('/student/progress')">查看毕业条件</el-button>
    </section>
    <el-alert v-else-if="eligibility?.package_status === 'PENDING'" class="eligible-alert" type="warning"
      :closable="false" show-icon title="归档待学院确认" description="学院确认后，方可设置公开范围。" />
  </template>
  <div v-if="listFailed" role="status">成果列表读取失败。<el-button link type="primary" @click="load">重试</el-button></div>
  <el-skeleton v-else-if="!loaded" :rows="4" aria-label="正在读取归档成果" aria-busy="true" />
  <section v-else-if="!packages.length && (publicOnly || eligibility?.eligible)" class="page-card blank">
    <el-icon><FolderOpened /></el-icon>
    <h2>{{ publicOnly ? '暂无他人公开的成果' : '暂无归档成果' }}</h2>
    <p v-if="!publicOnly && canSubmitArchive">点击「提交归档」核对材料清单，选择要提交的文件。</p>
    <p v-if="publicOnly">同学选择公开的毕业成果会显示在这里。</p>
  </section>
  <div v-for="p in packages" :key="p.id" class="page-card pkg-card">
    <div class="pkg-head">
      <el-icon class="folder"><FolderOpened /></el-icon>
      <strong class="pkg-title">{{ p.title || p.topic_title || '毕业设计成果' }}</strong>
      <el-tag size="small" :type="p.status === 'ARCHIVED' ? 'success' : p.status === 'PENDING' ? 'warning' : 'info'">
        {{ p.status === 'PENDING' ? '待学院确认' : p.status_cn }}
      </el-tag>
      <el-tag size="small" :type="p.visibility === 'PRIVATE' ? 'info' : 'warning'">{{ p.visibility_cn }}</el-tag>
    </div>
    <div class="pkg-meta">
      <span>{{ p.academic_year }} 学年</span>
      <span v-if="publicOnly && p.student_name">{{ p.student_name }}</span>
      <span v-if="p.result_score != null">答辩成绩 {{ p.result_score }} 分（{{ p.result_decision === 'PASS' ? '通过' : p.result_decision === 'FAIL' ? '不通过' : '待修改/延期' }}）</span>
      <span v-if="p.archived_at">归档于 {{ p.archived_at?.replace('T', ' ').slice(0, 16) || '—' }}</span>
      <span>{{ p.file_count }} 个文件</span>
      <el-button v-if="!publicOnly || p.visibility === 'FULL_TEXT'" type="primary" link :icon="Files" @click="openDetail(p)">查看文件清单</el-button>
    </div>
    <el-alert v-if="p.status === 'REVOKED' && p.review_comment" type="warning" :closable="false" :title="p.review_comment" />
    <p v-if="p.abstract" class="pkg-abstract">{{ p.abstract }}</p>
    <div v-if="p.keywords" class="pkg-keywords"><span v-for="(word, i) in p.keywords.split(/[，,;；]/).filter(Boolean)" :key="i">{{ word.trim() }}</span></div>

    <div v-if="!publicOnly && p.status === 'ARCHIVED' && p.visibility === 'PRIVATE'" class="consent-row">
      <div class="permission"><b><el-icon><Lock /></el-icon> 仅限授权查看</b>
        <p>公开题录后可查看摘要和关键词。公开全文还将展示作者和导师信息，并允许下载。获奖成果会在校内展馆列出题名和奖项。</p>
      </div>
      <el-button size="small" plain type="primary" @click="grant(p, 'METADATA')">公开题目与摘要</el-button>
      <el-button size="small" plain type="warning" @click="grant(p, 'FULL_TEXT')">公开全文</el-button>
    </div>
    <div v-else-if="!publicOnly && p.status === 'ARCHIVED'" class="consent-row">
      <span class="hint">当前公开范围　{{ p.visibility_cn }}</span>
      <el-button size="small" plain type="danger" @click="revoke(p)">撤回公开</el-button>
    </div>
  </div>

  <el-pagination v-if="total > 20" v-model:current-page="page" :total="total" :page-size="20"
                 layout="prev, pager, next" @current-change="load" />

  <el-dialog v-model="submitVisible" title="提交成果归档" width="min(1040px, 94vw)" destroy-on-close
             :close-on-click-modal="false" :close-on-press-escape="!uploading && !submitting" :show-close="!uploading && !submitting">
    <el-alert v-if="outdated" class="eligible-alert" type="warning" :closable="false"
              title="归档流程已更新，请保留填写的文字，关闭后重新核对申请。" />
    <el-alert v-else-if="target?.suggested" class="eligible-alert" type="info" :closable="false"
              :title="`已带入本期审核通过的 ${target.suggested} 份材料。请核对原件和用途，可取消勾选或补充文件。`" />
    <div class="submission">
      <section>
        <header class="picker-head">
          <h2>归档清单</h2>
          <el-upload :show-file-list="false" :accept="acceptOf()" :disabled="!policy || uploading || submitting" :before-upload="handleUpload">
            <el-button :icon="DocumentAdd" :disabled="!policy || submitting" :loading="uploading">添加成果文件</el-button>
          </el-upload>
        </header>
        <p v-if="policy" class="hint">{{ policyHint }}</p>
        <p v-else role="status">上传规则读取失败。<el-button link type="primary" @click="loadPolicy">重试</el-button></p>
        <form class="picker-bar" @submit.prevent="findFiles">
          <el-input v-model="fileSearch" :prefix-icon="Search" clearable aria-label="搜索归档文件" placeholder="按文件名搜索" @clear="findFiles" />
          <el-button native-type="submit">搜索</el-button>
        </form>
        <div v-if="fileLoadError" role="status">可选文件读取失败。<el-button link type="primary" @click="loadEligibility">重试</el-button></div>
        <div v-else v-loading="loadingFiles" class="file-list">
          <p v-if="!availableFiles.length" class="hint">{{ fileKeyword ? '未找到匹配文件' : '尚无可归档文件，请先添加成果文件。' }}</p>
          <div v-for="row in availableFiles" :key="row.file_id" class="file-choice" :class="{ picked: isPicked(row.file_id) }">
            <el-checkbox :aria-label="'选择 ' + row.original_name" :disabled="submitting" :model-value="isPicked(row.file_id)" @change="toggleFile(row)" />
            <span class="extension">{{ (row.extension || row.original_name.split('.').pop() || '文件').replace(/^\./, '').toUpperCase().slice(0, 5) }}</span>
            <div class="filename">
              <b>{{ row.original_name }}</b>
              <small>{{ sizeText(row.size) }}　{{ row.uploaded_at?.slice(0, 10) }}</small>
              <FileDownload :file-id="row.file_id" :filename="row.original_name" />
            </div>
            <el-select :aria-label="row.original_name + ' 用途'" :model-value="roleOf(row.file_id)" size="small"
              :disabled="!isPicked(row.file_id) || submitting" @change="(v: ArchiveFileRole) => setRole(row.file_id, v)">
              <el-option v-for="r in FILE_ROLES" :key="r.value" :label="r.label" :value="r.value" />
            </el-select>
          </div>
        </div>
        <el-pagination v-if="fileTotal > filePageSize" :current-page="filePage" :page-size="filePageSize"
                       :total="fileTotal" :pager-count="5" layout="prev, pager, next" @current-change="changeFilePage" />
        <el-form class="metadata" label-position="top" :disabled="submitting">
          <el-form-item label="成果题名"><el-input v-model="form.title" maxlength="255" show-word-limit placeholder="选填，填写最终题名" /></el-form-item>
          <el-form-item label="摘要"><el-input v-model="form.abstract" type="textarea" :rows="3" placeholder="选填" /></el-form-item>
          <el-form-item label="关键词"><el-input v-model="form.keywords" maxlength="500" placeholder="选填，多个关键词用逗号分隔" /></el-form-item>
        </el-form>
      </section>
      <section class="checklist">
        <h2>提交前核对</h2>
        <div class="picker-head"><span>学年</span><b>{{ eligibility?.academic_year }}</b></div>
        <div class="picker-head"><span>已选文件</span><b>{{ picked.length }} 份<span v-if="selectedSize && picked.length"> / {{ selectedSize }}</span></b></div>
        <ul v-if="picked.length" class="selected-files">
          <li v-for="file in picked" :key="file.file_id">
            <el-icon><Check /></el-icon><span>{{ file.name }}<small>{{ roleName(file.file_role) }}</small></span>
            <el-button link type="primary" :disabled="submitting" :aria-label="'移除 ' + file.name" @click="picked = picked.filter(item => item.file_id !== file.file_id)">移除</el-button>
          </li>
        </ul>
        <p v-else class="hint">至少选择 1 份成果文件。</p>
        <div class="permission"><b><el-icon><Lock /></el-icon> 默认仅限授权查看</b>
          <p>提交后由学院核对文件，确认归档后可设置公开范围。</p>
        </div>
      </section>
    </div>
    <template #footer>
      <el-button :disabled="uploading || submitting" @click="submitVisible = false">取消</el-button>
      <el-button type="primary" :loading="submitting" :disabled="uploading || loadingFiles || !canSubmitArchive || outdated || !picked.length" @click="submitArchive">提交归档</el-button>
    </template>
  </el-dialog>

  <el-dialog v-model="detailVisible" title="归档文件清单" width="min(700px, 94vw)" destroy-on-close>
    <template v-if="detail">
      <h2>{{ detail.title || detail.topic_title }}</h2>
      <p v-if="detail.abstract" class="pkg-abstract">{{ detail.abstract }}</p>
      <div v-for="file in detail.files" :key="file.id" class="file-detail">
        <div class="filename">
          <b>{{ file.original_name }}</b>
          <small>{{ roleName(file.file_role) }}　/　{{ sizeText(file.size) }}</small>
        </div>
        <FileDownload :file-id="file.id" :filename="file.original_name" :disabled="!detail.can_download" archive />
        <details v-if="file.sha256"><summary>SHA-256 校验值</summary><code>{{ file.sha256 }}</code></details>
      </div>
      <p v-if="!detail.files?.length" class="hint">没有可查看的文件。</p>
      <p v-else-if="!detail.can_download" class="hint">当前授权范围不包含原件预览和下载。</p>
    </template>
  </el-dialog>
</template>

<style scoped>
h2 { margin: 0; font-size: 17px; line-height: 1.6; color: var(--gx-text-main); overflow-wrap: anywhere; }
b { font-weight: 550; }
.archive-actions, .button-row, .switcher, .pkg-head, .pkg-meta, .consent-row, .archive-guide,
.picker-head, .picker-bar, .file-choice, .file-detail, .selected-files li {
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
}
.archive-actions, .switcher, .picker-head { justify-content: space-between; }
.button-row .el-button, .consent-row .el-button { margin: 0; }
.switcher { margin-bottom: 18px; }
.archive-guide { gap: 16px; }
.archive-guide > div, .permission, .filename { flex: 1; min-width: 0; }
.archive-guide p, .blank p, .permission p, small, .hint { color: var(--gx-text-sub); font-size: 13px; line-height: 1.7; margin: 4px 0 0; }
.archive-guide, .eligible-alert, .pkg-card { margin-bottom: 16px; }
.archive-guide > .el-icon, .folder, .blank .el-icon { color: var(--gx-link); font-size: 22px; height: 44px; width: 44px; border-radius: 12px; background: var(--gx-wash); flex: none; }
.blank { min-height: 280px; display: grid; align-content: center; justify-items: center; text-align: center; gap: 10px; }
.pkg-card { overflow-wrap: anywhere; }
.pkg-head { gap: 12px; }
.pkg-title { margin-right: auto; font-size: 18px; line-height: 1.65; color: var(--gx-text-main); }
.pkg-meta { gap: 8px 24px; font-size: 13px; color: var(--gx-text-sub); margin: 16px 0; }
.pkg-abstract { color: var(--gx-text-body); line-height: 1.9; margin-bottom: 14px; white-space: pre-wrap; overflow-wrap: anywhere; }
.pkg-keywords { display: flex; flex-wrap: wrap; gap: 8px; }
.pkg-keywords span { font-size: 12px; padding: 4px 10px; border-radius: 7px; background: var(--gx-page-bg); color: var(--gx-text-body); }
.consent-row, .file-detail { margin-top: 20px; padding-top: 20px; border-top: 1px solid var(--gx-border); }
.permission { max-width: 700px; margin-right: auto; }
.permission b { display: flex; align-items: center; gap: 6px; }
.permission p { text-wrap: pretty; }
.submission { display: grid; grid-template-columns: minmax(0, 1.8fr) minmax(260px, 1fr); align-items: start; gap: 24px; }
.picker-bar { margin: 16px 0; flex-wrap: nowrap; }
.file-list { min-height: 74px; }
.file-choice { display: grid; grid-template-columns: 20px auto minmax(0, 1fr) 124px; margin-bottom: 10px; border: 1px solid var(--gx-border); border-radius: 10px; padding: 12px; }
.file-choice.picked { background: #f8f9ff; border-color: var(--gx-primary-border); }
.extension { background: var(--gx-primary-light); color: var(--gx-link); border-radius: 8px; width: 42px; padding: 12px 0; text-align: center; font: 600 12px var(--gx-mono); }
.filename { display: grid; gap: 4px; overflow-wrap: anywhere; }
.filename small, .selected-files small { display: block; margin: 0; font-size: 12px; }
.checklist { border-radius: 12px; padding: 18px; background: var(--gx-surface-subtle); overflow-wrap: anywhere; }
.checklist .picker-head { margin-block: 14px; font-size: 13px; }
.selected-files, .checklist .permission { margin: 16px 0 0; padding: 16px 0 0; border-top: 1px solid var(--gx-border); }
.selected-files li { flex-wrap: nowrap; font-size: 13px; align-items: start; }
.selected-files li + li { margin-top: 12px; }
.selected-files .el-icon { color: var(--gx-success); margin-top: 4px; }
.selected-files .el-button { margin-left: auto; }
.metadata { margin-top: 18px; }
.file-detail details { width: 100%; font-size: 12px; color: var(--gx-text-sub); }
summary { cursor: pointer; }
code { overflow-wrap: anywhere; }
@media (max-width: 840px) {
  .submission { grid-template-columns: minmax(0, 1fr); gap: 4px; }
  .permission, .archive-guide > div { flex-basis: 100%; }
}
@media (max-width: 580px) {
  .folder, .extension { display: none; }
  .file-choice { grid-template-columns: 20px minmax(0, 1fr); }
  .file-choice :deep(.el-select) { grid-column: 2; }
  .pkg-title, .file-detail .filename { flex-basis: 100%; font-size: 16px; }
  .pkg-meta { gap: 8px 14px; }
}
</style>
