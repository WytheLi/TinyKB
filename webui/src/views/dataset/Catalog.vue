<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Button, Card, Empty, InputSearch, Pagination, Popconfirm, Select, Space, Spin, Tag, message } from 'ant-design-vue'
import { FileZipOutlined, DownloadOutlined, ReloadOutlined, DatabaseOutlined, GlobalOutlined, PlusOutlined } from '@ant-design/icons-vue'
import * as datasets from '@/api/datasets'
import type { Dataset } from '@/api/datasets'

import FolderPanel from '@/components/workspace/FolderPanel.vue'
import GenerateDialog from './GenerateDialog.vue'
import SyncDialog from './SyncDialog.vue'
import { useWorkspaceLabels } from '@/workspaceLabels'

const labelOf = useWorkspaceLabels()

const sync = ref<InstanceType<typeof SyncDialog>>()
const router = useRouter()
const page = ref(1)
const size = ref(12)
const name = ref('')
const rows = ref<Dataset[]>([])
const folder = ref<string[] | null>(null)
const folderId = ref<string>()
const generation = ref<InstanceType<typeof GenerateDialog>>()
const generationId = ref('')
const author = ref<number>()
const authors = computed(() => [...new Map(rows.value.map(row =>
  [row.user_id, { label: row.nick_name || row.username || String(row.user_id), value: row.user_id }]
)).values()])
const applied = ref('')
const busy = ref(false)
const filtered = computed(() => {
  const selected = folder.value === null ? null : new Set(folder.value)
  return rows.value.filter(row => (!selected || selected.has(row.id)) && (!author.value || row.user_id === author.value) &&
    row.name.toLowerCase().includes(applied.value))
})
const total = computed(() => filtered.value.length)
const items = computed(() => filtered.value.slice((page.value - 1) * size.value, page.value * size.value))
watch([folder, author], () => { page.value = 1 })
watch(total, count => { page.value = Math.min(page.value, Math.max(1, Math.ceil(count / size.value))) })

/** 目录选择和列表分页都基于用户有权查看的完整资源列表。 */
async function load() {
  busy.value = true
  try { rows.value = await datasets.all() } catch { return } finally { busy.value = false }
}

/** 应用搜索条件时回到第一页，切换目录时仍保留关键词。 */
function search() {
  applied.value = name.value.trim().toLowerCase()
  page.value = 1
}

/** 全库重建由后台执行，提交期间禁止重复点击。 */
async function rebuild(item: Dataset) {
  if (busy.value) return
  busy.value = true
  try {
    await datasets.rebuild(item.id)
    message.success('已提交向量化任务，可在文档列表查看进度')
  } catch { return } finally { busy.value = false }
}

/** 目录页可直接为整库生成问题，等待对话框接收最新知识库编号。 */
async function generate(item: Dataset) {
  generationId.value = item.id
  await nextTick()
  void generation.value?.open([])
}

async function remove(item: Dataset) {
  try {
    await datasets.remove(item.id)
    message.success('已删除数据集')
    await load()
  } catch { return }
}
onMounted(() => load())
</script>

<template>
  <section>
    <div class="wk-toolbar">
      <h1>{{ labelOf('数据集') }}</h1>
      <Button type="primary" @click="router.push({ path: '/dataset/create', query: { folder: folderId } })"><PlusOutlined />{{ labelOf('创建数据集') }}</Button>
      <Select v-model:value="author" allow-clear show-search option-filter-prop="label" placeholder="按创建者筛选"
        style="width: 160px" :options="authors" />
      <InputSearch v-model:value="name" allow-clear :placeholder="labelOf('搜索数据集名称')" class="search" @search="search" />
    </div>
    <FolderPanel source="knowledge" v-model="folder" :resources="rows" @select="folderId = $event" />
    <Spin :spinning="busy">
      <div v-if="!items.length" class="wk-panel">
        <Empty :description="name ? '没有匹配的数据集' : '暂无数据集，创建后可导入文档或同步 Web 站点'" />
      </div>
      <div class="cards">
        <Card v-for="item in items" :key="item.id" hoverable>
          <template #title>
            <RouterLink :to="'/dataset/' + item.id + '/document'">
              <GlobalOutlined v-if="item.type === '1'" /><DatabaseOutlined v-else /> {{ item.name }}
            </RouterLink>
          </template>
          <template #extra>
            <template v-if="item.can_manage !== false">
            <Button v-if="item.type === '1'" size="small" type="link" @click="sync?.open(item.id)">同步</Button>
            <Button size="small" type="text" title="导出 Excel" aria-label="导出 Excel"
              @click="datasets.downloadSheet(item.name, '/dataset/' + item.id + '/export')"><DownloadOutlined /></Button>
            <Button size="small" type="text" title="导出 ZIP（含插图）" aria-label="导出 ZIP"
              @click="datasets.downloadFile(item.name + '.zip', '/dataset/' + item.id + '/export_zip')"><FileZipOutlined /></Button>
            <Popconfirm title="重新生成此知识库的全部向量？" @confirm="rebuild(item)">
              <Button size="small" type="text" title="重新向量化" aria-label="重新向量化"><ReloadOutlined /></Button>
            </Popconfirm>
            </template>
            <Tag>{{ item.type === '1' ? 'Web 站点' : '通用' }}</Tag></template>
          <p class="description">{{ item.desc }}</p>
          <Space wrap class="wk-muted">
            <span v-if="item.nick_name || item.username">{{ item.nick_name || item.username }}</span>
            <span>{{ item.document_count }} 文档</span>
            <span>{{ item.char_length }} 字符</span>
            <span>{{ item.application_mapping_count }} 应用</span>
          </Space>
          <template #actions>
            <RouterLink :to="'/dataset/' + item.id + '/document'">{{ labelOf('文档') }}</RouterLink>
            <RouterLink :to="'/dataset/' + item.id + '/problem'">{{ labelOf('问题') }}</RouterLink>
            <RouterLink :to="'/dataset/' + item.id + '/hit-test'">{{ labelOf('命中测试') }}</RouterLink>
            <Button v-if="item.can_manage !== false" type="link" size="small" @click="generate(item)">生成问题</Button>
            <RouterLink v-if="item.can_manage !== false" :to="'/dataset/' + item.id + '/setting'">{{ labelOf('设置') }}</RouterLink>
            <Popconfirm v-if="item.can_manage !== false" title="确定删除数据集及其全部文档、段落和索引？" @confirm="remove(item)">
              <Button type="link" size="small" danger>删除</Button>
            </Popconfirm>
          </template>
        </Card>
      </div>
    </Spin>
    <GenerateDialog ref="generation" :dataset="generationId" />
    <SyncDialog ref="sync" @synced="load" />
    <Pagination v-model:current="page" :page-size="size" :total="total" hide-on-single-page :show-size-changer="false" />
  </section>
</template>

<style scoped>
.wk-toolbar { margin-bottom: 22px; flex-wrap: wrap; }
h1 { margin: 0; }
.search { width: 230px; margin-left: auto; }
.cards { display: grid; grid-template-columns: repeat(auto-fill,minmax(min(335px,100%),1fr)); gap: 18px; margin-bottom: 20px; }
.description { height: 46px; overflow: hidden; overflow-wrap: anywhere; }
</style>
