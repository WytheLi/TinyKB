import type { Edge, Node } from '@vue-flow/core'
import type { AppInput, InputField, ParametersMap, RetrievalSettings } from '@/api/application'

export const kinds = {
  'base-node': '基本信息', 'start-node': '开始', 'ai-chat-node': 'AI 对话', 'question-node': '问题优化',
  'search-dataset-node': '知识库检索', 'reranker-node': '多路召回', 'condition-node': '判断器',
  'reply-node': '指定回复', 'function-lib-node': '函数库', 'function-node': '自定义函数'
} as const
export type Kind = keyof typeof kinds
export type RefPath = string[]
export interface Branch {
  id: string
  type: 'IF' | 'ELSE IF' | 'ELSE'
  condition: 'and' | 'or'
  conditions: { field: RefPath; compare: string; value: string }[]
}
export interface Argument {
  name: string; type: 'string' | 'int' | 'float' | 'array' | 'dict'
  source: 'custom' | 'reference'; value: string | RefPath; is_required: boolean
}
export interface LibraryFunction { id: string; name: string; desc: string; input_field_list: Argument[]; is_active?: boolean }
export interface StepData {
  name?: string; desc?: string; prologue?: string; stt_model_id?: string | null; tts_model_id?: string | null
  tts_type?: 'TTS' | 'BROWSER'; stt_model_enable?: boolean; tts_model_enable?: boolean; tts_model_params_setting?: ParametersMap
  model_id?: string | null; model_params_setting?: ParametersMap; prompt?: string; system?: string; dialogue_number?: number
  dataset_id_list?: string[]; dataset_setting?: Omit<RetrievalSettings, 'no_references_setting'>
  question_reference_address?: RefPath; reranker_model_id?: string; reranker_reference_list?: RefPath[]
  reranker_setting?: Omit<RetrievalSettings, 'no_references_setting' | 'search_mode'>
  branch?: Branch[]; reply_type?: 'content' | 'referencing'; fields?: RefPath; content?: string; is_result?: boolean
  code?: string; function_lib_id?: string; input_field_list?: Argument[]
}
interface Output { value: string; label: string }
export interface Properties {
  stepName: string
  node_data: StepData
  user_input_field_list?: InputField[]
  api_input_field_list?: InputField[]
  config: { fields?: Output[]; globalFields?: Output[] }
}
interface StoredNode { id: string; type: Kind; x: number; y: number; properties: Properties }
interface StoredLink {
  id: string; sourceNodeId: string; targetNodeId: string; sourceAnchorId: string; targetAnchorId: string; type?: string
}
export interface Flow { nodes: StoredNode[]; edges: StoredLink[] }
export interface Step { kind: Kind; props: Properties }
export type CanvasNode = Pick<Node<Step>, 'id' | 'position' | 'type' | 'deletable' | 'data' | 'connectable'>
export type CanvasEdge = Pick<Edge, 'id' | 'source' | 'target' | 'sourceHandle' | 'targetHandle'>
export interface Graph { nodes: CanvasNode[]; edges: CanvasEdge[] }

export const terminal = ['reply-node', 'ai-chat-node', 'function-node', 'function-lib-node']
export const palette = (Object.keys(kinds) as Kind[]).slice(2)
export const comparisons: Record<string, string> = {
  is_null: '为空', is_not_null: '不为空', contain: '包含', not_contain: '不包含', eq: '等于', ne: '不等于',
  ge: '大于等于', gt: '大于', le: '小于等于', lt: '小于',
  len_eq: '长度等于', len_ge: '长度大于等于', len_gt: '长度大于', len_le: '长度小于等于', len_lt: '长度小于'
}
const outputs: Record<Kind, Record<string, string>> = {
  'base-node': {}, 'start-node': { question: '用户问题' },
  'ai-chat-node': { answer: 'AI 回答内容' }, 'question-node': { answer: '问题优化结果' },
  'search-dataset-node': { paragraph_list: '分段列表', is_hit_handling_method_list: '直接回答列表', data: '检索结果', directly_return: '直接回答内容' },
  'condition-node': { branch_name: '分支名称' }, 'reply-node': { answer: '内容' },
  'reranker-node': { result_list: '重排结果列表', result: '重排结果' },
  'function-node': { result: '结果' }, 'function-lib-node': { result: '结果' }
}

/** 非 HTTPS 部署同样可以创建节点，标识只在当前图中用于引用。 */
export function uid() {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 15) | 64
  bytes[8] = (bytes[8] & 63) | 128
  return Array.from(bytes, (n, index) => ([4, 6, 8, 10].includes(index) ? '-' : '') + n.toString(16).padStart(2, '0')).join('')
}

/** 所有节点参数都是 JSON 值，快照不包含 Vue 响应式代理。 */
export function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

/** 固定保留 ELSE 兜底分支，其他分支按数组顺序判定。 */
export function branch(type: Branch['type']): Branch {
  return { id: uid(), type, condition: 'and', conditions: type === 'ELSE' ? [] : [{ field: [], compare: 'is_not_null', value: '' }] }
}

/** 新建节点时初始化与服务端执行器一致的参数。 */
function defaults(kind: Kind): StepData {
  const budget = { top_n: 3, similarity: 0.6, max_paragraph_char_number: 5000 }
  const question = ['start-node', 'question']
  switch (kind) {
    case 'base-node': return { name: '', desc: '', prologue: '', tts_type: 'BROWSER', stt_model_enable: false, tts_model_enable: false }
    case 'start-node': return {}
    case 'question-node':
    case 'ai-chat-node': return {
      model_id: null, dialogue_number: 1, system: '', model_params_setting: {}, is_result: kind === 'ai-chat-node',
      prompt: kind === 'question-node' ? '请结合上下文补全问题，只输出完整的问题：{{开始.question}}' : '{{开始.question}}'
    }
    case 'search-dataset-node': return {
      dataset_id_list: [], dataset_setting: { ...budget, search_mode: 'embedding' }, question_reference_address: question
    }
    case 'reranker-node': return {
      reranker_model_id: '', reranker_reference_list: [[]], question_reference_address: question, reranker_setting: { ...budget, similarity: 0 }
    }
    case 'condition-node': return { branch: [branch('IF'), branch('ELSE')] }
    case 'reply-node': return { reply_type: 'content', content: '', fields: [], is_result: true }
    case 'function-node': return { code: 'def main():\n    return ""', input_field_list: [], is_result: false }
    case 'function-lib-node': return { function_lib_id: '', input_field_list: [], is_result: false }
  }
}

/** 创建画布节点，旧图中固定节点和输入字段缺失时补齐默认值。 */
export function createNode(kind: Kind, x: number, y: number, source?: StoredNode): CanvasNode {
  const root = kind === 'base-node' || kind === 'start-node'
  const properties = source?.properties
  const fields = Object.entries(outputs[kind]).map(([value, label]) => ({ value, label }))
  const props: Properties = {
    ...properties, stepName: properties?.stepName || kinds[kind],
    node_data: { ...defaults(kind), ...properties?.node_data },
    config: { ...properties?.config, fields }
  }
  if (kind === 'base-node') {
    props.user_input_field_list ??= []
    props.api_input_field_list ??= []
  }
  return {
    id: source?.id || (root ? kind : uid()), type: 'step', position: { x, y },
    data: { kind, props }, deletable: !root, connectable: kind !== 'base-node'
  }
}

/** 从后端的画布格式载入，编辑副本与已发布版本相互独立。 */
export function loadGraph(app: Partial<AppInput>): Graph {
  const source = app.work_flow && clone(app.work_flow)
  const nodes = (source?.nodes || []).map(n => createNode(n.type, n.x, n.y, n))
  if (!nodes.some(n => n.id === 'base-node')) {
    const base = createNode('base-node', 40, 30)
    Object.assign(base.data!.props.node_data, { name: app.name, desc: app.desc, prologue: app.prologue })
    nodes.unshift(base)
  }
  if (!nodes.some(n => n.id === 'start-node')) nodes.push(createNode('start-node', 40, 220))
  const edges = (source?.edges || []).map(edge => ({
    id: edge.id || uid(), source: edge.sourceNodeId, target: edge.targetNodeId,
    sourceHandle: edge.sourceAnchorId, targetHandle: edge.targetAnchorId
  }))
  return { nodes, edges }
}

/** 输出全局参数和保留变量，供变量选择和运行时共同使用。 */
export function globals(base: Properties) {
  return [
    { value: 'time', label: '当前时间' }, { value: 'history_context', label: '历史聊天记录' }, { value: 'chat_id', label: '对话 ID' },
    ...[...base.user_input_field_list ?? [], ...base.api_input_field_list ?? []].map(row => ({ value: row.field, label: row.label }))
  ]
}

/** 仅发送可移植的节点和连线，去除画布 DOM、拖拽和选中状态。 */
export function serialize(graph: Graph): Flow {
  const base = graph.nodes.find(node => node.id === 'base-node')!.data!.props
  return {
    nodes: graph.nodes.map(node => {
      const properties = clone(node.data!.props)
      if (node.id === 'start-node') properties.config.globalFields = globals(base)
      return { id: node.id, type: node.data!.kind, x: Math.round(node.position.x), y: Math.round(node.position.y), properties }
    }),
    edges: graph.edges.map(edge => ({
      id: edge.id, type: 'app-edge', sourceNodeId: edge.source, targetNodeId: edge.target,
      sourceAnchorId: edge.sourceHandle || edge.source + '_right', targetAnchorId: edge.targetHandle || edge.target + '_left'
    }))
  }
}

/** 从目标逆向查找上游，既用于变量选择，也用于阻止回环连线。 */
export function ancestors(graph: Graph, target: string) {
  const seen = new Set<string>()
  const stack = [target]
  while (stack.length) {
    const current = stack.pop()
    for (const edge of graph.edges) {
      if (edge.target === current && !seen.has(edge.source)) {
        seen.add(edge.source)
        stack.push(edge.source)
      }
    }
  }
  return seen
}

/** 草稿允许不完整，调试与发布前检查孤立节点、重名和缺失连接。 */
export function validateGraph(graph: Graph): string | undefined {
  const names = new Set<string>()
  if (graph.nodes.length <= 2) return '请从开始节点连接一个回答节点'
  for (const n of graph.nodes) {
    const { kind, props } = n.data!
    const data = props.node_data
    const label = props.stepName.trim()
    if (!label || label === '全局变量' || names.has(label) || /[.{}]/.test(label)) return '节点名称不能为空、重复、包含点和括号或使用保留名称'
    names.add(label)
    if (kind === 'base-node') {
      if (!data.name?.trim()) return '请填写应用名称'
      const fields = globals(props).map(field => field.value)
      if (fields.some(key => !key?.trim() || key === 'start_time') || new Set(fields).size !== fields.length) return '输入变量名不能为空、重复或使用系统保留名称'
      if (props.user_input_field_list?.some(row => row.input_type === 'SingleSelect' && !row.option_list?.some(o => o.value))) return '单选参数至少需要一个选项'
      if (data.stt_model_enable && !data.stt_model_id) return '请选择语音输入模型'
      if (data.tts_model_enable && data.tts_type === 'TTS' && !data.tts_model_id) return '请选择语音播放模型'
      continue
    }
    const up = ancestors(graph, n.id)
    if (up.has(n.id)) return label + ' 存在回环'
    if (kind !== 'start-node' && !up.has('start-node')) return label + ' 未连接到开始节点'
    const outgoing = graph.edges.filter(edge => edge.source === n.id)
    if (!outgoing.length && !terminal.includes(kind)) return label + ' 缺少下游节点'
    if (data.branch?.some(b => !outgoing.some(edge => edge.sourceHandle === n.id + '_' + b.id + '_right'))) return label + ' 有未连接的分支'
    if (data.branch?.some(b => b.conditions.some(c => !c.field?.length))) return label + ' 需要选择条件变量'
    if (['question-node', 'ai-chat-node'].includes(kind) && (!data.model_id || !data.prompt?.trim())) return label + ' 需要模型和提示词'
    if (kind === 'search-dataset-node' && !data.dataset_id_list?.length) return label + ' 需要关联知识库'
    if (kind === 'reranker-node' && !data.reranker_model_id) return label + ' 需要重排模型'
    if (kind === 'reranker-node' && (!data.reranker_reference_list?.length || data.reranker_reference_list.some(row => !row?.length))) return label + ' 需要选择召回数据'
    if ((data.dataset_setting || data.reranker_setting) && !data.question_reference_address?.length) return label + ' 需要选择用户问题'
    if (kind === 'reply-node' && !(data.reply_type === 'content' ? data.content?.trim() : data.fields?.length)) return label + ' 需要回复内容'
    if (kind === 'function-lib-node' && !data.function_lib_id) return label + ' 需要选择函数'
    if (kind === 'function-node' && !data.code?.trim()) return label + ' 需要填写函数代码'
  }
}
