<script lang="ts">
import MarkdownIt from 'markdown-it'

// 模型输出和历史消息都只显示文本。Markdown 不能触发外部图片请求或生成可点击的外链。
const md = new MarkdownIt({ html: false, linkify: false, breaks: true })
  .disable(['link', 'image', 'autolink', 'reference'])
</script>

<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{ content: string }>()
const html = computed(() => md.render(props.content || ''))
</script>

<template>
  <div class="markdown-body" v-html="html" />
</template>
