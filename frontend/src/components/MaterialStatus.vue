<script setup lang="ts">
import FileDownload from './FileDownload.vue'
import StatusTag from './StatusTag.vue'
import ReviewHistory from './ReviewHistory.vue'

defineProps<{
  view: any
  label: string
  teacher?: string
  failed?: boolean
  versions?: any[]
  hasDraft?: boolean
  versionState?: 'loading' | 'ready' | 'error'
  history?: any[]
}>()
defineEmits<{ retryVersions: []; compare: [] }>()
</script>

<template>
  <aside class="material-status">
    <section class="page-card">
      <header>
        <h2>提交要求</h2>
        <StatusTag v-if="view && !failed" :status="view.status" />
      </header>
      <p v-if="failed">暂时无法读取材料状态</p>
      <el-skeleton v-else-if="!view" :rows="3" aria-label="正在读取材料状态" aria-busy="true" />
      <template v-else>
        <dl>
          <dt>阶段</dt><dd>{{ label }}</dd>
          <template v-if="versions"><dt>当前版本</dt><dd>{{ view.current_version ? `第 ${view.current_version} 版` : '尚未提交' }}</dd></template>
          <dt>截止日期</dt>
          <dd :class="{ deadline: view.can_edit && view.deadline_info?.deadline }">
            {{ view.deadline_info?.deadline?.slice(0, 16).replace('T', ' ') || '以学院通知为准' }}
          </dd>
          <dt>指导教师</dt><dd>{{ teacher || '待确认' }}</dd>
        </dl>
        <p v-if="!view.edit_block_reason" class="access">
          {{ view.can_edit ? '可上传或替换文件' : view.status === 'APPROVED' ? '已审核通过，文件已锁定' : '材料已提交，等待审核' }}
        </p>
        <div v-if="view.review_comment && !view.revision" class="note">
          <strong>教师意见</strong>
          <p>{{ view.review_comment }}</p>
        </div>
      </template>
    </section>

    <section v-if="!failed && view && (versions || history?.length)" class="page-card">
      <header>
        <h2>提交历史</h2>
        <el-button v-if="versions && (hasDraft || view.current_version >= 2)" link type="primary" @click="$emit('compare')">{{ hasDraft ? '与上版对比' : '对比版本' }}</el-button>
      </header>
      <template v-if="versions">
        <el-skeleton v-if="versionState === 'loading'" :rows="1" aria-label="正在读取版本" aria-busy="true" />
        <div v-else-if="versionState === 'error'" role="status">
          版本读取失败。<el-button link type="primary" @click="$emit('retryVersions')">重试</el-button>
        </div>
        <div v-else-if="versions.length">
          <div v-for="version in versions" :key="version.id || version.version_no" class="version-row">
            <div><b>第 {{ version.version_no }} 版</b>
              <time>{{ version.submitted_at?.replace('T', ' ').slice(0, 16) }}</time>
            </div>
            <div v-if="version.file">
              <span>{{ version.file.original_name }}</span>
              <FileDownload :file-id="version.file.file_id" :filename="version.file.original_name" />
            </div>
          </div>
        </div>
        <p v-else-if="!history?.length" class="empty">提交后可在这里查看历史版本。</p>
      </template>
      <ReviewHistory v-if="history?.length" :records="history" />
    </section>
  </aside>
</template>

<style scoped>
.material-status { display: grid; align-content: start; grid-template-columns: minmax(0, 1fr); gap: 18px; min-width: 0; overflow-wrap: anywhere; }
header, .version-row > div { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px; }
header { margin-bottom: 18px; }
h2 { font-size: 17px; margin: 0; }
dl { display: grid; grid-template-columns: max-content 1fr; gap: 14px; padding-top: 16px; border-top: 1px solid var(--gx-border); margin: 0; }
dt, time, .empty { color: var(--gx-text-sub); }
dd { color: var(--gx-text-main); margin: 0; font-weight: 500; text-align: right; }
.deadline { color: var(--gx-warning); }
.access, .note { background: var(--gx-surface-subtle); color: var(--gx-text-body); padding: 10px 12px; border-radius: 9px; font-size: 13px; margin: 16px 0 0; }
.note p { margin: 4px 0 0; white-space: pre-wrap; }
.version-row { display: grid; gap: 4px; margin-bottom: 16px; padding-bottom: 14px; border-bottom: 1px solid var(--gx-border); font-size: 13px; }
.version-row span { color: var(--gx-text-body); }
.version-row b { font-weight: 550; }
.empty { font-size: 13px; margin: 12px 0 0; }
</style>
