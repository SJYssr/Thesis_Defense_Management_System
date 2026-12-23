<script setup lang="ts">
import { computed, onMounted, onScopeDispose, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Search } from '@element-plus/icons-vue'
import AnnouncementArticle from '@/components/AnnouncementArticle.vue'
import PageSelection from '@/components/PageSelection.vue'
import RecordTable from '@/components/RecordTable.vue'
import StatusFilters from '@/components/StatusFilters.vue'
import { announcementApi, type AnnouncementItem as AnnRow, type AnnouncementPayload } from '@/api/common'

const STATUS_CN = { DRAFT: '草稿', PUBLISHED: '已发布', OFFLINE: '已下线' }
const rows = ref<AnnRow[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)
const loading = ref(false)
const selected = ref<AnnRow[]>([])
const published = computed(() => rows.value.filter(row => row.status === 'PUBLISHED'))
const editVisible = ref(false)
const query = reactive({ status: '', priority: '', keyword: '' })
const counts = ref<Record<string, number>>({})
const tabs = computed(() => [
  { label: '全部', value: '', count: Object.values(counts.value).reduce((sum, count) => sum + count, 0) },
  ...['PUBLISHED', 'DRAFT', 'OFFLINE'].map(value => ({
    label: STATUS_CN[value as keyof typeof STATUS_CN], value, count: counts.value[value] ?? 0,
  })),
])
const fmtTime = (v?: string | null) => (v ? v.replace('T', ' ').slice(0, 16) : '—')
const fmtDate = (v?: string | null) => (v ? v.slice(0, 10) : '—')

let sequence = 0
let timer: ReturnType<typeof setTimeout>
async function refresh() {
  clearTimeout(timer)
  const request = ++sequence
  loading.value = true
  try {
    const { data } = await announcementApi.adminList({
      page: page.value, page_size: pageSize.value, status: query.status || undefined, include_counts: true,
      priority: query.priority || undefined, keyword: query.keyword.trim() || undefined,
    })
    if (request !== sequence) return
    if (!data.items.length && page.value > 1) {
      page.value = Math.max(1, Math.ceil(data.total / pageSize.value))
      await refresh()
      return
    }
    rows.value = data.items
    counts.value = data.status_counts ?? {}
    total.value = data.total
  } catch {
    if (request !== sequence) return
    rows.value = []
    counts.value = {}
    total.value = 0
  } finally { if (request === sequence) loading.value = false }
}
function onSearch() { page.value = 1; refresh() }
function scheduleSearch() {
  sequence++
  clearTimeout(timer)
  timer = setTimeout(onSearch, 300)
}
onScopeDispose(() => { sequence++; clearTimeout(timer) })

async function confirmAction(message: string, title: string, type: 'warning' | 'info' = 'warning') {
  try {
    await ElMessageBox.confirm(message, title, { type, confirmButtonText: '确定', cancelButtonText: '取消' })
    return true
  } catch { return false }
}

/** payload 统一构造: PUT 是全量更新(title/content 必填), 只改字段状态时也要带上正文 */
function payload(status: 'DRAFT' | 'PUBLISHED', row?: AnnRow): AnnouncementPayload {
  const source = row
    ? { title: row.title, content: row.content, priority: row.priority, expireTime: fmtDate(row.expire_time) === '—' ? '' : fmtDate(row.expire_time) }
    : { title: form.title, content: form.content, priority: form.priority, expireTime: form.expireTime }
  return {
    title: source.title.trim(),
    content: source.content.trim(),
    priority: source.priority as AnnouncementPayload['priority'],
    // expire_time 后端是 datetime: 传日期就落在当天 00:00, 这里补成当日 23:59:59 表示"有效到当天结束"
    expire_time: source.expireTime ? `${source.expireTime}T23:59:59` : null,
    status,
  }
}

async function onPublish(row: AnnRow) {
  if (row.expire_time && new Date(row.expire_time).getTime() <= Date.now()) {
    onEdit(row)
    ElMessage.warning('请先更新已过期的有效期，再发布公告')
    return
  }
  if (!(await confirmAction(`确定发布「${row.title}」吗？发布后学生端立即可见。`, '发布确认', 'info'))) return
  await announcementApi.update(row.id, payload('PUBLISHED', row))
  ElMessage.success('公告已发布')
  await refresh()
}

async function onRelist(row: AnnRow) {
  if (row.expire_time && new Date(row.expire_time).getTime() <= Date.now()) {
    onEdit(row)
    ElMessage.warning('请先更新已过期的有效期，再发布公告')
    return
  }
  if (!(await confirmAction(`确定重新上线「${row.title}」吗？上线后学生端可再次看到。`, '上线确认', 'info'))) return
  await announcementApi.update(row.id, payload('PUBLISHED', row))
  ElMessage.success('公告已重新上线')
  await refresh()
}

async function onOffline(row: AnnRow) {
  if (!(await confirmAction(`确定下线「${row.title}」吗？下线后不再对学生可见，可重新上线。`, '下线确认'))) return
  // DELETE 的语义是 transition(offline), 不是物理删除
  await announcementApi.remove(row.id)
  ElMessage.success('公告已下线')
  await refresh()
}

const takingDown = ref(false)
async function onBatchOffline() {
  if (takingDown.value) return
  const targets = selected.value.filter(row => row.status === 'PUBLISHED')
  if (!targets.length) return
  if (!(await confirmAction(`确定下线选中的 ${targets.length} 条公告吗？下线后不再公开，可重新上线。`, '批量下线'))) return
  takingDown.value = true
  try {
    let succeeded = 0
    for (const item of targets) {
      try {
        await announcementApi.remove(item.id)
        succeeded++
      } catch { /* 单条失败由请求层提示，继续处理其余公告。 */ }
    }
    if (succeeded === targets.length) ElMessage.success(`已下线 ${succeeded} 条公告`)
    else ElMessage.warning(`已下线 ${succeeded} 条，${targets.length - succeeded} 条未成功`)
    await refresh()
  } finally { takingDown.value = false }
}

const form = reactive({
  title: '',
  content: '',
  priority: 'NORMAL' as 'NORMAL' | 'IMPORTANT' | 'URGENT',
  expireTime: '',
  /** 草稿开关(DRAFT/PUBLISHED 单选): 后端 POST/PUT 接受这两个值, 缺省 PUBLISHED */
  status: 'PUBLISHED' as 'DRAFT' | 'PUBLISHED',
})
const editingId = ref<number | null>(null)
const editingStatus = ref('')
const editingPublishTime = ref<string | null>(null)

/** 只有新建或编辑草稿时才能存草稿: 已发布→草稿 后端返回 40003, 已下线→草稿 同样不在状态机转移表里 */
const draftDisabled = computed(() => !!editingId.value && editingStatus.value !== 'DRAFT')

/** 底部主按钮文案跟随草稿开关; 已发布/已下线只能存回发布态(40003) */
const submitLabel = computed(() => (form.status === 'DRAFT'
  ? '保存为草稿'
  : editingStatus.value === 'PUBLISHED' ? '保存' : '保存并发布'))

function resetForm() {
  form.title = ''
  form.content = ''
  form.priority = 'NORMAL'
  form.expireTime = ''
  form.status = 'PUBLISHED'
  editingId.value = null
  editingStatus.value = ''
  editingPublishTime.value = null
}

function onCreate() {
  resetForm()
  editVisible.value = true
}

function onEdit(row: AnnRow) {
  form.title = row.title
  form.content = row.content
  form.priority = (row.priority === 'IMPORTANT' || row.priority === 'URGENT' ? row.priority : 'NORMAL')
  form.expireTime = fmtDate(row.expire_time) === '—' ? '' : fmtDate(row.expire_time)
  // 已发布/已下线只能保存为发布态(→草稿会 40003); 草稿默认停在草稿
  form.status = row.status === 'DRAFT' ? 'DRAFT' : 'PUBLISHED'
  editingId.value = row.id
  editingStatus.value = row.status
  editingPublishTime.value = row.publish_time
  editVisible.value = true
}


const submitting = ref(false)
async function onSubmit(status: 'DRAFT' | 'PUBLISHED') {
  if (submitting.value) return
  if (form.title.trim().length < 2) { ElMessage.warning('公告标题至少 2 个字'); return }
  if (form.content.trim().length < 2) { ElMessage.warning('公告内容至少 2 个字'); return }
  if (editingId.value && status === 'DRAFT' && editingStatus.value !== 'DRAFT') {
    ElMessage.warning('已发布/已下线的公告不能退回草稿，请改用「下线」')
    return
  }
  if (status === 'PUBLISHED' && form.expireTime && new Date(form.expireTime + 'T23:59:59').getTime() <= Date.now()) {
    ElMessage.warning('公告有效期已过，请修改日期或清空有效期')
    return
  }
  submitting.value = true
  try {
    const body = payload(status)
    if (editingId.value) {
      await announcementApi.update(editingId.value, body)
      ElMessage.success(status === 'DRAFT' ? '草稿已保存' : '公告已更新')
    } else {
      await announcementApi.create(body)
      ElMessage.success(status === 'DRAFT' ? '草稿已保存' : '公告已发布')
    }
    editVisible.value = false
    resetForm()
    await refresh()
  } catch {
    /* 已提示 */
  } finally {
    submitting.value = false
  }
}

/* 查看弹窗 */
const viewVisible = ref(false)
const viewing = ref<AnnRow | null>(null)
function onView(row: AnnRow) {
  viewing.value = row
  viewVisible.value = true
}

onMounted(() => {
  refresh()
  const rawDraft = sessionStorage.getItem('ai_announcement_draft')
  if (rawDraft) {
    sessionStorage.removeItem('ai_announcement_draft')
    try {
      const parsed = JSON.parse(rawDraft)
      editingId.value = null
      editingStatus.value = ''
      editingPublishTime.value = null
      form.title = String(parsed.title || '').slice(0, 255)
      form.content = String(parsed.content || '').slice(0, 5000)
      form.priority = parsed.priority === 'URGENT' || parsed.priority === 'IMPORTANT' ? parsed.priority : 'IMPORTANT'
      form.status = 'DRAFT'
      editVisible.value = true
      ElMessage.info('已带入 AI 助手拟定的公告草稿，请核对修改后再保存或发布')
    } catch { /* 忽略格式异常 */ }
  }
})
</script>

<template>
  <div class="ann-page">
    <header class="workspace-heading has-actions">
      <div>
        <h1>公告管理</h1>
        <p>管理全校通知，保存草稿后可以继续编辑。</p>
      </div>
      <div class="workspace-actions">
        <el-button @click="$router.push('/announcements')">查看公告中心</el-button>
        <el-button type="primary" :icon="Plus" @click="onCreate">新增公告</el-button>
      </div>
    </header>

    <div class="table-card">
      <StatusFilters label="发布状态" :options="tabs" :value="query.status" @change="query.status = $event; onSearch()" />
      <div class="record-tools">
        <el-input v-model="query.keyword" aria-label="公告标题或内容" placeholder="搜索标题或公告内容"
                  :prefix-icon="Search" clearable @input="scheduleSearch" @keyup.enter="onSearch" @clear="onSearch" />
        <el-select v-model="query.priority" aria-label="优先级" placeholder="全部优先级" clearable @change="onSearch">
          <el-option label="普通" value="NORMAL" />
          <el-option label="重要" value="IMPORTANT" />
          <el-option label="紧急" value="URGENT" />
        </el-select>
        <PageSelection v-model="selected" :rows="published" label="全选本页已发布公告" class="tool-end" :disabled="takingDown || loading" />
        <el-button v-if="published.length" plain type="danger" :loading="takingDown" :disabled="!selected.length || loading" @click="onBatchOffline">批量下线</el-button>
      </div>
      <RecordTable label="公告管理" :rows="rows" :loading="loading" row-key="id" empty="暂无符合条件的公告"
        :columns="[
          { field: 'title', label: '公告标题', placement: 'title' },
          { field: 'priority', label: '优先级', width: '10%' },
          { field: 'publish_time', label: '发布时间', width: '15%' },
          { field: 'expire_time', label: '有效期至', width: '12%' },
          { field: 'status', label: '状态', width: '10%', placement: 'status' },
          { field: 'actions', label: '操作', width: '20%', placement: 'actions' },
        ]">
        <template #title="{ row }">
          <div class="notice-title">
            <input v-if="row.status === 'PUBLISHED'" v-model="selected" type="checkbox" :value="row" :aria-label="'选择' + row.title" :disabled="takingDown || loading" />
            <div>
              <button type="button" @click="onView(row)">{{ row.title }}</button>
              <small>{{ row.publisher_name || '发布人未登记' }}</small>
            </div>
          </div>
        </template>
        <template #priority="{ row }">
          <el-tag :type="row.priority === 'URGENT' ? 'danger' : row.priority === 'IMPORTANT' ? 'warning' : 'info'" size="small">{{ row.priority_cn }}</el-tag>
        </template>
        <template #publish_time="{ row }">
          {{ fmtTime(row.publish_time) }}
        </template>
        <template #expire_time="{ row }">
          {{ row.expire_time ? fmtDate(row.expire_time) : '长期有效' }}
        </template>
        <template #status="{ row }">
          <el-tag :type="row.status === 'PUBLISHED' ? 'success' : row.status === 'DRAFT' ? 'warning' : 'info'" size="small">{{ STATUS_CN[row.status] }}</el-tag>
        </template>
        <template #actions="{ row }">
          <el-button link type="primary" size="small" @click="onView(row)">查看</el-button>
          <el-button link type="primary" size="small" @click="onEdit(row)">编辑</el-button>
          <el-button v-if="row.status === 'DRAFT'" link type="primary" size="small" @click="onPublish(row)">发布</el-button>
          <el-button v-if="row.status === 'OFFLINE'" link type="success" size="small" @click="onRelist(row)">重新上线</el-button>
          <el-button v-if="row.status === 'PUBLISHED'" :disabled="takingDown" link type="danger" size="small" @click="onOffline(row)">下线</el-button>
        </template>
      </RecordTable>
      <el-pagination v-if="total > 10" v-model:current-page="page" v-model:page-size="pageSize" :page-sizes="[10, 20, 50]"
                     :total="total" layout="total, sizes, prev, pager, next" :pager-count="5" @current-change="refresh" @size-change="onSearch" />
    </div>

    <el-drawer v-model="editVisible" size="min(540px, 100vw)" :title="editingId ? '编辑公告' : '新增公告'"
               :close-on-click-modal="false" :close-on-press-escape="!submitting" :show-close="!submitting" @closed="resetForm">
      <el-form label-position="top" :disabled="submitting" class="detail-form">
        <el-form-item required>
          <template #label>公告标题</template>
          <el-input v-model="form.title" placeholder="请输入公告标题" maxlength="255">
            <template #suffix><span class="counter">{{ form.title.length }}/255</span></template>
          </el-input>
        </el-form-item>
        <el-form-item required>
          <template #label>优先级</template>
          <el-select v-model="form.priority" placeholder="请选择优先级" style="width: 100%">
            <el-option label="普通" value="NORMAL" />
            <el-option label="重要" value="IMPORTANT" />
            <el-option label="紧急" value="URGENT" />
          </el-select>
        </el-form-item>
        <el-form-item>
          <template #label>保存状态</template>
          <el-radio-group v-model="form.status">
            <el-radio value="DRAFT" :disabled="draftDisabled">存为草稿</el-radio>
            <el-radio value="PUBLISHED">立即发布</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item required>
          <template #label>公告内容</template>
          <div class="editor">
            <el-input
              v-model="form.content" type="textarea" :rows="8"
              placeholder="请输入公告内容" maxlength="5000"
            />
            <div class="editor-counter">{{ form.content.length }}/5000</div>
          </div>
        </el-form-item>
        <el-form-item>
          <template #label>有效期至</template>
          <el-date-picker
            v-model="form.expireTime" type="date" format="YYYY-MM-DD"
            value-format="YYYY-MM-DD" placeholder="留空表示长期有效" style="width: 100%"
          />
        </el-form-item>
        <el-form-item v-if="editingId">
          <template #label>发布时间</template>
          <span class="readonly-value">{{ fmtTime(editingPublishTime) }}（发布时自动记录）</span>
        </el-form-item>
      </el-form>

      <p v-if="draftDisabled" class="form-hint">已发布或已下线的公告不可退回草稿，可在列表中下线或重新上线。</p>
      <template #footer>
        <el-button :disabled="submitting" @click="editVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" :disabled="form.status === 'DRAFT' && draftDisabled" @click="onSubmit(form.status)">
          {{ submitLabel }}
        </el-button>
      </template>
    </el-drawer>

    <el-dialog v-model="viewVisible" :title="viewing ? '公告预览 · ' + STATUS_CN[viewing.status] : '公告预览'" width="min(760px, 96vw)">
      <AnnouncementArticle v-if="viewing" :notice="viewing" />
    </el-dialog>
  </div>
</template>

<style scoped>
.notice-title { display: flex; gap: 10px; align-items: flex-start; }
.notice-title input { width: 16px; height: 16px; flex: none; margin: 3px 0; cursor: pointer; accent-color: var(--gx-iris); }
.notice-title button { background: none; border: 0; padding: 0; font: inherit; color: inherit; cursor: pointer; text-align: left; overflow-wrap: anywhere; }
.notice-title button:hover { color: var(--gx-link); }
.editor { width: 100%; }
.counter, .editor-counter, .form-hint, .readonly-value { color: var(--gx-text-sub); font-size: 13px; line-height: 1.6; }
.editor-counter { text-align: right; margin-top: 5px; }
</style>
