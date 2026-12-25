<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Button, Cascader, Checkbox, Form, FormItem, Input, InputNumber, RadioButton, RadioGroup, Select, Switch, Textarea } from 'ant-design-vue'
import { api } from '@/api/workspace'
import { modelChoices, type ModelChoice, type Resource } from '@/api/application'
import { ancestors, branch, comparisons, globals, kinds, terminal, type CanvasNode, type Graph, type LibraryFunction, type RefPath } from './workflow'
import ModelParameters from './ModelParameters.vue'
import SpeechOptions from './SpeechOptions.vue'
import WorkflowFields from './WorkflowFields.vue'

const props = defineProps<{ appId: string; graph: Graph; node: CanvasNode }>()
const emit = defineEmits<{ removeBranch: [id: string]; snapshot: [] }>()
const kind = computed(() => props.node.data!.kind)
const info = computed(() => props.node.data!.props)
const data = computed(() => info.value.node_data)
const models = ref<ModelChoice[]>([])
const datasets = ref<Resource[]>([])
const library = ref<LibraryFunction[]>([])
const loading = ref(false)
const names = Object.entries(comparisons).map(([value, label]) => ({ value, label }))
const modes = [{ label: '向量检索', value: 'embedding' }, { label: '全文检索', value: 'keywords' }, { label: '混合检索', value: 'blend' }]
const budget = computed(() => data.value.dataset_setting || data.value.reranker_setting)
const variables = computed(() => {
  const ids = ancestors(props.graph, props.node.id)
  const base = props.graph.nodes.find(n => n.id === 'base-node')!.data!.props
  return [
    { label: '全局变量', value: 'global', children: globals(base) },
    ...props.graph.nodes.filter(n => ids.has(n.id)).map(n => ({
      label: n.data!.props.stepName, value: n.id, children: n.data!.props.config.fields || []
    }))
  ]
})
const variableOptions = computed(() => variables.value.flatMap(group => group.children.map(row => ({
  value: '{{' + group.label + '.' + row.value + '}}', label: group.label + ' · ' + row.label
}))))

/** 编辑某个节点时才读取其资源，避免初始化时对每个节点重复请求。 */
async function load() {
  loading.value = true
  const path = '/application/' + props.appId
  try {
    if (kind.value === 'search-dataset-node') datasets.value = await api<Resource[]>(path + '/list_dataset')
    else if (kind.value === 'function-lib-node') library.value = await api<LibraryFunction[]>(path + '/function_lib')
    else if (['ai-chat-node', 'question-node', 'reranker-node'].includes(kind.value)) {
      models.value = await modelChoices(props.appId, kind.value === 'reranker-node' ? 'RERANKER' : 'LLM')
    }
  } catch { /* 资源加载错误已提示，保留原节点 */ }
  finally { loading.value = false }
}
onMounted(load)

/** 参数以字段名匹配同一函数的新版本，避免把旧函数的值转移到其他函数。 */
async function bindFunction(id: string) {
  const old = data.value.function_lib_id === id ? data.value.input_field_list || [] : []
  loading.value = true
  try {
    const fn = await api<LibraryFunction>('/application/' + props.appId + '/function_lib/' + id)
    data.value.function_lib_id = id
    data.value.input_field_list = fn.input_field_list.map(field => {
      // 类型或来源已变化的形参不能复用旧值，其余值按名称保留。
      const previous = old.find(item => item.name === field.name && item.type === field.type && item.source === field.source)
      return { ...field, value: previous?.value ?? (field.source === 'reference' ? [] : '') }
    })
  } catch { /* 保留原函数配置 */ }
  finally { loading.value = false }
}

/** 切换检索方式时同步恢复默认相似度。 */
function changeMode(mode: string) {
  if (data.value.dataset_setting) data.value.dataset_setting.similarity = mode === 'keywords' ? 0 : 0.6
}

/** 增加 IF 和 ELSE 之间的中间分支。 */
function addBranch() {
  emit('snapshot')
  data.value.branch?.splice(-1, 0, branch('ELSE IF'))
}

/** 用端口而非数组位置标记分支，移除时同步清理连线。 */
function removeBranch(index: number) {
  const row = data.value.branch?.[index]
  if (!row) return
  emit('removeBranch', row.id)
  data.value.branch!.splice(index, 1)
}

/** 按源应用的变量表示法追加引用，模板交给后端处理。 */
function insert(value: string) {
  if (kind.value === 'reply-node') data.value.content = (data.value.content || '') + value
  else data.value.prompt = (data.value.prompt || '') + value
}
</script>

<template>
  <Form layout="vertical" :model="data" class="node-editor" @focusin="emit('snapshot')">
    <FormItem label="节点名称">
      <Input v-model:value="info.stepName" :disabled="['base-node','start-node'].includes(kind)" :maxlength="64" />
    </FormItem>
    <template v-if="kind === 'base-node'">
      <FormItem label="应用名称" required><Input v-model:value="data.name" :maxlength="64" /></FormItem>
      <FormItem label="应用描述"><Textarea v-model:value="data.desc" :maxlength="512" /></FormItem>
      <FormItem label="开场白"><Textarea v-model:value="data.prologue" :rows="4" :maxlength="1024" /></FormItem>
      <FormItem v-if="info.user_input_field_list" label="用户输入">
        <WorkflowFields v-model="info.user_input_field_list" />
      </FormItem>
      <FormItem v-if="info.api_input_field_list" label="API 输入">
        <WorkflowFields v-model="info.api_input_field_list" api />
      </FormItem>
      <SpeechOptions :settings="data" :app-id="appId" />
    </template>
    <template v-if="kind === 'start-node'">
      <p>开始节点接收用户问题。可在基本信息中增加用户和 API 输入参数。</p>
      <p v-for="option in variableOptions" :key="option.value">{{ option.label }} <code>{{ option.value }}</code></p>
    </template>
    <template v-if="kind === 'ai-chat-node' || kind === 'question-node'">
      <FormItem label="AI 模型" required>
        <div class="wk-toolbar">
          <Select style="flex:1" :value="data.model_id || undefined" :options="models" :loading="loading"
            placeholder="选择模型" @change="data.model_id = String($event); data.model_params_setting = {}" />
          <ModelParameters v-model="data.model_params_setting" :app-id="appId" :model-id="data.model_id" />
        </div>
      </FormItem>
      <FormItem label="历史聊天记录"><InputNumber v-model:value="data.dialogue_number" :min="0" :max="100" :precision="0" /></FormItem>
      <FormItem label="系统角色"><Textarea v-model:value="data.system" :rows="3" /></FormItem>
      <FormItem label="提示词" required><Textarea v-model:value="data.prompt" placeholder="请输入提示词" :rows="6" /></FormItem>
    </template>
    <template v-if="data.dataset_setting">
      <FormItem label="关联知识库" required>
        <Select v-model:value="data.dataset_id_list" mode="multiple" :loading="loading" placeholder="选择知识库"
          option-filter-prop="label" :options="datasets.map(ds => ({label: ds.name, value: ds.id}))" />
      </FormItem>
      <FormItem label="检索模式">
        <Select v-model:value="data.dataset_setting.search_mode" :options="modes" @change="changeMode(String($event))" />
      </FormItem>
    </template>
    <template v-if="data.reranker_setting">
      <FormItem label="重排模型" required><Select v-model:value="data.reranker_model_id" :options="models" :loading="loading" /></FormItem>
      <FormItem label="召回数据" required>
        <div v-for="(_, i) in data.reranker_reference_list" :key="i" class="wk-toolbar">
          <Cascader v-model:value="data.reranker_reference_list![i]" :options="variables" style="flex:1" placeholder="选择上游结果" />
          <Button type="text" danger @click="data.reranker_reference_list?.splice(i,1)">移除</Button>
        </div>
        <Button type="link" @click="data.reranker_reference_list?.push([])">添加引用</Button>
      </FormItem>
    </template>
    <template v-if="budget">
      <FormItem label="用户问题" required><Cascader v-model:value="data.question_reference_address" :options="variables" /></FormItem>
      <div class="wk-toolbar">
        <FormItem label="相似度">
          <InputNumber v-model:value="budget.similarity" :min="0" :max="data.dataset_setting?.search_mode === 'blend' ? 2 : 1" :step="0.05" />
        </FormItem>
        <FormItem label="引用分段数"><InputNumber v-model:value="budget.top_n" :min="1" :max="100" :precision="0" /></FormItem>
        <FormItem label="引用字符上限"><InputNumber v-model:value="budget.max_paragraph_char_number" :min="500" :max="10000" :step="500" /></FormItem>
      </div>
    </template>
    <template v-if="kind === 'reply-node'">
      <FormItem label="回复方式">
        <RadioGroup v-model:value="data.reply_type">
          <RadioButton value="content">自定义</RadioButton><RadioButton value="referencing">引用变量</RadioButton>
        </RadioGroup>
      </FormItem>
      <FormItem label="回复内容" required>
        <Textarea v-if="data.reply_type === 'content'" v-model:value="data.content" :rows="6" placeholder="请输入回复内容" />
        <Cascader v-else v-model:value="data.fields" :options="variables" placeholder="选择引用变量" />
      </FormItem>
    </template>
    <FormItem v-if="kind === 'ai-chat-node' || kind === 'question-node' || data.reply_type === 'content'">
      <Select :value="undefined" show-search option-filter-prop="label" placeholder="插入变量" :options="variableOptions" @select="insert(String($event))" />
    </FormItem>
    <template v-if="kind === 'condition-node'">
      <div v-for="(item, index) in data.branch" :key="item.id" class="block">
        <div class="wk-between">
          <strong>{{ item.type }}</strong>
          <RadioGroup v-if="item.type !== 'ELSE'" v-model:value="item.condition" size="small">
            <RadioButton value="and">全部满足</RadioButton><RadioButton value="or">任一满足</RadioButton>
          </RadioGroup>
          <Button v-if="item.type === 'ELSE IF'" type="text" danger @click="removeBranch(index)">删除分支</Button>
        </div>
        <template v-if="item.type !== 'ELSE'">
          <div v-for="(rule, i) in item.conditions" :key="i" class="rule">
            <Cascader v-model:value="rule.field" :options="variables" placeholder="选择变量" />
            <Select v-model:value="rule.compare" :options="names" />
            <Input v-if="!['is_null','is_not_null'].includes(rule.compare)" v-model:value="rule.value" placeholder="比较值" />
            <Button v-if="item.conditions.length > 1" danger type="text" @click="item.conditions.splice(i,1)">删除</Button>
          </div>
          <Button type="link" @click="item.conditions.push({ field: [], compare: 'eq', value: '' })">添加条件</Button>
        </template>
        <p v-else class="wk-muted">以上分支均不匹配时执行。</p>
      </div>
      <Button block type="dashed" @click="addBranch">添加分支</Button>
    </template>
    <template v-if="kind === 'function-node' || kind === 'function-lib-node'">
      <FormItem v-if="kind === 'function-lib-node'" label="函数库" required>
        <Select :value="data.function_lib_id || undefined" :loading="loading" :disabled="loading" placeholder="选择函数"
          :options="library.map(f => ({label: f.name, value: f.id, disabled: f.is_active === false}))" @change="bindFunction(String($event))" />
        <Button v-if="data.function_lib_id" type="link" @click="bindFunction(data.function_lib_id)">同步函数参数</Button>
      </FormItem>
      <FormItem label="输入参数">
        <div v-for="(arg, i) in data.input_field_list" :key="i" class="block">
          <div v-if="kind === 'function-node'" class="wk-toolbar">
            <Input v-model:value="arg.name" style="flex:1" placeholder="参数名" />
            <Select v-model:value="arg.type" style="width:100px" :options="['string','int','float','array','dict'].map(value => ({ value }))" />
            <Button danger type="text" @click="data.input_field_list?.splice(i,1)">删除</Button>
          </div>
          <strong v-else>{{ arg.name }} · {{ arg.type }}</strong>
          <div class="wk-toolbar">
            <RadioGroup v-if="kind === 'function-node'" v-model:value="arg.source" size="small" @change="arg.value = arg.source === 'custom' ? '' : []">
              <RadioButton value="custom">自定义</RadioButton><RadioButton value="reference">引用变量</RadioButton>
            </RadioGroup>
            <small v-else>{{ arg.source === 'reference' ? '引用变量' : '自定义' }} · {{ arg.is_required ? '必填' : '选填' }}</small>
            <Checkbox v-if="kind === 'function-node'" v-model:checked="arg.is_required">必填</Checkbox>
          </div>
          <Cascader v-if="arg.source === 'reference'" :value="arg.value as RefPath" :options="variables" @update:value="arg.value = $event as RefPath" />
          <Input v-else :value="String(arg.value ?? '')" placeholder="参数值" @update:value="arg.value = $event" />
        </div>
        <Button v-if="kind === 'function-node'" block type="dashed"
          @click="data.input_field_list?.push({ name: '', type: 'string', source: 'custom', is_required: true, value: '' })">添加参数</Button>
      </FormItem>
      <FormItem v-if="kind === 'function-node'" label="函数代码" required>
        <Textarea v-model:value="data.code" class="code" :rows="9" spellcheck="false" />
        <small>支持单个 Python 函数与纯数据处理表达式。不能导入模块、访问网络或系统资源。</small>
      </FormItem>
    </template>
    <FormItem v-if="terminal.includes(kind)" label="将结果作为回答输出"><Switch v-model:checked="data.is_result" /></FormItem>
    <div class="wk-muted">{{ kinds[kind] }}输出</div>
    <div v-for="f in info.config.fields" :key="f.value" class="wk-between"><span>{{ f.label }}</span><code>{{ f.value }}</code></div>
  </Form>
</template>

<style scoped>
.node-editor :deep(.ant-form-item) { margin-bottom: 14px }
.node-editor :deep(.ant-select) { min-width: 0 }
.block { display: grid; gap: 10px; padding: 12px; margin-bottom: 10px; background: #f4f8fa; border-radius: 10px }
.rule { display: grid; gap: 6px }
.code { font-family: Consolas, monospace }
code { font-size: 12px; overflow-wrap: anywhere }
</style>
