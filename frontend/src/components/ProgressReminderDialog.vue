<template>
  <el-dialog v-model="visible" title="发送进度提醒" width="min(520px, 92vw)" append-to-body
    :close-on-click-modal="false" :show-close="!sending" :close-on-press-escape="!sending">
    <el-form label-width="58px" :disabled="sending || loading">
      <el-form-item label="学生">{{ target?.student_name }}（{{ target?.student_no }}）</el-form-item>
      <div v-if="loading" role="status" class="context">正在核对当前进度和最近提醒…</div>
      <div v-else-if="action" class="context">
        <strong>{{ action.title }}</strong>
        <p>{{ action.detail }}</p>
        <p v-if="action.last_reminder" class="last">上次发送于 {{ action.last_reminder.created_at.slice(0, 16).replace('T', ' ') }} · {{ action.last_reminder.content }}</p>
      </div>
      <el-alert v-if="outdated" type="warning" :closable="false" show-icon
        title="进度或最近提醒已变化，原草稿已保留。请对照最新情况修改，确认后再发送。" />
      <el-form-item label="标题">
        <el-input v-model="form.title" maxlength="255" />
      </el-form-item>
      <el-form-item label="内容">
        <el-input v-model="form.content" type="textarea" :rows="4" maxlength="2000" show-word-limit
          placeholder="如需另行沟通，请填写具体内容" />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button :disabled="sending" @click="visible = false">取消</el-button>
      <el-button v-if="!action" type="primary" :loading="loading" @click="readLatest()">重新核对进度</el-button>
      <el-button v-else-if="outdated" type="warning" plain :disabled="loading" @click="outdated = false">已核对最新进度</el-button>
      <el-button v-else type="primary" :loading="sending" :disabled="!canSend" @click="sendReminder">发送</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch, onBeforeUnmount } from 'vue'
import { ElMessage } from 'element-plus'
import { progressApi } from '@/api/business'
import { currentSessionGeneration } from '@/api/session'

const visible = ref(false)
const loading = ref(false)
const sending = ref(false)
const outdated = ref(false)
const target = ref<any>(null)
const action = ref<any>(null)
const form = reactive({ title: '', content: '' })
let sequence = 0
let owner = currentSessionGeneration()
const current = (id: number) => id === sequence && visible.value && owner === currentSessionGeneration()
const canSend = computed(() => !!action.value?.context && !loading.value && !sending.value && !outdated.value
  && form.title.trim().length >= 2 && form.content.trim().length >= 2)

function clear() {
  sequence++
  target.value = action.value = null
  loading.value = sending.value = outdated.value = false
  form.title = form.content = ''
}
watch(visible, value => { if (!value) clear() }, { flush: 'sync' })
onBeforeUnmount(clear)

async function readLatest(preset?: string, expected?: string) {
  if (!target.value || loading.value) return
  const id = ++sequence
  loading.value = true
  action.value = null
  try {
    const { data } = await progressApi.teacherStudentDetail(target.value.student_id)
    if (!current(id) || data.student_id !== target.value.student_id) return
    action.value = data.teacher_action
    if (!action.value || outdated.value || form.content) return
    // 只在打开时填入一次。即使发送冲突后自动重读，也不会覆盖教师编辑。
    const matching = !expected || action.value.context === expected
    form.content = action.value.can_remind && matching && preset ? preset : action.value.reminder
  } catch {
    // 保留草稿并允许重读。未取到进度时禁止发送。
  } finally {
    if (current(id)) loading.value = false
  }
}

function open(row: any, preset?: string, expected?: string) {
  if (visible.value || sending.value) return
  owner = currentSessionGeneration()
  target.value = { student_id: row.student_id, student_name: row.student_name, student_no: row.student_no }
  form.title = '毕业设计进度提醒'
  visible.value = true
  return readLatest(preset, expected)
}

async function sendReminder() {
  const id = sequence
  if (!current(id) || !canSend.value) return
  sending.value = true
  try {
    await progressApi.sendReminder(target.value.student_id, {
      title: form.title.trim(), content: form.content.trim(), expected_context: action.value.context,
    })
    if (current(id)) {
      ElMessage.success('提醒已发送')
      visible.value = false
    }
  } catch (error: any) {
    if (current(id) && error?.response?.data?.code === 40900) {
      outdated.value = true
      await readLatest()
    }
  } finally {
    sending.value = false
  }
}

defineExpose({ open })
</script>

<style scoped>
.context { margin: 0 0 16px; padding: 12px; border-radius: 8px; background: var(--gx-wash); color: var(--gx-navy); font-size: 13px; line-height: 1.6; overflow-wrap: anywhere; }
.context p { margin: 4px 0 0; max-height: 80px; overflow: auto; white-space: pre-line; }
.context .last { color: var(--gx-text-body); border-top: 1px solid var(--gx-primary-border); padding-top: 6px; margin-top: 8px; }
.el-alert { margin-bottom: 16px; }
</style>
