<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { Button, Input, InputNumber, InputPassword, Modal, Popconfirm, Spin, Switch, Table, Textarea, Upload, message } from 'ant-design-vue'
import { CopyOutlined, LinkOutlined, ReloadOutlined } from '@ant-design/icons-vue'
import { api } from '@/api/workspace'
import { chatURL, copyText, useJob, type Application, type LinkInfo, type KeyInfo } from '@/api/application'
import StatisticsPanel from './StatisticsPanel.vue'
import brandIcon from '@/assets/tinykb.svg'

const path = '/application/' + useRoute().params.id
const app = ref<Application>()
const link = ref<LinkInfo>()
const keys = ref<KeyInfo[]>([])
const keyModal = ref(false)
const restriction = ref(false)
const keySettings = ref(false)
const selectedKey = ref<KeyInfo>()
const limit = ref(100)
const origins = ref('')
const showSource = ref(false)
const showHistory = ref(false)
const showExec = ref(false)
const language = ref('')
const authentication = ref(false)
const password = ref('')
const endpoint = location.origin + '/api' + path + '/chat/completions'
const enabled = ref(false)
const embed = ref(false)
const { run, busy } = useJob()
const url = computed(() => link.value ? chatURL(link.value) : '')
const columns = [
  { title: 'API Key', key: 'secret' }, { title: '状态', key: 'status', width: 90 },
  { title: '创建日期', key: 'time', width: 190 }, { title: '操作', key: 'remove', width: 150 }
]

// 两种嵌入模式都使用公开链接，不传递管理凭据。
const snippets = computed(() => {
  const frame = '<iframe title="TinyKB 对话" allow="microphone" src="' + url.value + '" style="border:0;width:100%;height:100%"></iframe>'
  return [
    { name: '全屏模式', code: '<div style="position:fixed;inset:0">' + frame + '</div>' },
    { name: '浮窗模式', code: '<script async defer src="' + location.origin + '/api/application/embed?protocol=' +
      location.protocol.slice(0, -1) + '&host=' + location.host + '&token=' + encodeURIComponent(link.value?.access_token || '') + '"><\/script>' }
  ]
})

/** 由服务器返回新的访问码或状态，失败时不展示错误链接。 */
function updateLink(body: Partial<LinkInfo> & { access_token_reset?: boolean }) {
  void run(async () => {
    link.value = await api<LinkInfo>(path + '/access_token', 'PUT', body)
    restriction.value = false
    password.value = ''
    message.success('访问设置已更新')
  })
}

/** 两个入口分别编辑嵌入来源与 API 跨域来源，打开时从已保存配置重新初始化。 */
function editPolicy(key?: KeyInfo) {
  if (!link.value) return
  selectedKey.value = key
  enabled.value = !!(key ? key.allow_cross_domain : link.value.white_active)
  origins.value = (key ? key.cross_domain_list : link.value.white_list)?.join('\n') || ''
  showSource.value = !!link.value.show_source
  showHistory.value = link.value.show_history ?? true
  showExec.value = !!link.value.show_exec
  language.value = link.value.language ?? ''
  authentication.value = !!link.value.authentication
  password.value = ''
  limit.value = link.value.access_num ?? 100
  if (key) keySettings.value = true
  else restriction.value = true
}

/** 保留每个密钥独立配置，更新时不回传密钥明文。 */
function savePolicy() {
  const sources = [...new Set(origins.value.split('\n').map(text => text.trim()).filter(Boolean))]
  const key = selectedKey.value
  if (!key) {
    if (authentication.value && (!link.value?.authentication || password.value) && password.value.length < 4) {
      message.warning('请填写至少 4 位访问密码')
      return
    }
    updateLink({
      show_source: showSource.value, show_history: showHistory.value, authentication: authentication.value,
      show_exec: showExec.value, language: language.value,
      password: authentication.value && password.value || undefined,
      access_num: limit.value, white_active: enabled.value, white_list: sources
    })
    return
  }
  void run(async () => {
    const saved = await api<KeyInfo>(path + '/api_key/' + key.id, 'PUT', {
      allow_cross_domain: enabled.value, cross_domain_list: sources
    })
    Object.assign(key, saved)
    keySettings.value = false
    message.success('密钥设置已更新')
  })
}

/** 使用应用专属上传入口，保存成功后刷新头像。 */
function updateIcon(file: File) {
  void run(async () => {
    const form = new FormData()
    form.append('file', file)
    app.value = await api<Application>(path + '/edit_icon', 'PUT', form)
    message.success('图标已更新')
  })
  return false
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
      <RouterLink :to="path + (app?.type === 'WORK_FLOW' ? '/workflow' : '/setting')">编辑应用 →</RouterLink>
    </div>
    <section class="wk-panel wk-stack">
      <div class="wk-toolbar">
        <img :src="app?.icon || brandIcon" width="44" height="44" alt="" />
        <h2>应用信息</h2>
        <Upload :show-upload-list="false" accept="image/png,image/jpeg,image/webp,image/gif" :before-upload="updateIcon">
          <Button size="small" :disabled="busy">修改图标</Button>
        </Upload>
      </div>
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
        <Button :disabled="!link || busy" @click="editPolicy()">访问限制</Button>
        <Popconfirm title="刷新后旧链接及其嵌入代码都会失效，继续吗？" @confirm="updateLink({ access_token_reset: true })">
          <Button :disabled="busy"><ReloadOutlined /> 刷新链接</Button>
        </Popconfirm>
      </div>
      <hr />
      <div class="wk-toolbar">API 访问凭据 <Button :loading="busy" @click="keyAction()">API Key</Button></div>
      <label>兼容 OpenAI 的对话接口</label>
      <Input readonly :value="endpoint">
        <template #suffix>
          <Button type="text" title="复制接口地址" @click="copyText(endpoint)"><CopyOutlined /></Button>
        </template>
      </Input>
    </section>
  </Spin>
  <StatisticsPanel v-if="app" :path="path" />
  <Modal v-model:open="restriction" title="访问限制" :confirm-loading="busy" @ok="savePolicy" @cancel="password = ''"
    :ok-button-props="{ disabled: limit == null }">
    <div class="wk-stack">
      <label><Switch v-model:checked="showSource" /> 显示知识来源</label>
      <label><Switch v-model:checked="showHistory" /> 显示历史对话</label>
      <label><Switch v-model:checked="showExec" /> 显示执行步骤与耗时</label>
      <label>对话语言 <Input v-model:value="language" :maxlength="16" placeholder="默认跟随浏览器，例如 zh-CN" /></label>
      <label><Switch v-model:checked="authentication" /> 访问密码</label>
      <InputPassword v-if="authentication" v-model:value="password" autocomplete="new-password" :maxlength="128"
        :placeholder="link?.authentication ? '留空保留原密码' : '请设置 4 至 128 位访问密码'" />
      <label>客户端提问限制　<InputNumber v-model:value="limit" :min="0" :max="10000" :precision="0" /> 次 / 天</label>
      <label><Switch v-model:checked="enabled" /> 启用嵌入白名单</label>
      <Textarea v-if="enabled" v-model:value="origins" :rows="5" placeholder="每行一个嵌入来源，例如 https://example.com" />
      <small v-if="enabled" class="wk-muted">留空将禁止外部网站嵌入。</small>
    </div>
  </Modal>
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
        <Button v-if="column.key === 'remove'" type="link" @click="editPolicy(record as KeyInfo)">跨域</Button>
        <Popconfirm v-if="column.key === 'remove'" title="删除后无法继续使用此密钥，确认删除？" @confirm="keyAction('DELETE', record.id)">
          <Button type="link" danger>删除</Button>
        </Popconfirm>
      </template>
    </Table>
  </Modal>
  <Modal v-model:open="keySettings" title="API Key 跨域设置" :confirm-loading="busy" @ok="savePolicy">
    <div class="wk-stack">
      <label><Switch v-model:checked="enabled" /> 允许跨域</label>
      <Textarea v-if="enabled" v-model:value="origins" :rows="5" placeholder="每行一个调用来源，例如 https://example.com" />
      <small v-if="enabled" class="wk-muted">留空允许所有来源使用此密钥调用。</small>
    </div>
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
