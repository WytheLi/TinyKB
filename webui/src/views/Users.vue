<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { Button, Form, FormItem, Input, InputPassword, InputSearch, Modal, Popconfirm, Space, Switch, Table, Tag, message } from 'ant-design-vue'
import { api, type Page } from '@/api/workspace'
import type { User } from '@/api/user'

const keyword = ref('')
const data = ref<Page<User>>({ records: [], current: 1, size: 10, total: 0 })
const loading = ref(false)
const saving = ref(false)
const selected = ref<User['id'][]>([])
/** 批量操作沿用单项删除对管理员的保护。 */
function selectRows(keys: (string | number)[]) {
  selected.value = keys
}
function selectionProps(row: User) {
  return { disabled: row.role === 'ADMIN' || saving.value }
}
async function generatePassword() {
  const current = draft.value
  try {
    const { password } = await api<{password: string}>('/user_manage/password')
    if (current !== draft.value) return
    current.password = current.re_password = password
    message.success('已生成临时密码，点击密码框中的眼睛查看')
  } catch { return }
}
const mode = ref<'新建用户' | '编辑用户' | '重置密码'>()
const draft = ref(emptyUser())
let generation = 0

/** 每次打开都清除临时密码，避免切换账户时复用。 */
function emptyUser() {
  return { id: '' as User['id'], username: '', nick_name: '', phone: '', email: '', password: '', re_password: '' }
}

/** 翻页或搜索时只接受最后一次请求的结果。 */
async function load(current = 1, size = data.value.size) {
  const revision = ++generation
  loading.value = true
  try {
    const result = await api<Page<User>>('/user_manage/' + current + '/' + size, 'GET', undefined,
      { email_or_username: keyword.value.trim() || undefined })
    if (revision === generation) {
      data.value = result
      selected.value = []
    }
  } catch { return } finally { if (revision === generation) loading.value = false }
}
onMounted(() => load())

/** 将编辑内容与表格行分离，取消对话框不会污染列表。 */
function edit(action: NonNullable<typeof mode.value>, user?: User) {
  draft.value = { ...emptyUser(), ...user }
  mode.value = action
}

/** 成功后重读当前页，末页被删空时采用服务端修正后的页码。 */
async function change(path: string, method: 'PUT' | 'POST' | 'DELETE', body?: object) {
  if (saving.value) return
  saving.value = true
  try {
    await api(path, method, body)
    mode.value = undefined
    draft.value = emptyUser()
    message.success('操作成功')
    await load(method === 'POST' ? 1 : data.value.current)
  } catch { return } finally { saving.value = false }
}

/** 按当前操作构造允许修改的字段。 */
function submit() {
  const { id, username, email, phone, nick_name, password, re_password } = draft.value
  const base = '/user_manage/' + id
  if (mode.value === '编辑用户') return change(base, 'PUT', { email, phone, nick_name })
  if (password.length < 6 || password.length > 30) return message.warning('密码长度为 6 到 30 个字符')
  if (password !== re_password) return message.warning('密码与确认密码不一致')
  if (mode.value === '重置密码') return change(base + '/re_password', 'PUT', { password, re_password })
  return change('/user_manage', 'POST', { username, email, nick_name, phone, password, re_password })
}

const columns = [
  { title: '用户名', dataIndex: 'username', key: 'username' },
  { title: '姓名', dataIndex: 'nick_name' },
  { title: '邮箱', dataIndex: 'email' },
  { title: '手机号', dataIndex: 'phone' },
  { title: '启用', key: 'enabled', width: 85 },
  { title: '操作', key: 'action', width: 225 }
]
</script>

<template>
  <section class="wk-panel wk-stack">
    <div class="wk-between">
      <h1>用户管理</h1>
      <Space wrap>
        <InputSearch v-model:value="keyword" placeholder="用户名、姓名或邮箱" allow-clear @search="load(1)" />
        <Popconfirm v-if="selected.length" :title="'删除选中的 ' + selected.length + ' 个账户及关联资源？此操作不可撤销。'"
          @confirm="change('/user_manage/batch_delete', 'POST', { ids: selected })">
          <Button danger :disabled="saving">批量删除 ({{ selected.length }})</Button>
        </Popconfirm>
        <Button type="primary" @click="edit('新建用户')">新建用户</Button>
      </Space>
    </div>
    <Table row-key="id" :row-selection="{ selectedRowKeys: selected, onChange: selectRows, getCheckboxProps: selectionProps }" :loading="loading" :columns="columns" :data-source="data.records" :scroll="{ x: 900 }"
      :pagination="{ current: data.current, pageSize: data.size, total: data.total, showSizeChanger: true }"
      @change="page => load(page.current, page.pageSize)">
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'username'">
          {{ record.username }} <Tag v-if="record.role === 'ADMIN'" color="blue">管理员</Tag>
        </template>
        <Switch v-else-if="column.key === 'enabled'" :checked="record.is_active" :disabled="record.role === 'ADMIN' || saving"
          :aria-label="'启用 ' + record.username" @change="value => change('/user_manage/' + record.id, 'PUT', { is_active: value })" />
        <Space v-else-if="column.key === 'action' && record.role !== 'ADMIN'">
          <Button type="link" size="small" @click="edit('编辑用户', record as User)">编辑</Button>
          <Button type="link" size="small" @click="edit('重置密码', record as User)">重置密码</Button>
          <Popconfirm :title="'永久删除 ' + record.username + ' 及其应用、知识库和会话？'" ok-text="确认删除"
            @confirm="change('/user_manage/' + record.id, 'DELETE')">
            <Button type="link" size="small" danger>删除</Button>
          </Popconfirm>
        </Space>
      </template>
    </Table>
    <Modal :open="!!mode" :title="mode" :confirm-loading="saving" destroy-on-close @ok="submit"
      @cancel="mode = undefined; draft = emptyUser()">
      <Form :model="draft" layout="vertical" @finish="submit">
        <FormItem label="用户名" required><Input v-model:value.trim="draft.username" :disabled="!!draft.id" :maxlength="150" /></FormItem>
        <template v-if="mode !== '重置密码'">
          <FormItem label="邮箱" required><Input v-model:value.trim="draft.email" type="email" /></FormItem>
          <FormItem label="姓名"><Input v-model:value.trim="draft.nick_name" :maxlength="64" /></FormItem>
          <FormItem label="手机号"><Input v-model:value.trim="draft.phone" :maxlength="32" /></FormItem>
        </template>
        <template v-if="mode !== '编辑用户'">
          <Button type="link" @click="generatePassword">生成临时密码</Button>
          <FormItem label="临时密码" required><InputPassword v-model:value="draft.password" autocomplete="new-password" /></FormItem>
          <FormItem label="确认密码" required><InputPassword v-model:value="draft.re_password" autocomplete="new-password" /></FormItem>
          <p class="wk-muted">用户下次登录后需要修改临时密码。</p>
        </template>
      </Form>
    </Modal>
  </section>
</template>
