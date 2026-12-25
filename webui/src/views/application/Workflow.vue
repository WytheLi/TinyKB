<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute } from 'vue-router'
import { Background } from '@vue-flow/background'
import { Controls } from '@vue-flow/controls'
import { MiniMap } from '@vue-flow/minimap'
import { Handle, Position, VueFlow, useVueFlow, type Connection } from '@vue-flow/core'
import { Button, Drawer, Empty, Input, Modal, Spin, Switch, Tooltip, message } from 'ant-design-vue'
import {
  ApartmentOutlined, ArrowLeftOutlined, BranchesOutlined, CodeOutlined, CopyOutlined, DatabaseOutlined, DeleteOutlined,
  FieldTimeOutlined, FunctionOutlined, HistoryOutlined, MessageOutlined, PlayCircleOutlined, PlusOutlined,
  RedoOutlined, RobotOutlined, SearchOutlined, SettingOutlined, UndoOutlined,
  AudioOutlined, FileTextOutlined, FormOutlined, PictureOutlined, SoundOutlined, ApiOutlined,
  AppstoreOutlined, EditOutlined, EyeOutlined, PartitionOutlined
} from '@ant-design/icons-vue'
import { api } from '@/api/workspace'
import { useJob, type AppInput, type Application } from '@/api/application'
import ChatPanel from '@/components/workspace/ChatPanel.vue'
import NodeEditor from './NodeEditor.vue'
import { ancestors, clone, createNode, kinds, loadGraph, palette, serialize, uid, validateGraph, type Flow, type Graph, type Kind, type Step } from './workflow'
import '@vue-flow/core/dist/style.css'
import '@vue-flow/core/dist/theme-default.css'
import '@vue-flow/controls/dist/style.css'
import '@vue-flow/minimap/dist/style.css'
import '@/workspace.css'

interface Version { id: string; name: string; update_time: string; create_time: string; publish_user_name?: string }
const icons = {
  'base-node': SettingOutlined, 'start-node': PlayCircleOutlined, 'ai-chat-node': RobotOutlined,
  'search-dataset-node': DatabaseOutlined, 'question-node': SearchOutlined, 'condition-node': BranchesOutlined,
  'reranker-node': ApartmentOutlined, 'reply-node': MessageOutlined, 'function-node': CodeOutlined, 'function-lib-node': FunctionOutlined,
  'form-node': FormOutlined, 'variable-assign-node': EditOutlined, 'application-node': AppstoreOutlined,
  'image-understand-node': EyeOutlined, 'image-generate-node': PictureOutlined, 'document-extract-node': FileTextOutlined,
  'speech-to-text-node': AudioOutlined, 'text-to-speech-node': SoundOutlined, 'mcp-node': ApiOutlined
}
const id = String(useRoute().params.id)
const path = '/application/' + id
const store = useVueFlow({ id: 'editor' })
const graph = reactive<Graph>({ nodes: [], edges: [] })
const selection = ref('')
const edgeId = ref('')
const selected = computed(() => graph.nodes.find(n => n.id === selection.value))
const base = computed(() => graph.nodes.find(n => n.id === 'base-node')?.data?.props)
const app = ref<Application>()
const preview = ref<Partial<AppInput>>()
const previewOpen = ref(false)
const versions = ref<Version[]>([])
const historyOpen = ref(false)
const historyId = ref('')
const historyGraph = ref<Graph>()
const rename = ref<Version>()
const auto = ref(localStorage.getItem('tinykb.workflow.auto') === 'true')
watch(auto, value => localStorage.setItem('tinykb.workflow.auto', String(value)))
const previous = ref<Flow[]>([])
const forward = ref<Flow[]>([])
const { busy, run } = useJob()
const persisted = ref('')
// 查看历史时仍用暂存的草稿判断是否有未保存的编辑。
const dirty = computed(() => !!app.value && JSON.stringify(serialize(historyGraph.value ?? graph)) !== persisted.value)
const port = ref('')
const filter = ref('')
const filteredPalette = computed(() => palette.filter(kind => (kinds[kind] + kind).toLowerCase().includes(filter.value.toLowerCase())))
let autoTimer: number
let dragging: Kind | undefined
let copied: Step | undefined

/** 从图快照载入草稿或历史版本，保留画布外部的应用信息。 */
function replaceGraph(next: Graph) {
  selection.value = edgeId.value = port.value = ''
  graph.nodes = next.nodes
  graph.edges = next.edges
  void nextTick(() => store.fitView({ padding: 0.25, maxZoom: 1 }))
}

/** 编辑前按操作记录快照，避免输入每个字符都创建一次撤销记录。 */
function snapshot() {
  if (historyId.value || !base.value) return
  const current = serialize(graph)
  if (JSON.stringify(previous.value.at(-1)) === JSON.stringify(current)) return
  previous.value = [...previous.value.slice(-39), current]
  forward.value = []
}

/** 撤销和恢复均使用服务端可保存的图数据，避免残留组件内部状态。 */
function travel(redo: boolean) {
  if (historyId.value) return
  const source = redo ? forward : previous
  const target = redo ? previous : forward
  const next = source.value.pop()
  if (!next) return
  target.value.push(serialize(graph))
  replaceGraph(loadGraph({ work_flow: next }))
}

/** 固定节点不可删除，节点连线由编辑器统一清理。 */
function remove() {
  if (historyId.value || (!edgeId.value && !selected.value?.deletable)) return
  snapshot()
  if (edgeId.value) graph.edges = graph.edges.filter(edge => edge.id !== edgeId.value)
  else {
    graph.nodes = graph.nodes.filter(n => n.id !== selection.value)
    graph.edges = graph.edges.filter(edge => edge.target !== selection.value && edge.source !== selection.value)
  }
  select('')
}

/** 入边不能指向起点，限制回路、重复连接与分支端口错配。 */
function connect(link: Connection, remember = true) {
  const { source, target, sourceHandle, targetHandle } = link
  if (!source || !target || historyId.value || source === 'base-node' || ['start-node', 'base-node'].includes(target)) return
  if (source === target || ancestors(graph, source).has(target)) {
    message.warning('工作流不能形成回环')
    return
  }
  if (graph.edges.some(e => e.source === source && e.target === target && e.sourceHandle === sourceHandle)) return
  if (remember) snapshot()
  graph.edges.push({ id: uid(), source, target, sourceHandle, targetHandle })
  port.value = ''
}

/** 首次点击输出端口后，新增节点或点击目标节点也可以完成连线。 */
function select(nodeId: string) {
  if (port.value && nodeId && selection.value !== nodeId) {
    connect({ source: selection.value, target: nodeId, sourceHandle: port.value, targetHandle: nodeId + '_left' })
  }
  selection.value = nodeId
  edgeId.value = port.value = ''
}

/** 聚焦特定分支的输出，下一次添加节点时连接到此处。 */
function startLink(source: string, handle: string) {
  if (historyId.value) return
  selection.value = source
  edgeId.value = ''
  port.value = handle
}

/** 保留 IF/ELSE 的独立输出端口。 */
function ports(nodeId: string, step: Step) {
  const branches = step.props.node_data.branch
  if (branches) return branches.map(b => ({ id: nodeId + '_' + b.id + '_right', label: b.type }))
  return [{ id: nodeId + '_right', label: '下一步' }]
}

/** 删除分支时只删除属于这个端口的边。 */
function removeBranch(branchId: string) {
  snapshot()
  graph.edges = graph.edges.filter(e => e.sourceHandle !== selection.value + '_' + branchId + '_right')
  port.value = ''
}

/** 从左到右按依赖层级排布，孤立节点和基本信息也保留在画布中。 */
function arrange() {
  snapshot()
  const remaining = new Set(graph.nodes.map(n => n.id))
  let column = 0
  while (remaining.size) {
    const ready = graph.nodes.filter(n => remaining.has(n.id) && !graph.edges.some(e => e.target === n.id && remaining.has(e.source)))
    if (!ready.length) break
    let y = 40
    for (const n of ready) {
      n.position = { x: 40 + column * 335, y }
      y += 160 + Math.max(0, (n.data?.props.node_data.branch?.length || 1) - 1) * 32
      remaining.delete(n.id)
    }
    column++
  }
  void nextTick(() => store.fitView({ padding: 0.2, maxZoom: 1 }))
}

/** 单击节点库时默认接到当前节点，拖放时按鼠标在画布上的真实位置创建。 */
function add(kind: Kind, position?: { x: number; y: number }, duplicate?: Step) {
  if (historyId.value || !app.value) return
  snapshot()
  const source = selected.value && selection.value !== 'base-node'
    ? selected.value : graph.nodes.find(n => n.id === 'start-node')!
  const outputs = ports(source.id, source.data!)
  const handle = port.value || outputs.find(o => !graph.edges.some(e => e.sourceHandle === o.id))?.id || outputs[0].id
  const x = position?.x ?? source.position.x + 342
  let y = position?.y ?? source.position.y
  while (graph.nodes.some(n => Math.abs(x - n.position.x) < 255 && Math.abs(y - n.position.y) < 125)) y += 160
  const node = createNode(kind, x, y)
  if (duplicate) node.data = clone(duplicate)
  const label = node.data!.props.stepName
  let index = 2
  while (graph.nodes.some(n => n.data?.props.stepName === node.data?.props.stepName)) node.data!.props.stepName = label + ' ' + index++
  if (!duplicate && kind === 'ai-chat-node' && source.data?.kind === 'search-dataset-node') {
    node.data!.props.node_data.prompt = '参考资料：{{' + source.data.props.stepName + '.data}}\n请据此回答：{{开始.question}}'
  }
  graph.nodes.push(node)
  if (!position && !duplicate) connect({ source: source.id, target: node.id, sourceHandle: handle, targetHandle: node.id + '_left' }, false)
  port.value = ''
  select(node.id)
  if (!position) void nextTick(() => store.fitView({ padding: 0.22, maxZoom: 1 }))
}

/** 将页面坐标转换为当前平移、缩放后的画布坐标。 */
function drop(event: DragEvent) {
  if (dragging) add(dragging, store.screenToFlowCoordinate({ x: event.clientX, y: event.clientY }))
  dragging = undefined
}

/** 保存对应时间点的副本。请求期间的编辑保留为新改动，不误标记为已保存。 */
function save(publish = false, silent = false) {
  if (!app.value || historyId.value || busy.value) return
  const error = publish && validateGraph(graph)
  if (error) { message.warning(error); return }
  const work_flow = serialize(graph)
  void run(async () => {
    await api(path + (publish ? '/publish' : ''), 'PUT', { work_flow })
    persisted.value = JSON.stringify(work_flow)
    if (!silent) message.success(publish ? '发布成功' : '草稿已保存')
  })
}

/** 仅预览当前编辑快照，调试问答不会保存到公开会话。 */
function debug() {
  const error = validateGraph(graph)
  if (error) { message.warning(error); return }
  const info = base.value!
  preview.value = {
    name: info.node_data.name, prologue: info.node_data.prologue, type: 'WORK_FLOW', work_flow: serialize(graph),
    icon: app.value?.icon, tts_model_enable: info.node_data.tts_model_enable, tts_type: info.node_data.tts_type,
    stt_model_enable: info.node_data.stt_model_enable,
    file_upload_enable: info.node_data.file_upload_enable, file_upload_setting: info.node_data.file_upload_setting,
    stt_autosend: info.node_data.stt_autosend, tts_autoplay: info.node_data.tts_autoplay,
    user_input_field_list: info.user_input_field_list, api_input_field_list: info.api_input_field_list
  }
  previewOpen.value = true
}

/** 版本列表与编辑中的草稿分开管理。 */
function showVersions() {
  void run(async () => {
    versions.value = await api<Version[]>(path + '/work_flow_version')
    historyOpen.value = true
  })
}

/** 历史版本以只读画布展示，返回时恢复未保存的草稿。 */
function inspectVersion(version: Version) {
  void run(async () => {
    const result = await api<Application>(path + '/work_flow_version/' + version.id)
    if (!historyId.value) historyGraph.value = loadGraph({ work_flow: serialize(graph) })
    historyId.value = version.id
    replaceGraph(loadGraph(result))
    historyOpen.value = false
  })
}

/** 恢复历史先写入本地草稿，可继续编辑并手动发布。 */
function leaveHistory(restore: boolean) {
  historyId.value = ''
  if (!restore && historyGraph.value) replaceGraph(historyGraph.value)
  if (restore && historyGraph.value) {
    previous.value.push(serialize(historyGraph.value))
    forward.value = []
  }
  selection.value = edgeId.value = ''
  historyGraph.value = undefined
}

/** 修改备注不改变对应版本的历史内容。 */
function updateName() {
  const target = rename.value
  if (!target?.name.trim()) return
  void run(async () => {
    await api(path + '/work_flow_version/' + target.id, 'PUT', { name: target.name.trim() })
    const row = versions.value.find(v => v.id === target.id)
    if (row) row.name = target.name.trim()
    rename.value = undefined
  })
}

/** 键盘操作避开输入框及对话框，支持桌面常用快捷键。 */
function keydown(event: KeyboardEvent) {
  if (historyId.value || previewOpen.value || historyOpen.value || !app.value) return
  if ((event.target as HTMLElement)?.closest('input,textarea,[contenteditable=true],.ant-modal')) return
  const key = event.key.toLowerCase()
  if (key === 'delete' || key === 'backspace') { event.preventDefault(); remove(); return }
  if (!event.ctrlKey && !event.metaKey) return
  if (key === 's') save()
  else if (key === 'z' || key === 'y') travel(key === 'y' || event.shiftKey)
  else if (key === 'c' && selected.value?.deletable) copied = clone(selected.value.data!)
  else if (key === 'v' && copied) add(copied.kind, undefined, copied)
  else return
  event.preventDefault()
}

/** 关闭标签页前仅对实际未保存的改动发出提醒。 */
function confirmLeave(event: BeforeUnloadEvent) {
  if (dirty.value) event.preventDefault()
}
onBeforeRouteLeave(() => !dirty.value || window.confirm('当前草稿尚未保存，确认离开？'))
onMounted(() => {
  void run(async () => {
    const result = await api<Application>(path)
    replaceGraph(loadGraph(result))
    persisted.value = JSON.stringify(serialize(graph))
    app.value = result
  })
  autoTimer = window.setInterval(() => { if (auto.value && dirty.value) save(false, true) }, 15000)
  window.addEventListener('keydown', keydown)
  window.addEventListener('beforeunload', confirmLeave)
})
onBeforeUnmount(() => {
  window.clearInterval(autoTimer)
  window.removeEventListener('keydown', keydown)
  window.removeEventListener('beforeunload', confirmLeave)
})
</script>

<template>
  <main class="workflow">
    <header>
      <RouterLink :to="path + '/overview'" title="返回概览"><ArrowLeftOutlined /></RouterLink>
      <strong>{{ base?.node_data.name || app?.name || '工作流' }}</strong>
      <small v-if="historyId">历史版本 · 只读</small>
      <small v-else-if="app">{{ dirty ? '有未保存的修改' : '已保存' }}</small>
      <div class="grow"></div>
      <template v-if="!historyId">
        <Tooltip title="每 15 秒保存一次有改动的草稿"><label>自动保存 <Switch size="small" v-model:checked="auto" @change="auto && save(false,true)" /></label></Tooltip>
        <Button :disabled="!previous.length" title="撤销" @click="travel(false)"><UndoOutlined /></Button>
        <Button :disabled="!forward.length" title="恢复" @click="travel(true)"><RedoOutlined /></Button>
        <Button :disabled="!app" title="自动布局" @click="arrange"><PartitionOutlined /></Button>
        <Button :disabled="!app || busy" @click="save()">保存草稿</Button>
      </template>
      <template v-else>
        <Button @click="leaveHistory(false)">返回草稿</Button>
        <Button type="primary" @click="leaveHistory(true)">恢复版本</Button>
      </template>
      <Button :disabled="busy" @click="showVersions"><HistoryOutlined /> 发布历史</Button>
      <Button :disabled="!app" @click="debug"><PlayCircleOutlined /> 调试</Button>
      <Button v-if="!historyId" :disabled="!app" type="primary" :loading="busy" @click="save(true)">发布</Button>
    </header>
    <section class="board" :class="{ inspect: selected && !historyId }">
      <aside v-if="!historyId" class="palette">
        <strong>添加节点</strong>
        <Input v-model:value="filter" placeholder="搜索节点" allow-clear />
        <Button v-for="kind in filteredPalette" :key="kind" draggable="true" @dragstart="dragging = kind"
          @dragend="dragging = undefined" @click="add(kind)">
          <component :is="icons[kind]" /> {{ kinds[kind] }}
        </Button>
        <small>拖到画布，或点击接入选中节点。点击输出端口可指定分支。</small>
      </aside>
      <div class="canvas" @dragover.prevent @drop.prevent="drop">
        <VueFlow id="editor" v-model:nodes="graph.nodes" v-model:edges="graph.edges"
          :delete-key-code="null" :nodes-draggable="!historyId" :nodes-connectable="!historyId"
          :min-zoom="0.1" :max-zoom="2" :default-edge-options="{ type: 'smoothstep', style: { stroke: '#6290a3', strokeWidth: 2 } }"
          @connect="connect($event)" @node-drag-start="snapshot" @node-click="select($event.node.id)"
          @edge-click="selection = ''; edgeId = $event.edge.id" @pane-click="select('')">
          <Background :gap="22" :size="1.2" pattern-color="#bfd3d5" />
          <Controls position="bottom-left" :show-interactive="false" />
          <MiniMap pannable zoomable node-color="#659d9b" />
          <template #node-step="{ id: nodeId, data }">
            <div class="node" :class="{ chosen: selection === nodeId }">
              <Handle v-if="!['base-node', 'start-node'].includes(nodeId)" type="target" :id="nodeId + '_left'" :position="Position.Left" />
              <div class="heading"><component :is="icons[(data as Step).kind]" /><b>{{ data.props.stepName }}</b></div>
              <small>{{ kinds[(data as Step).kind] }} {{ data.props.node_data.name || data.props.node_data.content || '' }}</small>
              <template v-if="nodeId !== 'base-node'">
                <div v-for="out in ports(nodeId, data)" :key="out.id" class="out">
                  <button :class="{ pending: port === out.id }" type="button" @click.stop="startLink(nodeId, out.id)">{{ out.label }} <PlusOutlined /></button>
                  <Handle type="source" :id="out.id" :position="Position.Right" :connectable="!historyId" />
                </div>
              </template>
            </div>
          </template>
        </VueFlow>
        <Button v-if="edgeId && !historyId" danger class="delete-edge" @click="remove"><DeleteOutlined /> 删除连线</Button>
        <Spin v-if="!app && busy" class="delete-edge" />
      </div>
      <aside v-if="selected" class="inspector">
        <div class="wk-between">
          <b>节点设置</b>
          <div>
            <Button v-if="selected.deletable && !historyId" type="text" title="复制节点" @click="add(selected.data!.kind, undefined, selected.data)"><CopyOutlined /></Button>
            <Button v-if="selected.deletable && !historyId" type="text" danger title="删除节点" @click="remove"><DeleteOutlined /></Button>
            <Button type="text" @click="select('')">收起</Button>
          </div>
        </div>
        <div :inert="!!historyId">
          <NodeEditor :key="selected.id" :node="selected" :graph="graph" :app-id="id" @snapshot="snapshot" @remove-branch="removeBranch" />
        </div>
      </aside>
    </section>
  </main>
  <Drawer v-model:open="previewOpen" title="调试预览" :width="490" destroy-on-close>
    <ChatPanel v-if="preview" :preview-id="id" :config="preview" />
  </Drawer>
  <Drawer v-model:open="historyOpen" title="发布历史" :width="420">
    <Empty v-if="!versions.length" description="尚未发布" />
    <div v-for="row in versions" :key="row.id" class="version">
      <FieldTimeOutlined />
      <Button type="link" @click="inspectVersion(row)">{{ row.name || new Date(row.update_time || row.create_time).toLocaleString() }}</Button>
      <Button type="text" @click="rename = { ...row }">重命名</Button>
      <small v-if="row.create_time">{{ row.publish_user_name }}　{{ new Date(row.create_time).toLocaleString() }}</small>
    </div>
  </Drawer>
  <Modal :open="!!rename" title="重命名版本" @cancel="rename = undefined" @ok="updateName" :confirm-loading="busy">
    <Input v-if="rename" v-model:value="rename.name" placeholder="版本名称" :maxlength="64" />
  </Modal>
</template>

<style scoped>
.workflow { background:#f5f8fb; height:100dvh; display:grid; grid-template-rows:auto minmax(0,1fr); color:#203d4d }
header,.version { display:flex; align-items:center; gap:10px; flex-wrap:wrap; padding:14px 18px; background:white; border-bottom:1px solid #dde9e8 }
.grow,.canvas { flex:1; min-width:0 }
.board { position:relative; display:flex; min-height:0; overflow:hidden }
.canvas { position:relative }
aside { background:white; overflow-y:auto; padding:16px; border-right:1px solid #dde9e8 }
.palette { width:174px; display:flex; flex-direction:column; gap:10px }
.palette button { text-align:left; flex-shrink:0 }
.inspector { width:min(400px,90vw); border-left:1px solid #dde9e8 }
.node { width:244px; padding:14px 18px; background:white; border:2px solid #dce7ec; border-radius:14px; box-shadow:0 5px 12px #304c6a0c }
.node.chosen { border-color:#147567 }
.heading,.out { display:flex; align-items:center; gap:10px }
.heading { font-size:16px; margin-bottom:8px }
.heading :deep(.anticon) { background:#e5f4f2; color:#137c72; border-radius:9px; padding:8px }
small { color:#627e89; overflow:hidden; display:block; text-overflow:ellipsis; max-width:100%; overflow-wrap:anywhere }
.node small { white-space:nowrap }
.out { position:relative; justify-content:flex-end; margin-top:8px }
.out button { cursor:pointer; border:none; color:#147567; background:#e5f4f2; border-radius:6px; padding:3px 8px }
.out button.pending { background:#147567; color:white }
.node :deep(.vue-flow__handle) { width:13px; height:13px; background:#388a85; border:2px solid white }
.out :deep(.vue-flow__handle) { right:-20px }
.delete-edge { position:absolute; top:16px; left:50%; transform:translateX(-50%); z-index:8 }
@media(max-width:1050px) {
  .inspector { position:absolute; z-index:12; top:0; bottom:0; right:0 }
  .palette { width:146px; padding:8px }
}
</style>
