<script setup lang="ts">
import { computed } from 'vue'
import DOMPurify from 'dompurify'
import { marked } from 'marked'

const props = defineProps<{ text: string }>()
// 对话、知识库和日志中的 Markdown 均先转换再过滤，禁止执行原始 HTML 脚本。
const html = computed(() => DOMPurify.sanitize(marked.parse(props.text, { async: false, breaks: true }), {
  USE_PROFILES: { html: true },
  FORBID_TAGS: ['style', 'form', 'input'],
  FORBID_ATTR: ['style']
}))
</script>

<template>
  <div class="answer" v-html="html"></div>
</template>

<style scoped>
.answer { overflow-wrap: anywhere; min-width: 0; line-height: 1.8 }
.answer :deep(pre) { white-space: pre-wrap; color: #dff9f1; background: #173336; padding: 14px; border-radius: 10px }
.answer :deep(img) { max-width: 100% }
.answer :deep(table) { display: block; max-width: 100%; overflow: auto; border-collapse: collapse }
.answer :deep(td), .answer :deep(th) { border: 1px solid #dce7e6; padding: 5px 10px }
.answer :deep(p:last-child) { margin-bottom: 0 }
</style>
