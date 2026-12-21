<script setup lang="ts">
import { ref } from 'vue'
import { Alert, Modal, Radio, RadioGroup, Space, message } from 'ant-design-vue'
import { sync } from '@/api/datasets'

const emit = defineEmits<{ synced: [] }>()
const visible = ref(false)
const saving = ref(false)
const id = ref('')
const mode = ref<'replace' | 'complete'>('replace')

/** 每次重新打开默认保留不在采集结果中的本地文档。 */
function open(datasetId: string) {
  id.value = datasetId
  mode.value = 'replace'
  visible.value = true
}
defineExpose({ open })

/** 站点同步结束后通知当前列表刷新。 */
async function submit() {
  if (saving.value) return
  saving.value = true
  try {
    await sync(id.value, mode.value)
    visible.value = false
    message.success('站点同步完成')
    emit('synced')
  } catch { return } finally { saving.value = false }
}
</script>

<template>
  <Modal v-model:open="visible" title="同步知识库" ok-text="确认同步" cancel-text="取消" :mask-closable="!saving"
    :confirm-loading="saving" :ok-type="mode === 'complete' ? 'danger' : 'primary'" @ok="submit">
    <RadioGroup v-model:value="mode">
      <Space direction="vertical">
        <Radio value="replace">替换同步</Radio>
        <p class="wk-muted">更新同一地址的网页，保留其他文档。</p>
        <Radio value="complete">完整同步</Radio>
        <p class="wk-muted">删除知识库中的所有文档，按当前站点重新建立文档和分段。</p>
      </Space>
    </RadioGroup>
    <Alert type="warning" show-icon message="同步会覆盖原有正文和分段，手动编辑的内容将丢失。" />
  </Modal>
</template>
