<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Loading, Promotion } from '@element-plus/icons-vue'
import MarkdownViewer from '@/components/MarkdownViewer.vue'
import { authorizedFetch } from '@/api/sse'
import { useAiSuggestionsStore } from '@/stores/aiSuggestions'
import { useUserStore } from '@/stores/user'
import { useAiTasksStore, type ChatMessage } from '@/stores/aiTasks'
import { promptsForRoute } from '@/utils/aiWorkflow'

const props = defineProps<{
  modelValue: boolean
  pageTitle: string
}>()
const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void }>()

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const suggestions = useAiSuggestionsStore()
const aiTasks = useAiTasksStore()

const open = computed({
  get: () => props.modelValue,
  set: (v: boolean) => emit('update:modelValue', v),
})

const input = ref('')
const listRef = ref<HTMLElement | null>(null)
const messages = computed(() => aiTasks.chat.messages)
const sending = computed(() => aiTasks.chat.sending)
const quickPrompts = computed(() => promptsForRoute(route.path, userStore.role || 'STUDENT'))
const fullAssistantPath = computed(() => {
  if (userStore.role === 'ADMIN') return '/admin/ai-assistant'
  if (userStore.role === 'TEACHER') return '/teacher/ai-assistant'
  return '/student/ai-chat'
})

function scrollBottom() {
  nextTick(() => {
    if (listRef.value) listRef.value.scrollTop = listRef.value.scrollHeight
  })
}

watch(() => messages.value.length, scrollBottom)
watch(() => messages.value[messages.value.length - 1]?.content, scrollBottom)

function send(preset?: string) {
  const q = (preset ?? input.value).trim()
  if (!q || sending.value) return
  if (q.length < 2) return
  input.value = ''

  const history = messages.value
    .slice(-10)
    .filter((m) => !m.streaming && m.content)
    .map((m) => ({ role: m.role, content: m.content }))

  aiTasks.chat.messages.push({
    role: 'user',
    content: q,
    steps: [],
    citations: null,
    degraded: false,
    openSteps: [],
  })
  const assistantMsg: ChatMessage = {
    role: 'assistant',
    content: '',
    streaming: true,
    steps: [],
    citations: null,
    degraded: false,
    openSteps: [],
  }
  aiTasks.chat.messages.push(assistantMsg)
  const reactiveMsg = aiTasks.chat.messages[aiTasks.chat.messages.length - 1]
  scrollBottom()

  const pageContext: Record<string, string> = {
    path: route.path,
    title: props.pageTitle || String(route.meta.title || ''),
  }
  if (route.meta.stage) pageContext.stage = String(route.meta.stage)

  aiTasks.beginChatStream({
    question: q,
    routePath: fullAssistantPath.value,
    assistantMsg: reactiveMsg,
    fetchResponse: (signal) =>
      authorizedFetch('/api/v1/ai/super-agent/stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          query: q,
          history,
          conversation_id: aiTasks.chat.activeConversationId,
          persist: true,
          page_context: pageContext,
        }),
        signal,
      }),
    onEvent: (msg, ev, data) => {
      if (ev === 'meta' && data && typeof data === 'object') {
        if (data.specialist_label) msg.specialistLabel = String(data.specialist_label)
      } else if (ev === 'step' && data && typeof data === 'object') {
        msg.steps.push(data)
      } else if (ev === 'delta') {
        msg.content += typeof data === 'string' ? data : String(data?.content ?? '')
      } else if (ev === 'citations' && data && typeof data === 'object') {
        msg.citations = data
      } else if (ev === 'done' && data && typeof data === 'object') {
        if (data.degraded) msg.degraded = true
        if (data.specialist_label && !msg.specialistLabel) msg.specialistLabel = String(data.specialist_label)
      } else if (ev === 'error' && data && typeof data === 'object') {
        if (!msg.content) msg.content = `> ${data.message || '执行受阻'}`
      }
    },
  })
}

function openFullPage() {
  open.value = false
  router.push(fullAssistantPath.value)
}
</script>

<template>
  <el-drawer
    v-model="open"
    size="min(460px, 100vw)"
    append-to-body
    class="copilot-drawer"
    :with-header="false"
  >
    <div class="copilot-shell">
      <header class="copilot-head">
        <div class="head-left">
          <span class="dot-badge" />
          <div>
            <strong>AI 流程副驾驶</strong>
            <div class="ctx-pill">当前页面：{{ pageTitle || route.path }}</div>
          </div>
        </div>
        <div class="head-right">
          <el-button link size="small" @click="aiTasks.startNewConversation()">新对话</el-button>
          <el-button link type="primary" size="small" @click="openFullPage">全屏模式</el-button>
          <el-button link size="small" @click="open = false">关闭</el-button>
        </div>
      </header>

      <div class="form-preference">
        <el-switch v-model="suggestions.automatic" active-text="表单自动提示" />
        <div>开启后，停笔或打开待审材料时，系统会将相关内容交给已配置的模型分析。建议需自行采用。</div>
      </div>
      <div ref="listRef" class="copilot-body">
        <div v-if="!messages.length" class="welcome-box">
          <p class="welcome-tip">已自动感知您当前所在页面，可直接点选下方场景提问，或输入任意毕设与规范问题（切换页面不中断生成）。</p>
          <div class="prompt-chips">
            <button
              v-for="p in quickPrompts"
              :key="p"
              type="button"
              class="prompt-chip"
              :disabled="sending"
              @click="send(p)"
            >{{ p }}</button>
          </div>
        </div>

        <div v-for="(m, idx) in messages" :key="idx" class="msg-row" :class="m.role">
          <div class="msg-bubble">
            <div v-if="m.role === 'assistant' && m.specialistLabel" class="spec-line">
              <span>{{ m.specialistLabel }}</span>
              <span v-if="m.streaming" class="stream-dot"><el-icon class="is-loading"><Loading /></el-icon> 生成中</span>
            </div>
            <MarkdownViewer v-if="m.role === 'assistant'" :content="m.content || (m.streaming ? '正在调取实时数据并整理回复…' : '')" />
            <div v-else class="user-text">{{ m.content }}</div>
          </div>
        </div>
      </div>

      <footer class="copilot-foot">
        <div v-if="messages.length" class="mini-chips">
          <button
            v-for="p in quickPrompts.slice(0, 2)"
            :key="p"
            type="button"
            class="mini-chip"
            :disabled="sending"
            @click="send(p)"
          >{{ p }}</button>
        </div>
        <div class="input-row">
          <el-input
            v-model="input"
            type="textarea"
            :rows="2"
            resize="none"
            placeholder="针对当前页面向 AI 副驾驶提问…（Enter 发送，Shift+Enter 换行）"
            @keydown.enter.exact.prevent="send()"
          />
          <el-button v-if="sending" type="danger" plain class="send-btn" @click="aiTasks.stopChatStream()">停止</el-button>
          <el-button v-else type="primary" class="send-btn" :disabled="input.trim().length < 2" @click="send()">
            <el-icon><Promotion /></el-icon>
          </el-button>
        </div>
      </footer>
    </div>
  </el-drawer>
</template>

<style scoped>
.copilot-shell { display: flex; flex-direction: column; height: 100%; background: #fafaf8; }
.copilot-head {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  padding: 14px 16px; background: #fff; border-bottom: 1px solid #e6e6e1;
}
.head-left { display: flex; align-items: center; gap: 10px; min-width: 0; }
.dot-badge { width: 9px; height: 9px; border-radius: 50%; background: #1b5e4a; flex: none; }
.head-left strong { font-size: 14.5px; color: #18181b; display: block; }
.ctx-pill { font-size: 11.5px; color: #71717a; margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 220px; }
.head-right { display: flex; align-items: center; gap: 2px; flex: none; }
.form-preference { padding: 8px 16px 12px; background: #fff; font-size: 12px; color: #52525b; line-height: 1.6; border-bottom: 1px solid #e6e6e1; }
.copilot-body { flex: 1; overflow-y: auto; padding: 14px 16px; display: flex; flex-direction: column; gap: 12px; }
.welcome-box { background: #fff; border: 1px solid #e6e6e1; border-radius: 10px; padding: 14px; }
.welcome-tip { margin: 0 0 12px; font-size: 12.5px; color: #52525b; line-height: 1.6; }
.prompt-chips { display: flex; flex-direction: column; gap: 8px; }
.prompt-chip {
  text-align: left; border: 1px solid #e2e8f0; background: #fafaf8; color: #27272a;
  border-radius: 8px; padding: 9px 12px; font-size: 12.5px; line-height: 1.5; cursor: pointer;
  transition: border-color .15s, background .15s;
}
.prompt-chip:hover:not(:disabled) { border-color: #1b5e4a; background: #edf5f1; color: #1b5e4a; }
.msg-row { display: flex; }
.msg-row.user { justify-content: flex-end; }
.msg-row.assistant { justify-content: flex-start; }
.msg-bubble { max-width: 92%; border-radius: 10px; padding: 10px 13px; font-size: 13px; line-height: 1.65; }
.msg-row.user .msg-bubble { background: #1b5e4a; color: #fff; }
.msg-row.assistant .msg-bubble { background: #fff; border: 1px solid #e6e6e1; color: #18181b; }
.spec-line { display: flex; align-items: center; justify-content: space-between; font-size: 11px; color: #1b5e4a; font-weight: 600; margin-bottom: 6px; padding-bottom: 4px; border-bottom: 1px solid #f0f0eb; }
.stream-dot { display: inline-flex; align-items: center; gap: 4px; color: #71717a; font-weight: 400; }
.user-text { white-space: pre-wrap; word-break: break-word; }
.copilot-foot { padding: 10px 14px 14px; background: #fff; border-top: 1px solid #e6e6e1; }
.mini-chips { display: flex; gap: 6px; overflow-x: auto; margin-bottom: 8px; padding-bottom: 2px; }
.mini-chip {
  flex: none; max-width: 200px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  border: 1px solid #e6e6e1; background: #fafaf8; color: #52525b; border-radius: 999px;
  padding: 3px 10px; font-size: 11.5px; cursor: pointer;
}
.mini-chip:hover:not(:disabled) { border-color: #1b5e4a; color: #1b5e4a; background: #edf5f1; }
.input-row { display: flex; gap: 8px; align-items: flex-end; }
.send-btn { height: 52px; }
</style>
