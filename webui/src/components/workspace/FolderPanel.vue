<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Button, Form, FormItem, Input, Modal, Popconfirm, Select, Space, TreeSelect, message } from 'ant-design-vue'
import { FolderOpenOutlined, FolderAddOutlined } from '@ant-design/icons-vue'
import { api } from '@/api/workspace'
import { useWorkspaceLabels } from '@/workspaceLabels'

const labelOf = useWorkspaceLabels()

interface Branch { id: string; name: string; desc?: string; parent_id?: string; children: Branch[] }
interface Tree extends Branch { resources: Record<string, string | null> }
const props = defineProps<{
  source: 'application' | 'knowledge' | 'tool'
  resources: {id?: string; name: string}[]
}>()
const filter = defineModel<string[] | null>({ required: true })
const emit = defineEmits<{ select: [id: string | undefined]; moved: [] }>()
const url = computed(() => '/workspace/default/' + props.source + '/folder')
const tree = ref<Tree>()
const current = ref<string>()
const mode = ref<'新建目录' | '编辑目录' | '移动资源'>()
const saving = ref(false)
const name = ref('')
const description = ref('')
const parent = ref('default')
const selected = ref<string[]>([])
const branches = computed(() => (tree.value?.children || []).flatMap(row => [row, ...row.children]))
const active = computed(() => branches.value.find(row => row.id === current.value))
const options = computed(() => (tree.value ? [{ ...tree.value, name: labelOf('根目录') }] : []))
const movable = computed(() => props.resources.filter(row => row.id && Object.hasOwn(tree.value?.resources ?? {}, row.id))
  .map(row => ({ label: row.name, value: row.id })))
const parents = computed(() => [{ value: 'default', label: labelOf('根目录') }, ...(tree.value?.children || [])
  .filter(row => mode.value === '新建目录' || (row.id !== current.value && !active.value?.children.length))
  .map(row => ({ label: row.name, value: row.id }))])
let revision = 0

/** 更新目录或资源后，保持当前分类并清除已经删除的选中项。 */
async function refresh() {
  const run = ++revision
  try {
    const result = await api<Tree>(url.value)
    if (revision !== run || !result?.resources) return
    tree.value = result
    if (current.value !== 'default' && !active.value) current.value = undefined
  } catch { return }
}
watch(() => [props.source, props.resources], refresh, { immediate: true })
watch([tree, current], () => {
  const id = current.value
  filter.value = !id ? null : Object.entries(tree.value?.resources ?? {})
    .filter(([, folder]) => (folder ?? 'default') === id).map(([pk]) => pk)
})
watch(current, id => emit('select', id))

/** 目录编辑只操作副本，资源列表仅允许移动本人记录。 */
function open(action: NonNullable<typeof mode.value>) {
  mode.value = action
  const entry = action === '编辑目录' ? active.value : undefined
  name.value = entry?.name || ''
  description.value = entry?.desc || ''
  parent.value = entry?.parent_id || (action === '新建目录' && entry === undefined && active.value?.parent_id === 'default' ? active.value.id : 'default')
  selected.value = []
}

async function save(remove = false) {
  if (saving.value) return
  if (!remove && (mode.value === '移动资源' ? !selected.value.length : !name.value.trim())) {
    message.warning(labelOf(mode.value === '移动资源' ? '请选择要移动的资源' : '请填写目录名称'))
    return
  }
  saving.value = true
  try {
    if (remove) {
      await api(url.value + '/' + current.value, 'DELETE')
      current.value = undefined
    } else if (mode.value === '移动资源') {
      await api(url.value, 'PUT', { ids: selected.value, folder_id: parent.value })
      if (current.value === parent.value) emit('moved')
      current.value = parent.value
    } else {
      const edit = mode.value === '编辑目录'
      const row = await api<Branch>(url.value + (edit ? '/' + current.value : ''), edit ? 'PUT' : 'POST',
        { name: name.value, desc: description.value, parent_id: parent.value })
      current.value = row.id
    }
    mode.value = undefined
    await refresh()
    message.success(labelOf('目录已更新'))
  } catch { return } finally { saving.value = false }
}
</script>

<template>
  <Space wrap class="folder-actions">
    <FolderOpenOutlined />
    <TreeSelect v-model:value="current" style="min-width:180px; max-width: 320px" :placeholder="labelOf('全部目录')" allow-clear
      tree-default-expand-all :tree-data="options" :field-names="{label:'name',value:'id',children:'children'}" />
    <Button @click="open('新建目录')"><FolderAddOutlined />{{ labelOf('新建目录') }}</Button>
    <Button v-if="active" @click="open('编辑目录')">{{ labelOf('编辑目录') }}</Button>
    <Popconfirm v-if="active" :title="labelOf('确认删除该空目录？')" @confirm="save(true)"><Button danger>{{ labelOf('删除目录') }}</Button></Popconfirm>
    <Button :disabled="!movable.length" @click="open('移动资源')">{{ labelOf('移动资源') }}</Button>
  </Space>
  <Modal :open="!!mode" :title="labelOf(mode || '')" :confirm-loading="saving" @cancel="mode=undefined" @ok="save()">
    <Form layout="vertical">
      <template v-if="mode === '移动资源'">
        <FormItem :label="labelOf('选择本人资源')" required>
          <Select v-model:value="selected" mode="multiple" :options="movable" option-filter-prop="label" />
        </FormItem>
        <FormItem :label="labelOf('移至')"><TreeSelect v-model:value="parent" :tree-data="options"
          :field-names="{label:'name',value:'id',children:'children'}" tree-default-expand-all /></FormItem>
      </template>
      <template v-else>
        <FormItem :label="labelOf('目录名称')" required><Input v-model:value.trim="name" :maxlength="64" /></FormItem>
        <FormItem :label="labelOf('上级目录')"><Select v-model:value="parent" :options="parents" /></FormItem>
        <FormItem :label="labelOf('描述')"><Input v-model:value.trim="description" :maxlength="200" /></FormItem>
      </template>
    </Form>
  </Modal>
</template>

<style scoped>
.folder-actions { margin: 0 0 16px; color: #42645b }
</style>
