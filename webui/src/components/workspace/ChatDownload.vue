<script setup lang="ts">
import { Button, Dropdown, Menu, MenuItem } from 'ant-design-vue'
import { DownloadOutlined } from '@ant-design/icons-vue'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import type { ChatRecord } from '@/api/application'

const props = defineProps<{ name?: string; rows: ChatRecord[] }>()

/** 文件仅包含当前对话的问答，排除访客凭证、工作流明细和输入参数。 */
function download(html: boolean) {
  const name = props.name || '对话记录'
  const md = '# ' + name + '\n\n' + props.rows.map(row =>
    '## 提问\n\n' + row.problem_text + '\n\n## 回答\n\n' + row.answer_text
  ).join('\n\n---\n\n')
  // 独立 HTML 文件离开浏览器应用上下文后仍需禁用脚本、表单及远程加载。
  const content = html
    ? '<!doctype html><html lang="zh-CN"><meta charset="utf-8">' +
      '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">' +
      '<title>对话记录</title><style>body{margin:2rem auto;max-width:800px;line-height:1.8;padding:0 1rem;overflow-wrap:anywhere}pre{white-space:pre-wrap}</style>' +
      '<body>' + DOMPurify.sanitize(marked.parse(md, { async: false, breaks: true }), {
        USE_PROFILES: { html: true }, FORBID_TAGS: ['form', 'input', 'style', 'meta', 'base', 'img'], FORBID_ATTR: ['style']
      }) + '</body></html>'
    : md
  const file = new Blob([content], { type: html ? 'text/html;charset=utf-8' : 'text/markdown;charset=utf-8' })
  const anchor = document.createElement('a')
  anchor.href = URL.createObjectURL(file)
  anchor.download = name.replace(/[<>:"/\\|?*]/g, '_') + (html ? '.html' : '.md')
  anchor.click()
  window.setTimeout(() => URL.revokeObjectURL(anchor.href), 1000)
}
</script>

<template>
  <Dropdown :trigger="['click']">
    <Button type="text" size="small" title="导出聊天记录"><DownloadOutlined /> {{ rows.length }} 条提问</Button>
    <template #overlay>
      <Menu>
        <MenuItem @click="download(false)">导出 Markdown</MenuItem>
        <MenuItem @click="download(true)">导出 HTML</MenuItem>
      </Menu>
    </template>
  </Dropdown>
</template>
