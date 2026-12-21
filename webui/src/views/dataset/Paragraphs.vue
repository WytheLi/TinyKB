<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Button, Card, Empty, InputSearch, Modal, Select, Space, Spin, Switch, Tooltip, message } from 'ant-design-vue'
import { ArrowLeftOutlined, DeleteOutlined, PlusOutlined } from '@ant-design/icons-vue'
import { api, mergePage, type Page } from '@/api/workspace'
import ParagraphDialog from '@/components/workspace/ParagraphDialog.vue'

interface Paragraph {
  id: string
  dataset_id: string
  document_id: string
  title: string
  content: string
  is_active: boolean
}

const route = useRoute()
const router = useRouter()
const doc = computed(() => `/dataset/${route.params.id}/document/${route.params.documentId}`)
const endpoint = computed(() => doc.value + '/paragraph')
const heading = ref('')
const rows = ref<Paragraph[]>([])
const total = ref(0)
const query = ref('')
const field = ref('title')
const applied = ref('')
const busy = ref(false)
const pending = ref('')
const dialog = ref<InstanceType<typeof ParagraphDialog>>()
const sentinel = ref<HTMLElement>()
const fields = [{ label: '标题', value: 'title' }, { label: '内容', value: 'content' }]
const pageSize = 20
let revision = 0

/** 查询条件变化后重新分页，滚动加载只合并尚未展示的分段。 */
async function load(reset = false) {
  if (!reset && (busy.value || rows.value.length >= total.value)) return
  if (reset) {
    rows.value = []
    total.value = 0
    applied.value = query.value.trim()
  }
  const current = ++revision
  busy.value = true
  try {
    // 删除段落会改变分页边界，从当前末尾所属的页补齐。
    const page = Math.floor(rows.value.length / pageSize) + 1
    const data = await api<Page<Paragraph>>(`${endpoint.value}/${page}/${pageSize}`, 'GET', undefined,
      { [field.value]: applied.value || undefined })
    if (current !== revision) return
    rows.value = mergePage(rows.value, data)
    total.value = data.total
  } catch { return } finally {
    if (current === revision) busy.value = false
  }
}

watch(doc, async path => {
  heading.value = ''
  query.value = ''
  void load(true)
  try {
    const result = await api<{ name: string }>(path)
    if (doc.value === path) heading.value = result.name
  } catch { return }
}, { immediate: true })

/** 监听最后一行，兼容嵌套滚动区，保留手动加载入口。 */
const observer = new IntersectionObserver(entries => {
  if (entries.some(item => item.isIntersecting)) void load()
}, { rootMargin: '160px' })
watch(sentinel, element => {
  observer.disconnect()
  if (element) observer.observe(element)
}, { flush: 'post' })
onBeforeUnmount(() => observer.disconnect())

async function toggle(item: Paragraph) {
  if (pending.value) return
  pending.value = item.id
  try {
    await api(endpoint.value + '/' + item.id, 'PUT', { is_active: !item.is_active })
    item.is_active = !item.is_active
  } catch { return } finally { pending.value = '' }
}

function remove(item: Paragraph) {
  const url = endpoint.value + '/' + item.id
  Modal.confirm({
    title: '删除分段“' + (item.title || '未命名') + '”？', content: '删除后无法恢复，请谨慎操作。',
    okText: '删除', okType: 'danger', cancelText: '取消',
    async onOk() {
      await api(url, 'DELETE')
      const index = rows.value.findIndex(row => row.id === item.id)
      if (index >= 0) {
        rows.value.splice(index, 1)
        total.value--
      }
      message.success('删除成功')
    }
  })
}

/** 编辑已加载的段落时保留当前位置，新建或搜索条件变化时重新查询。 */
function saved(record: Pick<Paragraph, 'id' | 'title' | 'content'>) {
  const item = rows.value.find(row => row.id === record.id)
  if (item && !applied.value) Object.assign(item, record)
  else void load(true)
}
</script>

<template>
  <section class="wk-panel">
    <div class="wk-toolbar heading">
      <Button type="text" aria-label="返回文档列表" @click="router.push('/dataset/' + route.params.id + '/document')">
        <ArrowLeftOutlined />
      </Button>
      <h2 :title="heading">{{ heading || '文档详情' }}</h2>
      <Button type="primary" @click="dialog?.open()"><PlusOutlined /> 添加分段</Button>
    </div>
    <div class="wk-toolbar filters">
      <span class="wk-muted">共 {{ total.toLocaleString() }} 个分段</span>
      <Space :size="6">
        <Select v-model:value="field" aria-label="搜索范围" :options="fields" style="width: 88px" @change="load(true)" />
        <InputSearch v-model:value="query" placeholder="搜索分段" allow-clear class="query"
          @search="load(true)" @blur="query.trim() !== applied && load(true)" />
      </Space>
    </div>
    <Spin :spinning="busy && !rows.length">
      <Empty v-if="!rows.length" :description="applied ? '没有匹配的分段' : '暂无分段'" />
      <div v-else class="grid">
        <Card v-for="item in rows" :key="item.id" hoverable class="paragraph" :class="{ inactive: !item.is_active }"
          tabindex="0" @click="dialog?.open(item)" @keydown.enter.self="dialog?.open(item)">
          <div class="summary">
            <strong :title="item.title">{{ item.title || '—' }}</strong>
            <span @click.stop>
              <Switch :checked="item.is_active" :loading="pending === item.id" size="small" aria-label="启用分段"
                @change="toggle(item)" />
            </span>
          </div>
          <p>{{ item.content }}</p>
          <div class="summary">
            <span class="wk-muted">{{ item.content.length.toLocaleString() }} 个字符</span>
            <Tooltip title="删除">
              <Button type="text" size="small" danger aria-label="删除分段" @click.stop="remove(item)">
                <DeleteOutlined />
              </Button>
            </Tooltip>
          </div>
        </Card>
      </div>
    </Spin>
    <div v-if="rows.length < total" ref="sentinel" class="more">
      <Button type="link" :loading="busy" @click="load()">加载更多</Button>
    </div>
    <ParagraphDialog ref="dialog" @saved="saved" />
  </section>
</template>

<style scoped>
.heading h2, .summary strong { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.heading h2 { font-size: 20px; margin: 0 auto 0 0; }
.filters, .summary { display: flex; justify-content: space-between; align-items: center; gap: 14px; }
.filters { flex-wrap: wrap; }
.query { width: min(190px, 46vw); }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(250px, 100%), 1fr)); gap: 16px; }
.paragraph { min-width: 0; background: #f7faf9; }
.paragraph:hover { background: #fff; border-color: #bdd8d2; }
.paragraph :deep(.ant-card-body) { padding: 16px; }
.paragraph p { color: #47605e; display: -webkit-box; -webkit-line-clamp: 5; -webkit-box-orient: vertical;
  height: 110px; line-height: 22px; margin: 14px 0; overflow: hidden; white-space: pre-wrap; overflow-wrap: anywhere; }
.inactive strong, .inactive p { color: #97a8a6; }
.more { text-align: center; margin-top: 16px; }
</style>
