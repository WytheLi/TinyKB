<script setup lang="ts">
import { ref } from 'vue'
import { Form, FormItem, Modal, Select, Textarea, message } from 'ant-design-vue'
import { generate, generationModels, type DatasetModel } from '@/api/datasets'

const props = defineProps<{ dataset: string; document?: string }>()
const emit = defineEmits<{ changed: [] }>()
const visible = ref(false)
const loading = ref(false)
const saving = ref(false)
const selected = ref<string[]>([])
const models = ref<DatasetModel[]>([])
const model = ref<string>()
const states = ref<string[]>([])
const scope = [
  { label: '未生成', value: 'n' }, { label: '已成功', value: '2' },
  { label: '失败', value: '3' }, { label: '已取消', value: '5' }
]
const prompt = ref('请根据下方分段生成 3 个可从中直接获得答案的问题。每行只输出一个问题，不要添加序号或解释。\n\n{data}')
let revision = 0

/** 保留当前批次的选择，重新核对可用模型，避免沿用已被移除的模型。 */
async function open(ids: string[]) {
  const request = ++revision
  selected.value = [...ids]
  states.value = []
  loading.value = true
  visible.value = true
  try {
    const result = await generationModels(props.dataset)
    if (request !== revision) return
    models.value = result
    if (!result.some(row => row.id === model.value)) model.value = result[0]?.id
  } catch { visible.value = false } finally {
    if (request === revision) loading.value = false
  }
}
defineExpose({ open })

/** 提交所选文档或分段，任务成功后刷新问题数和向量状态。 */
async function submit() {
  if (saving.value || loading.value || !model.value || !prompt.value.includes('{data}')) return
  saving.value = true
  try {
    await generate(props.dataset, model.value, prompt.value.trim(), selected.value, props.document,
      states.value.length ? states.value : undefined)
    message.success(props.document ? '已生成关联问题' : '已提交生成任务，可在文档列表查看进度')
    visible.value = false
    emit('changed')
  } catch { return } finally { saving.value = false }
}
</script>

<template>
  <Modal v-model:open="visible" title="生成关联问题" ok-text="开始生成" cancel-text="取消"
    :confirm-loading="saving" :ok-button-props="{ disabled: loading || !model || !prompt.includes('{data}') }"
    :closable="!saving" :keyboard="!saving" :mask-closable="!saving" :cancel-button-props="{ disabled: saving }" @ok="submit">
    <p v-if="!selected.length">将逐段处理整个知识库，保留已有问题并自动去重。</p>
    <p v-else>将逐段处理所选的 {{ selected.length }} {{ document ? '个分段' : '篇文档' }}，保留已有问题并自动去重。</p>
    <Form layout="vertical">
      <FormItem label="大语言模型" required>
        <Select v-model:value="model" show-search option-filter-prop="label" placeholder="选择可用的模型"
          :loading="loading" :options="models.map(item => ({ label: item.name + ' · ' + item.model_name, value: item.id }))" />
        <p v-if="!loading && !models.length" class="wk-muted">暂无可用模型，请先在模型设置中配置大语言模型。</p>
      </FormItem>
      <FormItem v-if="!document" label="分段处理范围">
        <Select v-model:value="states" mode="multiple" allow-clear placeholder="全部分段" :options="scope" />
      </FormItem>
      <FormItem label="提示词" required extra="请保留 {data} 占位符，生成时会替换成每个分段的正文。">
        <Textarea v-model:value="prompt" aria-label="提示词" :rows="6" :maxlength="65536" />
      </FormItem>
    </Form>
  </Modal>
</template>
