<template>
  <div class="material-page">
    <ReviewQueue mode="material" title="毕业材料" :items="items" :list="list"
      v-model:selected="selected" :batching="batching" @open="openDetail"
      @batch="batch(selected, $event)" />

    <el-dialog v-model="detailVisible" title="毕业材料详情" width="780px" append-to-body destroy-on-close class="detail-dialog review-dialog">
      <div v-if="detailFailed" role="status">详情加载失败。<el-button link type="primary" @click="retry">重试</el-button></div>
      <el-skeleton v-else-if="!current" :rows="4" aria-label="正在加载审核详情" aria-busy="true" />
      <template v-else>
          <div class="panel-body">
            <SubmissionChanged :draft="previous" :can-restore="!comment && current.status === 'SUBMITTED' && !reviewing"
              @restore="comment = previous || ''" />
            <div class="sec-title"><i class="sec-icon blue" />基本信息</div>
            <div class="info-rows">
              <div class="info-row"><span class="k">学生姓名</span><span class="v">{{ current.student_name || '—' }}</span></div>
              <div class="info-row"><span class="k">学号</span><span class="v">{{ current.student_no || '—' }}</span></div>
              <div class="info-row"><span class="k">题目名称</span><span class="v">{{ current.topic_title || '—' }}</span></div>
              <div class="info-row"><span class="k">提交时间</span><span class="v">{{ fmt(current.submitted_at) }}</span></div>
              <div class="info-row"><span class="k">审核状态</span><span class="status-tag" :class="current.statusClass">{{ current.statusCn }}</span></div>
              <div class="info-row">
                <span class="k">查重结果</span>
                <span class="v" style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
                  <template v-if="current.plagiarism_rate != null">
                    <el-tag size="small" :type="current.plagiarism_passed ? 'success' : 'danger'">
                      {{ current.plagiarism_rate }}%（{{ current.plagiarism_source || '未注明平台' }}）
                    </el-tag>
                    <FileDownload
                      v-if="current.plagiarism_report_file_id"
                      :file-id="current.plagiarism_report_file_id"
                      :filename="current.plagiarism_report_name || '查重报告.pdf'"
                    >查重报告</FileDownload>
                  </template>
                  <span v-else style="color:#8a97ad">学生暂未登记</span>
                </span>
              </div>
            </div>

            <div class="sec-title"><i class="sec-icon cyan" />提交材料</div>
            <MaterialCompare v-for="group in current.comparison_groups" :key="current.id + '-' + group.material_type"
              :group="group" :material-id="current.id" role="teacher" :disabled="reviewing" />
            <div v-if="(current.files || []).length" class="file-list">
              <div v-for="f in current.files" :key="f.id" class="file-item">
                <span class="file-badge" :class="fileBadgeClass(f)">{{ fileExt(f).slice(0, 4).toUpperCase() || 'FILE' }}</span>
                <div class="file-info">
                  <div class="file-name" :title="f.original_name">{{ f.original_name }}</div>
                  <div class="file-meta">{{ f.material_type_cn || '附件' }} · {{ fmtSize(f.size) }}</div>
                </div>
                <FileDownload :file-id="f.file_id" :filename="f.original_name" class="file-dl">
                  <el-icon><Download /></el-icon>&nbsp;下载
                </FileDownload>
              </div>
            </div>
            <el-empty v-else description="未上传材料文件" :image-size="55" />

            <div class="sec-title"><i class="sec-icon purple" />审核历史</div>
            <ReviewHistory :records="current?.review_history || []" />

            <template v-if="current.status === 'SUBMITTED'">
              <div class="sec-title"><i class="sec-icon green" />指导意见（退回或驳回时必填）</div>
              <el-input v-model="comment" :disabled="reviewing" type="textarea" :rows="4" maxlength="500" show-word-limit placeholder="请输入审核意见" />
            </template>
          </div>
          <div v-if="current.status === 'SUBMITTED'" class="panel-footer">
            <el-button @click="detailVisible = false">取消</el-button>
            <el-button type="danger" :loading="reviewing" @click="review('reject')">不通过</el-button>
            <el-button type="warning" plain :loading="reviewing" @click="review('request_revision')">退回修改</el-button>
            <el-button type="primary" :loading="reviewing" @click="review('approve')">通过</el-button>
          </div>
        </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import ReviewQueue from '@/components/ReviewQueue.vue'
import { useReviewTarget } from '@/utils/useReviewTarget'
import FileDownload from '@/components/FileDownload.vue'
import MaterialCompare from '@/components/MaterialCompare.vue'
import { computed, onMounted, ref } from 'vue'
import SubmissionChanged from '@/components/SubmissionChanged.vue'
import { Download } from '@element-plus/icons-vue'
import { useMaterialReview, type MaterialSubmission } from '@/utils/useMaterialReview'
import { useReviewList } from '@/utils/reviewList'
import { materialApi } from '@/api/business'
import ReviewHistory from '@/components/ReviewHistory.vue'

const list = useReviewList(materialApi.teacherList,
  () => detailVisible.value || reviewing.value || selected.value.length > 0 || batching.value)

const { rows, rowOffset, refresh } = list

const STATUS_CN: Record<string, string> = {
  DRAFT: '草稿', SUBMITTED: '待审核', APPROVED: '已通过', REJECTED: '未通过',
  RESUBMIT_REQUIRED: '需重新提交', NOT_SUBMITTED: '未提交',
}
const STATUS_CLASS: Record<string, string> = {
  DRAFT: 's-draft', SUBMITTED: 's-pending', APPROVED: 's-passed', REJECTED: 's-failed',
  RESUBMIT_REQUIRED: 's-resubmit', NOT_SUBMITTED: 's-withdraw',
}

const items = computed(() => rows.value.map((row, index) => ({
  ...row, index: rowOffset.value + index + 1,
  statusCn: STATUS_CN[row.status] || row.status,
  statusClass: STATUS_CLASS[row.status] || 's-withdraw',
})))

const selected = ref<MaterialSubmission[]>([])


const { visible: detailVisible, detail: current, failed: detailFailed, openReview: openDetail,
  retry, comment, previous, reviewing, review, batching, batch } = useMaterialReview('teacher', async (id, signal) => {
  const res = await materialApi.teacherDetail(id, signal)
  return {
    ...res.data,
    statusCn: STATUS_CN[res.data.status] || res.data.status,
    statusClass: STATUS_CLASS[res.data.status] || 's-withdraw',
  }
}, refresh)

function fmt(value?: string | null) { return (value || '—').replace('T', ' ').slice(0, 16) }
function fmtSize(size?: number) {
  if (!size && size !== 0) return '—'
  return size >= 1024 * 1024 ? `${(size / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(size / 1024))} KB`
}
function fileExt(f: any) { return (f.original_name || '').split('.').pop() || '' }
function fileBadgeClass(f: any) {
  const ext = fileExt(f).toLowerCase()
  if (['doc', 'docx'].includes(ext)) return 'fb-word'
  if (ext === 'pdf') return 'fb-pdf'
  if (['ppt', 'pptx'].includes(ext)) return 'fb-ppt'
  if (['zip', 'rar', '7z', 'tar', 'gz'].includes(ext)) return 'fb-zip'
  return 'fb-other'
}

onMounted(refresh)

useReviewTarget(() => detailVisible.value || reviewing.value || batching.value, openDetail)
</script>

<style scoped>
.file-list { display: flex; flex-direction: column; gap: 8px; margin-bottom: 16px; }
.file-item {
  display: flex;
  align-items: center;
  gap: 10px;
  background: var(--gx-surface-subtle);
  border-radius: 8px;
  padding: 9px 12px;
}
.file-badge {
  width: 34px;
  height: 34px;
  border-radius: 6px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 9px;
  font-weight: 700;
  color: #fff;
  flex-shrink: 0;
}
.fb-word { background: var(--gx-primary); }
.fb-pdf { background: var(--gx-danger); }
.fb-ppt { background: #f97316; }
.fb-zip { background: var(--gx-purple); }
.fb-other { background: var(--gx-text-muted); }
.file-info { flex: 1; min-width: 0; }
.file-name {
  font-size: 12.5px;
  color: var(--gx-text-main);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.file-meta { font-size: 11px; color: var(--gx-text-sub); margin-top: 2px; }
.file-dl { flex-shrink: 0; font-size: 12px; }
</style>
