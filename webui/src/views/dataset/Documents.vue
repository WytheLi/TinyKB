<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Badge, Button, Dropdown, Form, FormItem, Input, InputNumber, InputSearch, Menu, MenuItem, Modal, Select, Space, Switch, Table, Textarea, Tooltip, RadioGroup, message } from 'ant-design-vue'
import type { TableColumnsType, TablePaginationConfig } from 'ant-design-vue'
import { FileZipOutlined, FileDoneOutlined, FileExcelOutlined, QuestionCircleOutlined, DeleteOutlined, DownloadOutlined, EditOutlined, PlusOutlined, ReloadOutlined, SettingOutlined, SwapOutlined, UploadOutlined } from '@ant-design/icons-vue'
import { api, type Page } from '@/api/workspace'

import { downloadFile, downloadSheet, rebuild, submitTask, downloadText, getDataset, type Segment } from '@/api/datasets'
import GenerateDialog from './GenerateDialog.vue'
import MoveDialog from './MoveDialog.vue'
import SyncDialog from './SyncDialog.vue'

interface DocumentRow {
  type: '0' | '1'
  hit_handling_method: 'optimization' | 'directly_return'
  directly_return_similarity: number
  meta: { source_url?: string; selector?: string }
  id: string
  name: string
  char_length: number
  paragraph_count: number
  status: '0' | '1' | '2' | '3' | '4' | '5'
  index_state?: string
  generate_state?: string
  sync_state?: string
  status_meta?: { aggs: { status: string; count: number }[] }
  source_file_id?: string
  source_file_name?: string
  is_active: boolean
  create_time: string
  update_time: string
}

const route = useRoute()
const router = useRouter()
const datasetId = computed(() => String(route.params.id))
const endpoint = computed(() => '/dataset/' + datasetId.value + '/document')
const rows = ref<DocumentRow[]>([])
const query = ref('')
const applied = ref('')
const busy = ref(false)
const saving = ref(false)
const editing = ref('')
const name = ref('')
const pagination = reactive({ current: 1, pageSize: 10, total: 0, showSizeChanger: true })
const selected = ref<string[]>([])
const generation = ref<InstanceType<typeof GenerateDialog>>()
const move = ref<InstanceType<typeof MoveDialog>>()
const site = ref(false)
const canManage = ref(true)
const sync = ref<InstanceType<typeof SyncDialog>>()
const showWeb = ref(false)
const showSettings = ref(false)
const configuring = ref<DocumentRow>()
const webForm = reactive({ urls: '', selector: '' })
const hitFilter = ref<string>()
const statusFilter = ref<string>()
const orderBy = ref('-create_time')
const ordering = [
  { value: '-create_time', label: '最近创建' }, { value: 'create_time', label: '最早创建' },
  { value: '-update_time', label: '最近更新' }, { value: 'update_time', label: '最早更新' },
  { value: '-char_length', label: '字符数从多到少' }, { value: 'char_length', label: '字符数从少到多' },
  { value: '-paragraph_count', label: '分段从多到少' }, { value: 'paragraph_count', label: '分段从少到多' }
]
const taskTypes = ['向量化', '生成问题', '同步']
const stateText: Record<string, string> = {
  n: '未执行', '0': '排队中', '1': '执行中', '2': '成功', '3': '失败', '5': '已取消'
}

/** 接口允许按任务类型单独撤销，已经完成的批次会被保留。 */
function activeTask(row: DocumentRow) {
  return [row.index_state, row.generate_state, row.sync_state].findIndex(state => state === '0' || state === '1') + 1
}

/** 后端把每种状态相同的分段合并计数，按任务分别展示剩余数。 */
function remaining(row: DocumentRow) {
  const task = activeTask(row)
  if (!task || !row.status_meta) return ''
  const count = row.status_meta.aggs.reduce((n, item) =>
    n + (['0', '1'].includes(item.status.at(-task) || '') ? item.count : 0), 0)
  return count ? '剩余 ' + count + ' 段' : ''
}

async function cancelTask(type: number, row?: DocumentRow) {
  if (!type || saving.value) return
  saving.value = true
  try {
    if (row) await api(endpoint.value + '/' + row.id + '/cancel_task', 'PUT', { type })
    else await api(endpoint.value + '/batch_cancel_task', 'PUT', { type, id_list: selected.value })
    await refresh()
    message.success('已取消未完成的任务')
  } catch { return } finally { saving.value = false }
}
const activeFilter = ref<string>()
const statuses = [
  { value: '0', label: '向量化中' }, { value: '1', label: '成功' }, { value: '2', label: '失败' },
  { value: '3', label: '排队中' }, { value: '4', label: '生成问题中' }, { value: '5', label: '已取消' }
]
const settings = reactive({
  method: 'optimization', threshold: 0.9, source: '', selector: ''
})
const methods = [
  { value: 'optimization', label: '模型优化' },
  { value: 'directly_return', label: '直接回答' }
]

/** 批量操作完成后清除选择，避免对同一批文档重复提交。 */
async function refresh() {
  selected.value = []
  await load()
}

/** 批量删除前二次确认，批量同步时禁用重复提交。 */
async function bulk(method: 'PUT' | 'DELETE') {
  const ids = [...selected.value]
  const url = endpoint.value + '/_bach'
  async function execute() {
    if (!ids.length || saving.value) return
    saving.value = true
    try {
      if (method === 'PUT') await submitTask(url, { id_list: ids })
      else await api(url, method, { id_list: ids })
      await refresh()
      message.success(method === 'DELETE' ? '已删除选中文档' : '已提交同步')
    } finally { saving.value = false }
  }
  if (method === 'DELETE') {
    Modal.confirm({
      title: '删除选中的 ' + ids.length + ' 篇文档？', content: '相关分段和索引也将删除，操作无法撤销。',
      okType: 'danger', okText: '删除', cancelText: '取消', onOk: execute
    })
  } else if (ids.some(id => rows.value.find(row => row.id === id)?.type !== '0')) {
    Modal.confirm({
      title: '同步选中文档？', content: '已选网页的现有分段和手动修改将被覆盖。',
      okText: '同步', cancelText: '取消', onOk: execute
    })
  } else {
    try { await execute() } catch { return }
  }
}

const selectedIndex = ref<string[]>([])
const reindexAll = ref(false)

/** 重试未完成的分段或重建全部，网页正文保持不变。 */
function chooseIndex(ids: string[]) {
  reindexAll.value = false
  selectedIndex.value = [...ids]
}

/** 只重建文档向量，手工修改的正文和 Web 来源保持不变。 */
async function reindex(ids: string[], states?: string[]) {
  if (saving.value) return
  saving.value = true
  try {
    await rebuild(datasetId.value, ids, states)
    selectedIndex.value = []
    await refresh()
    message.success('已提交向量化任务')
  } catch { return } finally { saving.value = false }
}

/** 编辑单篇文档时同步显示网页来源及自定义选择器。 */
function configure(row?: DocumentRow) {
  configuring.value = row
  settings.method = row?.hit_handling_method || 'optimization'
  settings.threshold = row?.directly_return_similarity ?? 0.9
  settings.source = row?.meta?.source_url || ''
  settings.selector = row?.meta?.selector || ''
  showSettings.value = true
}

/** 批量只提交命中策略，不覆盖每个文档的来源地址。 */
async function saveSettings() {
  const row = configuring.value
  const body = {
    hit_handling_method: settings.method,
    ...(settings.method === 'directly_return' && { directly_return_similarity: settings.threshold })
  }
  if (settings.method === 'directly_return' && !Number.isFinite(settings.threshold)) {
    return message.warning('请填写直接回答阈值')
  }
  if (saving.value) return
  saving.value = true
  try {
    if (row) {
      const meta = { source_url: settings.source.trim(), selector: settings.selector.trim() }
      await api(endpoint.value + '/' + row.id, 'PUT', {
        ...body, ...(row.type === '1' && (meta.source_url || row.meta?.source_url) ? { meta } : {})
      })
    } else {
      await api(endpoint.value + '/batch_hit_handling', 'PUT', { ...body, id_list: selected.value })
    }
    showSettings.value = false
    await refresh()
    message.success('设置已保存')
  } catch { return } finally { saving.value = false }
}

/** 导入显式指定的网页，保留首次出现的顺序。 */
async function importWeb() {
  const urls = [...new Set(webForm.urls.split(/\r?\n/).map(row => row.trim()).filter(Boolean))]
  if (!urls.length || saving.value) return
  saving.value = true
  try {
    await api(endpoint.value + '/web', 'POST', { source_url_list: urls, selector: webForm.selector.trim() }, { async: 'true' })
    showWeb.value = false
    webForm.urls = ''
    webForm.selector = ''
    query.value = ''
    search()
    message.success('网页已提交导入')
  } catch { return } finally { saving.value = false }
}

/** 导出所选文档的全部分段和标题，保留 Markdown 段落格式。 */
async function exportDocument(row: DocumentRow) {
  try {
    const data = await api<Segment[]>(endpoint.value + '/' + row.id + '/paragraph')
    const body = data.map(item => (item.title ? '# ' + item.title + '\n\n' : '') + item.content).join('\n\n')
    downloadText(row.name.replace(/\.(md|markdown)$/i, '') + '.md', body)
  } catch { return }
}

const columns: TableColumnsType<DocumentRow> = [
  { title: '文件名称', key: 'name', width: 265 },
  { title: '字符数', key: 'length', width: 92, align: 'right' },
  { title: '分段', dataIndex: 'paragraph_count', width: 76, align: 'right' },
  { title: '文件状态', key: 'status', width: 145 },
  { title: '启用状态', key: 'active', width: 96 },
  { title: '命中处理方式', key: 'handling', width: 155 },
  { title: '创建时间', dataIndex: 'create_time', key: 'time', width: 175 },
  { title: '更新时间', dataIndex: 'update_time', key: 'timeUpdated', width: 175 },
  { title: '操作', key: 'actions', width: 260, fixed: 'right' }
]
let revision = 0
let timer: number | undefined

/** 页面切换或搜索时丢弃旧请求，后台轮询不打断行内编辑。 */
async function load(silent = false) {
  const current = ++revision
  if (!silent) busy.value = true
  try {
    const result = await api<Page<DocumentRow>>(
      `${endpoint.value}/${pagination.current}/${pagination.pageSize}`, 'GET', undefined, {
        name: applied.value || undefined, hit_handling_method: hitFilter.value,
        status: statusFilter.value, is_active: activeFilter.value, order_by: orderBy.value
      }
    )
    if (current !== revision) return
    rows.value = result.records
    pagination.current = result.current
    pagination.total = result.total
  } catch { return } finally {
    if (current === revision) busy.value = false
  }
}

/** 搜索或改变每页数量时从第一页开始。 */
function search() {
  selected.value = []
  applied.value = query.value.trim()
  pagination.current = 1
  editing.value = ''
  void load()
}

function changePage({ current, pageSize }: TablePaginationConfig) {
  pagination.current = pageSize === pagination.pageSize ? current || 1 : 1
  pagination.pageSize = pageSize || 10
  editing.value = ''
  void load()
}

/** 行内录入在点按确认或回车后提交，取消不会影响原文档。 */
function edit(row?: DocumentRow) {
  editing.value = row?.id || 'new'
  name.value = row?.name || ''
}

async function saveName() {
  const value = name.value.trim()
  if (!value || saving.value) return
  const creating = editing.value === 'new'
  saving.value = true
  try {
    if (creating) {
      await api(endpoint.value + '/_bach', 'POST', [{ name: value, paragraphs: [] }])
      query.value = ''
      search()
    } else {
      await api(endpoint.value + '/' + editing.value, 'PUT', { name: value })
      editing.value = ''
      await load()
    }
    message.success(creating ? '创建成功' : '修改成功')
  } catch { return } finally { saving.value = false }
}

/** 按服务端处理结果重新读取状态，失败时保留原有开关位置。 */
function confirmRefresh(row: DocumentRow) {
  if (row.type !== '1') return chooseIndex([row.id])
  if (!row.meta?.source_url) {
    message.info('请先设置文档地址')
    return configure(row)
  }
  Modal.confirm({
    title: '同步网页文档？', content: '将从网页重新获取正文，原有分段和手动修改将被覆盖。',
    okText: '同步', cancelText: '取消', onOk: () => update(row, true)
  })
}

/** 启用状态和文档刷新完成后读取最新列表。 */
async function update(row: DocumentRow, retry = false) {
  if (saving.value) return
  saving.value = true
  try {
    const url = endpoint.value + '/' + row.id
    if (retry) await submitTask(url + '/sync')
    else await api(url, 'PUT', { is_active: !row.is_active })
    message.success(retry ? '已提交刷新' : row.is_active ? '禁用成功' : '启用成功')
    await load(true)
  } catch { return } finally { saving.value = false }
}

function remove(row: DocumentRow) {
  const url = endpoint.value + '/' + row.id
  Modal.confirm({
    title: '删除文档“' + row.name + '”？',
    content: `同时删除此文档下的 ${row.paragraph_count} 个分段，删除后无法恢复。`,
    okText: '删除', okType: 'danger', cancelText: '取消',
    async onOk() {
      await api(url, 'DELETE')
      await refresh()
      message.success('删除成功')
    }
  })
}

function rowEvents(row: DocumentRow) {
  return { onClick: (event: MouseEvent) => {
    if (!(event.target as Element).closest('.ant-table-selection-column')) {
      void router.push(`/dataset/${datasetId.value}/${row.id}`)
    }
  }, style: { cursor: 'pointer' } }
}

watch(datasetId, async id => {
  query.value = ''
  site.value = false
  hitFilter.value = undefined
  statusFilter.value = undefined
  activeFilter.value = undefined
  search()
  try {
    const dataset = await getDataset(id)
    if (datasetId.value === id) {
      site.value = dataset.type === '1'
      canManage.value = dataset.can_manage !== false
    }
  } catch { return }
}, { immediate: true })

onMounted(() => {
  // 仅在本页包含未完成任务时轮询，离开页面立即停止。
  timer = window.setInterval(() => {
    if (!busy.value && !saving.value && rows.value.some(row => ['0', '3', '4'].includes(row.status))) void load(true)
  }, 6000)
})
onBeforeUnmount(() => window.clearInterval(timer))
</script>

<template>
  <section class="wk-panel">
    <div class="wk-toolbar documents">
      <h2>文档</h2>
      <Button v-if="canManage" type="primary" @click="router.push({ path: '/dataset/upload', query: { id: datasetId } })">
        <UploadOutlined /> 上传文档
      </Button>
      <Button v-if="canManage" @click="showWeb = true">导入网页</Button>
      <Button v-if="canManage && site" @click="sync?.open(datasetId)">同步知识库</Button>
      <Button v-if="canManage" @click="generation?.open([])">整库生成问题</Button>
      <Select v-model:value="orderBy" aria-label="文档排序" style="width: 150px" :options="ordering" @change="search" />
      <Select v-model:value="statusFilter" placeholder="文件状态" style="width: 136px" :options="statuses" allow-clear @change="search" />
      <Select v-model:value="activeFilter" placeholder="启用状态" style="width: 120px"
        :options="[{ label: '启用', value: 'true' }, { label: '禁用', value: 'false' }]" allow-clear @change="search" />
      <Select v-model:value="hitFilter" placeholder="命中处理方式" style="width: 146px" :options="methods" allow-clear @change="search" />
      <InputSearch v-model:value="query" placeholder="按文档名称搜索" allow-clear class="filter"
        @search="search" @blur="query.trim() !== applied && search()" />
    </div>
    <Space v-if="canManage && selected.length" wrap class="selection">
      <span>已选 {{ selected.length }} 篇文档</span>
      <Button type="link" @click="selected = []">取消选择</Button>
      <Button :disabled="saving" @click="bulk('PUT')">同步文档</Button>
      <Button :disabled="saving" @click="chooseIndex(selected)">重新向量化</Button>
      <Dropdown :disabled="saving" :trigger="['click']">
        <Button>取消任务</Button>
        <template #overlay>
          <Menu>
            <MenuItem v-for="(title, index) in taskTypes" :key="title" @click="cancelTask(index + 1)">{{ title }}</MenuItem>
          </Menu>
        </template>
      </Dropdown>
      <Button :disabled="saving" @click="generation?.open(selected)">生成关联问题</Button>
      <Button :disabled="saving" @click="move?.open(selected)">迁移</Button>
      <Button :disabled="saving" @click="configure()">设置命中方式</Button>
      <Button danger :disabled="saving" @click="bulk('DELETE')">批量删除</Button>
    </Space>
    <Table :row-selection="canManage ? { preserveSelectedRowKeys: true, selectedRowKeys: selected, onChange: keys => selected = keys.map(String) } : undefined" row-key="id" :columns="columns" :data-source="rows" :custom-row="rowEvents"
      :pagination="pagination" :loading="busy" :scroll="{ x: 1450 }" @change="changePage">
      <template #bodyCell="{ column, record, text }">
        <template v-if="column.key === 'name'">
          <Space v-if="editing === record.id" @click.stop>
            <Input v-model:value="name" :maxlength="150" autofocus placeholder="请输入文档名称"
              @pressEnter="saveName" @keydown.esc="editing = ''" />
            <Button type="link" size="small" :loading="saving" :disabled="!name.trim()" @click="saveName">保存</Button>
            <Button type="text" size="small" @click="editing = ''">取消</Button>
          </Space>
          <div v-else class="filename">
            <RouterLink :to="`/dataset/${datasetId}/${record.id}`" :title="record.name" @click.stop>{{ record.name }}</RouterLink>
            <Tooltip v-if="canManage" title="重命名">
              <Button type="text" size="small" aria-label="重命名" @click.stop="edit(record as DocumentRow)"><EditOutlined /></Button>
            </Tooltip>
          </div>
        </template>
        <template v-else-if="column.key === 'length'">{{ record.char_length.toLocaleString() }}</template>
        <template v-else-if="column.key === 'status'">
          <Tooltip :title="'向量化 ' + (stateText[record.index_state] || '—') + ' · 生成问题 ' + (stateText[record.generate_state] || '—') + ' · 同步 ' + (stateText[record.sync_state] || '—')">
          <Badge v-if="record.status === '1'" status="success" text="成功" />
          <Badge v-else-if="record.status === '2'" status="error" text="失败" />
          <Badge v-else-if="record.status === '3'" status="default" text="排队中" />
          <Badge v-else-if="record.status === '4'" status="processing" text="生成问题中" />
          <Badge v-else-if="record.status === '5'" status="default" text="已取消" />
          <Badge v-else status="processing" :text="record.sync_state === '1' ? '同步中' : '向量化中'" />
          </Tooltip>
          <Button v-if="canManage && activeTask(record as DocumentRow)" type="link" size="small" aria-label="取消当前任务"
            :disabled="saving" @click.stop="cancelTask(activeTask(record as DocumentRow), record as DocumentRow)">取消</Button>
          <div class="wk-muted">{{ remaining(record as DocumentRow) }}</div>
        </template>
        <span v-else-if="column.key === 'active'" @click.stop>
          <Switch :checked="record.is_active" :disabled="saving || !canManage" size="small" aria-label="启用文档" @change="update(record as DocumentRow)" />
        </span>
        <template v-else-if="column.key === 'handling'">
          {{ record.hit_handling_method === 'directly_return' ? '直接回答 ≥ ' + record.directly_return_similarity : '模型优化' }}
        </template>
        <template v-else-if="column.key === 'time' || column.key === 'timeUpdated'">
          {{ new Date(text).toLocaleString('zh-CN', { hour12: false }) }}
        </template>
        <Space v-else-if="canManage && column.key === 'actions'" :size="4" @click.stop>
          <Tooltip title="文档设置">
            <Button type="text" size="small" aria-label="文档设置" @click="configure(record as DocumentRow)"><SettingOutlined /></Button>
          </Tooltip>
          <Tooltip title="迁移">
            <Button type="text" size="small" aria-label="迁移文档" @click="move?.open([record.id])"><SwapOutlined /></Button>
          </Tooltip>
          <Tooltip title="生成关联问题">
            <Button type="text" size="small" aria-label="生成文档问题" @click="generation?.open([record.id])"><QuestionCircleOutlined /></Button>
          </Tooltip>
          <Tooltip title="导出 Excel">
            <Button type="text" size="small" aria-label="导出 Excel" @click="downloadSheet(record.name, endpoint + '/' + record.id + '/export')"><FileExcelOutlined /></Button>
          </Tooltip>
          <Tooltip title="导出 ZIP（含插图）">
            <Button type="text" size="small" aria-label="导出 ZIP"
              @click="downloadFile(record.name + '.zip', endpoint + '/' + record.id + '/export_zip')"><FileZipOutlined /></Button>
          </Tooltip>
          <Tooltip v-if="record.source_file_id" title="下载原文件">
            <Button type="text" size="small" aria-label="下载原文件"
              @click="downloadFile(record.source_file_name || record.name, endpoint + '/' + record.id + '/download_source_file')"><FileDoneOutlined /></Button>
          </Tooltip>
          <Tooltip title="导出 Markdown">
            <Button type="text" size="small" aria-label="导出文档" @click="exportDocument(record as DocumentRow)"><DownloadOutlined /></Button>
          </Tooltip>
          <Tooltip :title="record.status === '2' ? '重试' : '刷新文档'">
            <Button type="text" size="small" :aria-label="record.status === '2' ? '重试' : '刷新文档'" @click="confirmRefresh(record as DocumentRow)"><ReloadOutlined /></Button>
          </Tooltip>
          <Tooltip title="删除">
            <Button type="text" size="small" danger aria-label="删除文档" @click="remove(record as DocumentRow)"><DeleteOutlined /></Button>
          </Tooltip>
        </Space>
      </template>
      <template v-if="canManage" #footer>
        <Space v-if="editing === 'new'">
          <Input v-model:value="name" :maxlength="150" autofocus placeholder="请输入文档名称"
            @pressEnter="saveName" @keydown.esc="editing = ''" />
          <Button type="primary" :loading="saving" :disabled="!name.trim()" @click="saveName">创建</Button>
          <Button @click="editing = ''">取消</Button>
        </Space>
        <Button v-else type="link" @click="edit()"><PlusOutlined /> 快速创建空白文档</Button>
      </template>
    </Table>
    <SyncDialog ref="sync" @synced="refresh" />
    <GenerateDialog ref="generation" :dataset="datasetId" @changed="refresh" />
    <MoveDialog ref="move" :dataset="datasetId" @moved="refresh" />
    <Modal :open="selectedIndex.length > 0" title="重新向量化" ok-text="开始" cancel-text="取消"
      :confirm-loading="saving" @cancel="selectedIndex = []"
      @ok="reindex(selectedIndex, reindexAll ? undefined : ['0', '1', '3', '4', '5', 'n'])">
      <RadioGroup v-model:value="reindexAll" :options="[
        { value: false, label: '仅重试未成功的分段' }, { value: true, label: '全部分段' }
      ]" />
      <p class="wk-muted">使用当前知识库的向量模型，保留手工编辑的分段和问题。</p>
    </Modal>
    <Modal v-model:open="showWeb" title="导入网页" ok-text="导入" cancel-text="取消" :confirm-loading="saving"
      :ok-button-props="{ disabled: !webForm.urls.trim() }" @ok="importWeb">
      <Form layout="vertical">
        <FormItem label="文档地址" required>
          <Textarea v-model:value="webForm.urls" :rows="6" placeholder="每行填写一个公开网页地址" />
        </FormItem>
        <FormItem label="正文选择器">
          <Input v-model:value="webForm.selector" :maxlength="256" placeholder="例如 article 或 .main" />
        </FormItem>
      </Form>
      <p class="wk-muted">仅采集列出的网页。已有同地址的文档会替换正文。</p>
    </Modal>
    <Modal v-model:open="showSettings" :title="configuring ? '文档设置' : '批量设置命中方式'" ok-text="保存"
      cancel-text="取消" :confirm-loading="saving" @ok="saveSettings">
      <Form layout="vertical">
        <FormItem label="命中处理方式">
          <Select v-model:value="settings.method" :options="methods" />
        </FormItem>
        <FormItem v-if="settings.method === 'directly_return'" label="直接回答阈值">
          <InputNumber v-model:value="settings.threshold" :min="0" :max="2" :step="0.05" />
          <p class="wk-muted">命中分数达到阈值时直接回复分段原文。混合检索最高分为 2。</p>
        </FormItem>
        <template v-if="configuring?.type === '1'">
          <FormItem label="文档地址">
            <Input v-model:value="settings.source" :maxlength="2048" placeholder="公开网页地址" />
          </FormItem>
          <FormItem label="正文选择器">
            <Input v-model:value="settings.selector" :maxlength="256" placeholder="例如 article 或 .main" />
          </FormItem>
          <p class="wk-muted">修改来源后，下次刷新时更新网页正文。</p>
        </template>
      </Form>
    </Modal>
  </section>
</template>

<style scoped>
.documents { flex-wrap: wrap; }
.selection { margin-bottom: 14px; }
.documents h2 { margin: 0 auto 0 0; font-size: 20px; }
.filter { max-width: 255px; }
.filename { display: flex; gap: 8px; align-items: center; }
.filename a { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; color: inherit; }
.filename a:hover { color: var(--primary); }
</style>
