<script setup lang="ts">
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { excellenceApi, type ExcellenceCandidate } from '@/api/defense'
import AiSuggestion from '@/components/AiSuggestion.vue'

const visible = defineModel<boolean>({ required: true })
const props = defineProps<{ student: ExcellenceCandidate }>()
const emit = defineEmits<{ saved: []; stale: [] }>()
// 父级按次挂载。使用打开时的快照，列表后台刷新不能改写正在编辑的内容。
const student = props.student
const reason = ref(student.previous_reason || '')
const level = ref(student.award_level || 'COLLEGE')
const saving = ref(false)
const expired = ref(false)

function markStale() {
  expired.value = true
  emit('stale')
}

function adopt(text: string, apply: (mutate: () => void) => void) {
  const draft = reason.value.trim() ? reason.value + '\n' + text : text
  if (draft.length > 2000) return ElMessage.warning('合并后超过 2000 字，请精简原稿或手动摘录建议。')
  apply(() => { reason.value = draft })
}

async function submit() {
  if (saving.value || expired.value) return
  if (reason.value.trim().length < 5) return ElMessage.warning('请填写不少于 5 个字的推荐理由')
  saving.value = true
  try {
    await excellenceApi.nominate({
      cycle_id: student.cycle_id,
      expected_version: student.version_key,
      award_level: level.value,
      nomination_reason: reason.value.trim(),
    })
    ElMessage.success('已提交提名，等待教务评审')
    visible.value = false
    emit('saved')
  } catch (error: any) {
    if (error?.response?.status === 409) markStale()
  } finally { saving.value = false }
}
</script>

<template>
  <el-dialog v-model="visible" title="提名优秀毕业论文（设计）" width="min(600px, 94vw)"
             :close-on-click-modal="false" :show-close="!saving" :close-on-press-escape="!saving" append-to-body>
    <el-form label-width="84px">
      <el-form-item label="学生">{{ student.student_name }} · {{ student.student_no }}</el-form-item>
      <el-form-item label="课题">{{ student.topic_title }}</el-form-item>
      <el-form-item label="终期成绩">
        {{ student.final_score }} 分 · 查重率{{ student.plagiarism_rate == null ? '未登记' : student.plagiarism_rate + '%' }}
      </el-form-item>
      <el-form-item label="推荐级别">
        <el-radio-group v-model="level" :disabled="saving || expired">
          <el-radio value="COLLEGE">院级优秀</el-radio>
          <el-radio value="UNIVERSITY">校级优秀</el-radio>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="student.review_comment" label="教务意见">
        <el-alert type="warning" :closable="false" :title="student.review_comment" />
      </el-form-item>
      <el-form-item label="推荐理由">
        <el-input v-model="reason" type="textarea" :rows="5" maxlength="2000" show-word-limit
                  :readonly="saving || expired" placeholder="请结合实测数据或具体成果，说明推荐依据" />
      </el-form-item>
      <el-alert v-if="expired" type="warning" show-icon :closable="false"
                title="资格或提名状态已变化。可复制保留上方文字，关闭后重新核对。" />
      <AiSuggestion v-else-if="!saving" scene="excellence_reason" :title="student.previous_reason ? '推荐理由修改建议' : '推荐理由草稿'"
                    :payload="{ cycle_id: student.cycle_id, expected_version: student.version_key }"
                    @stale="markStale" v-slot="{ result, apply }">
        <p>{{ result.nomination_reason }}</p>
        <el-button v-if="result.nomination_reason" type="primary" plain size="small"
                   @click="adopt(result.nomination_reason, apply)">
          {{ reason.trim() ? '追加到原稿' : '填入推荐理由' }}
        </el-button>
      </AiSuggestion>
    </el-form>
    <template #footer>
      <el-button :disabled="saving" @click="visible = false">{{ expired ? '关闭' : '取消' }}</el-button>
      <el-button type="primary" :loading="saving" :disabled="expired" @click="submit">提交提名</el-button>
    </template>
  </el-dialog>
</template>
