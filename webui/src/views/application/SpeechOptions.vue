<script setup lang="ts">
import { ref, watch } from 'vue'
import { FormItem, RadioButton, RadioGroup, Select, Switch } from 'ant-design-vue'
import { modelChoices, type ModelChoice, type SpeechSettings } from '@/api/application'
import ModelParameters from './ModelParameters.vue'

const props = defineProps<{ appId?: string; settings: SpeechSettings }>()
const stt = ref<ModelChoice[]>([])
const tts = ref<ModelChoice[]>([])
const loading = ref(false)
let requestId = 0

/** 与普通应用、工作流共享按需加载的语音模型选择。 */
watch(() => [props.settings.stt_model_enable, props.settings.tts_model_enable, props.settings.tts_type], async () => {
  const current = ++requestId
  loading.value = true
  try {
    const [input, output] = await Promise.all([
      props.settings.stt_model_enable ? modelChoices(props.appId, 'STT') : [],
      props.settings.tts_model_enable && props.settings.tts_type === 'TTS' ? modelChoices(props.appId, 'TTS') : []
    ])
    if (current === requestId) { stt.value = input; tts.value = output }
  } catch { /* 请求层展示错误 */ }
  finally { if (current === requestId) loading.value = false }
}, { immediate: true })
</script>

<template>
  <FormItem label="语音输入">
    <div class="wk-toolbar">
      <Switch v-model:checked="settings.stt_model_enable" aria-label="语音输入" />
      <Select v-if="settings.stt_model_enable" style="flex:1" :loading="loading" :value="settings.stt_model_id || undefined"
        :options="stt" placeholder="请选择语音识别模型" @change="settings.stt_model_id = String($event)" />
      <label v-if="settings.stt_model_enable"><Switch v-model:checked="settings.stt_autosend" /> 识别后自动发送</label>
    </div>
  </FormItem>
  <FormItem label="语音播放">
    <div class="wk-stack">
      <div class="wk-toolbar">
        <Switch v-model:checked="settings.tts_model_enable" aria-label="语音播放" />
        <RadioGroup v-if="settings.tts_model_enable" v-model:value="settings.tts_type" size="small">
          <RadioButton value="BROWSER">浏览器</RadioButton>
          <RadioButton value="TTS">语音模型</RadioButton>
        </RadioGroup>
        <label v-if="settings.tts_model_enable"><Switch v-model:checked="settings.tts_autoplay" /> 自动播放</label>
      </div>
      <div v-if="settings.tts_model_enable && settings.tts_type === 'TTS'" class="wk-toolbar">
        <Select style="flex:1" :value="settings.tts_model_id || undefined" :options="tts" :loading="loading"
          placeholder="请选择语音合成模型" @change="settings.tts_model_id = String($event); settings.tts_model_params_setting = {}" />
        <ModelParameters v-model="settings.tts_model_params_setting" :model-id="settings.tts_model_id" :app-id="appId" speech />
      </div>
    </div>
  </FormItem>
</template>
