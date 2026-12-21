<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Badge, Button, Input, InputSearch, Modal, Space, Switch, Table, Tooltip, message } from 'ant-design-vue'
import type { TableColumnsType, TablePaginationConfig } from 'ant-design-vue'
import { DeleteOutlined, EditOutlined, PlusOutlined, ReloadOutlined, UploadOutlined } from '@ant-design/icons-vue'
import { api, type Page } from '@/api/workspace'

interface DocumentRow {
  id: string
  name: string
  char_length: number
  paragraph_count: number
  status: '0' | '1' | '2'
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
const columns: TableColumnsType<DocumentRow> = [
  { title: '文件名称', key: 'name', width: 265 },
  { title: '字符数', key: 'length', width: 92, align: 'right' },
  { title: '分段', dataIndex: 'paragraph_count', width: 76, align: 'right' },
  { title: '文件状态', key: 'status', width: 104 },
  { title: '启用状态', key: 'active', width: 96 },
  { title: '创建时间', dataIndex: 'create_time', key: 'time', width: 175 },
  { title: '更新时间', dataIndex: 'update_time', key: 'timeUpdated', width: 175 },
  { title: '操作', key: 'actions', width: 102, fixed: 'right' }
]
let revision = 0
let timer: number | undefined

/** 页面切换或搜索时丢弃旧请求，后台轮询不打断行内编辑。 */
async function load(silent = false) {
  const current = ++revision
  if (!silent) busy.value = true
  try {
    const result = await api<Page<DocumentRow>>(
      `${endpoint.value}/${pagination.current}/${pagination.pageSize}`, 'GET', undefined, { name: applied.value || undefined }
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
async function update(row: DocumentRow, retry = false) {
  if (saving.value) return
  saving.value = true
  try {
    const url = endpoint.value + '/' + row.id
    if (retry) await api(url + '/refresh', 'PUT')
    else await api(url, 'PUT', { is_active: !row.is_active })
    message.success(retry ? '已重新导入' : row.is_active ? '禁用成功' : '启用成功')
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
      await load()
      message.success('删除成功')
    }
  })
}

function rowEvents(row: DocumentRow) {
  return { onClick: () => router.push(`/dataset/${datasetId.value}/${row.id}`), style: { cursor: 'pointer' } }
}

watch(datasetId, () => {
  query.value = ''
  search()
}, { immediate: true })

onMounted(() => {
  // 只在本页包含导入中或失败文档时轮询，离开页面立即停止。
  timer = window.setInterval(() => {
    if (!busy.value && !saving.value && rows.value.some(row => row.status !== '1')) void load(true)
  }, 6000)
})
onBeforeUnmount(() => window.clearInterval(timer))
</script>

<template>
  <section class="wk-panel">
    <div class="wk-toolbar documents">
      <h2>文档</h2>
      <Button type="primary" @click="router.push({ path: '/dataset/upload', query: { id: datasetId } })">
        <UploadOutlined /> 上传文档
      </Button>
      <InputSearch v-model:value="query" placeholder="按文档名称搜索" allow-clear class="filter"
        @search="search" @blur="query.trim() !== applied && search()" />
    </div>
    <Table row-key="id" :columns="columns" :data-source="rows" :custom-row="rowEvents"
      :pagination="pagination" :loading="busy" :scroll="{ x: 1085 }" @change="changePage">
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
            <Tooltip title="重命名">
              <Button type="text" size="small" aria-label="重命名" @click.stop="edit(record as DocumentRow)"><EditOutlined /></Button>
            </Tooltip>
          </div>
        </template>
        <template v-else-if="column.key === 'length'">{{ record.char_length.toLocaleString() }}</template>
        <template v-else-if="column.key === 'status'">
          <Badge v-if="record.status === '1'" status="success" text="成功" />
          <Badge v-else-if="record.status === '2'" status="error" text="失败" />
          <Badge v-else status="processing" text="导入中" />
        </template>
        <span v-else-if="column.key === 'active'" @click.stop>
          <Switch :checked="record.is_active" :disabled="saving" size="small" aria-label="启用文档" @change="update(record as DocumentRow)" />
        </span>
        <template v-else-if="column.key === 'time' || column.key === 'timeUpdated'">
          {{ new Date(text).toLocaleString('zh-CN', { hour12: false }) }}
        </template>
        <Space v-else-if="column.key === 'actions'" :size="4" @click.stop>
          <Tooltip v-if="record.status === '2'" title="重试">
            <Button type="text" size="small" aria-label="重试" @click="update(record as DocumentRow, true)"><ReloadOutlined /></Button>
          </Tooltip>
          <Tooltip title="删除">
            <Button type="text" size="small" danger aria-label="删除文档" @click="remove(record as DocumentRow)"><DeleteOutlined /></Button>
          </Tooltip>
        </Space>
      </template>
      <template #footer>
        <Space v-if="editing === 'new'">
          <Input v-model:value="name" :maxlength="150" autofocus placeholder="请输入文档名称"
            @pressEnter="saveName" @keydown.esc="editing = ''" />
          <Button type="primary" :loading="saving" :disabled="!name.trim()" @click="saveName">创建</Button>
          <Button @click="editing = ''">取消</Button>
        </Space>
        <Button v-else type="link" @click="edit()"><PlusOutlined /> 快速创建空白文档</Button>
      </template>
    </Table>
  </section>
</template>

<style scoped>
.documents { flex-wrap: wrap; }
.documents h2 { margin: 0 auto 0 0; font-size: 20px; }
.filter { max-width: 255px; }
.filename { display: flex; gap: 8px; align-items: center; }
.filename a { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; color: inherit; }
.filename a:hover { color: var(--primary); }
</style>
