<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Button, Checkbox, Form, FormItem, Input, InputNumber, Modal, Select, Spin, Switch, Tag, Textarea, message } from 'ant-design-vue'
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons-vue'
import { defaultPrompt, defaultRetrieval, useJob, type Application, type AppInput, type Resource } from '@/api/application'
import { modelChoices, type ModelChoice } from '@/api/application'
import ModelParameters from './ModelParameters.vue'
import SpeechOptions from './SpeechOptions.vue'
import FileOptions from './FileOptions.vue'
import SimpleVersions from './SimpleVersions.vue'
import { api } from '@/api/workspace'
import ChatPanel from '@/components/workspace/ChatPanel.vue'
import RetrievalDialog from './RetrievalDialog.vue'

const id = useRoute().params.id as string | undefined
const router = useRouter()
const { run, busy } = useJob()
const form = reactive<AppInput>({
  name: '', desc: '', model_id: null, prologue: '', example: ['', ''],
  type: 'SIMPLE', dataset_id_list: [], multiple_rounds_dialogue: true, dialogue_number: 1, problem_optimization: false,
  model_setting: { prompt: defaultPrompt, system: '', no_references_prompt: '{question}' }, dataset_setting: defaultRetrieval(),
  model_params_setting: {}, problem_optimization_prompt: '根据历史对话补全问题（{question}），只输出一个问题，放在 <data></data> 中。',
  tts_type: 'BROWSER', tts_model_enable: false, stt_model_enable: false
})
const datasets = ref<Resource[]>([])
const modelOptions = ref<ModelChoice[]>([])
// 空选项在组件中为 undefined，后端使用 null 表示只检索知识库。
const selectedModel = computed({
  get: () => form.model_id ?? undefined,
  set: (value: string | undefined) => { form.model_id = value || null; form.model_params_setting = {} }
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
  const [available, options, imageModels] = await Promise.all([
    api<Resource[]>(path), modelChoices(id, 'LLM'), modelChoices(id, 'IMAGE')
  ])
  datasets.value = available
  modelOptions.value = [...options, ...imageModels]
}

/** 不把只读的所有者、创建时间等详情字段回写。 */
function initialize() {
  return run(async () => {
    if (id) {
      const app = await api<Application>('/application/' + id)
      if (app.type === 'WORK_FLOW') { await router.replace('/application/' + id + '/workflow'); return }
      form.name = app.name
      form.desc = app.desc ?? ''
      form.model_id = app.model_id
      form.dialogue_number = app.dialogue_number ?? (app.multiple_rounds_dialogue ? 3 : 0)
      form.multiple_rounds_dialogue = form.dialogue_number > 0
      form.model_setting = { ...form.model_setting, ...app.model_setting }
      form.model_params_setting = app.model_params_setting ?? {}
      form.problem_optimization_prompt = app.problem_optimization_prompt || form.problem_optimization_prompt
      form.file_upload_enable = app.file_upload_enable ?? false
      form.file_upload_setting = app.file_upload_setting ?? {}
      form.tts_autoplay = app.tts_autoplay ?? false
      form.stt_autosend = app.stt_autosend ?? false
      form.tts_model_enable = app.tts_model_enable ?? false
      form.stt_model_enable = app.stt_model_enable ?? false
      form.tts_type = app.tts_type || 'BROWSER'
      form.tts_model_id = app.tts_model_id ?? app.tts_model ?? null
      form.stt_model_id = app.stt_model_id ?? app.stt_model ?? null
      form.tts_model_params_setting = app.tts_model_params_setting || {}
      form.dataset_setting = app.dataset_setting ?? defaultRetrieval()
      form.problem_optimization = app.problem_optimization ?? false
      form.icon = app.icon
      form.prologue = app.prologue ?? ''
      form.dataset_id_list = app.dataset_id_list
      // 默认至少显示两个输入框，编辑时保留接口返回的全部示例。
      form.example = [...(app.example ?? [])]
      while (form.example.length < 2) form.example.push('')
    }
    await loadSources()
    ready.value = true
  })
}

/** 独立编辑选择列表，取消不改变预览中的数据源。 */
function toggleDataset(datasetId: string, check: boolean) {
  selected.value = check ? [...selected.value, datasetId] : selected.value.filter(key => key !== datasetId)
}

/** 保存成功后，创建页回到列表，已有应用继续留在编辑页。 */
function save() {
  if (form.stt_model_enable && !form.stt_model_id) return message.warning('请选择语音识别模型')
  if (form.tts_model_enable && form.tts_type === 'TTS' && !form.tts_model_id) return message.warning('请选择语音合成模型')
  if (form.problem_optimization && !form.problem_optimization_prompt?.trim()) return message.warning('请输入问题优化提示词')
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
    <SimpleVersions v-if="id && ready" :id="id" @restore="Object.assign(form, $event)" />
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
          <Textarea v-model:value="form.desc" placeholder="介绍应用的用途和适用场景" :maxlength="512" :rows="2" show-count />
        </FormItem>
        <FormItem label="选择模型">
          <div class="wk-toolbar">
            <Select v-model:value="selectedModel" style="flex:1;min-width:180px" allow-clear placeholder="不选模型时直接返回知识库原文"
              :options="modelOptions" />
            <Button title="刷新模型和知识库" @click="run(loadSources)"><ReloadOutlined /></Button>
            <ModelParameters v-model="form.model_params_setting" :app-id="id" :model-id="form.model_id" />
            <RouterLink to="/template" target="_blank"><PlusOutlined /> 添加模型</RouterLink>
          </div>
        </FormItem>
        <FormItem label="系统角色">
          <Textarea v-model:value="form.model_setting.system" placeholder="定义助手的角色和回答要求" :rows="2" />
        </FormItem>
        <FormItem label="提示词" :name="['model_setting', 'prompt']"
          :rules="[{ required: true, whitespace: true, message: '请输入提示词' }]">
          <Textarea v-model:value="form.model_setting.prompt" :maxlength="102400" :rows="5" show-count placeholder="请输入提示词" />
          <div class="wk-between">
            <small class="wk-muted">{data} 为检索资料，{question} 为用户问题</small>
            <Button type="link" size="small" @click="form.model_setting.prompt = defaultPrompt">恢复默认</Button>
          </div>
        </FormItem>
        <FormItem label="无引用知识库时的提示词">
          <Textarea v-model:value="form.model_setting.no_references_prompt" placeholder="使用 {question} 引用用户问题" />
        </FormItem>
        <FormItem label="多轮对话">
          <Switch v-model:checked="form.multiple_rounds_dialogue" @change="form.dialogue_number = $event ? 1 : 0" />
          <span v-if="form.multiple_rounds_dialogue"> 保留最近 <InputNumber v-model:value="form.dialogue_number" :min="1" :max="100" :precision="0" /> 轮问答</span>
        </FormItem>
        <FormItem label="问题优化">
          <Switch v-model:checked="form.problem_optimization" /> 由模型结合上下文补全问题后检索
          <Textarea v-if="form.problem_optimization" v-model:value="form.problem_optimization_prompt" :rows="3" placeholder="请输入问题优化提示词" />
        </FormItem>
        <FormItem label="思考过程">
          <div class="wk-toolbar">
            <Switch v-model:checked="form.model_setting.reasoning_content_enable" aria-label="展示思考过程" />
            <span>展示思考过程</span>
          </div>
          <div v-if="form.model_setting.reasoning_content_enable" class="wk-toolbar" style="margin-top: 8px">
            <Input v-model:value="form.model_setting.reasoning_content_start" placeholder="开始标记 <think>" :maxlength="64" style="width:45%" />
            <Input v-model:value="form.model_setting.reasoning_content_end" placeholder="结束标记 </think>" :maxlength="64" style="width:45%" />
          </div>
        </FormItem>
        <FormItem label="关联知识库">
          <div class="wk-toolbar">
            <Tag v-for="row in selectedRows" :key="row.id" closable color="cyan"
              @close="form.dataset_id_list = form.dataset_id_list.filter(key => key !== row.id)">{{ row.name }}</Tag>
            <Button type="dashed" @click="selected = [...form.dataset_id_list]; choosing = true; filter = ''">
              <PlusOutlined /> 添加关联知识库
            </Button>
            <RetrievalDialog v-model="form.dataset_setting" />
          </div>
        </FormItem>
        <FormItem label="开场白">
          <Textarea v-model:value="form.prologue" placeholder="开始对话时的欢迎语" :maxlength="40960" :rows="4" />
          <small class="wk-muted">支持 Markdown。以「- 」开头的一行会成为可点击的提问。</small>
        </FormItem>
        <FileOptions :config="form" />
        <SpeechOptions :settings="form" :app-id="id" />
        <FormItem label="示例">
          <div class="wk-stack">
            <Input v-for="(_, index) in form.example" :key="index" v-model:value="form.example[index]" :maxlength="256" :placeholder="'用户提问示例 ' + (index + 1)" />
          </div>
        </FormItem>
        <div class="wk-toolbar">
          <Button type="primary" html-type="submit" :aria-label="id ? '保存' : '创建'" :disabled="!ready" :loading="busy">{{ id ? '保存并发布' : '创建' }}</Button>
          <Button v-if="!id" @click="router.push('/application')">取消</Button>
        </div>
      </Form>
      <section class="wk-panel preview">
        <h3>调试预览</h3>
        <ChatPanel :config="form" :preview-id="id" />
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
