<script setup lang="ts">
import { DatePicker, Input, InputPassword, RadioButton, RadioGroup, Select, Switch } from 'ant-design-vue'
import type { InputField } from '@/api/application'

defineProps<{ fields: InputField[]; values: Record<string, any>; disabled: boolean }>()
</script>

<template>
  <div class="chat-fields">
    <label v-for="f in fields" :key="f.field">
      <span>{{ f.label || f.field }}{{ f.required ? ' *' : '' }}</span>
      <Select v-if="f.input_type === 'SingleSelect' || f.input_type === 'MultiSelect'" v-model:value="values[f.field]" :disabled="disabled"
        :mode="f.input_type === 'MultiSelect' ? 'multiple' : undefined"
        :options="f.option_list?.map(x => ({ label: x.key, value: x.value }))" />
      <RadioGroup v-else-if="f.input_type === 'RadioCard'" v-model:value="values[f.field]" :disabled="disabled">
        <RadioButton v-for="item in f.option_list" :key="item.value" :value="item.value">{{ item.key }}</RadioButton>
      </RadioGroup>
      <Switch v-else-if="f.input_type === 'SwitchInput'" v-model:checked="values[f.field]" :disabled="disabled" />
      <InputPassword v-else-if="f.input_type === 'PasswordInput'" v-model:value="values[f.field]" :disabled="disabled" autocomplete="off" />
      <DatePicker v-else-if="f.input_type === 'DatePicker'" v-model:value="values[f.field]" :disabled="disabled" value-format="YYYY-MM-DD" />
      <Input v-else v-model:value="values[f.field]" :disabled="disabled" :placeholder="'请输入' + (f.label || f.field)" />
    </label>
  </div>
</template>

<style scoped>
.chat-fields { display:grid; grid-template-columns:repeat(auto-fit,minmax(165px,1fr)); gap:10px; max-height:36%; overflow:auto; background:#f5f8f8; padding:12px; border-radius:8px; margin-top:12px }
.chat-fields label { display:grid; gap:4px; min-width:0 }
</style>
