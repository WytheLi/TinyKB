<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { Button, Empty, Form, FormItem, Input, InputNumber, Modal, Select, Switch, message } from 'ant-design-vue'
import { api } from '@/api/workspace'
import { modelParamsForm, type Parameter } from '@/api/settings'
import { applicationFile, useJob, type ParametersMap } from '@/api/application'

const props = defineProps<{ appId?: string; modelId?: string | null; speech?: boolean }>()
const parameters = defineModel<ParametersMap>()
const opened = ref(false)
const fields = ref<Parameter[]>([])
const draft = ref<ParametersMap>({})
const { busy, run } = useJob()
let audio: HTMLAudioElement | undefined

/** 只把当前服务端声明的参数回传给所选模型。 */
function initialize(useSaved: boolean) {
  draft.value = Object.fromEntries(fields.value.map(f => [f.field,
    (useSaved ? parameters.value?.[f.field] : undefined) ?? f.default_value ?? null
  ]))
}

/** 参数定义随模型而变，不将前一个模型的字段带入新模型。 */
function edit() {
  const selected = props.modelId
  if (!selected) return
  void run(async () => {
    const rows = props.appId ? await api<Parameter[]>('/application/' + props.appId + '/model_params_form/' + selected)
      : await modelParamsForm(selected)
    if (selected !== props.modelId) return
    fields.value = rows
    initialize(true)
    opened.value = true
  })
}

/** 保存显式输入，空的非必选字段留给模型默认值。 */
function save() {
  if (fields.value.some(f => f.required && (draft.value[f.field] == null || draft.value[f.field] === ''))) {
    message.warning('请补全必填参数')
    return
  }
  parameters.value = Object.fromEntries(Object.entries(draft.value).filter(([, v]) => v != null))
  opened.value = false
}

/** 关闭参数窗口时释放试听音频。 */
function stop() {
  if (audio) { audio.pause(); URL.revokeObjectURL(audio.src); audio = undefined }
}

/** 使用未保存的语音参数试听。 */
function demo() {
  void run(async () => {
    stop()
    const file = await applicationFile('/application/' + props.appId + '/play_demo_text', {
      tts_model_id: props.modelId, tts_model_params_setting: draft.value
    })
    if (!opened.value) return
    audio = new Audio(URL.createObjectURL(file))
    audio.onended = stop
    await audio.play().catch(() => message.warning('当前浏览器无法播放该音频'))
  })
}
watch(opened, value => { if (!value) stop() })
onBeforeUnmount(stop)
</script>

<template>
  <Button :loading="busy" :disabled="!modelId" @click="edit">{{ speech ? '语音参数' : '模型参数' }}</Button>
  <Modal v-model:open="opened" :title="speech ? '语音参数' : '模型参数'" @ok="save">
    <Empty v-if="!fields.length" description="该模型没有可调整的参数" />
    <Form layout="vertical" :model="draft">
      <FormItem v-for="f in fields" :key="f.field" :label="f.label" :required="f.required">
        <Select v-if="f.attrs?.options?.length" :value="draft[f.field] as string"
          :options="f.attrs.options" @update:value="draft[f.field] = String($event)" />
        <Switch v-else-if="typeof f.default_value === 'boolean'"
          :checked="Boolean(draft[f.field])" @update:checked="draft[f.field] = Boolean($event)" />
        <InputNumber v-else-if="typeof f.default_value === 'number' || /number|slider/i.test(f.input_type)"
          style="width:100%" :value="draft[f.field] as number" :min="f.attrs?.min" :max="f.attrs?.max"
          :step="f.attrs?.step" @update:value="draft[f.field] = $event == null ? null : Number($event)" />
        <Input v-else :value="String(draft[f.field] ?? '')" @update:value="draft[f.field] = $event" />
      </FormItem>
    </Form>
    <Button @click="initialize(false)">恢复默认</Button>
    <Button v-if="speech && appId" :loading="busy" @click="demo">试听</Button>
  </Modal>
</template>
