<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import { Button, message } from 'ant-design-vue'
import { AudioOutlined, StopOutlined } from '@ant-design/icons-vue'
import { chatApi, useJob } from '@/api/application'

const props = defineProps<{ appId: string; token?: string; disabled: boolean }>()
const emit = defineEmits<{ text: [value: string]; recording: [active: boolean] }>()
const { run, busy } = useJob()
const recording = ref(false)
let recorder: MediaRecorder | undefined
let timer: number
let disposed = false

/** 停止时立即释放麦克风，销毁页面时不再上传之前录制的内容。 */
function stop() {
  clearTimeout(timer)
  if (recorder?.state === 'recording') recorder.stop()
  recorder?.stream.getTracks().forEach(track => track.stop())
  recorder = undefined
  recording.value = false
  emit('recording', false)
}

/** 用户主动点击后才请求录音权限，音频文件保留浏览器实际编码。 */
async function start() {
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
    message.warning('当前浏览器无法录音，请使用支持录音的浏览器并通过 HTTPS 访问')
    return
  }
  let stream: MediaStream | undefined
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    if (disposed || props.disabled) {
      stream.getTracks().forEach(track => track.stop())
      return
    }
    const current = recorder = new MediaRecorder(stream)
    const chunks: Blob[] = []
    current.ondataavailable = event => { if (event.data.size) chunks.push(event.data) }
    current.onstop = () => {
      if (current === recorder) stop()
      if (disposed || !chunks.length) return
      const form = new FormData()
      const ext = current.mimeType.includes('mp4') ? 'mp4' : current.mimeType.includes('ogg') ? 'ogg' : 'webm'
      form.append('file', new Blob(chunks, { type: current.mimeType }), 'audio.' + ext)
      void run(async () => {
        const text = await chatApi<string>('/application/' + props.appId + '/speech_to_text', props.token, form)
        if (!disposed) emit('text', text)
      })
    }
    current.start()
    recording.value = true
    emit('recording', true)
    timer = window.setTimeout(stop, 60000)
  } catch {
    stream?.getTracks().forEach(track => track.stop())
    if (!disposed) message.warning('无法开始录音，请检查麦克风权限')
  }
}

onBeforeUnmount(() => { disposed = true; stop() })
</script>

<template>
  <Button :danger="recording" :title="recording ? '停止录音' : '语音输入'" :loading="busy" :disabled="disabled"
    @click="recording ? stop() : run(start)">
    <StopOutlined v-if="recording" /><AudioOutlined v-else />
  </Button>
</template>
