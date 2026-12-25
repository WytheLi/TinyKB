<script setup lang="ts">
import { computed } from 'vue'
import DOMPurify from 'dompurify'
import { marked } from 'marked'

const props = defineProps<{ text: string; interactive?: boolean }>()
const emit = defineEmits<{ ask: [question: string] }>()
const Chart = defineAsyncComponent(() => import('./AnswerChart.vue'))

/** 识别回答中的快捷提问、图表和 HTML 片段，保留普通 Markdown 的先后顺序。 */
const parts = computed(() => {
  const rows: { type: string; text: string }[] = []
  // 生成的媒体由 ChatFiles 携带会话令牌读取，避免 Markdown 重复发起匿名请求。
  const content = (props.text || '').replace(/!?\[(?:生成图片|播放语音)\]\(\/api\/application\/chat_file\/[0-9a-f-]{36}\)/gi, '')
  const tags = /<(quick_question|html_rander|echarts_rander)>([\s\S]*?)<\/\1>/g
  let offset = 0
  for (const match of content.matchAll(tags)) {
    if (match.index! > offset) rows.push({ type: 'md', text: content.slice(offset, match.index) })
    rows.push({ type: match[1], text: match[2] })
    offset = match.index! + match[0].length
  }
  if (offset < content.length) rows.push({ type: 'md', text: content.slice(offset) })
  return rows.map(row => {
    if (row.type === 'md') {
      row.text = DOMPurify.sanitize(marked.parse(row.text, { async: false, breaks: true }), {
        USE_PROFILES: { html: true }, FORBID_TAGS: ['style', 'form', 'input'], FORBID_ATTR: ['style']
      })
    } else if (row.type === 'html_rander') {
      // 静态 HTML 在独立沙箱中展示，关闭脚本、提交、导航及远程资源。
      row.text = '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:">' +
        DOMPurify.sanitize(row.text, { USE_PROFILES: { html: true }, FORBID_TAGS: ['form', 'input', 'a', 'meta', 'base'] })
    }
    return row
  })
})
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
