<script setup lang="ts">
import { computed, ref } from 'vue'
import { Button, Card, Empty, InputSearch, Modal, Pagination, Select, Space, Spin, message } from 'ant-design-vue'
import { api, type Page } from '@/api/workspace'
import { batchRelate, relate, type NamedResource, type Segment } from '@/api/datasets'

const props = defineProps<{ dataset: string }>()
const emit = defineEmits<{ changed: []; batchChanged: [] }>()
const visible = ref(false)
const documents = ref<NamedResource[]>([])
const rows = ref<Segment[]>([])
const problem = ref('')
const document = ref<string>()
const selected = ref(new Map<string, Segment>())
const batch = ref<string[]>([])
const page = ref(1)
const total = ref(0)
const field = ref('title')
const query = ref('')
const busy = ref(false)
const pending = ref('')
const endpoint = computed(() => '/dataset/' + props.dataset + '/document')
let version = 0

/** 先回显所有已有关系，切换文档时保留其他文档的勾选状态。 */
async function open(id: string, linked: Segment[], ids: string[] = []) {
  batch.value = [...ids]
  const current = ++version
  visible.value = true
  problem.value = id
  selected.value = new Map(linked.map(item => [item.id, item]))
  rows.value = []
  documents.value = []
  document.value = undefined
  total.value = 0
  query.value = ''
  busy.value = true
  try {
    const list = await api<NamedResource[]>(endpoint.value)
    if (current !== version) return
    documents.value = list
    document.value = list[0]?.id
    if (document.value) await load()
  } catch { return } finally { if (current === version) busy.value = false }
}
/** 批量关联保留用户跨文档和跨分页选择的分段，确认时只发送一次请求。 */
function openBatch(ids: string[]) {
  return open('', [], ids)
}
defineExpose({ open, openBatch })

/** 关联只会增加关系，重复选中不会覆盖已有的问题。 */
async function confirmBatch() {
  if (pending.value || !selected.value.size) return
  pending.value = 'batch'
  try {
    await batchRelate(props.dataset, batch.value, [...selected.value.values()])
    message.success('已关联所选分段')
    visible.value = false
    emit('batchChanged')
  } catch { return } finally { pending.value = '' }
}

/** 按标题或正文分页检索当前文档可关联的分段。 */
async function load(currentPage = 1) {
  if (!document.value) return
  const current = ++version
  busy.value = true
  try {
    const path = endpoint.value + '/' + document.value + '/paragraph/' + currentPage + '/10'
    const result = await api<Page<Segment>>(path, 'GET', undefined, { [field.value]: query.value.trim() })
    if (current !== version) return
    rows.value = result.records
    page.value = result.current
    total.value = result.total
  } catch { return } finally { if (current === version) busy.value = false }
}

/** 以服务端成功结果为准，失败时保留原关系。 */
async function toggle(row: Segment) {
  if (pending.value) return
  const remove = selected.value.has(row.id)
  if (batch.value.length) {
    if (remove) selected.value.delete(row.id)
    else selected.value.set(row.id, row)
    return
  }
  pending.value = row.id
  try {
    await relate(row, problem.value, remove)
    if (remove) selected.value.delete(row.id)
    else selected.value.set(row.id, row)
    emit('changed')
  } catch { return } finally { pending.value = '' }
}
</script>

<template>
  <Modal v-model:open="visible" title="关联分段" :footer="null" :width="780" destroy-on-close
    :closable="!pending" :keyboard="!pending" :mask-closable="!pending">
    <Space wrap class="search">
      <Select v-model:value="document" show-search option-filter-prop="label" style="width: 210px"
        :options="documents.map(row => ({ label: row.name, value: row.id }))" placeholder="选择文档" @change="load()" />
      <Select v-model:value="field" :options="[{ label: '标题', value: 'title' }, { label: '内容', value: 'content' }]"
        style="width: 90px" @change="load()" />
      <InputSearch v-model:value="query" allow-clear placeholder="搜索分段" @search="load()" />
      <span v-if="!batch.length" class="wk-muted">已关联 {{ selected.size }} 个分段</span>
    </Space>
    <Spin :spinning="busy">
      <div class="results">
        <Empty v-if="!rows.length" description="暂无可选分段" />
        <Card v-for="row in rows" :key="row.id" size="small" class="item" :title="row.title || '未命名分段'">
          <template #extra>
            <Button type="link" :loading="pending === row.id" :disabled="!!pending && pending !== row.id"
              @click="toggle(row)">{{ batch.length
                ? (selected.has(row.id) ? '取消选择' : '选择')
                : (selected.has(row.id) ? '取消关联' : '关联') }}</Button>
          </template>
          {{ row.content }}
        </Card>
      </div>
      <Pagination v-if="total > 10" :current="page" :total="total" :show-size-changer="false" @change="load" />
    </Spin>
    <Space v-if="batch.length" class="search">
      <span>将为 {{ batch.length }} 个问题分别关联 {{ selected.size }} 个分段</span>
      <Button type="primary" :loading="!!pending" :disabled="!selected.size" @click="confirmBatch">确认关联</Button>
    </Space>
  </Modal>
</template>

<style scoped>
.search { margin: 10px 0; }
.results { max-height: 55vh; overflow-y: auto; padding: 8px 6px 0 0; }
.item { margin-bottom: 12px; white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
