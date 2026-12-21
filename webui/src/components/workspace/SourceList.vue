<script setup lang="ts">
import { ref } from 'vue'
import { Button, Empty, Modal, Tag } from 'ant-design-vue'
import { chatApi, useJob, type ChatRecord, type Paragraph } from '@/api/application'
import Answer from './Answer.vue'

const props = defineProps<{ record: ChatRecord; path?: string; token?: string }>()
const open = ref(false)
const items = ref<Paragraph[]>([])
const { busy, run } = useJob()

/** 日志使用已返回的引用快照，公开会话每次打开都要重新验证展示权限。 */
function inspect() {
  void run(async () => {
    const source = props.path ? await chatApi<ChatRecord>(props.path, props.token) : props.record
    items.value = source.paragraph_list || []
    open.value = true
  })
}
</script>

<template>
  <Button type="link" :loading="busy" @click="inspect">知识来源</Button>
  <Modal v-model:open="open" title="知识来源" :width="760" :footer="null">
    <Empty v-if="!items.length" description="暂无引用分段" />
    <article v-for="(item, index) in items" :key="item.id" class="source">
      <div class="wk-toolbar">
        <Tag color="blue">引用 {{ index + 1 }}</Tag>
        <strong>{{ item.dataset_name }} · {{ item.document_name }}</strong>
        <span v-if="item.similarity != null" class="wk-muted">相似度 {{ item.similarity.toFixed(3) }}</span>
      </div>
      <h4>{{ item.title }}</h4>
      <Answer :text="item.content" />
    </article>
  </Modal>
</template>

<style scoped>
.source { border-top: 1px solid #dce7e6; padding: 18px 0; overflow-wrap: anywhere }
</style>
