<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { Button, message } from 'ant-design-vue'
import { SoundOutlined, StopOutlined } from '@ant-design/icons-vue'
import { applicationFile } from '@/api/application'
import { ApiError } from '@/request'

const props = defineProps<{ appId: string; token?: string; text: string; mode?: 'TTS' | 'BROWSER'; autoplay?: boolean; language?: string }>()
const playing = ref(false)
let controller: AbortController | undefined
let audio: HTMLAudioElement | undefined
let speech: SpeechSynthesisUtterance | undefined

/** 中断未完成的合成请求，避免快速切换或退出对话后仍播放音频。 */
function stop() {
  controller?.abort()
  controller = undefined
  if (speech) {
    speech.onend = speech.onerror = null
    window.speechSynthesis.cancel()
    speech = undefined
  }
  if (audio) {
    audio.onended = audio.onerror = null
    audio.pause()
    URL.revokeObjectURL(audio.src)
    audio = undefined
  }
  playing.value = false
}

/** 本地语音与服务端模型共用播放按钮，仅服务端合成需要提交文本。 */
async function play() {
  if (playing.value) { stop(); return }
  const { signal } = controller = new AbortController()
  playing.value = true
  try {
    if (props.mode !== 'TTS') {
      speech = new SpeechSynthesisUtterance(props.text)
      if (props.language) speech.lang = props.language
      speech.onend = speech.onerror = stop
      window.speechSynthesis.speak(speech)
      return
    }
    const blob = await applicationFile('/application/' + props.appId + '/text_to_speech', { text: props.text }, props.token, signal)
    if (signal.aborted) return
    audio = new Audio(URL.createObjectURL(blob))
    audio.onended = audio.onerror = stop
    await audio.play()
  } catch (error) {
    if (signal.aborted) return
    if (!(error instanceof ApiError)) message.warning('当前浏览器无法播放语音')
    stop()
  }
}
onMounted(() => { if (props.autoplay) void play() })
onBeforeUnmount(stop)
</script>

<template>
  <Button type="text" :title="playing ? '停止播放' : '语音播放'" @click="play">
    <StopOutlined v-if="playing" /><SoundOutlined v-else />
  </Button>
</template>
