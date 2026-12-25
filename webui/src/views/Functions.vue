<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { Button, Drawer, Empty, Form, FormItem, Input, InputSearch, Popconfirm, RadioButton, RadioGroup, Select, Space, Switch, Table, Tag, Textarea, message } from 'ant-design-vue'
import { PlusOutlined, PlayCircleOutlined, DeleteOutlined } from '@ant-design/icons-vue'
import { api, type Page } from '@/api/workspace'
import { useUserStore } from '@/stores/user'

interface Field { name: string; type: string; source: 'custom' | 'reference'; is_required: boolean }
interface Script {
  id?: string; user_id?: number; name: string; desc: string; permission_type: 'PUBLIC' | 'PRIVATE'
  code: string; is_active: boolean; input_field_list: Field[]
}
const session = useUserStore()
const rows = ref<Page<Script>>({ records: [], current: 1, size: 10, total: 0 })
const search = ref('')
const loading = ref(false)
const modal = ref(false)
const busy = ref(false)
const debug = ref(false)
const values = ref<Record<string, string>>({})
const output = ref('')
const editing = ref(blank())
const types = ['string', 'int', 'float', 'dict', 'array'].map(value => ({ value, label: value }))
let revision = 0

/** 示例仅处理传入文本，首次使用即可直接调试。 */
function blank(): Script {
  return { name: '', desc: '', permission_type: 'PRIVATE', is_active: true,
    code: 'def main(text):\n    return text.strip()', input_field_list: [
      { name: 'text', type: 'string', source: 'reference', is_required: true }
    ] }
}

/** 保证快速搜索时旧响应不会覆盖新结果。 */
async function load(current = 1, size = rows.value.size) {
  const key = ++revision
  loading.value = true
  try {
    const page = await api<Page<Script>>('/function_lib/' + current + '/' + size, 'GET', undefined, { name: search.value.trim() || undefined })
    if (key === revision) rows.value = page
  } catch { return } finally { if (key === revision) loading.value = false }
}
onMounted(() => load())

/** 复制时不沿用原始 ID 和共享范围。 */
function edit(item?: Script, copy = false) {
  const data: Script = item ? JSON.parse(JSON.stringify(item)) : blank()
  if (copy) { delete data.id; data.name = data.name.slice(0, 60) + ' 副本'; data.permission_type = 'PRIVATE' }
  editing.value = data
  values.value = {}
  debug.value = false
  output.value = ''
  modal.value = true
}

/** 保存、停用和删除后以服务器分页结果为准。 */
async function change(method: string, id?: string, body?: object) {
  if (busy.value) return
  busy.value = true
  try {
    await api('/function_lib' + (id ? '/' + id : ''), method, body)
    modal.value = false
    message.success('操作成功')
    await load(method === 'POST' ? 1 : rows.value.current)
  } catch { return } finally { busy.value = false }
}

/** 只提交可编辑字段，归属由服务端根据登录会话指定。 */
function save() {
  const { id, name, desc, permission_type, is_active, code, input_field_list } = editing.value
  if (!name.trim() || !code.trim()) return message.warning('请填写函数名称与代码')
  return change(id ? 'PUT' : 'POST', id, { name, desc, permission_type, is_active, code, input_field_list })
}

/** 校验和试运行不会持久化未保存的脚本。 */
async function check(run = false) {
  if (busy.value) return
  busy.value = true
  const { code, input_field_list } = editing.value
  try {
    debug.value = true
    output.value = ''
    if (!run) {
      const issues = await api<{line:number;message:string}[]>('/function_lib/pylint', 'POST', { code })
      output.value = issues.length ? issues.map(row => '第 ' + row.line + ' 行  ' + row.message).join('\n') : '代码校验通过'
      return
    }
    const debug_field_list = input_field_list.map(({name}) => ({ name, value: values.value[name] ?? '' }))
    const result = await api('/function_lib/debug', 'POST', { code, input_field_list, debug_field_list })
    output.value = JSON.stringify(result ?? null, null, 2)
  } catch { return } finally { busy.value = false }
}
</script>

<template>
  <section class="wk-stack">
    <div class="wk-between">
      <h1>函数库</h1>
      <Space wrap>
        <InputSearch v-model:value="search" placeholder="搜索函数名称" allow-clear @search="load(1)" />
        <Button type="primary" @click="edit()"><PlusOutlined />新建函数</Button>
      </Space>
    </div>
    <div class="wk-panel">
      <Table row-key="id" :data-source="rows.records" :loading="loading" :scroll="{ x: 820 }"
        :pagination="{current:rows.current,total:rows.total,pageSize:rows.size,showSizeChanger:true}"
        @change="p => load(p.current,p.pageSize)"
        :columns="[{ title:'函数名称',key:'name' },{title:'描述',dataIndex:'desc'},{title:'可见范围',key:'permission'},{title:'启用',key:'active'},{title:'操作',key:'act',width:250}]">
        <template #emptyText><Empty description="没有符合条件的函数" /></template>
        <template #bodyCell="{ column, record }">
          <strong v-if="column.key === 'name'">{{ record.name }}</strong>
          <Tag v-else-if="column.key === 'permission'">{{ record.permission_type === 'PUBLIC' ? '公开' : '私有' }}</Tag>
          <Switch v-else-if="column.key === 'active'" :checked="record.is_active" :disabled="busy || record.user_id !== session.user?.id"
            @change="value => change('PUT', record.id, { is_active:value })" />
          <Space v-else-if="column.key === 'act'">
            <Button v-if="record.user_id === session.user?.id" type="link" @click="edit(record as Script)">编辑</Button>
            <Button type="link" @click="edit(record as Script,true)">复制</Button>
            <Popconfirm v-if="record.user_id === session.user?.id" title="删除后，引用此函数的工作流将无法运行。确认删除？"
              @confirm="change('DELETE',record.id)"><Button type="link" danger>删除</Button></Popconfirm>
          </Space>
        </template>
      </Table>
    </div>
    <Drawer v-model:open="modal" :width="780" :title="editing.id ? '编辑函数' : '新建函数'" :mask-closable="false">
      <Form layout="vertical" :model="editing" @finish="save">
        <FormItem label="函数名称" required><Input v-model:value="editing.name" placeholder="输入函数名称" :maxlength="64" /></FormItem>
        <FormItem label="描述"><Input v-model:value="editing.desc" placeholder="说明用途及返回值" :maxlength="128" /></FormItem>
        <FormItem label="可见范围">
          <RadioGroup v-model:value="editing.permission_type"><RadioButton value="PRIVATE">私有</RadioButton><RadioButton value="PUBLIC">公开</RadioButton></RadioGroup>
          <span v-if="editing.permission_type==='PUBLIC'" class="wk-muted"> 其他用户可以查看、引用与复制代码，请勿填写密钥。</span>
        </FormItem>
        <div class="wk-between"><strong>输入参数</strong>
          <Button type="link" @click="editing.input_field_list.push({name:'',type:'string',source:'reference',is_required:true})"><PlusOutlined />添加参数</Button>
        </div>
        <div v-for="(f,i) in editing.input_field_list" :key="i" class="arg">
          <Input v-model:value.trim="f.name" placeholder="变量名" />
          <Select v-model:value="f.type" :options="types" />
          <Select v-model:value="f.source" :options="[{label:'引用',value:'reference'},{label:'固定值',value:'custom'}]" />
          <Switch v-model:checked="f.is_required" checked-children="必填" un-checked-children="可选" />
          <Button type="text" danger aria-label="移除参数" @click="editing.input_field_list.splice(i,1)"><DeleteOutlined /></Button>
        </div>
        <FormItem label="Python 代码" required>
          <Textarea v-model:value="editing.code" :rows="10" :maxlength="102400" class="code" spellcheck="false" />
          <small class="wk-muted">默认解释器支持单个函数的数据运算。导入模块等复杂脚本需管理员配置独立沙箱。</small>
        </FormItem>
        <Space><Button :loading="busy" @click="check()">代码校验</Button><Button @click="debug=true;output=''">调试</Button></Space>
        <div v-if="debug" class="testarea">
          <FormItem v-for="(f,i) in editing.input_field_list" :key="i" :label="f.name" :required="f.is_required">
            <Input v-model:value="values[f.name]" :placeholder="'输入 ' + f.name + ' 的调试值'" />
          </FormItem>
          <Button :loading="busy" @click="check(true)"><PlayCircleOutlined />运行调试</Button>
          <pre v-if="output">{{ output }}</pre>
        </div>
      </Form>
      <template #footer><Space><Button @click="modal=false">取消</Button><Button type="primary" :loading="busy" @click="save">保存函数</Button></Space></template>
    </Drawer>
  </section>
</template>

<style scoped>
.arg { display:grid; grid-template-columns: minmax(90px,1fr) 105px 105px 62px 32px; gap:8px; margin:10px 0; align-items:center }
.code, pre { font:14px/1.7 Consolas,monospace; white-space:pre-wrap; overflow-wrap:anywhere }
.testarea { background:#f5f8fa; padding:16px; margin:12px 0; border-radius:8px }
@media (max-width:560px) { .arg { grid-template-columns:repeat(2,minmax(0,1fr)) } }
</style>
