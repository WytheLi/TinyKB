<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { Button } from 'ant-design-vue'
import { DownloadOutlined } from '@ant-design/icons-vue'
import { applicationFile, type ChatFile } from '@/api/application'

const props = defineProps<{ files: ChatFile[]; token?: string }>()
const urls = ref<Record<string, string>>({})
let controller = new AbortController()

/** 文件地址不携带令牌，鉴权下载后只在当前消息内使用短期 Blob URL。 */
async function fetchFile(file: ChatFile) {
  if (urls.value[file.id]) return urls.value[file.id]
  const signal = controller.signal
  const data = await applicationFile('/application/chat_file/' + encodeURIComponent(file.id), undefined, props.token, signal)
  if (signal.aborted) return
  return urls.value[file.id] ??= URL.createObjectURL(data)
}

async function download(file: ChatFile) {
  try {
    const url = await fetchFile(file)
    if (!url) return
    const a = document.createElement('a')
    a.href = url
    a.download = file.name
    a.click()
  } catch { /* 请求层已提示 */ }
}

/** 退出会话时释放所有文件、播放器和下载请求。 */
function reset() {
  controller.abort()
  for (const url of Object.values(urls.value)) URL.revokeObjectURL(url)
  urls.value = {}
}
watch(() => props.files, files => {
  reset()
  controller = new AbortController()
  for (const file of files) {
    if (file.type === 'image' || file.generated) void fetchFile(file).catch(() => undefined)
  }
}, { immediate: true })
onBeforeUnmount(reset)
</script>

<template>
  <div class="chat-files">
    <div v-for="file in files" :key="file.id">
      <img v-if="file.type === 'image' && urls[file.id]" :src="urls[file.id]" :alt="file.name" />
      <audio v-if="file.type === 'audio' && urls[file.id]" :src="urls[file.id]" controls preload="metadata" />
      <video v-if="file.type === 'video' && urls[file.id]" :src="urls[file.id]" controls preload="metadata" />
      <Button size="small" @click="download(file)"><DownloadOutlined />{{ file.name }}</Button>
    </div>
  </div>
</template>

<style scoped>
.chat-files { display:flex; flex-wrap:wrap; gap:8px; margin-bottom:8px }
.chat-files > div { display:grid; gap:6px; max-width:100% }
.chat-files button { max-width:240px; overflow:hidden; text-overflow:ellipsis }
.chat-files img, .chat-files video, .chat-files audio { max-width:min(360px,100%); max-height:300px; border-radius:8px }
</style>
