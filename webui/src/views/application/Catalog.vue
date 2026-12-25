<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { AppstoreOutlined, DeleteOutlined, PlayCircleOutlined, PlusOutlined, SettingOutlined } from '@ant-design/icons-vue'
import { Button, Empty, Input, InputSearch, Modal, Popconfirm, RadioButton, RadioGroup, Spin, Tag, Textarea, Tooltip, Upload, message } from 'ant-design-vue'
import { useUserStore } from '@/stores/user'
import { loadGraph, serialize } from './workflow'
import { api, mergePage, type Page } from '@/api/workspace'
import FolderPanel from '@/components/workspace/FolderPanel.vue'
import { applicationFile, chatURL, useJob, type Application, type LinkInfo } from '@/api/application'
import { useWorkspaceLabels } from '@/workspaceLabels'

const labelOf = useWorkspaceLabels()

const router = useRouter()
const session = useUserStore()
const creating = ref(false)
const original = ref<Application>()
const name = ref('')
const desc = ref('')
const kind = ref<'SIMPLE' | 'WORK_FLOW'>('SIMPLE')

/** 复制时加载完整配置，公开令牌、发布历史和日志不随新应用复制。 */
function openCreation(app?: Application) {
  void run(async () => {
    original.value = app ? await api<Application>('/application/' + app.id) : undefined
    name.value = app ? (app.name + ' 副本').slice(0, 64) : ''
    desc.value = app?.desc || ''
    kind.value = app?.type || 'SIMPLE'
    creating.value = true
  })
}

/** 只提交应用配置，不复制所有者、访问设置或版本编号。 */
function create() {
  if (!name.value.trim()) return
  void run(async () => {
    const source = original.value
    const payload: Partial<Application> = { type: kind.value, name: name.value.trim(), desc: desc.value.trim() }
    if (folderId.value) payload.folder_id = folderId.value
    if (source) {
      const { model_id, dialogue_number, model_setting, model_params_setting, dataset_setting, dataset_id_list, example,
        problem_optimization, problem_optimization_prompt, prologue, tts_model_id, stt_model_id, tts_type,
        tts_model_enable, stt_model_enable, tts_model_params_setting } = source
      Object.assign(payload, {
        stt_autosend: source.stt_autosend, tts_autoplay: source.tts_autoplay, file_upload_enable: source.file_upload_enable,
        file_upload_setting: source.file_upload_setting, model_id, dialogue_number, model_setting, model_params_setting, dataset_setting, dataset_id_list,
        example, problem_optimization, problem_optimization_prompt, prologue, tts_model_id: tts_model_id ?? source.tts_model,
        stt_model_id: stt_model_id ?? source.stt_model, tts_type, tts_model_enable, stt_model_enable, tts_model_params_setting })
    }
    if (kind.value === 'WORK_FLOW') {
      const graph = loadGraph(source || payload)
      const config = graph.nodes.find(node => node.id === 'base-node')!.data!.props.node_data
      config.name = payload.name
      config.desc = payload.desc
      payload.work_flow = serialize(graph)
    }
    const app = await api<Application>('/application', 'POST', payload)
    creating.value = false
    message.success(source ? '复制成功' : '创建成功')
    await router.push('/application/' + app.id + (kind.value === 'WORK_FLOW' ? '/workflow' : '/setting'))
  })
}
const keyword = ref('')
const rows = ref<Application[]>([])
const folder = ref<string[] | null>(null)
const folderId = ref<string>()
const visibleRows = computed(() => rows.value.filter(row => folder.value === null || folder.value.includes(row.id)))

/** 上传配置包后提示检查本地模型与资源绑定，避免误用旧系统中的配置。 */
function importApp(file: File) {
  void run(async () => {
    const data = new FormData()
    data.append('file', file)
    await api('/application/import', 'POST', data)
    message.success('已导入应用，请重新绑定本地资源并检查配置')
    keyword.value = ''
    await fetchPage(true)
  })
  return false
}

/** 应用配置文件不包含已有的会话、访问令牌或外部服务凭据。 */
function exportApp(app: Application) {
  void run(async () => {
    const file = await applicationFile('/application/' + app.id + '/export', undefined)
    const link = document.createElement('a')
    link.href = URL.createObjectURL(file)
    link.download = app.name + '.mk'
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 1000)
  })
}
const total = ref(0)
const page = ref(0)
const more = ref<HTMLElement>()
const { busy, run } = useJob()
let observer: IntersectionObserver | undefined
let search = ''

/** 仅在提交搜索后改变分页条件，避免滚动时混入未提交的筛选。 */
function load(reset = false) {
  if (!reset && rows.value.length >= total.value) return
  return run(() => fetchPage(reset))
}

/** 普通翻页和导入成功后的刷新共用同一查询，避免重复进入操作锁。 */
async function fetchPage(reset: boolean) {
    const next = reset ? 1 : page.value + 1
    const filter = reset ? keyword.value.trim() : search
    const result = await api<Page<Application>>('/application/' + next + '/20', 'GET', undefined, { name: filter || undefined, folder_id: folderId.value })
    rows.value = mergePage(rows.value, result)
    total.value = result.total
    page.value = result.current
    search = filter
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
    <h1>{{ labelOf('应用') }}</h1>
    <div class="wk-toolbar">
      <InputSearch v-model:value="keyword" :disabled="busy" allow-clear :placeholder="labelOf('按名称搜索')" style="width: 220px" @search="load(true)" />
      <Upload :before-upload="importApp" :show-upload-list="false" accept=".mk,.json" :disabled="busy"><Button :disabled="busy">{{ labelOf('导入应用') }}</Button></Upload>
      <Button type="primary" :disabled="busy" @click="openCreation()"><PlusOutlined /> {{ labelOf('创建应用') }}</Button>
    </div>
  </div>
  <FolderPanel source="application" v-model="folder" :resources="rows" @select="folderId = $event; load(true)" @moved="load(true)" />
  <Spin :spinning="busy">
    <Empty v-if="!visibleRows.length && !busy" :description="search ? '没有匹配的应用' : '暂无应用'" />
    <div class="wk-grid">
      <article v-for="app in visibleRows" :key="app.id" class="wk-panel wk-tile">
        <RouterLink :to="'/application/' + app.id + '/overview'" class="card-link wk-stack">
          <div class="wk-toolbar wk-title">
            <img v-if="app.icon" :src="app.icon" width="36" height="36" alt="" />
            <AppstoreOutlined v-else class="badge" /> {{ app.name }}
          </div>
          <p class="wk-muted">{{ app.desc || '暂无描述' }}</p>
          <div><Tag :color="app.type === 'WORK_FLOW' ? 'orange' : 'blue'">{{ app.type === 'WORK_FLOW' ? '高级编排' : '简单配置' }}</Tag>
            <Tag v-if="app.type === 'WORK_FLOW' && app.is_publish === false">未发布</Tag></div>
        </RouterLink>
        <div class="wk-toolbar">
          <Button type="text" @click="demo(app.id)"><PlayCircleOutlined /> 演示</Button>
          <Button type="text" @click="router.push('/application/' + app.id + (app.type === 'WORK_FLOW' ? '/workflow' : '/setting'))"><SettingOutlined /> {{ labelOf('设置') }}</Button>
          <Button v-if="app.user_id != null && String(session.user?.id) === String(app.user_id)" type="text" @click="openCreation(app)">复制</Button>
          <Button type="text" @click="exportApp(app)">导出</Button>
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
  <Modal v-model:open="creating" :title="original ? '复制应用' : '创建应用'" :confirm-loading="busy" @ok="create"
    :ok-button-props="{ disabled: !name.trim() }">
    <div class="wk-stack">
      <Input v-model:value="name" placeholder="请输入应用名称" :maxlength="64" show-count />
      <Textarea v-model:value="desc" placeholder="介绍应用的用途和适用场景" :maxlength="512" :rows="3" />
      <RadioGroup v-model:value="kind" :disabled="!!original" button-style="solid">
        <RadioButton value="SIMPLE">简单配置</RadioButton>
        <RadioButton value="WORK_FLOW">高级编排</RadioButton>
      </RadioGroup>
      <small class="wk-muted">{{ kind === 'WORK_FLOW' ? '通过工作流组合模型、知识库、函数和判断分支。' : '通过提示词和知识库配置问答助手。' }}</small>
    </div>
  </Modal>
</template>

<style scoped>
.card-link { flex: 1 }
.badge { font-size: 23px; background: #e0f3ef; border-radius: 12px; padding: 12px; color: var(--primary) }
.card-link p { min-height: 42px; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 3; overflow: hidden }
article > .wk-toolbar { border-top: 1px solid #e7efec; padding-top: 12px; justify-content: space-between }
.more { margin-top: 24px; text-align: center }
</style>
