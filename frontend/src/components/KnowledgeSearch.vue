<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { Search } from '@element-plus/icons-vue'
import { aiApi } from '@/api/common'
import type { RetrievalResult } from '@/types/api'

const visible = ref(false)
const input = ref<{ focus: () => void }>()
const query = ref('')
const result = ref<RetrievalResult>()
const expanded = ref(false)
// 保留服务端混排顺序。首屏展示到最后一个原词命中，纯语义检索时先展示前三条。
const preview = computed(() => {
  const rows = result.value?.chunks || []
  let matched = 0
  rows.forEach((row, i) => {
    if (row.channels.includes('keyword') || row.channels.includes('phrase')) matched = i + 1
  })
  const end = matched || Math.min(3, rows.length)
  return { matched, more: rows.length - end, rows: expanded.value ? rows : rows.slice(0, end) }
})
const failed = ref(false)
const loading = ref(false)
let active: AbortController | undefined

function cancel() {
  active?.abort()
  active = undefined
  loading.value = false
  failed.value = false
  result.value = undefined
  expanded.value = false
}
async function search() {
  const question = query.value.trim()
  if (question.length < 2) return
  cancel()
  const request = active = new AbortController()
  loading.value = true
  try {
    const { data } = await aiApi.ragQuery({ query: question }, request.signal)
    if (active === request) result.value = data
  } catch {
    if (active === request) failed.value = true
  } finally {
    if (active === request) loading.value = false
  }
}

const labels = computed<Record<string, string>>(() => ({
  keyword: '关键词', phrase: '完整短语', intent: '意图扩展',
  vector: result.value?.vector === 'hash' ? '测试向量' : '语义相似',
}))
function highlight(content: string, section: string | null) {
  const prefix = section ? '[' + section + '] ' : ''
  const text = prefix && content.startsWith(prefix) ? content.slice(prefix.length) : content
  const words = (result.value?.analysis.keywords || []).filter(Boolean).sort((a, b) => b.length - a.length)
  if (!words.length) return [{ text, hit: false }]
  // 只渲染文本，不把原件中的标记、链接、图片或搜索词当作 HTML。
  const parts = []
  const lower = text.toLowerCase()
  let start = 0
  for (let i = 0; i < text.length;) {
    const found = words.find(word => lower.startsWith(word, i))
    if (!found) { i++; continue }
    if (i > start) parts.push({ text: text.slice(start, i), hit: false })
    parts.push({ text: text.slice(i, i + found.length), hit: true })
    i += found.length
    start = i
  }
  if (start < text.length) parts.push({ text: text.slice(start), hit: false })
  return parts
}
onBeforeUnmount(cancel)
</script>

<template>
  <el-button link type="primary" :icon="Search" @click="visible = true">查找原文</el-button>
  <el-drawer v-model="visible" title="查找原文" size="min(700px, 100vw)" append-to-body destroy-on-close
             @opened="input?.focus()" @close="cancel">
    <div class="knowledge-search">
      <p class="note">仅搜索本人本期材料和校内公共资料。结果按相关性排列。</p>
      <form role="search" @submit.prevent="search">
        <el-input ref="input" v-model="query" maxlength="500" clearable :prefix-icon="Search" @input="cancel"
                  aria-label="在材料中搜索" placeholder="输入问题、关键词或短语" />
        <el-button native-type="submit" type="primary" :loading="loading" :disabled="query.trim().length < 2">查找</el-button>
      </form>
      <p v-if="failed" role="alert">暂时无法检索，请稍后重试。<el-button type="primary" link @click="search">重试</el-button></p>
      <div v-else-if="loading" role="status"><p>正在检索有权查看的资料…</p><el-skeleton :rows="5" animated /></div>
      <section v-else-if="result">
        <p role="status" class="count">
          找到 {{ result.chunks.length }} 个候选片段
          <span v-if="result.analysis.intents.length"> · {{ result.analysis.intents.join('、') }}</span>
        </p>
        <p v-if="result.vector === 'unavailable'" class="note">当前语义检索不可用，已保留关键词结果。</p>
        <p v-else-if="result.vector === 'hash'" class="note">当前使用测试向量，只能匹配相近词语。</p>
        <p v-if="result.keyword === 'unavailable'" class="note">当前关键词检索不可用，已保留向量结果。</p>
        <el-empty v-if="!result.chunks.length" description="未找到相关片段。请换用原文中的词，或检查材料索引。" :image-size="72" />
        <p v-else-if="!preview.matched && result.keyword === 'enabled'" class="note">
          未匹配到原词，以下是相近片段，请核对原文。
        </p>
        <article v-for="(row, i) in preview.rows" :key="row.chunk_id">
          <h3>{{ i + 1 }}. {{ row.document_name }}</h3>
          <p class="note">{{ row.section || '正文' }} · 片段 {{ row.chunk_index + 1 }}</p>
          <p class="excerpt"><template v-for="(part, j) in highlight(row.content, row.section)" :key="j"><mark v-if="part.hit">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></p>
          <small>{{ row.channels.map(c => labels[c]).filter(Boolean).join(' · ') }}{{ row.stage === 'reranked' ? ' · 已精排' : '' }}</small>
        </article>
        <el-button v-if="preview.more" text type="primary" :aria-expanded="expanded" @click="expanded = !expanded">
          {{ expanded ? '收起相近片段' : '展开其余 ' + preview.more + ' 个相近片段' }}
        </el-button>
      </section>
    </div>
  </el-drawer>
</template>

<style scoped>
.knowledge-search { font-size: 14px; line-height: 1.6; overflow-wrap: anywhere; color: var(--gx-text-main); }
form { display: flex; gap: 10px; margin: 10px 0 16px; }
form .el-input { min-width: 0; }
.note, small { font-size: 13px; color: var(--gx-text-sub); }
p, h3 { margin: 0; }
h3 { font-size: 15px; font-weight: 600; }
article { padding: 16px 0; border-top: 1px solid var(--gx-border); }
.count { font-weight: 500; margin-bottom: 6px; }
article:first-of-type { margin-top: 14px; }
.excerpt { white-space: pre-wrap; margin: 8px 0; }
mark { background: var(--gx-wash); color: var(--gx-link); font-weight: 600; }
</style>
