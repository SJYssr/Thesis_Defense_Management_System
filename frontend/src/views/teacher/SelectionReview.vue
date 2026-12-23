<template>
  <div class="selection-page">
    <ReviewQueue mode="selection" title="选题申请" :items="items" :list="list"
      v-model:selected="selected" :admin="isAdmin" :batching="batching" @open="openDetail"
      @batch="onBatch">
      <template #actions>
        <el-button @click="openChangeDrawer">
          换题 / 改题审批
          <el-tag v-if="pendingChangeCount > 0" size="small" type="danger" style="margin-left: 6px">{{ pendingChangeCount }}</el-tag>
        </el-button>
      </template>
    </ReviewQueue>

    <el-dialog v-model="detailVisible" title="选题审核详情" width="780px" append-to-body destroy-on-close class="detail-dialog review-dialog">
      <template v-if="current">
          <div class="panel-body">
            <div class="sec-title"><i class="sec-icon blue" />基本信息</div>
            <div class="info-rows">
              <div class="info-row"><span class="k">学生姓名</span><span class="v">{{ current.student_name || '—' }}</span></div>
              <div class="info-row"><span class="k">学号</span><span class="v">{{ current.student_no || '—' }}</span></div>
              <div class="info-row"><span class="k">题目名称</span><span class="v">{{ current.topic_title || '题目已删除' }}</span></div>
              <div class="info-row"><span class="k">申请时间</span><span class="v">{{ fmt(current.created_at) }}</span></div>
              <div class="info-row"><span class="k">审核状态</span><span class="status-tag" :class="current.statusClass">{{ current.statusCn }}</span></div>
            </div>

            <el-alert v-if="current.status === 'PENDING' && current.remaining_slots != null"
              :closable="false" :type="current.remaining_slots <= 1 ? 'warning' : 'info'"
              :title="capacityHint(current)" />
            <div class="sec-title"><i class="sec-icon cyan" />选题理由</div>
            <div class="content-block">{{ current.student_reason || '未填写选题理由' }}</div>

            <template v-if="current.review_comment">
              <div class="sec-title"><i class="sec-icon purple" />审核意见</div>
              <div class="content-block">{{ current.review_comment }}</div>
            </template>

            <template v-if="current.status === 'PENDING'">
              <div class="sec-title"><i class="sec-icon green" />审核意见（驳回时必填）</div>
              <el-input v-model="comment" type="textarea" :rows="4" maxlength="500" show-word-limit placeholder="请输入审核意见" />
            </template>
          </div>
          <div v-if="current.status === 'PENDING'" class="panel-footer">
            <el-button @click="detailVisible = false">取消</el-button>
            <el-button type="danger" :loading="reviewing" @click="review(false)">不通过</el-button>
            <el-button type="primary" :disabled="current.remaining_slots === 0" :loading="reviewing" @click="review(true)">通过</el-button>
          </div>
        </template>
    </el-dialog>

    <!-- 换题 / 改题二级审批抽屉 (G2) -->
    <el-drawer v-model="changeDrawerVisible" :title="isAdmin ? '换题 / 改题教务终审' : '换题 / 改题导师初审'" size="min(860px, 95vw)" append-to-body>
      <el-table v-loading="changeLoading" :data="changeRows" size="small" empty-text="暂无换题或改题申请">
        <el-table-column label="学生" width="110">
          <template #default="{ row }"><div><b>{{ row.student_name }}</b><div style="font-size:12px;color:var(--gx-text-sub)">{{ row.student_no }}</div></div></template>
        </el-table-column>
        <el-table-column prop="change_type_cn" label="类型" width="84" align="center" />
        <el-table-column prop="old_topic_title" label="原题目" min-width="150" />
        <el-table-column label="拟变更题目" min-width="160">
          <template #default="{ row }">
            <div>{{ row.new_topic_title }}</div>
            <div v-if="row.change_type === 'TOPIC_SWITCH'" style="font-size:12px;color:var(--gx-text-sub)">目标导师：{{ row.new_teacher_name || '—' }}</div>
          </template>
        </el-table-column>
        <el-table-column prop="reason" label="理由" min-width="150" />
        <el-table-column label="状态" width="110" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === 'APPROVED' ? 'success' : row.status === 'REJECTED' ? 'danger' : row.status === 'CANCELLED' ? 'info' : 'warning'">
              {{ row.status_cn }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="120" align="center">
          <template #default="{ row }">
            <template v-if="row.status === (isAdmin ? 'PENDING_ADMIN' : 'PENDING_TEACHER')">
              <el-button link type="success" size="small" @click="approveChange(row)">同意</el-button>
              <el-button link type="danger" size="small" @click="rejectChange(row)">驳回</el-button>
            </template>
            <span v-else style="color:#a1a1aa;font-size:12px">{{ row.admin_comment || row.teacher_comment || '—' }}</span>
          </template>
        </el-table-column>
      </el-table>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import ReviewQueue from '@/components/ReviewQueue.vue'
import { useReviewTarget } from '@/utils/useReviewTarget'
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useReviewBatch, useReviewList } from '@/utils/reviewList'
import { selectionApi, topicChangeApi } from '@/api/business'

const changeDrawerVisible = ref(false)
const changeRows = ref<any[]>([])
const changeLoading = ref(false)
const pendingChangeCount = computed(() =>
  changeRows.value.filter((r) => r.status === (isAdmin.value ? 'PENDING_ADMIN' : 'PENDING_TEACHER')).length,
)

async function loadChanges() {
  changeLoading.value = true
  try {
    const res = isAdmin.value ? await topicChangeApi.adminList({ page: 1, page_size: 50 }) : await topicChangeApi.teacherList({ page: 1, page_size: 50 })
    changeRows.value = res.data?.items || []
  } catch { /* 忽略 */ }
  finally { changeLoading.value = false }
}

function openChangeDrawer() {
  changeDrawerVisible.value = true
  void loadChanges()
}

async function approveChange(row: any) {
  try {
    const { value } = await ElMessageBox.prompt(
      isAdmin.value ? '教务终审通过后将立即生效并同步课题与阶段材料，可填写审批意见：' : '导师初审同意后将流转至教务处终审，可填写初审意见：',
      isAdmin.value ? '教务终审通过' : '导师初审同意',
      { inputValue: '同意变更', inputValidator: () => true },
    )
    if (isAdmin.value) await topicChangeApi.adminApprove(row.id, (value || '').trim() || undefined)
    else await topicChangeApi.teacherApprove(row.id, (value || '').trim() || undefined)
    ElMessage.success(isAdmin.value ? '终审已通过，变更已生效' : '初审已同意，已提交教务终审')
    await Promise.all([loadChanges(), refresh()])
  } catch { /* 取消 */ }
}

async function rejectChange(row: any) {
  try {
    const { value } = await ElMessageBox.prompt('请输入驳回原因（必填）', '驳回换题/改题申请', {
      inputPattern: /\S+/,
      inputErrorMessage: '驳回原因不能为空',
    })
    if (isAdmin.value) await topicChangeApi.adminReject(row.id, value.trim())
    else await topicChangeApi.teacherReject(row.id, value.trim())
    ElMessage.success('已驳回该变更申请')
    await loadChanges()
  } catch { /* 取消 */ }
}

const route = useRoute()
const router = useRouter()
const isAdmin = computed(() => route.meta.reviewer === 'admin')
const listLoader = (params: Record<string, unknown>, signal?: AbortSignal) =>
  isAdmin.value ? selectionApi.adminList(params, signal) : selectionApi.teacherList(params, signal)

const list = useReviewList(listLoader,
  () => detailVisible.value || reviewing.value || selected.value.length > 0 || changeDrawerVisible.value)

const { rows, rowOffset, refresh } = list

const STATUS_CN: Record<string, string> = { PENDING: '待审核', APPROVED: '已通过', REJECTED: '未通过', CANCELLED: '已撤销' }
const STATUS_CLASS: Record<string, string> = { PENDING: 's-pending', APPROVED: 's-passed', REJECTED: 's-failed', CANCELLED: 's-withdraw' }

const items = computed(() => rows.value.map((row, index) => ({
  ...row, index: rowOffset.value + index + 1,
  statusCn: row.released_by_capacity ? '名额已满' : STATUS_CN[row.status] || row.status,
  statusClass: STATUS_CLASS[row.status] || 's-withdraw',
})))

const current = ref<any>(null)
const detailVisible = ref(false)
const comment = ref('')
const reviewing = ref(false)
const selected = ref<any[]>([])


function openDetail(row: any) {
  current.value = {
    ...row, statusCn: row.released_by_capacity ? '名额已满' : STATUS_CN[row.status] || row.status,
    statusClass: STATUS_CLASS[row.status] || 's-withdraw',
  }
  comment.value = ''
  detailVisible.value = true
}

function fmt(value?: string | null) { return (value || '—').replace('T', ' ').slice(0, 16) }

function capacityHint(row: any) {
  const count = Math.max(0, row.pending_for_topic - 1)
  if (!row.remaining_slots) return '该题目名额已满，请刷新待办。'
  if (row.remaining_slots === 1 && count) {
    return '这是最后一个名额。通过后将结束其余 ' + count + ' 份待审申请，并通知对应学生改选。'
  }
  return '剩余 ' + row.remaining_slots + ' 个名额，当前共有 ' + row.pending_for_topic + ' 份待审申请。'
}

async function review(approve: boolean) {
  const record = current.value
  if (reviewing.value || !record) return
  if (!approve && !comment.value.trim()) { ElMessage.warning('请填写审核意见'); return }
  reviewing.value = true
  try {
    let released = 0
    if (isAdmin.value) {
      if (approve) released = (await selectionApi.adminApprove(record.id, comment.value || undefined)).data.released_count || 0
      else await selectionApi.adminReject(record.id, comment.value)
    } else if (approve) {
      const { data } = await selectionApi.approve(record.id, comment.value || undefined)
      // 仅本人单项审批且学校要求签收时继续。批量审核、中途切换记录或关闭弹窗都不自动跳转。
      released = data?.released_count || 0
      const cycle = data?.next_task_cycle
      if (Number.isSafeInteger(cycle) && cycle > 0 && detailVisible.value && current.value === record
          && !selected.value.length && router.currentRoute.value.path === '/teacher/selections') {
        detailVisible.value = false
        ElMessage.success(released ? '已通过并通知其余 ' + released + ' 名学生改选' : '选题已通过，学生签收任务书后即可开题')
        await router.push({ path: '/teacher/task-books', query: { review: String(cycle), from: 'selection' } })
        return
      }
    } else {
      await selectionApi.reject(record.id, comment.value)
    }
    ElMessage.success(released ? '已通过并通知其余 ' + released + ' 名学生改选' : approve ? '已通过' : '已驳回')
    if (current.value === record) detailVisible.value = false
    await refresh()
  } catch {
    /* 已提示 */
  } finally {
    reviewing.value = false
  }
}

const { batching, onBatch } = useReviewBatch(list, async (approve, isCurrent) => {
  const pending = selected.value.filter(s => s.status === 'PENDING')
  if (!pending.length) { ElMessage.warning('请先勾选待审核的申请'); return }
  const proposed = new Map<number, number>()
  if (approve) {
    for (const item of pending) {
      const n = (proposed.get(item.topic_id) || 0) + 1
      if (n > item.remaining_slots) {
        ElMessage.warning('《' + item.topic_title + '》剩余 ' + item.remaining_slots + ' 个名额，请明确勾选要通过的申请。')
        return
      }
      proposed.set(item.topic_id, n)
    }
  }
  let commentText: string | undefined
  if (!approve) {
    const { value } = await ElMessageBox.prompt(
      `将为 ${pending.length} 条申请统一填写驳回意见（必填）`, '批量驳回',
      { inputPlaceholder: '请输入驳回意见', inputValidator: (v: string) => Boolean(v?.trim()) || '请输入驳回意见' },
    )
    commentText = value.trim()
  }
  await ElMessageBox.confirm(
    approve ? `确定批量通过选中的 ${pending.length} 条申请吗？满额后其余待审申请将自动结束，相关学生将收到改选提示。` : `确定批量驳回选中的 ${pending.length} 条申请吗？`,
    approve ? '批量通过' : '批量驳回',
    { type: approve ? 'success' : 'warning' },
  )
  if (!isCurrent()) return
  const results = await Promise.allSettled(pending.map(s =>
    isAdmin.value
      ? (approve ? selectionApi.adminApprove(s.id, commentText) : selectionApi.adminReject(s.id, commentText))
      : (approve ? selectionApi.approve(s.id, commentText) : selectionApi.reject(s.id, commentText))))
  const success = results.filter(r => r.status === 'fulfilled').length
  ElMessage[success === pending.length ? 'success' : 'warning'](
    `成功${approve ? '通过' : '驳回'} ${success}/${pending.length} 条申请`)
  if (isCurrent()) await refresh()
})

onMounted(() => { void refresh(); void loadChanges() })

useReviewTarget(() => detailVisible.value || reviewing.value || batching.value, openDetail, listLoader)
</script>
