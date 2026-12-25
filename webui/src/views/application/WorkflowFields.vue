<script setup lang="ts">
import { Button, Checkbox, Input, Select, Switch } from 'ant-design-vue'
import type { InputField } from '@/api/application'

defineProps<{ api?: boolean; variable?: boolean }>()
const rows = defineModel<InputField[]>({ required: true })

/** 参数名用于模板引用，显示名称可以单独修改。 */
function add() {
  rows.value.push({ label: '', field: '', required: true, input_type: 'TextInput', attrs: {}, default_value: '' })
}

/** 兼容源表单为单选项保存的键值结构。 */
function setOptions(row: InputField, text: string) {
  row.option_list = text.split(/[,，]/).map(value => ({ key: value.trim(), value: value.trim() }))
}

/** 多选和布尔值直接以 JSON 类型提交，不把数组写成逗号分隔的普通字符串。 */
function changeType(row: InputField, value: string) {
  row.default_value = value === 'MultiSelect' ? [] : value === 'SwitchInput' ? false : ''
  row.option_list = []
}
</script>

<template>
  <div class="wk-stack">
    <div v-for="(row, index) in rows" :key="index" class="parameter">
      <div class="wk-toolbar">
        <Input v-model:value="row.label" placeholder="显示名称" style="flex:1" />
        <Input v-model:value="row.field" placeholder="变量名称" style="flex:1" />
        <Button type="text" danger @click="rows.splice(index, 1)">移除</Button>
      </div>
      <div class="wk-toolbar">
        <Select v-if="!api && !variable" v-model:value="row.input_type" style="width:100px" @change="changeType(row, String($event))" :options="[
          {label:'文本',value:'TextInput'},{label:'单选',value:'SingleSelect'},{label:'日期',value:'DatePicker'},
          {label:'密码',value:'PasswordInput'},{label:'多选',value:'MultiSelect'},{label:'单选卡片',value:'RadioCard'},
          {label:'开关',value:'SwitchInput'}
        ]" />
        <Select v-if="row.input_type === 'MultiSelect'" mode="multiple" style="flex:1" placeholder="默认值"
          :value="Array.isArray(row.default_value) ? row.default_value : []" @change="row.default_value = $event as string[]"
          :options="row.option_list?.map(item => ({ label:item.key, value:item.value }))" />
        <Switch v-else-if="row.input_type === 'SwitchInput'" :checked="!!row.default_value" @change="row.default_value = Boolean($event)" />
        <Input v-else-if="row.input_type !== 'PasswordInput'" :value="String(row.default_value ?? '')" @update:value="row.default_value = $event" placeholder="默认值" style="flex:1" />
        <Checkbox v-if="!variable" v-model:checked="row.required">必填</Checkbox>
      </div>
      <Input v-if="['SingleSelect','MultiSelect','RadioCard'].includes(row.input_type || '')" :value="row.option_list?.map(o => o.value).join(',')"
        placeholder="选项，以逗号分隔" @update:value="setOptions(row, $event)" />
    </div>
    <Button block type="dashed" @click="add">{{ variable ? '添加变量' : api ? '添加 API 输入参数' : '添加输入字段' }}</Button>
  </div>
</template>

<style scoped>
.parameter { display: grid; gap: 6px; background: #f4f8fa; padding: 10px; border-radius: 8px }
</style>
