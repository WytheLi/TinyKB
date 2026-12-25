<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { Button, Drawer, Empty, Input, InputSearch, Modal, Pagination, Popconfirm, Select, Spin, Table, Tag, Textarea, message } from 'ant-design-vue'
import { CopyOutlined, DislikeOutlined, LikeOutlined } from '@ant-design/icons-vue'
import { api, mergePage, type Page } from '@/api/workspace'
import { applicationFile, copyText, useJob, type Application, type Resource, type ChatRecord, type Paragraph } from '@/api/application'
import Answer from '@/components/workspace/Answer.vue'
import ChatFiles from '@/components/workspace/ChatFiles.vue'
import SourceList from '@/components/workspace/SourceList.vue'
import ExecutionDetail from '@/components/workspace/ExecutionDetail.vue'
import { InputNumber, RadioButton, RadioGroup, RangePicker } from 'ant-design-vue'

interface ChatLog {
  id: string
  abstract: string
  chat_record_count: number
  star_num: number
  trample_num: number
  mark_sum: number
  create_time: string
}

const path = '/application/' + useRoute().params.id
const base = path + '/chat'
const columns = [
  { title: '摘要', key: 'summary', ellipsis: true },
  { title: '对话提问数', dataIndex: 'chat_record_count', width: 115 },
  { title: '用户反馈', key: 'votes', width: 130 },
  { title: '改进标注', dataIndex: 'mark_sum', width: 100 },
  { title: '时间', key: 'time', width: 190 },
  { title: '操作', key: 'remove', width: 90 }
]
const ranges = [7, 30, 90, 183].map(value => ({ value, label: value === 183 ? '过去半年' : '过去' + value + '天' }))
const { busy, run } = useJob()
const days = ref(7)
const range = ref<[string, string]>()
const selectedIds = ref<string[]>([])
const retention = ref(180)
const retentionOpen = ref(false)
const keyword = ref('')
const minStar = ref<number>()
const minTrample = ref<number>()
const comparer = ref('and')
const filterOpen = ref(false)
const filters = computed(() => ({
  history_day: range.value?.length ? undefined : days.value, abstract: keyword.value.trim() || undefined,
  start_time: range.value?.[0], end_time: range.value?.[1],
  min_star: minStar.value ?? undefined, min_trample: minTrample.value ?? undefined, comparer: comparer.value
}))

/** 筛选条件与列表一致，勾选会话后仅导出对应记录。 */
function download() {
  void run(async () => {
    const params = new URLSearchParams()
    for (const [key, value] of Object.entries(filters.value)) if (value != null) params.set(key, String(value))
    const file = await applicationFile(base + '/export?' + params, { select_ids: selectedIds.value })
    const link = document.createElement('a')
    link.href = URL.createObjectURL(file)
    link.download = '对话日志.xlsx'
    link.click()
    window.setTimeout(() => URL.revokeObjectURL(link.href), 1000)
  })
}

/** 修改保留天数时只发送该字段，避免覆盖正在编辑的应用配置。 */
function configureRetention(save = false) {
  void run(async () => {
    if (!save) {
      retention.value = (await api<Application>(path)).clean_time ?? 180
      retentionOpen.value = true
      return
    }
    await api(path, 'PUT', { clean_time: retention.value })
    retentionOpen.value = false
    message.success('日志保留时间已更新')
  })
}
const rows = ref<ChatLog[]>([])
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
// 新对话可能在保存标注期间插到列表前面，明细和标注始终使用已打开的会话编号。
const activeId = ref('')
const active = computed(() => rows.value.findIndex(row => row.id === activeId.value))
const position = computed(() => (page.value - 1) * pageSize.value + active.value)
const drawer = ref(false)
const records = ref<ChatRecord[]>([])
const count = ref(0)
const recordBase = computed(() => base + '/' + activeId.value + '/chat_record')

/** 使用同一筛选条件切换对话页，删除当前页最后一条时退回前页。 */
async function load(next = 1, size = pageSize.value) {
  const result = await api<Page<ChatLog>>(base + '/' + next + '/' + size, 'GET', undefined, filters.value)
  rows.value = result.records
  selectedIds.value = []
  total.value = result.total
  page.value = result.current
  pageSize.value = result.size
}

/** 调整每页数量时回到第一页，仅在加载成功后更新分页器。 */
function changePage(next: number, size: number) {
  void run(() => load(size === pageSize.value ? next : 1, size))
}

/** 整行可打开对话，操作栏的按钮单独处理点击事件。 */
function clickableRow(_row: unknown, index?: number) {
  return { class: 'log-row', onClick: (event: MouseEvent) => {
    if (index !== undefined && !(event.target as HTMLElement).closest('.ant-table-selection-column')) show(index)
  } }
}

/** 打开、前后切换或追加同一会话的问答明细。 */
function show(index: number, append = false) {
  void run(async () => {
    if (!append && index < 0) {
      await load(page.value - 1)
      index = rows.value.length - 1
    } else if (!append && index >= rows.value.length) {
      await load(page.value + 1)
      index = 0
    }
    const chatId = append ? activeId.value : rows.value[index]?.id
    if (!chatId) return
    const next = append ? Math.floor(records.value.length / 20) + 1 : 1
    const result = await api<Page<ChatRecord>>(base + '/' + chatId + '/chat_record/' + next + '/20')
    activeId.value = chatId
    records.value = mergePage(records.value, result)
    count.value = result.total
    drawer.value = true
  })
}

/** 删除日志只影响选中会话，随后重新读取服务端统计。 */
function remove(id: string) {
  void run(async () => {
    await api(base + '/' + id, 'DELETE')
    await load(page.value)
    message.success('删除成功')
  })
}

const batch = ref(false)

/** 选中的会话由服务端统一校验归属、批量建立分段和关联问题。 */
function addToKnowledge(save = false) {
  void run(async () => {
    if (save) {
      const count = await api<number>(path + '/add_knowledge', 'POST', {
        knowledge_id: dataset.value, document_id: documentId.value, chat_ids: selectedIds.value
      })
      batch.value = false
      selectedIds.value = []
      message.success('已添加 ' + count + ' 条问答')
      await load(page.value)
    } else {
      datasets.value = await api<Resource[]>('/dataset')
      dataset.value = documentId.value = undefined
      documents.value = []
      batch.value = true
    }
  })
}

const editing = ref(false)
const selected = ref<ChatRecord>()
const existing = ref<Paragraph>()
const title = ref('')
const content = ref('')
const datasets = ref<Resource[]>([])
const documents = ref<Resource[]>([])
const dataset = ref<string>()
const documentId = ref<string>()
const recordPath = computed(() => recordBase.value + '/' + selected.value?.id)

/** 已有标注指向原段落，新标注从当前回答生成可编辑草稿。 */
function annotate(row: ChatRecord) {
  void run(async () => {
    selected.value = row
    existing.value = undefined
    dataset.value = undefined
    documentId.value = undefined
    documents.value = []
    if (row.improve_paragraph_id_list?.length) {
      const marks = await api<Paragraph[]>(recordPath.value + '/improve')
      existing.value = marks[0]
    }
    title.value = existing.value?.title || ''
    content.value = existing.value?.content || row.answer_text
    if (!existing.value) datasets.value = await api<Resource[]>('/dataset')
    editing.value = true
  })
}

/** 切换知识库后先清空原文档选择，避免将标注保存到另一个知识库。 */
function loadDocuments() {
  documentId.value = undefined
  documents.value = []
  void run(async () => {
    documents.value = await api<Resource[]>('/dataset/' + dataset.value + '/document')
  })
}

/** 修改或删除既有标注时复用分段接口，创建时由服务端自动关联原问题。 */
function save(remove = false) {
  const current = selected.value
  if (!current) return
  void run(async () => {
    const body = { title: title.value, content: content.value }
    const mark = existing.value
    if (mark) {
      const path = remove
        ? recordPath.value + '/dataset/' + mark.dataset_id + '/document_id/' + mark.document_id + '/improve/' + mark.id
        : '/dataset/' + mark.dataset_id + '/document/' + mark.document_id + '/paragraph/' + mark.id
      await api(path, remove ? 'DELETE' : 'PUT', remove ? undefined : body)
      if (remove) current.improve_paragraph_id_list = current.improve_paragraph_id_list?.filter(id => id !== mark.id)
    } else {
      const path = recordPath.value + '/dataset/' + dataset.value + '/document_id/' + documentId.value + '/improve'
      Object.assign(current, await api<ChatRecord>(path, 'PUT', body))
    }
    message.success(remove ? '删除成功' : '保存成功')
    editing.value = false
    await load(page.value)
  })
}
onMounted(() => run(() => load()))
</script>

<template>
  <section class="wk-panel">
    <div class="wk-between">
      <h1>对话日志</h1>
      <div class="wk-toolbar">
        <Select :value="range?.length ? undefined : days" :options="ranges" :disabled="busy" placeholder="自定义"
          style="width:128px" @change="days = Number($event); range = undefined; run(() => load())" />
        <RangePicker v-model:value="range" value-format="YYYY-MM-DD" :disabled="busy" @change="run(() => load())" />
        <InputSearch v-model:value="keyword" allow-clear :disabled="busy" placeholder="搜索摘要" style="width:220px" @search="run(() => load())" />
        <Button @click="filterOpen = !filterOpen">反馈筛选</Button>
        <Button v-if="selectedIds.length" :disabled="busy" @click="addToKnowledge()">添加到知识库</Button>
        <Button :loading="busy" @click="download">{{ selectedIds.length ? '导出选中 (' + selectedIds.length + ')' : '导出日志' }}</Button>
        <Button :disabled="busy" @click="configureRetention()">自动清理</Button>
      </div>
    </div>
    <div v-if="filterOpen" class="wk-toolbar" style="margin-bottom: 16px">
      <label>赞同 ≥ <InputNumber v-model:value="minStar" :min="0" :precision="0" /></label>
      <RadioGroup v-model:value="comparer">
        <RadioButton value="and">且</RadioButton><RadioButton value="or">或</RadioButton>
      </RadioGroup>
      <label>反对 ≥ <InputNumber v-model:value="minTrample" :min="0" :precision="0" /></label>
      <Button type="primary" :disabled="busy" @click="run(() => load())">筛选</Button>
      <Button :disabled="busy" @click="minStar = undefined; minTrample = undefined; comparer = 'and'; run(() => load())">重置</Button>
    </div>
    <Table :columns="columns" :data-source="rows" :custom-row="clickableRow" row-key="id" :loading="busy" :pagination="false"
      :row-selection="{ selectedRowKeys: selectedIds, onChange: keys => selectedIds = keys.map(String) }" :scroll="{ x: 860 }">
      <template #bodyCell="{ column, record, index }">
        <Button v-if="column.key === 'summary'" type="link" @click.stop="show(index)">{{ record.abstract || '查看对话' }}</Button>
        <span v-else-if="column.key === 'votes'">
          <LikeOutlined /> {{ record.star_num }}　<DislikeOutlined /> {{ record.trample_num }}
        </span>
        <span v-else-if="column.key === 'time'">{{ new Date(record.create_time).toLocaleString() }}</span>
        <Popconfirm v-else-if="column.key === 'remove'" title="删除此对话后无法恢复，继续吗？" @confirm="remove(record.id)">
          <Button danger type="link" @click.stop>删除</Button>
        </Popconfirm>
      </template>
    </Table>
    <Pagination class="wk-page" :current="page" :page-size="pageSize" :total="total" show-size-changer :disabled="busy" @change="changePage" />
  </section>
  <Modal v-model:open="retentionOpen" title="自动清理" :confirm-loading="busy" :ok-button-props="{ disabled: retention == null }"
    @ok="configureRetention(true)">
    <label>日志保留 <InputNumber v-model:value="retention" :min="0" :max="36500" :precision="0" /> 天</label>
    <p class="wk-muted">超过保留期的对话将被自动清理。填 0 表示永久保留。</p>
  </Modal>
  <Drawer v-model:open="drawer" :width="'min(700px, 100vw)'" title="对话详情">
    <template #extra>
      <Button :disabled="busy || active < 0 || position <= 0" @click="show(active - 1)">上一条</Button>
      <Button :disabled="busy || active < 0 || position + 1 >= total" @click="show(active + 1)">下一条</Button>
    </template>
    <Spin :spinning="busy">
      <Empty v-if="!records.length" description="暂无提问" />
      <article v-for="row in records" :key="row.id">
        <h3 class="wk-text">{{ row.problem_text }}</h3>
        <p v-if="row.padding_problem_text" class="wk-muted">优化后问题　{{ row.padding_problem_text }}</p>
        <ChatFiles v-if="row.attachments?.length" :files="row.attachments" />
        <details v-if="row.reasoning_content"><summary>思考过程</summary><p class="wk-text">{{ row.reasoning_content }}</p></details>
        <Answer :text="row.answer_text" />
        <div class="wk-toolbar">
          <SourceList v-if="row.paragraph_list?.length" :record="row" />
          <ExecutionDetail :record="row" />
          <span v-if="row.run_time != null" class="wk-muted">{{ row.run_time.toFixed(2) }} 秒</span>
          <span class="wk-muted">{{ (row.message_tokens || 0) + (row.answer_tokens || 0) }} tokens</span>
          <Tag v-if="row.vote_status === '0'" color="green">赞同</Tag>
          <Tag v-if="row.vote_status === '1'">反对</Tag>
          <Button type="text" title="复制" @click="copyText(row.answer_text)"><CopyOutlined /></Button>
          <Button type="link" @click="annotate(row)">{{ row.improve_paragraph_id_list?.length ? '修改标注' : '修改内容' }}</Button>
        </div>
      </article>
      <Button v-if="records.length < count" block @click="show(active, true)">加载更多</Button>
    </Spin>
  </Drawer>
  <Modal v-model:open="batch" title="添加选中会话到知识库" :confirm-loading="busy"
    :ok-button-props="{ disabled: !documentId }" @ok="addToKnowledge(true)">
    <div class="wk-stack">
      <span>将 {{ selectedIds.length }} 个会话的全部问答添加为独立分段。</span>
      <Select v-model:value="dataset" :disabled="busy" placeholder="选择知识库" :options="datasets.map(row => ({ label: row.name, value: row.id }))" @change="loadDocuments" />
      <Select v-model:value="documentId" :disabled="busy || !dataset" placeholder="保存至文档" :options="documents.map(row => ({ label: row.name, value: row.id }))" />
    </div>
  </Modal>
  <Modal v-model:open="editing" :title="existing ? '修改标注' : '修改内容'" :footer="null">
    <div class="wk-stack">
      <p class="wk-text">关联问题　{{ selected?.problem_text }}</p>
      <Input v-model:value="title" placeholder="分段标题" :maxlength="256" />
      <Textarea v-model:value="content" placeholder="请输入内容" :rows="6" />
      <template v-if="!existing">
        <Select v-model:value="dataset" :disabled="busy" placeholder="选择知识库" :options="datasets.map(row => ({ label: row.name, value: row.id }))" @change="loadDocuments" />
        <Select v-model:value="documentId" :disabled="busy || !dataset" placeholder="保存至文档" :options="documents.map(row => ({ label: row.name, value: row.id }))" />
      </template>
      <div class="wk-toolbar">
        <Button type="primary" :loading="busy" :disabled="!content.trim() || (!existing && !documentId)" @click="save()">保存</Button>
        <Button @click="editing = false">取消</Button>
        <Popconfirm v-if="existing" title="确定删除对应的知识库分段吗？" @confirm="save(true)">
          <Button danger>删除标注</Button>
        </Popconfirm>
      </div>
    </div>
  </Modal>
</template>

<style scoped>
:deep(.log-row) { cursor: pointer }
article { padding-bottom: 18px; border-bottom: 1px solid #dbe7e4; margin-bottom: 20px }
article h3 { padding: 16px; background: #eff8f5; border-radius: 10px }
article .wk-toolbar { margin-top: 16px }
</style>
