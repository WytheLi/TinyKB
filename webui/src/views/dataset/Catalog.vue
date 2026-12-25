<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Button, Card, Empty, InputSearch, Pagination, Popconfirm, Space, Spin, Tag, message } from 'ant-design-vue'
import { DownloadOutlined, ReloadOutlined, DatabaseOutlined, GlobalOutlined, PlusOutlined } from '@ant-design/icons-vue'
import * as datasets from '@/api/datasets'
import type { Dataset } from '@/api/datasets'

import SyncDialog from './SyncDialog.vue'

const sync = ref<InstanceType<typeof SyncDialog>>()
const router = useRouter()
const page = ref(1)
const size = ref(12)
const name = ref('')
const items = ref<Dataset[]>([])
const total = ref(0)
const busy = ref(false)
let query = 0

/** 仅最新的分页查询可以覆盖列表。 */
async function load(next = 1, count = size.value) {
  const current = ++query
  busy.value = true
  try {
    const data = await datasets.list(next, count, name.value.trim())
    if (current !== query) return
    items.value = data.records
    total.value = data.total
    page.value = data.current
    size.value = data.size
  } catch { return } finally { if (current === query) busy.value = false }
}
/** 全库重建后刷新列表，避免在同一知识库重复提交。 */
async function rebuild(item: Dataset) {
  if (busy.value) return
  busy.value = true
  try {
    await datasets.rebuild(item.id)
    await load(page.value)
    message.success('知识库向量已更新')
  } catch { return } finally { busy.value = false }
}

async function remove(item: Dataset) {
  try {
    await datasets.remove(item.id)
    message.success('已删除数据集')
    await load(page.value)
  } catch { return }
}
onMounted(() => load())
</script>

<template>
  <section>
    <div class="wk-toolbar">
      <h1>数据集</h1>
      <Button type="primary" @click="router.push('/dataset/create')"><PlusOutlined />创建数据集</Button>
      <InputSearch v-model:value="name" allow-clear placeholder="搜索数据集名称" class="search" @search="load(1)" />
    </div>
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
            <Button v-if="item.type === '1'" size="small" type="link" @click="sync?.open(item.id)">同步</Button>
            <Button size="small" type="text" title="导出 Excel" aria-label="导出 Excel"
              @click="datasets.downloadSheet(item.name, '/dataset/' + item.id + '/export')"><DownloadOutlined /></Button>
            <Popconfirm title="重新生成此知识库的全部向量？" @confirm="rebuild(item)">
              <Button size="small" type="text" title="重新向量化" aria-label="重新向量化"><ReloadOutlined /></Button>
            </Popconfirm>
            <Tag>{{ item.type === '1' ? 'Web 站点' : '通用' }}</Tag></template>
          <p class="description">{{ item.desc }}</p>
          <Space wrap class="wk-muted">
            <span>{{ item.document_count }} 文档</span>
            <span>{{ item.char_length }} 字符</span>
            <span>{{ item.application_mapping_count }} 应用</span>
          </Space>
          <template #actions>
            <RouterLink :to="'/dataset/' + item.id + '/document'">文档</RouterLink>
            <RouterLink :to="'/dataset/' + item.id + '/problem'">问题</RouterLink>
            <RouterLink :to="'/dataset/' + item.id + '/hit-test'">命中测试</RouterLink>
            <RouterLink :to="'/dataset/' + item.id + '/setting'">设置</RouterLink>
            <Popconfirm title="确定删除数据集及其全部文档、段落和索引？" @confirm="remove(item)">
              <Button type="link" size="small" danger>删除</Button>
            </Popconfirm>
          </template>
        </Card>
      </div>
    </Spin>
    <SyncDialog ref="sync" @synced="load(page)" />
    <Pagination :current="page" :page-size="size" :total="total" hide-on-single-page :show-size-changer="false" @change="load" />
  </section>
</template>

<style scoped>
.wk-toolbar { margin-bottom: 22px; flex-wrap: wrap; }
h1 { margin: 0; }
.search { width: 230px; margin-left: auto; }
.cards { display: grid; grid-template-columns: repeat(auto-fill,minmax(min(335px,100%),1fr)); gap: 18px; margin-bottom: 20px; }
.description { height: 46px; overflow: hidden; overflow-wrap: anywhere; }
</style>
