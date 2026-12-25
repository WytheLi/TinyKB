<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { Button, Card, Drawer, Empty, Input, InputSearch, Modal, Space, Spin, Table, Textarea, message } from 'ant-design-vue'
import type { TableColumnsType, TablePaginationConfig } from 'ant-design-vue'
import { useRoute } from 'vue-router'
import { getDataset, questions, relate, downloadText, type Problem, type Segment } from '@/api/datasets'
import { api } from '@/api/workspace'
import ParagraphDialog from '@/components/workspace/ParagraphDialog.vue'
import RelateDialog from './RelateDialog.vue'

const route = useRoute()
const dataset = computed(() => String(route.params.id))
const base = computed(() => '/dataset/' + dataset.value + '/problem')
const rows = ref<Problem[]>([])
const query = ref('')
const applied = ref('')
const draft = ref('')
const canManage = ref(true)
const quick = ref('')
const content = ref('')
const selected = ref<string[]>([])
const busy = ref(false)
const saving = ref(false)
const creating = ref(false)
const detail = ref(false)
const current = ref<Problem>()
const linked = ref<Segment[]>([])
const linking = ref(false)
const pagination = reactive({ current: 1, pageSize: 10, total: 0, showSizeChanger: true })
const index = computed(() => rows.value.findIndex(row => row.id === current.value?.id))
const position = computed(() => (pagination.current - 1) * pagination.pageSize + index.value)
const relation = ref<InstanceType<typeof RelateDialog>>()
const editor = ref<InstanceType<typeof ParagraphDialog>>()
const columns: TableColumnsType<Problem> = [
  { title: '问题', key: 'question', width: 280 },
  { title: '关联分段数', dataIndex: 'paragraph_count', align: 'right', width: 105 },
  { title: '创建时间', dataIndex: 'create_time', key: 'time', width: 172 },
  { title: '更新时间', dataIndex: 'update_time', key: 'updated', width: 172 },
  { title: '操作', key: 'action', width: 165, fixed: 'right' }
]
let version = 0
let linkVersion = 0

/** 忽略迟到的旧搜索结果，翻页时保留勾选项。 */
async function load(page = pagination.current) {
  const request = ++version
  busy.value = true
  try {
    const data = await questions(dataset.value, applied.value, page, pagination.pageSize)
    if (request !== version) return
    rows.value = data.records
    pagination.current = data.current
    pagination.total = data.total
    return true
  } catch { return } finally { if (request === version) busy.value = false }
}

/** 搜索时重新从第一页浏览。 */
function search() {
  selected.value = []
  applied.value = query.value.trim()
  void load(1)
}
watch(dataset, id => {
  void getDataset(id).then(row => {
    if (id === dataset.value) canManage.value = row.can_manage !== false
  }).catch(() => {})
  query.value = ''
  quick.value = ''
  detail.value = false
  current.value = undefined
  search()
}, { immediate: true })

/** 每页条数发生变化时重置页码。 */
function changePage(config: TablePaginationConfig) {
  const page = pagination.pageSize === config.pageSize ? config.current : 1
  pagination.pageSize = config.pageSize || 10
  void load(page || 1)
}

/** 快速创建和多行创建均按内容去重，服务端再核对已有问题。 */
async function create(text: string) {
  const values = [...new Set(text.split(/\r?\n/).map(item => item.trim()).filter(Boolean))]
  if (!values.length || saving.value) return
  if (values.some(item => item.length > 256)) return message.warning('每个问题最多 256 个字符')
  saving.value = true
  try {
    const added = await api<Problem[]>(base.value, 'POST', values)
    if (!added.length) return message.info('这些问题已存在')
    if (creating.value) draft.value = ''
    else quick.value = ''
    creating.value = false
    query.value = ''
    search()
    message.success('已创建 ' + added.length + ' 个问题')
  } catch { return } finally { saving.value = false }
}

/** 问题删除时保留分段正文及其他关联。 */
function remove(item?: Problem) {
  const ids = item ? [item.id] : [...selected.value]
  const path = base.value + (item ? '/' + item.id : '/_batch')
  Modal.confirm({
    title: '确认删除 ' + ids.length + ' 个问题？', content: '已有的分段关联将被解除，分段正文会保留。',
    okText: '删除', cancelText: '取消', okType: 'danger',
    async onOk() {
      await api(path, 'DELETE', item ? undefined : ids)
      selected.value = selected.value.filter(id => !ids.includes(id))
      await load()
      message.success('问题已删除')
    }
  })
}

/** 详情、关联弹窗共用同一次关联列表读取。 */
async function show(item: Problem, associate = false) {
  current.value = item
  content.value = item.content
  if (!associate) detail.value = true
  linked.value = []
  if (await refreshLinks() && associate) await relation.value?.open(item.id, linked.value)
}

/** 关联成功后刷新显示的关联数量，无需重载整个问题库。 */
async function refreshLinks() {
  const item = current.value
  if (!item) return
  linking.value = true
  const request = ++linkVersion
  try {
    const list = await api<Segment[]>(base.value + '/' + item.id + '/paragraph')
    if (request !== linkVersion) return
    linked.value = list
    item.paragraph_count = list.length
    return true
  } catch { return } finally { if (request === linkVersion) linking.value = false }
}

/** 详情抽屉可跨分页连续浏览。 */
async function next(delta: number) {
  let target = index.value + delta
  if (target < 0 || target >= rows.value.length) {
    if (!await load(pagination.current + delta)) return
    target = delta === 1 ? 0 : rows.value.length - 1
  }
  if (rows.value[target]) await show(rows.value[target])
}

/** 修改问题内容会同步更新全部已关联的检索项。 */
async function save() {
  const row = current.value
  const value = content.value.trim()
  if (!row || !value || saving.value) return
  saving.value = true
  try {
    const data = await api<Problem>(base.value + '/' + row.id, 'PUT', { content: value })
    Object.assign(row, data)
    content.value = value
    message.success('问题已更新')
  } catch { return } finally { saving.value = false }
}

/** 单独解除当前问题关联，不删除段落。 */
async function unlink(row: Segment) {
  if (!current.value || linking.value) return
  try {
    await relate(row, current.value.id, true)
    await refreshLinks()
  } catch { return }
}

/** 仅导出当前勾选的问题文本，便于重新批量创建。 */
async function exportQuestions() {
  try {
    const ids = new Set(selected.value)
    const list = (await api<Problem[]>(base.value)).filter(row => ids.has(row.id))
    downloadText('问题.txt', list.map(row => row.content).join('\n'), 'text/plain')
  } catch { return }
}
</script>

<template>
  <section class="wk-panel">
    <div class="wk-toolbar tools">
      <h2>问题</h2>
      <Button v-if="canManage" type="primary" @click="creating = true">创建问题</Button>
      <Button v-if="selected.length" type="link" @click="selected = []">取消选择（{{ selected.length }}）</Button>
      <Button v-if="canManage && selected.length" @click="relation?.openBatch(selected)">批量关联分段</Button>
      <Button v-if="selected.length" @click="exportQuestions">导出问题</Button>
      <Button v-if="canManage" danger :disabled="!selected.length" @click="remove()">批量删除</Button>
      <InputSearch v-model:value="query" placeholder="搜索问题内容" allow-clear style="max-width: 250px" @search="search" />
    </div>
    <Table row-key="id" :columns="columns" :pagination="pagination" :data-source="rows" :loading="busy"
      :row-selection="{ preserveSelectedRowKeys: true, selectedRowKeys: selected, onChange: keys => selected = keys.map(String) }"
      :scroll="{ x: 950 }" @change="changePage">
      <template #bodyCell="{ column, record, text }">
        <a v-if="column.key === 'question'" class="question" @click="show(record as Problem)">{{ record.content }}</a>
        <template v-else-if="column.key === 'time' || column.key === 'updated'">
          {{ new Date(text).toLocaleString('zh-CN', { hour12: false }) }}
        </template>
        <Space v-else-if="canManage && column.key === 'action'" size="small">
          <Button size="small" type="link" @click="show(record as Problem, true)">关联分段</Button>
          <Button size="small" type="link" danger @click="remove(record as Problem)">删除</Button>
        </Space>
      </template>
      <template v-if="canManage" #footer>
        <Space>
          <Input v-model:value="quick" :maxlength="256" placeholder="快速创建问题" @press-enter="create(quick)" />
          <Button type="link" :loading="saving" :disabled="!quick.trim()" @click="create(quick)">添加</Button>
        </Space>
      </template>
    </Table>
    <Modal v-model:open="creating" title="创建问题" ok-text="创建" cancel-text="取消" :confirm-loading="saving"
      :ok-button-props="{ disabled: !draft.trim() }" @ok="create(draft)">
      <p>每行一个问题，每个问题最多 256 个字符，自动忽略重复内容。</p>
      <Textarea v-model:value="draft" :rows="9" placeholder="请输入问题，每行一个" />
    </Modal>
    <Drawer v-model:open="detail" title="问题详情" width="min(620px, 95vw)">
      <Textarea v-model:value="content" :readonly="!canManage" :maxlength="256" :rows="3" />
      <div v-if="canManage" class="tools">
        <Button type="primary" :disabled="!content.trim() || current?.content === content.trim()" :loading="saving" @click="save">
          保存问题
        </Button>
        <Button :disabled="linking || !current" @click="current && relation?.open(current.id, linked)">关联分段</Button>
      </div>
      <h3>关联分段（{{ linked.length }}）</h3>
      <Spin :spinning="linking">
        <Empty v-if="!linked.length" description="暂未关联分段" />
        <Card v-for="item in linked" :key="item.id" size="small" class="segment"
          :title="item.document_name" :hoverable="canManage" @click="canManage && editor?.open(item)">
          <template #extra>
            <Button v-if="canManage" type="link" size="small" @click.stop="unlink(item)">取消关联</Button>
          </template>
          <strong>{{ item.title }}</strong>
          <div class="question">{{ item.content }}</div>
        </Card>
      </Spin>
      <template #footer>
        <Space>
          <Button :disabled="position <= 0 || busy || saving" @click="next(-1)">上一条</Button>
          <Button :disabled="position >= pagination.total - 1 || busy || saving" @click="next(1)">下一条</Button>
        </Space>
      </template>
    </Drawer>
    <RelateDialog ref="relation" :dataset="dataset" @changed="refreshLinks" @batch-changed="selected = []; load()" />
    <ParagraphDialog ref="editor" @saved="refreshLinks" @relations-changed="refreshLinks" />
  </section>
</template>

<style scoped>
.tools { display: flex; flex-wrap: wrap; gap: 12px; margin-bottom: 18px; align-items: center; }
.tools h2 { margin: 0 auto 0 0; font-size: 20px; }
.ant-drawer-body .tools { margin-top: 12px; }
.question { white-space: pre-wrap; overflow-wrap: anywhere; }
.segment { margin: 12px 0; }
</style>
