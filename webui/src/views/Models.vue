<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Alert, Button, Card, Empty, Form, FormItem, Input, InputPassword, Modal, Popconfirm, Progress, Select, Space, Spin, Switch, Tag, message } from 'ant-design-vue'
import { PlusOutlined, SearchOutlined } from '@ant-design/icons-vue'
import { baseModels, deleteModel, listModels, listProviders, modelForm, modelMeta, modelTypes, saveModel } from '@/api/settings'
import type { ModelInfo, Field, Provider } from '@/api/settings'

const qianfan = 'model_wenxin_provider'
const ollama = 'model_ollama_provider'
const models = ref<ModelInfo[]>([])
const providers = ref<Provider[]>()
const filter = ref('')
const loading = ref(false)
const showProviders = ref(false)
const editing = ref(false)
const saving = ref(false)
const draft = ref<ModelInfo>(blank())
const types = ref<{key: string; value: string}[]>([])
// 仅在接口成功返回空目录时提示等待同步，加载中或请求失败时不误报。
const names = ref<{name: string; desc: string; unlisted?: boolean}[]>()
const fields = ref<Field[]>([])
// 动态目录可能随资源和权限变化，仅缺少该条目时不能断言模型已退役。
const unlistedHint = computed(() => {
  const { provider, model_name } = draft.value
  if (!names.value?.some(m => m.unlisted && m.name === model_name)) return ''
  if (provider === qianfan) return '当前模型未列入千帆目录。切换模型时可沿用原 API Key。'
  if (provider === 'model_azure_provider') return '当前模型未列入 Azure 目录，请核对资源和部署名。'
  return '当前模型未列入供应商目录，请确认是否仍可使用。'
})
// 千帆以官方名称展示，同时保留可搜索和提交的模型 ID。
const baseOptions = computed(() => names.value?.map(({ name, desc }) => ({
  value: name,
  label: draft.value.provider === qianfan && desc && desc !== name ? desc + ' (' + name + ')' : name
})))
const visible = computed(() => models.value.filter(m => m.name.toLowerCase().includes(filter.value.toLowerCase())))
let revision = 0
const downloading = computed(() => models.value.filter(row => row.status === 'DOWNLOAD'))
let timer: number | undefined
let stopped = false
let polling = false

/** 有下载任务时才轮询，等待上一轮结束，避免弱网下重复发起请求。 */
function scheduleProgress() {
  if (stopped || polling || !downloading.value.length || timer !== undefined) return
  timer = window.setTimeout(async () => {
    timer = undefined
    polling = true
    try {
      await Promise.allSettled(downloading.value.map(async row => {
        const result = await modelMeta(row.id)
        if (!stopped && models.value.includes(row)) {
          row.status = result.status
          row.meta = result.meta
        }
      }))
    } finally {
      polling = false
      scheduleProgress()
    }
  }, 2500)
}
watch(downloading, scheduleProgress)
onBeforeUnmount(() => {
  stopped = true
  window.clearTimeout(timer)
})

function blank(): ModelInfo {
  return { id: '', name: '', model_type: '', model_name: '', provider: '', is_active: true, credential: {} }
}
function providerName(key: string) {
  return providers.value?.find(row => row.provider === key)?.name || key
}
onMounted(async () => {
  loading.value = true
  try { [models.value, providers.value] = await Promise.all([listModels(), listProviders()]) }
  catch { return } finally { loading.value = false }
})

/** 切换供应商时清空旧表单。编辑沿用脱敏占位符，不在浏览器保存实际密钥。 */
async function openForm(provider: string, model?: ModelInfo) {
  const rev = ++revision
  showProviders.value = false
  draft.value = model ? { ...model, credential: { ...model.credential } } : { ...blank(), provider }
  types.value = []
  names.value = undefined
  fields.value = []
  editing.value = true
  loading.value = true
  try {
    const choices = await modelTypes(provider)
    if (rev !== revision) return
    types.value = choices
    if (!draft.value.model_type) draft.value.model_type = choices[0]?.value || ''
    if (draft.value.model_type) await loadBases()
    else names.value = []
  } catch { return } finally { if (rev === revision) loading.value = false }
}
/** 编辑时保留已配置的模型，目录更新后仅新建配置默认选择第一项。 */
async function loadBases() {
  const rev = ++revision
  const { provider, model_type, model_name, id } = draft.value
  fields.value = []
  names.value = undefined
  loading.value = true
  try {
    const choices = await baseModels(provider, model_type)
    if (rev !== revision) return
    names.value = choices
    if (!choices.some(m => m.name === model_name)) {
      if (id && model_name) names.value = [{ name: model_name, desc: '', unlisted: true }, ...choices]
      else draft.value.model_name = choices[0]?.name || ''
    }
    if (draft.value.model_name) await loadFields()
  } catch { return } finally { if (rev === revision) loading.value = false }
}
/** 只渲染当前基础模型的字段，丢弃先前请求的迟到响应。 */
async function loadFields() {
  const rev = ++revision
  const { provider, model_type, model_name } = draft.value
  fields.value = []
  loading.value = true
  try {
    const form = await modelForm(provider, model_type, model_name)
    if (rev !== revision) return
    fields.value = form
    const previous = draft.value.credential
    draft.value.credential = Object.fromEntries(form.map(field => [field.field, previous[field.field] ?? field.default_value ?? '']))
  } catch { return } finally { if (rev === revision) loading.value = false }
}
function close() {
  ++revision
  editing.value = false
  loading.value = false
  draft.value = blank()
}
async function submit() {
  if (saving.value || loading.value || !fields.value.length) return
  saving.value = true
  try {
    const model = await saveModel(draft.value)
    models.value = [model, ...models.value.filter(item => item.id !== model.id)]
    close()
    message.success(model.status === 'DOWNLOAD' ? '已提交模型下载任务' : '模型已保存')
  } catch { return } finally { saving.value = false }
}
async function remove(row: ModelInfo) {
  try {
    await deleteModel(row.id)
    models.value = models.value.filter(item => item.id !== row.id)
    message.success('模型已删除')
  } catch { return }
}
</script>

<template>
  <section class="wk-panel">
    <div class="wk-toolbar">
      <Button type="primary" :disabled="!providers?.length" @click="showProviders = true"><PlusOutlined />添加模型</Button>
      <Input v-model:value="filter" allow-clear placeholder="搜索模型名称" style="width: 208px; margin-left: auto">
        <template #prefix><SearchOutlined /></template>
      </Input>
    </div>
    <Spin :spinning="loading && !editing">
      <Empty v-if="providers?.length === 0" description="尚未初始化模型供应商，请联系管理员。" />
      <Empty v-else-if="!visible.length" :description="filter ? '没有匹配的模型' : '暂无模型，请添加模型'" />
      <div class="model-list">
        <Card v-for="model in visible" :key="model.id" :title="model.name">
          <template #extra>
            <Tag v-if="model.status === 'DOWNLOAD'" color="processing">下载中</Tag>
            <Tag v-else-if="model.status === 'ERROR'" color="error">下载失败</Tag>
            <Tag v-else :color="model.is_active ? 'cyan' : 'default'">{{ model.is_active ? '已启用' : '停用' }}</Tag>
          </template>
          <p class="wk-muted">{{ providerName(model.provider) }}</p>
          <p>{{ model.model_name }}</p>
          <template v-if="model.status === 'DOWNLOAD'">
            <span v-if="!model.meta?.down_model_chunk?.length" class="wk-muted">正在准备模型文件…</span>
            <div v-for="layer in model.meta?.down_model_chunk" :key="layer.digest">
              <small>分层 {{ layer.index + 1 }}</small>
              <Progress :percent="layer.progress" size="small" :status="layer.progress < 100 ? 'active' : 'success'" />
            </div>
          </template>
          <Alert v-else-if="model.status === 'ERROR'" type="error" show-icon
            :message="model.meta?.message || '下载中断，请检查配置后重试。'" />
          <template #actions>
            <Button type="link" :disabled="model.status === 'DOWNLOAD'" @click="openForm(model.provider, model)">
              {{ model.status === 'ERROR' ? '编辑并重试' : '编辑' }}
            </Button>
            <Popconfirm title="确定删除此模型配置？已关联应用的模型需要先解除关联。" @confirm="remove(model)">
              <Button type="link" danger>删除</Button>
            </Popconfirm>
          </template>
        </Card>
      </div>
    </Spin>
    <Modal v-model:open="showProviders" title="选择模型供应商" :footer="null">
      <Space direction="vertical" class="provider-options">
        <Button v-for="provider in providers" :key="provider.provider" block size="large" @click="openForm(provider.provider)">
          {{ provider.name }}
        </Button>
      </Space>
    </Modal>
    <Modal :open="editing" :title="(draft.id ? '编辑模型 · ' : '添加模型 · ') + providerName(draft.provider)"
      :footer="null" :closable="!saving" :keyboard="!saving" :mask-closable="false" destroy-on-close @cancel="close">
      <Spin :spinning="loading">
        <Empty v-if="names?.length === 0" description="暂无可用模型，请等待目录同步或联系管理员。" />
        <Form v-else layout="vertical" :model="draft" @finish="submit">
          <FormItem label="模型名称" name="name" :rules="[{ required: true, whitespace: true, message: '请填写模型名称' }]">
            <Input v-model:value="draft.name" :maxlength="128" placeholder="为这个模型配置命名" />
          </FormItem>
          <FormItem label="模型类型">
            <Select v-model:value="draft.model_type" :options="types.map(t => ({ label: t.key, value: t.value }))" @change="loadBases" />
          </FormItem>
          <FormItem label="基础模型">
            <Select v-model:value="draft.model_name" show-search option-filter-prop="label" :options="baseOptions" @change="loadFields" />
            <Alert v-if="unlistedHint" type="warning" show-icon :message="unlistedHint" />
          </FormItem>
          <FormItem v-for="field in fields" :key="field.field" :label="field.label" :name="['credential', field.field]"
            :rules="[{ required: field.required, whitespace: true, message: '请填写 ' + field.label }]">
            <InputPassword v-if="field.input_type === 'PasswordInput'" v-model:value="draft.credential[field.field]"
              autocomplete="new-password" :placeholder="draft.id ? '保留原值或输入新密钥' : '请输入密钥'" />
            <Input v-else v-model:value="draft.credential[field.field]" :placeholder="field.field === 'api_base' ?
              (field.required ? 'https://资源名.openai.azure.com' : '留空使用管理员配置，仅接受已批准的地址') :
              field.field === 'spark_api_url' ? 'wss://spark-api.xf-yun.com/v3.5/chat' : field.default_value" />
          </FormItem>
          <FormItem label="启用模型"><Switch v-model:checked="draft.is_active" /></FormItem>
          <p v-if="draft.provider === ollama" class="wk-muted">使用管理员配置的 Ollama 服务。尚未安装的模型将在保存后下载，下载完成即可使用。</p>
          <p v-else class="wk-muted">保存新的连接配置时，服务器默认向供应商发送简短测试消息，可能产生少量费用。</p>
          <div class="operations">
            <Button :disabled="saving" @click="close">取消</Button>
            <Button html-type="submit" type="primary" :loading="saving" :disabled="loading || !fields.length">保存</Button>
          </div>
        </Form>
      </Spin>
    </Modal>
  </section>
</template>

<style scoped>
.wk-toolbar { margin-bottom: 24px; }
.model-list { display: grid; gap: 18px; grid-template-columns: repeat(auto-fill,minmax(min(100%,280px),1fr)); }
.provider-options { width: 100%; margin-block: 16px; }
.operations { display: flex; justify-content: flex-end; gap: 10px; }
</style>
