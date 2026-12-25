<script setup lang="ts">
import { ref } from 'vue'
import { Form, FormItem, Modal, Select, message } from 'ant-design-vue'
import { api } from '@/api/workspace'
import type { NamedResource } from '@/api/datasets'

const props = defineProps<{ dataset: string; document?: string }>()
const emit = defineEmits<{ moved: [] }>()
const visible = ref(false)
const saving = ref(false)
const selected = ref<string[]>([])
const datasets = ref<NamedResource[]>([])
const documents = ref<NamedResource[]>([])
const target = ref<string>()
const documentId = ref<string>()
const options = (rows: NamedResource[]) => rows.map(row => ({ label: row.name, value: row.id }))

/** 段落可移动至本库其他文档，整篇文档只允许移至其他知识库。 */
async function open(ids: string[]) {
  selected.value = [...ids]
  target.value = props.document ? props.dataset : undefined
  documentId.value = undefined
  documents.value = []
  try {
    const list = await api<NamedResource[]>('/dataset')
    datasets.value = list.filter(item => props.document || item.id !== props.dataset)
    visible.value = true
    if (target.value) await loadDocuments()
  } catch { return }
}
defineExpose({ open })

/** 切换知识库后清空旧文档选择，忽略先前的延迟响应。 */
async function loadDocuments() {
  const id = target.value
  documentId.value = undefined
  documents.value = []
  if (!props.document || !id) return
  try {
    const rows = await api<NamedResource[]>('/dataset/' + id + '/document')
    if (id === target.value) documents.value = rows.filter(item => item.id !== props.document)
  } catch { return }
}

/** 提交打开弹窗时选定的整批资源。 */
async function submit() {
  if (saving.value || !target.value || (props.document && !documentId.value)) return
  const path = props.document
    ? '/' + props.document + '/paragraph/migrate/dataset/' + target.value + '/document/' + documentId.value
    : '/migrate/' + target.value
  saving.value = true
  try {
    await api('/dataset/' + props.dataset + '/document' + path, 'PUT', selected.value)
    visible.value = false
    message.success('迁移成功')
    emit('moved')
  } catch { return } finally { saving.value = false }
}
</script>

<template>
  <Modal v-model:open="visible" :title="document ? '迁移分段' : '迁移文档'" ok-text="确认迁移" cancel-text="取消"
    :confirm-loading="saving" :ok-button-props="{ disabled: !target || (!!document && !documentId) }" @ok="submit">
    <p>已选 {{ selected.length }} 项，迁移后相关问题可在目标知识库中使用。若目标向量模型不同，迁移时将重新生成向量。</p>
    <Form layout="vertical">
      <FormItem label="目标知识库" required>
        <Select v-model:value="target" :options="options(datasets)" show-search option-filter-prop="label"
          placeholder="选择目标知识库" @change="loadDocuments" />
      </FormItem>
      <FormItem v-if="document" label="目标文档" required>
        <Select v-model:value="documentId" :options="options(documents)" show-search option-filter-prop="label"
          placeholder="选择目标文档" />
      </FormItem>
    </Form>
  </Modal>
</template>
