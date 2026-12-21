<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { Button, Input, Modal, Popconfirm, Spin, Switch, Table, Textarea, message } from 'ant-design-vue'
import { CopyOutlined, LinkOutlined, ReloadOutlined } from '@ant-design/icons-vue'
import { api } from '@/api/workspace'
import { chatURL, copyText, useJob, type Application, type LinkInfo, type KeyInfo } from '@/api/application'

const path = '/application/' + useRoute().params.id
const app = ref<Application>()
const link = ref<LinkInfo>()
const keys = ref<KeyInfo[]>([])
const keyModal = ref(false)
const embed = ref(false)
const { run, busy } = useJob()
const url = computed(() => link.value ? chatURL(link.value) : '')
const columns = [
  { title: 'API Key', key: 'secret' }, { title: '状态', key: 'status', width: 90 },
  { title: '创建日期', key: 'time', width: 190 }, { title: '操作', key: 'remove', width: 90 }
]

// 两种嵌入模式都使用公开链接，不传递管理凭据。
const snippets = computed(() => {
  const frame = '<iframe title="TinyKB 对话" src="' + url.value + '" style="border:0;width:100%;height:100%"></iframe>'
  return [
    { name: '全屏模式', code: '<div style="position:fixed;inset:0">' + frame + '</div>' },
    { name: '浮窗模式', code: '<details style="position:fixed;bottom:18px;right:18px;z-index:1000;background:white"><summary style="cursor:pointer;padding:10px">智能问答</summary><div style="width:min(400px,90vw);height:70vh">' + frame + '</div></details>' }
  ]
})

/** 由服务器返回新的访问码或状态，失败时不展示错误链接。 */
function updateLink(body: { is_active?: boolean; access_token_reset?: boolean }) {
  void run(async () => {
    link.value = await api<LinkInfo>(path + '/access_token', 'PUT', body)
    message.success('访问设置已更新')
  })
}

/** 对单个应用密钥操作后重新获取本人可见的完整列表。 */
function keyAction(method = 'GET', id = '', isActive?: boolean) {
  void run(async () => {
    const base = path + '/api_key'
    if (method !== 'GET') await api(base + (id ? '/' + id : ''), method,
      isActive === undefined ? undefined : { is_active: isActive })
    keys.value = await api<KeyInfo[]>(base)
    keyModal.value = true
  })
}
onMounted(() => run(async () => {
  const [detail, access] = await Promise.all([api<Application>(path), api<LinkInfo>(path + '/access_token')])
  app.value = detail
  link.value = access
}))
</script>

<template>
  <Spin :spinning="busy && !app">
    <div class="wk-between">
      <h1>{{ app?.name || '应用概览' }}</h1>
      <RouterLink :to="path + '/setting'">编辑应用 →</RouterLink>
    </div>
    <section class="wk-panel wk-stack">
      <h2>应用信息</h2>
      <p class="wk-muted">{{ app?.desc || '暂无描述' }}</p>
      <div class="wk-toolbar">
        <LinkOutlined /> 公开访问链接
        <Switch :checked="link?.is_active" :disabled="busy" @change="updateLink({ is_active: Boolean($event) })" />
      </div>
      <Input :value="url" readonly :disabled="!link?.is_active">
        <template #suffix>
          <Button type="text" :disabled="!link?.is_active" title="复制链接" @click="copyText(url)"><CopyOutlined /></Button>
        </template>
      </Input>
      <div class="wk-toolbar">
        <Button type="primary" :href="link?.is_active ? url : undefined" target="_blank" :disabled="!link?.is_active">演示</Button>
        <Button :disabled="!link?.is_active" @click="embed = true">嵌入第三方</Button>
        <Popconfirm title="刷新后旧链接及其嵌入代码都会失效，继续吗？" @confirm="updateLink({ access_token_reset: true })">
          <Button :disabled="busy"><ReloadOutlined /> 刷新链接</Button>
        </Popconfirm>
      </div>
      <hr />
      <div class="wk-toolbar">API 访问凭据 <Button :loading="busy" @click="keyAction()">API Key</Button></div>
    </section>
  </Spin>
  <Modal v-model:open="keyModal" title="API Key" :width="850" :footer="null">
    <Button type="primary" :disabled="busy" @click="keyAction('POST')">创建</Button>
    <Table :columns="columns" :data-source="keys" row-key="id" :loading="busy" :scroll="{ x: 640 }" :pagination="false">
      <template #bodyCell="{ column, record }">
        <div v-if="column.key === 'secret'" class="wk-text">
          {{ record.secret_key }}
          <Button type="text" title="复制密钥" @click="copyText(record.secret_key)"><CopyOutlined /></Button>
        </div>
        <Switch v-if="column.key === 'status'" :checked="record.is_active" @change="keyAction('PUT', record.id, Boolean($event))" />
        <span v-if="column.key === 'time'">{{ new Date(record.create_time).toLocaleString() }}</span>
        <Popconfirm v-if="column.key === 'remove'" title="删除后无法继续使用此密钥，确认删除？" @confirm="keyAction('DELETE', record.id)">
          <Button type="link" danger>删除</Button>
        </Popconfirm>
      </template>
    </Table>
  </Modal>
  <Modal v-model:open="embed" title="嵌入第三方" :footer="null" :width="780">
    <div class="wk-split">
      <div v-for="snippet in snippets" :key="snippet.name">
        <div class="wk-between">
          <strong>{{ snippet.name }}</strong>
          <Button size="small" @click="copyText(snippet.code)">复制代码</Button>
        </div>
        <Textarea readonly :rows="9" :value="snippet.code" />
      </div>
    </div>
  </Modal>
</template>

<style scoped>
hr { width: 100%; border: none; border-top: 1px solid #e7efec }
h2, p { margin: 0 }
</style>
