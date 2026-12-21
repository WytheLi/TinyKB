<script setup lang="ts">
import { reactive, ref } from 'vue'
import { Button, Form, FormItem, InputNumber, Modal, RadioButton, RadioGroup, Textarea } from 'ant-design-vue'
import { defaultRetrieval, type RetrievalSettings } from '@/api/application'

const model = defineModel<RetrievalSettings>({ required: true })
const open = ref(false)
const draft = ref(defaultRetrieval())
const answers = reactive({ ai_questioning: '', designated_answer: '' })

/** 每种未命中策略分开保留本次编辑内容，取消时不改变预览。 */
function edit(settings: RetrievalSettings) {
  draft.value = { ...settings, no_references_setting: { ...settings.no_references_setting } }
  answers.ai_questioning = '{question}'
  answers.designated_answer = '没有在知识库中查找到相关信息，请补充问题或联系技术支持。'
  answers[settings.no_references_setting.status] = settings.no_references_setting.value
  open.value = true
}

/** 切换检索方式时恢复该方式的建议阈值。 */
function changeMode() {
  draft.value.similarity = draft.value.search_mode === 'keywords' ? 0 : 0.6
}

/** 只提交当前选中的未命中处理方式。 */
function save() {
  const fallback = draft.value.no_references_setting
  fallback.value = answers[fallback.status].trim()
  model.value = draft.value
  open.value = false
}
</script>

<template>
  <Button @click="edit(model)">参数设置</Button>
  <Modal v-model:open="open" title="知识库参数设置" :width="580" @ok="save"
    :ok-button-props="{ disabled: !answers[draft.no_references_setting.status].trim() || !draft.top_n || !draft.max_paragraph_char_number || draft.similarity == null }">
    <Form layout="vertical" :model="draft">
      <FormItem label="检索模式">
        <RadioGroup v-model:value="draft.search_mode" button-style="solid" @change="changeMode">
          <RadioButton value="embedding">向量检索</RadioButton>
          <RadioButton value="keywords">全文检索</RadioButton>
          <RadioButton value="blend">混合检索</RadioButton>
        </RadioGroup>
      </FormItem>
      <div class="wk-toolbar">
        <FormItem label="相似度阈值">
          <InputNumber v-model:value="draft.similarity" :min="0" :max="draft.search_mode === 'blend' ? 2 : 1" :step="0.05" />
        </FormItem>
        <FormItem label="引用分段数">
          <InputNumber v-model:value="draft.top_n" :min="1" :max="100" :precision="0" />
        </FormItem>
        <FormItem label="最多引用字符数">
          <InputNumber v-model:value="draft.max_paragraph_char_number" :min="500" :max="10000" :step="500" :precision="0" />
        </FormItem>
      </div>
      <FormItem label="未命中知识库时">
        <RadioGroup v-model:value="draft.no_references_setting.status">
          <RadioButton value="ai_questioning">向模型提问</RadioButton>
          <RadioButton value="designated_answer">指定回答</RadioButton>
        </RadioGroup>
      </FormItem>
      <Textarea v-model:value="answers[draft.no_references_setting.status]" :rows="4" :maxlength="4096"
        :placeholder="draft.no_references_setting.status === 'ai_questioning' ? '使用 {question} 引用用户问题' : '请输入指定回答'" />
    </Form>
    <Button type="link" @click="edit(defaultRetrieval())">恢复默认设置</Button>
  </Modal>
</template>
