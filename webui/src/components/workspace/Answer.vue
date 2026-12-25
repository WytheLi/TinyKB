<script setup lang="ts">
import { computed, defineAsyncComponent } from 'vue'
import { Button } from 'ant-design-vue'
import DOMPurify from 'dompurify'
import { marked } from 'marked'

const props = defineProps<{ text: string; interactive?: boolean }>()
const emit = defineEmits<{ ask: [question: string] }>()
const Chart = defineAsyncComponent(() => import('./AnswerChart.vue'))

/** 识别回答中的快捷提问、图表和 HTML 片段，保留普通 Markdown 的先后顺序。 */
const parts = computed(() => {
  const rows: { type: string; text: string }[] = []
  const content = props.text || ''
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
  <div class="answer">
    <template v-for="(part, index) in parts" :key="index">
      <div v-if="part.type === 'md'" v-html="part.text"></div>
      <Button v-else-if="part.type === 'quick_question'" type="link" :disabled="!interactive" @click="emit('ask', part.text)">{{ part.text }}</Button>
      <iframe v-else-if="part.type === 'html_rander'" title="回答内容" sandbox="" referrerpolicy="no-referrer" :srcdoc="part.text"></iframe>
      <Chart v-else :source="part.text" />
    </template>
  </div>
</template>

<style scoped>
.answer { overflow-wrap: anywhere; min-width: 0; line-height: 1.8 }
.answer iframe { border: 0; width: 100%; height: 280px }
.answer :deep(pre) { white-space: pre-wrap; color: #dff9f1; background: #173336; padding: 14px; border-radius: 10px }
.answer :deep(img) { max-width: 100% }
.answer :deep(table) { display: block; max-width: 100%; overflow: auto; border-collapse: collapse }
.answer :deep(td), .answer :deep(th) { border: 1px solid #dce7e6; padding: 5px 10px }
.answer :deep(p:last-child) { margin-bottom: 0 }
</style>
