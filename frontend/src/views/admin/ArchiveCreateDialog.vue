<script setup lang="ts">
import RecordTable from '@/components/RecordTable.vue'
import { computed, onScopeDispose, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { archiveApi } from '@/api/defense'
import type { ArchiveCandidate } from '@/types/api'

const props = defineProps<{ year: string; fileRoles: Record<string, string> }>()
const emit = defineEmits<{ done: [] }>()
const visible = defineModel<boolean>({ required: true })
const query = ref('')
const page = ref(1)
const pageSize = 5
const total = ref(0)
const rows = ref<ArchiveCandidate[]>([])
const selected = ref<ArchiveCandidate | null>(null)
const fileIds = ref<number[]>([])
const title = ref('')
const abstractText = ref('')
const keywords = ref('')
const saving = ref(false)
const loading = ref(false)
const failed = ref(false)
let serial = 0
let timer: ReturnType<typeof setTimeout> | undefined

async function load() {
  clearTimeout(timer)
  const request = ++serial
  loading.value = true
  failed.value = false
  try {
    const { data } = await archiveApi.candidates({
      academic_year: props.year || undefined, keyword: query.value.trim() || undefined,
      page: page.value, page_size: pageSize,
    })
    if (request !== serial) return
    rows.value = data.items
    total.value = data.total
  } catch {
    if (request === serial) failed.value = true
  } finally {
    if (request === serial) loading.value = false
  }
}

function search() {
  clearTimeout(timer)
  serial++
  rows.value = []
  total.value = 0
  page.value = 1
  loading.value = true
  timer = setTimeout(load, 320)
}

function choose(candidate: ArchiveCandidate) {
  selected.value = candidate
  fileIds.value = candidate.files.map(file => file.file_id)
  title.value = candidate.topic_title ?? ''
  abstractText.value = ''
  keywords.value = ''
}

const files = computed(() => selected.value?.files.filter(file => fileIds.value.includes(file.file_id))
  .map(({ file_id, file_role }) => ({ file_id, file_role })) ?? [])

async function submit() {
  const candidate = selected.value
  if (!candidate || saving.value || !files.value.length) return
  saving.value = true
  const payload = {
    cycle_id: candidate.cycle_id, expected_review: candidate.review_version, title: title.value.trim() || undefined,
    abstract: abstractText.value.trim() || undefined, keywords: keywords.value.trim() || undefined, files: files.value,
  }
  try {
    await ElMessageBox.confirm(
      `为 ${candidate.student_name}（${candidate.student_no}）确认归档 ${payload.files.length} 个文件？归档将立即生效，默认私有。`,
      '确认代办归档', { confirmButtonText: '确认归档', type: 'warning' })
    await archiveApi.create(payload)
    ElMessage.success('成果已归档')
    visible.value = false
    emit('done')
  } catch (error: any) {
    if (error?.response?.status === 409) {
      selected.value = null
      void load()
      emit('done')
    }
  } finally {
    saving.value = false
  }
}

watch(visible, open => {
  clearTimeout(timer)
  serial++
  if (open) {
    selected.value = null
    page.value = 1
    query.value = ''
    rows.value = []
    total.value = 0
    void load()
  }
})
onScopeDispose(() => { serial++; clearTimeout(timer) })
</script>

<template>
  <el-dialog v-model="visible" title="新建归档包" width="min(960px, 95vw)" destroy-on-close
             :close-on-click-modal="false" :close-on-press-escape="!saving" :show-close="!saving">
    <template v-if="!selected">
      <p>仅列出{{ year || '全部' }}学年中已通过正式答辩和材料审核、尚未归档且没有待确认申请的学生。</p>
      <el-input v-model="query" placeholder="搜索姓名、学号或课题" clearable @input="search" @keyup.enter="load" />
      <RecordTable label="归档学生与材料" :loading="loading" :rows="rows" row-key="cycle_id" :empty="failed ? '读取失败，请重试' : '无符合条件的学生'"
        :columns="[
          { field: 'student', label: '学生', width: '17%', placement: 'title' },
          { field: 'academic_year', label: '学年', width: '15%' },
          { field: 'topic_title', label: '课题' },
          { field: 'actions', label: '审核通过的材料', width: '22%', placement: 'actions' },
        ]">
        <template #student="{ row }">
          {{ row.student_name }}<br />{{ row.student_no }}
        </template>
        <template #actions="{ row }">
          <el-button v-if="row.files.length" link type="primary" @click="choose(row)">选择（{{ row.files.length }} 个文件）</el-button>
          <span v-else>请学生自助补交</span>
        </template>
      </RecordTable>
      <el-button v-if="failed" link type="primary" @click="load">重试</el-button>
      <el-pagination v-if="total > pageSize" v-model:current-page="page" :total="total" :page-size="pageSize"
                     layout="total, prev, pager, next" @current-change="load" />
    </template>
    <el-form v-else label-position="top" :disabled="saving">
      <strong>{{ selected.student_name }} · {{ selected.student_no }} · {{ selected.academic_year }} 学年</strong>
      <el-form-item label="成果题名"><el-input v-model="title" maxlength="255" /></el-form-item>
      <el-form-item label="摘要"><el-input v-model="abstractText" type="textarea" :rows="2" /></el-form-item>
      <el-form-item label="关键词"><el-input v-model="keywords" maxlength="500" /></el-form-item>
      <el-form-item label="本次通过审核的文件">
        <el-checkbox-group v-model="fileIds">
          <el-checkbox v-for="file in selected.files" :key="file.file_id" :value="file.file_id">
            {{ fileRoles[file.file_role] }} · {{ file.original_name }}
          </el-checkbox>
        </el-checkbox-group>
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button :disabled="saving" @click="visible = false">取消</el-button>
      <el-button v-if="selected" :disabled="saving" @click="selected = null">重新选择学生</el-button>
      <el-button v-if="selected" :disabled="!files.length" :loading="saving" type="primary" @click="submit">
        代办归档（{{ files.length }}）
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.el-checkbox { height: auto; max-width: 100%; margin: 6px 0; }
.el-checkbox :deep(.el-checkbox__label) { white-space: normal; overflow-wrap: anywhere; line-height: 1.6; }
</style>
