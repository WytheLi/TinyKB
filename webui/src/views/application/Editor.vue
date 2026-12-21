<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Button, Checkbox, Form, FormItem, Input, Modal, Select, Spin, Switch, Tag, Textarea, message } from 'ant-design-vue'
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons-vue'
import { useJob, type Application, type AppInput, type Resource } from '@/api/application'
import { listModels, type ModelInfo } from '@/api/settings'
import { api } from '@/api/workspace'
import ChatPanel from '@/components/workspace/ChatPanel.vue'

const id = useRoute().params.id as string | undefined
const router = useRouter()
const { run, busy } = useJob()
const form = reactive<AppInput>({
  name: '', desc: '', model_id: null, prologue: '', example: ['', ''],
  dataset_id_list: [], multiple_rounds_dialogue: false
})
const datasets = ref<Resource[]>([])
const models = ref<ModelInfo[]>([])
// 空选项在组件中为 undefined，后端使用 null 表示只检索知识库。
const selectedModel = computed({
  get: () => form.model_id ?? undefined,
  set: (value: string | undefined) => { form.model_id = value || null }
})
const selected = ref<string[]>([])
const choosing = ref(false)
const ready = ref(false)
const filter = ref('')
const filtered = computed(() => datasets.value.filter(row => row.name.includes(filter.value)))
const selectedRows = computed(() => datasets.value.filter(row => form.dataset_id_list.includes(row.id)))

/** 编辑已有应用时仅展示当前用户和应用所有者均可使用的知识库。 */
async function loadSources() {
  const path = id ? '/application/' + id + '/list_dataset' : '/dataset'
  const [available, options] = await Promise.all([api<Resource[]>(path), listModels()])
  datasets.value = available
  models.value = options.filter(model => model.is_active)
}

/** 不把只读的所有者、创建时间等详情字段回写。 */
function initialize() {
  return run(async () => {
    await loadSources()
    if (id) {
      const app = await api<Application>('/application/' + id)
      form.name = app.name
      form.desc = app.desc ?? ''
      form.model_id = app.model_id
      form.multiple_rounds_dialogue = app.multiple_rounds_dialogue
      form.prologue = app.prologue ?? ''
      form.dataset_id_list = app.dataset_id_list
      // 默认至少显示两个输入框，编辑时保留接口返回的全部示例。
      form.example = [...(app.example ?? [])]
      while (form.example.length < 2) form.example.push('')
    }
    ready.value = true
  })
}

/** 独立编辑选择列表，取消不改变预览中的数据源。 */
function toggleDataset(datasetId: string, check: boolean) {
  selected.value = check ? [...selected.value, datasetId] : selected.value.filter(key => key !== datasetId)
}

/** 保存成功后，创建页回到列表，已有应用继续留在编辑页。 */
function save() {
  return run(async () => {
    const body = { ...form, model_id: form.model_id || null, example: form.example.map(value => value.trim()).filter(Boolean) }
    await api(id ? '/application/' + id : '/application', id ? 'PUT' : 'POST', body)
    message.success(id ? '保存成功' : '创建成功')
    if (!id) await router.push('/application')
  })
}
onMounted(initialize)
</script>

<template>
  <div class="wk-between">
    <h1>{{ id ? '应用设置' : '创建应用' }}</h1>
    <Button v-if="!ready && !busy" @click="initialize">重新加载</Button>
  </div>
  <Spin :spinning="busy && !ready">
    <div class="wk-split">
      <Form class="wk-panel" layout="vertical" :model="form" @finish="save">
        <h3>应用信息</h3>
        <FormItem name="name" label="应用名称" :rules="[{ required: true, whitespace: true, message: '请输入应用名称' }]">
          <Input v-model:value="form.name" placeholder="请输入应用名称" :maxlength="128" show-count />
        </FormItem>
        <FormItem label="应用描述">
          <Textarea v-model:value="form.desc" placeholder="介绍应用的用途和适用场景" :maxlength="128" :rows="2" show-count />
        </FormItem>
        <FormItem label="选择模型">
          <div class="wk-toolbar">
            <Select v-model:value="selectedModel" style="flex:1;min-width:180px" allow-clear placeholder="不选模型时直接返回知识库原文"
              :options="models.map(m => ({ value: m.id, label: m.provider + ' · ' + m.name }))" />
            <Button title="刷新模型和知识库" @click="run(loadSources)"><ReloadOutlined /></Button>
            <RouterLink to="/template" target="_blank"><PlusOutlined /> 添加模型</RouterLink>
          </div>
        </FormItem>
        <FormItem label="多轮对话"><Switch v-model:checked="form.multiple_rounds_dialogue" /></FormItem>
        <FormItem label="关联知识库">
          <div class="wk-toolbar">
            <Tag v-for="row in selectedRows" :key="row.id" closable color="cyan"
              @close="form.dataset_id_list = form.dataset_id_list.filter(key => key !== row.id)">{{ row.name }}</Tag>
            <Button type="dashed" @click="selected = [...form.dataset_id_list]; choosing = true; filter = ''">
              <PlusOutlined /> 添加关联知识库
            </Button>
          </div>
        </FormItem>
        <FormItem label="开场白"><Textarea v-model:value="form.prologue" placeholder="开始对话时的欢迎语" :maxlength="1024" /></FormItem>
        <FormItem label="示例">
          <div class="wk-stack">
            <Input v-for="(_, index) in form.example" :key="index" v-model:value="form.example[index]" :maxlength="256" :placeholder="'用户提问示例 ' + (index + 1)" />
          </div>
        </FormItem>
        <div class="wk-toolbar">
          <Button type="primary" html-type="submit" :disabled="!ready" :loading="busy">{{ id ? '保存' : '创建' }}</Button>
          <Button v-if="!id" @click="router.push('/application')">取消</Button>
        </div>
      </Form>
      <section class="wk-panel preview">
        <h3>调试预览</h3>
        <ChatPanel :config="form" />
      </section>
    </div>
  </Spin>
  <Modal v-model:open="choosing" title="添加关联知识库" @ok="form.dataset_id_list = selected; choosing = false">
    <div class="wk-stack">
      <div class="wk-toolbar">
        <Input v-model:value="filter" style="flex:1" placeholder="搜索知识库" allow-clear />
        <Button :loading="busy" @click="run(loadSources)">刷新</Button>
      </div>
      <div v-for="item in filtered" :key="item.id">
        <Checkbox :checked="selected.includes(item.id)" @change="toggleDataset(item.id, $event.target.checked)">{{ item.name }}</Checkbox>
      </div>
      <span v-if="!filtered.length" class="wk-muted">暂无可选知识库</span>
    </div>
  </Modal>
</template>

<style scoped>
.preview { position: sticky; top: 18px; height: clamp(530px, 78vh, 970px); display: grid; grid-template-rows: auto minmax(0,1fr) }
</style>
