<script setup lang="ts">
import type { DraftDifference } from '@/utils/stageDraft'

defineProps<{
  differences: DraftDifference[]
  detached: boolean
  labels: Record<string, string>
}>()
defineEmits<{ resolve: [item: DraftDifference, useSaved: boolean] }>()
</script>

<template>
  <section v-if="differences.length" class="draft-conflicts" aria-label="核对草稿">
    <h4 role="status">{{ detached ? '本页未保存的修改' : '请核对两处都改过的字段' }}</h4>
    <p>{{ detached
      ? '学年或提交状态已变化。以下内容仅保留在此页面，离开前请复制需要的文字。'
      : '其他字段已合并。逐项选择后，仍需手动保存或提交。' }}</p>
    <article v-for="item in differences" :key="item.key">
      <strong>{{ labels[item.key] }}</strong>
      <div class="draft-options">
        <div>
          <span>本页输入</span>
          <p>{{ item.local || '（已清空）' }}</p>
          <el-button v-if="!detached" size="small" @click="$emit('resolve', item, false)">保留本页</el-button>
        </div>
        <div v-if="!detached">
          <span>已保存的内容</span>
          <p>{{ item.saved || '（已清空）' }}</p>
          <el-button size="small" @click="$emit('resolve', item, true)">采用已保存内容</el-button>
        </div>
      </div>
    </article>
  </section>
</template>

<style scoped>
.draft-conflicts { background: #fffbeb; border: 1px solid #fde2a4; border-radius: 10px; padding: 14px; margin: 12px 0; color: #784412; }
h4 { margin: 0; font-size: 15px; }
p { margin: 6px 0; font-size: 13px; line-height: 1.65; }
article { margin-top: 12px; font-size: 14px; }
.draft-options { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 225px), 1fr)); gap: 8px; margin-top: 6px; }
.draft-options > div { min-width: 0; display: grid; grid-template-rows: auto 1fr auto; justify-items: start; background: white; padding: 12px; border-radius: 6px; }
.draft-options span { font-size: 12px; color: #64748b; }
.draft-options p { color: #1e293b; max-height: 200px; overflow: auto; overflow-wrap: anywhere; white-space: pre-wrap; }
</style>
