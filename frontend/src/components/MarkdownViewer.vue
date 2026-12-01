<script lang="ts">
import MarkdownIt from 'markdown-it'

const md = new MarkdownIt({ html: false, linkify: true, breaks: true })
</script>

<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{ content: string }>()
const html = computed(() => md.render(props.content || ''))
</script>

<template>
  <div class="markdown-body" v-html="html" />
</template>
