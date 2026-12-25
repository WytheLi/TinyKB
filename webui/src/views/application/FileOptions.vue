<script setup lang="ts">
import { computed } from 'vue'
import { Checkbox, FormItem, InputNumber, Select, Switch } from 'ant-design-vue'

const props = defineProps<{ config: { file_upload_enable?: boolean; file_upload_setting?: Record<string, any> } }>()
const kinds = { document: '文档', image: '图片', audio: '音频', video: '视频', other: '其他' }
const defaults = { maxFiles: 3, fileLimit: 50, document: true, image: false, audio: false, video: false, other: false, otherExtensions: [] }
const setting = computed(() => props.config.file_upload_setting)

/** 首次开启时为新建和升级应用填充相同的上传策略。 */
function toggle(value: unknown) {
  props.config.file_upload_enable = !!value
  if (value) props.config.file_upload_setting = { ...defaults, ...props.config.file_upload_setting }
}
</script>

<template>
  <FormItem label="对话附件">
    <div class="wk-stack">
      <div class="wk-toolbar">
        <Switch :checked="!!config.file_upload_enable" aria-label="允许上传附件" @change="toggle" />
        <span>允许上传附件</span>
      </div>
      <template v-if="config.file_upload_enable && setting">
        <div class="wk-toolbar">
          <Checkbox v-for="(label, kind) in kinds" :key="kind" v-model:checked="setting[kind]">{{ label }}</Checkbox>
        </div>
        <Select v-if="setting.other" v-model:value="setting.otherExtensions" mode="tags" :token-separators="[',', ' ']"
          placeholder="输入其他扩展名后按回车" />
        <div class="wk-toolbar">
          每次最多 <InputNumber v-model:value="setting.maxFiles" :min="1" :max="10" :precision="0" /> 个
          单个上限 <InputNumber v-model:value="setting.fileLimit" :min="1" :max="50" :precision="0" /> MB
        </div>
      </template>
    </div>
  </FormItem>
</template>
