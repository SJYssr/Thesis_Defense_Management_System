<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowRight, Close, FullScreen, Loading, Plus } from '@element-plus/icons-vue'
import ChatComposer from '@/components/ChatComposer.vue'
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

const composer = ref<InstanceType<typeof ChatComposer>>()
function fillQuestion(question: string) {
  aiTasks.chat.draft = question
  composer.value?.focus()
}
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

function send() {
  const q = aiTasks.chat.draft.trim()
  if (!q || sending.value || aiTasks.chat.messagesLoading) return
  aiTasks.chat.draft = ''

  const history = messages.value
    .slice(-10)
    .filter((m) => !m.streaming && m.content)
    .map((m) => ({ role: m.role, content: m.content }))

  aiTasks.chat.messages.push({
    role: 'user',
    content: q,
    createdAt: new Date().toLocaleTimeString('zh-CN', { hour12: false }),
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
  <el-drawer v-model="open" title="AI 助手" size="min(460px, 100vw)" append-to-body class="copilot-drawer"
    :with-header="false" @opened="scrollBottom">
    <div class="copilot-shell">
      <header class="copilot-head">
        <span class="spark"><img src="/art/spark.svg" alt="" /></span>
        <strong>AI 助手</strong>
        <el-button link :icon="Plus" :disabled="sending" @click="aiTasks.startNewConversation()">新对话</el-button>
        <el-button link :icon="FullScreen" title="打开完整对话" aria-label="打开完整对话" @click="openFullPage" />
        <el-button link :icon="Close" title="关闭" aria-label="关闭" @click="open = false" />
      </header>

      <div ref="listRef" class="copilot-body" v-loading="aiTasks.chat.messagesLoading">
        <div class="form-preference">
          <div>
            <strong>表单自动提示</strong>
            <el-switch v-model="suggestions.automatic" aria-label="表单自动提示" />
          </div>
          <p>开启后，停笔或打开待审材料时，系统会将相关内容交给已配置的模型分析。你可以自行决定是否采用建议。</p>
        </div>
        <div v-if="!messages.length" class="welcome-box">
          <h3>关于「{{ pageTitle }}」</h3>
          <button v-for="prompt in quickPrompts" :key="prompt" type="button" class="prompt-chip"
            @click="fillQuestion(prompt)">{{ prompt }}<el-icon><ArrowRight /></el-icon></button>
        </div>
        <div v-for="(m, idx) in messages" :key="idx" class="msg-row" :class="m.role">
          <template v-if="m.role === 'assistant'">
            <div class="spec-line">
              <img src="/art/spark.svg" alt="" />
              <strong>{{ m.specialistLabel || 'AI 助手' }}</strong>
              <span v-if="m.streaming"><el-icon class="is-loading"><Loading /></el-icon> 生成中</span>
            </div>
            <MarkdownViewer :content="m.content || (m.streaming ? '正在整理回复…' : '')" />
            <p v-if="m.degraded" class="degraded">服务已降级，本次回答未经多步检索。</p>
            <el-button v-if="m.citations?.sources?.length || m.sources?.length" link type="primary" @click="openFullPage">
              {{ m.citations?.checked === false ? '引用未核验，查看来源' : '查看引用来源' }}
            </el-button>
          </template>
          <div v-else class="user-text">{{ m.content }}</div>
        </div>
      </div>

      <footer>
        <div v-if="messages.length" class="mini-chips">
          <button v-for="prompt in quickPrompts.slice(0, 2)" :key="prompt" type="button" :title="prompt"
            class="mini-chip" @click="fillQuestion(prompt)">{{ prompt }}</button>
        </div>
        <ChatComposer ref="composer" :scope="pageTitle || '当前页面'" placeholder="询问当前页面的事项…" @send="send" />
        <p>切换页面后会继续生成，请在使用前核对内容。</p>
      </footer>
    </div>
  </el-drawer>
</template>

<style scoped>
:global(.copilot-drawer .el-drawer__body) { padding: 0; overflow: hidden; }
.copilot-shell { display: flex; flex-direction: column; height: 100%; color: var(--gx-text-main); }
.copilot-head, .form-preference > div, .spec-line, .mini-chips { display: flex; align-items: center; gap: 10px; }
.copilot-head { padding: 16px 20px; border-bottom: 1px solid var(--gx-border); }
.copilot-head strong { font-size: 17px; margin-right: auto; }
.spark { display: grid; place-items: center; width: 36px; height: 36px; background: var(--gx-wash); border-radius: 12px; }
.spark img { width: 20px; height: 20px; }
.copilot-head .el-button { margin: 0; height: 34px; min-width: 32px; }
.copilot-head .el-button:last-child, .copilot-head .el-button:nth-last-child(2) { font-size: 18px; }
.copilot-body { overflow-y: auto; flex: 1; min-height: 0; padding: 18px 20px; overscroll-behavior: contain; }
.form-preference { border-radius: 14px; background: var(--gx-surface-subtle); padding: 12px 16px; }
.form-preference > div { justify-content: space-between; font-size: 14px; }
.form-preference p, footer p { font-size: 13px; color: var(--gx-text-sub); line-height: 1.65; margin: 4px 0 0; }
.welcome-box { margin-top: 28px; }
h3 { font-size: 16px; margin: 0 0 14px; }
.prompt-chip, .mini-chip {
  font: inherit;
  font-size: 14px;
  line-height: 1.6;
  color: var(--gx-text-body);
  cursor: pointer;
  background: var(--gx-surface);
  border: 1px solid var(--gx-border);
  border-radius: 12px;
  padding: 12px 14px;
  text-align: left;
}
.prompt-chip { display: flex; align-items: center; gap: 12px; width: 100%; justify-content: space-between; margin-bottom: 10px; }
.prompt-chip .el-icon { color: var(--gx-link); }
.prompt-chip:hover, .mini-chip:hover { color: var(--gx-link); background: var(--gx-wash); }
.msg-row { margin: 22px 0 0; overflow-wrap: anywhere; font-size: 14px; }
.spec-line { color: var(--gx-link); }
.spec-line span { color: var(--gx-text-sub); font-size: 12px; }
.user-text { background: var(--gx-primary); color: white; width: fit-content; max-width: 92%; margin-left: auto; padding: 10px 14px; border-radius: 14px; white-space: pre-wrap; line-height: 1.7; }
.degraded { color: var(--gx-warning); font-size: 13px; }
footer { padding: 12px 20px 16px; border-top: 1px solid var(--gx-border); }
footer p { font-size: 12px; margin-top: 8px; text-align: center; }
.mini-chips { margin-bottom: 10px; }
.mini-chip { min-width: 0; font-size: 12px; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; padding: 6px 10px; border-radius: 8px; }
@media (max-width: 420px) {
  .copilot-head { gap: 4px; }
  .copilot-head, .copilot-body, footer { padding: 12px; }
}
</style>
