<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { AppstoreOutlined, DeleteOutlined, PlayCircleOutlined, PlusOutlined, SettingOutlined } from '@ant-design/icons-vue'
import { Button, Empty, InputSearch, Popconfirm, Spin, Tooltip, message } from 'ant-design-vue'
import { api, mergePage, type Page } from '@/api/workspace'
import { chatURL, useJob, type Application, type LinkInfo } from '@/api/application'

const router = useRouter()
const keyword = ref('')
const rows = ref<Application[]>([])
const total = ref(0)
const page = ref(0)
const more = ref<HTMLElement>()
const { busy, run } = useJob()
let observer: IntersectionObserver | undefined
let search = ''

/** 仅在提交搜索后改变分页条件，避免滚动时混入未提交的筛选。 */
function load(reset = false) {
  if (!reset && rows.value.length >= total.value) return
  return run(async () => {
    const next = reset ? 1 : page.value + 1
    const filter = reset ? keyword.value.trim() : search
    const result = await api<Page<Application>>('/application/' + next + '/20', 'GET', undefined, { name: filter || undefined })
    rows.value = mergePage(rows.value, result)
    total.value = result.total
    page.value = result.current
    search = filter
  })
}

/** 演示链接与管理员会话分离。 */
async function demo(id: string) {
  try {
    const link = await api<LinkInfo>('/application/' + id + '/access_token')
    if (!link.is_active) return message.warning('请在应用概览中启用公开访问链接')
    window.open(chatURL(link), '_blank', 'noopener')
  } catch { /* 请求层已提示 */ }
}

/** 删除后从第一页重新读取，避免滚动分页跳过相邻应用。 */
async function remove(id: string) {
  try {
    await api('/application/' + id, 'DELETE')
    message.success('删除成功')
    await load(true)
  } catch { /* 保留原列表 */ }
}

onMounted(() => {
  void load(true)
  observer = new IntersectionObserver(([entry]) => { if (entry.isIntersecting) void load() })
  if (more.value) observer.observe(more.value)
})
onBeforeUnmount(() => observer?.disconnect())
</script>

<template>
  <div class="wk-between">
    <h1>应用</h1>
    <div class="wk-toolbar">
      <InputSearch v-model:value="keyword" :disabled="busy" allow-clear placeholder="按名称搜索" style="width: 220px" @search="load(true)" />
      <Button type="primary" @click="router.push('/application/create')"><PlusOutlined /> 创建应用</Button>
    </div>
  </div>
  <Spin :spinning="busy">
    <Empty v-if="!rows.length && !busy" :description="search ? '没有匹配的应用' : '暂无应用'" />
    <div class="wk-grid">
      <article v-for="app in rows" :key="app.id" class="wk-panel wk-tile">
        <RouterLink :to="'/application/' + app.id + '/overview'" class="card-link wk-stack">
          <div class="wk-toolbar wk-title">
            <img v-if="app.icon" :src="app.icon" width="36" height="36" alt="" />
            <AppstoreOutlined v-else class="badge" /> {{ app.name }}
          </div>
          <p class="wk-muted">{{ app.desc || '暂无描述' }}</p>
        </RouterLink>
        <div class="wk-toolbar">
          <Button type="text" @click="demo(app.id)"><PlayCircleOutlined /> 演示</Button>
          <Button type="text" @click="router.push('/application/' + app.id + '/setting')"><SettingOutlined /> 设置</Button>
          <Popconfirm :title="'确认删除应用“' + app.name + '”吗？删除后将停止服务。'" @confirm="remove(app.id)">
            <Tooltip title="删除"><Button danger type="text" aria-label="删除应用"><DeleteOutlined /></Button></Tooltip>
          </Popconfirm>
        </div>
      </article>
    </div>
    <div ref="more" class="more">
      <Button v-if="rows.length < total" type="link" @click="load()">加载更多</Button>
    </div>
  </Spin>
</template>

<style scoped>
.card-link { flex: 1 }
.badge { font-size: 23px; background: #e0f3ef; border-radius: 12px; padding: 12px; color: var(--primary) }
.card-link p { min-height: 42px; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 3; overflow: hidden }
article > .wk-toolbar { border-top: 1px solid #e7efec; padding-top: 12px; justify-content: space-between }
.more { margin-top: 24px; text-align: center }
</style>
