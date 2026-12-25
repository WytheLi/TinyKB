<script setup lang="ts">
import { Button, Checkbox, Input, Select } from 'ant-design-vue'
import type { InputField } from '@/api/application'

defineProps<{ api?: boolean }>()
const rows = defineModel<InputField[]>({ required: true })

/** 参数名用于模板引用，显示名称可以单独修改。 */
function add() {
  rows.value.push({ label: '', field: '', required: true, input_type: 'TextInput', attrs: {}, default_value: '' })
}

/** 兼容源表单为单选项保存的键值结构。 */
function setOptions(row: InputField, text: string) {
  row.option_list = text.split(/[,，]/).map(value => ({ key: value.trim(), value: value.trim() }))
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
        <Select v-if="!api" v-model:value="row.input_type" style="width:100px" :options="[
          {label:'文本',value:'TextInput'},{label:'单选',value:'SingleSelect'},{label:'日期',value:'DatePicker'}
        ]" />
        <Input v-model:value="row.default_value" placeholder="默认值" style="flex:1" />
        <Checkbox v-model:checked="row.required">必填</Checkbox>
      </div>
      <Input v-if="row.input_type === 'SingleSelect'" :value="row.option_list?.map(o => o.value).join(',')"
        placeholder="选项，以逗号分隔" @update:value="setOptions(row, $event)" />
    </div>
    <Button block type="dashed" @click="add">添加{{ api ? ' API ' : '用户' }}输入参数</Button>
  </div>
</template>

<style scoped>
.parameter { display: grid; gap: 6px; background: #f4f8fa; padding: 10px; border-radius: 8px }
</style>
