<script setup lang="ts">
import FileDownload from './FileDownload.vue'
import StatusTag from './StatusTag.vue'
import ReviewHistory from './ReviewHistory.vue'
defineProps<{ view: any; failed?: boolean; versions?: any[]; versionState?: 'loading' | 'ready' | 'error'; history?: any[] }>()
defineEmits<{ retryVersions: [] }>()
</script>
<template>
  <aside class="page-card material-status">
    <h3 class="ms-title">当前状态</h3>
    <p v-if="failed">暂时无法读取材料状态</p>
    <el-skeleton v-else-if="!view" :rows="3" aria-label="正在读取材料状态" aria-busy="true" />
    <template v-else>
      <div class="ms-status"><StatusTag :status="view.status" /></div>

      <h4>编辑权限</h4>
      <span class="prereq" :class="view?.can_edit === false ? 'locked' : 'ok'">
        {{ view.edit_block_reason || (view.can_edit === false
          ? (view?.status === 'APPROVED' ? '该阶段已审核通过，不可编辑' : '材料已提交，等待审核')
          : '当前材料可编辑') }}
      </span>

      <template v-if="versions">
        <h4>版本记录</h4>
        <el-skeleton v-if="versionState === 'loading'" :rows="1" aria-label="正在读取版本" aria-busy="true" />
        <div v-else-if="versionState === 'error'" role="status">版本读取失败。<el-button link type="primary" @click="$emit('retryVersions')">重试</el-button></div>
        <div v-else class="version-list">
          <div v-for="v in versions" :key="v.id" class="version-row">
            V{{ v.version_no }} · {{ (v.submitted_at || '').replace('T', ' ').slice(0, 16) }}
            <div v-if="v.file" class="version-file">
              <span>{{ v.file.original_name }}</span>
              <FileDownload :file-id="v.file.file_id" :filename="v.file.original_name" />
            </div>
          </div>
          <div v-if="!versions?.length" class="version-row muted">{{ view?.current_version ? `当前版本 V${view.current_version}` : '暂无提交版本' }}</div>
        </div>
      </template>

      <h4>教师意见</h4>
      <div class="teacher-note" :class="{ empty: !view?.review_comment }">{{ view?.review_comment || '提交材料后，教师的审核意见将在此显示。' }}</div>

      <el-collapse v-if="history?.length" class="status-history"><el-collapse-item title="查看审核历史"><ReviewHistory :records="history" /></el-collapse-item></el-collapse>
    </template>
  </aside>
</template>

<style scoped>
.material-status { padding: 20px 22px; min-width: 0; overflow-wrap: anywhere; }
.ms-title { font-size: 15px; font-weight: 600; color: #18181b; margin: 0 0 12px; }
.ms-status :deep(.el-tag) { font-size: 12px; }
h4 { font-size: 13.5px; font-weight: 600; color: #18181b; margin: 22px 0 10px; }
.prereq {
  display: inline-block;
  padding: 3px 10px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 20px;
  font-weight: 500;
}
.prereq.ok { color: #1b5e4a; background: #edf5f1; }
.prereq.locked { color: #71717a; background: #f3f3ef; }
.version-list { display: flex; flex-direction: column; gap: 8px; }
.version-row {
  background: #fafaf8;
  border: 1px solid #efefe9;
  border-radius: 7px;
  padding: 9px 12px;
  font-size: 12.5px;
  color: #3f3f46;
}
.version-file { display: flex; align-items: center; justify-content: space-between; gap: 6px; margin-top: 6px; flex-wrap: wrap; }
.version-row.muted { color: #a1a1aa; }
.teacher-note {
  background: #fdf6e7;
  border: 1px solid #f2e4c4;
  border-radius: 8px;
  padding: 12px 14px;
  font-size: 13px;
  color: #7c4d08;
  line-height: 1.75;
  white-space: pre-wrap;
}
.teacher-note.empty { background: #fafaf8; border-color: #efefe9; color: #a1a1aa; }
</style>
