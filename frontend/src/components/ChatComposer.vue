<script setup lang="ts">
import { computed, ref } from 'vue'
import { FolderOpened, Position } from '@element-plus/icons-vue'
import { useAiTasksStore } from '@/stores/aiTasks'

const props = defineProps<{ scope: string; placeholder: string; disabled?: boolean }>()
const emit = defineEmits<{ send: [] }>()
const tasks = useAiTasksStore()
const field = ref<HTMLTextAreaElement>()
const length = computed(() => Array.from(tasks.chat.draft.trim()).length)
const valid = computed(() => !props.disabled && !tasks.chat.messagesLoading && length.value >= 2 && length.value <= 2000)

function send() {
  if (valid.value && !tasks.chat.sending) emit('send')
}

function onKeydown(event: KeyboardEvent) {
  // 保留中文输入法选词、Shift+Enter 换行和键盘快捷键。
  if (event.key !== 'Enter' || event.isComposing || event.keyCode === 229 ||
    event.shiftKey || event.altKey || event.ctrlKey || event.metaKey) return
  event.preventDefault()
  if (!event.repeat) send()
}

defineExpose({ focus: () => field.value?.focus() })
</script>

<template>
  <div class="composer-wrap">
    <textarea
      ref="field"
      v-model="tasks.chat.draft"
      :disabled="disabled || tasks.chat.messagesLoading"
      aria-label="输入问题"
      :placeholder="placeholder"
      rows="2"
      @keydown="onKeydown"
    />
    <div class="composer-tools">
      <span class="scope"><el-icon><FolderOpened /></el-icon>{{ scope }}</span>
      <small v-if="length === 1 || length > 2000" role="status">{{ length === 1 ? '至少 2 个字' : '请缩减至 2000 字' }}</small>
      <span v-else-if="!disabled" class="key-tip" title="Shift + Enter 换行">Enter 发送</span>
      <el-button v-if="tasks.chat.sending" plain type="danger" @click="tasks.stopChatStream()">停止</el-button>
      <el-button v-else type="primary" :icon="Position" :disabled="!valid" aria-label="发送问题" title="发送问题" @click="send" />
    </div>
  </div>
</template>

<style scoped>
.composer-wrap {
  background: white;
  border-radius: 14px;
  border: 1px solid var(--gx-border-strong);
  padding: 14px 16px;
  display: grid;
  gap: 10px;
  container-type: inline-size;
}
.composer-wrap:focus-within {
  border-color: var(--gx-primary);
  box-shadow: 0 0 0 3px var(--gx-wash);
}
textarea {
  display: block;
  width: 100%;
  box-sizing: border-box;
  background: none;
  color: var(--gx-text-main);
  padding: 0;
  border: 0;
  resize: none;
  outline: none;
  font: 14px/1.52 var(--gx-font);
  max-height: 128px;
  field-sizing: content;
  min-height: 42px;
}
textarea::placeholder { color: var(--gx-text-sub); }
.composer-tools, .scope { display: flex; gap: 8px; align-items: center; font-size: 13px; color: var(--gx-text-sub); }
.scope { margin-right: auto; min-width: 0; overflow: hidden; white-space: nowrap; color: var(--gx-text-body); }
.scope .el-icon { font-size: 19px; color: var(--gx-link); }
.key-tip, small { font-size: 12px; white-space: nowrap; }
small { color: var(--gx-danger); }
.composer-tools .el-button { border-radius: 10px; height: 36px; }
.composer-tools .el-button--primary { width: 36px; padding: 0; font-size: 19px; }
@container (max-width: 320px) {
  .key-tip { display: none; }
  .scope { font-size: 12px; gap: 5px; }
}
@media (max-height: 800px), (max-width: 700px) {
  .composer-wrap { padding: 10px 12px; gap: 6px; }
  textarea { max-height: 76px; }
}
</style>
