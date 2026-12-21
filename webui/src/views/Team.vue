<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Button, Checkbox, Drawer, Empty, Input, InputSearch, List, ListItem, Modal, Popconfirm, Space, Table, Tabs, TabPane, Tag, message } from 'ant-design-vue'
import { UserAddOutlined } from '@ant-design/icons-vue'
import { invite, listMembers, permissions, removeMember, searchPeople, updatePermissions } from '@/api/settings'
import type { Grant, Kind, Matrix, Member, Operation, Person } from '@/api/settings'
import { useUserStore } from '@/stores/user'

const session = useUserStore()
const rows = ref<Member[]>([])
const memberFilter = ref('')
const filteredMembers = computed(() => rows.value.filter(row => row.username.toLowerCase().includes(memberFilter.value.trim().toLowerCase())))
const busy = ref(false)
const saving = ref(false)
const adding = ref(false)
const term = ref('')
const results = ref<Person[]>()
const chosen = ref<Person[]>([])
const member = ref<Member>()
const kind = ref<Kind>('DATASET')
const grants = ref<Matrix>({ DATASET: [], APPLICATION: [] })
const tabs: Record<Kind, string> = { DATASET: '数据集', APPLICATION: '应用' }
const operations: Record<Operation, string> = { MANAGE: '管理', USE: '使用' }
const resourceFilter = ref('')
// 批量操作只作用于筛选结果，提交时保留另一标签和隐藏资源的勾选状态。
const current = computed(() => grants.value[kind.value].filter(row =>
  row.name.toLowerCase().includes(resourceFilter.value.trim().toLowerCase())))
const columns = [
  { title: '用户名', dataIndex: 'username' }, { title: '邮箱', dataIndex: 'email' },
  { title: '角色', key: 'role' }, { title: '操作', key: 'actions', width: 190 }
]

/** 请求错误由工作区请求层显示，保留当前弹窗以便重试。 */
async function run(action: () => Promise<void>) {
  if (saving.value) return
  saving.value = true
  try { await action() } catch { return } finally { saving.value = false }
}
onMounted(async () => {
  busy.value = true
  try { rows.value = await listMembers() } catch { return } finally { busy.value = false }
})

/** 支持多次搜索并累积待邀请成员，排除本人和已加入的账户。 */
function lookup() {
  if (!term.value.trim()) return
  void run(async () => {
    const matches = await searchPeople(term.value.trim())
    results.value = matches.filter(person => !rows.value.some(row => row.user_id === person.id)
      && String(person.id) !== String(session.user?.id))
  })
}
function addMembers() {
  void run(async () => {
    rows.value = await invite(chosen.value.map(person => person.id))
    adding.value = false
    message.success('已添加成员')
  })
}
function remove(row: Member) {
  return run(async () => {
    await removeMember(row.id)
    rows.value = rows.value.filter(item => item.id !== row.id)
    message.success('已移除成员并收回权限')
  })
}
function configure(row: Member) {
  void run(async () => {
    grants.value = await permissions(row.id)
    resourceFilter.value = ''
    kind.value = 'DATASET'
    member.value = row
  })
}

/** 管理包含使用，取消使用时同步收回管理权限。 */
function toggle(items: Grant[], key: Operation, checked: boolean) {
  for (const item of items) {
    item.operate[key] = checked
    if (key === 'MANAGE' && checked) item.operate.USE = true
    if (key === 'USE' && !checked) item.operate.MANAGE = false
  }
}
function applyGrants() {
  const id = member.value?.id
  if (!id) return
  void run(async () => {
    await updatePermissions(id, [...grants.value.DATASET, ...grants.value.APPLICATION])
    member.value = undefined
    message.success('权限已更新')
  })
}
</script>

<template>
  <section class="wk-panel">
    <div class="wk-toolbar">
      <strong>团队成员 · {{ rows.length }}</strong>
      <Input v-model:value="memberFilter" placeholder="搜索用户名" allow-clear style="width: 180px; margin-left: auto" />
      <Button type="primary" @click="term = ''; chosen = []; results = undefined; adding = true">
        <UserAddOutlined /> 添加成员
      </Button>
    </div>
    <Table :columns="columns" row-key="id" :data-source="filteredMembers" :loading="busy" :scroll="{ x: 620 }" :pagination="{ hideOnSinglePage: true }">
      <template #bodyCell="{ column, record }">
        <Tag v-if="column.key === 'role'" :color="record.type === 'manage' ? 'cyan' : undefined">
          {{ record.type === 'manage' ? '所有者' : '成员' }}
        </Tag>
        <Space v-if="column.key === 'actions'">
          <Button type="link" size="small" @click="configure(record as Member)">{{ record.id === 'root' ? '查看权限' : '权限设置' }}</Button>
          <Popconfirm v-if="record.id !== 'root'" title="移除成员并收回全部权限？" @confirm="remove(record as Member)">
            <Button type="link" danger size="small">移除</Button>
          </Popconfirm>
        </Space>
      </template>
    </Table>
    <Modal v-model:open="adding" title="添加成员" :confirm-loading="saving" :ok-button-props="{ disabled: !chosen.length }" @ok="addMembers">
      <InputSearch v-model:value="term" placeholder="输入完整用户名或邮箱" enter-button="查找" :loading="saving" @search="lookup" />
      <List v-if="results?.length" :data-source="results">
        <template #renderItem="{ item }">
          <ListItem>
            {{ item.username }} · {{ item.email }}
            <Button size="small" :disabled="chosen.some(p => p.id === item.id)" @click="chosen.push(item)">选择</Button>
          </ListItem>
        </template>
      </List>
      <p v-else-if="results" class="wk-muted">未找到可添加的用户</p>
      <p class="wk-muted">已选择 {{ chosen.length }} 人，可继续搜索添加</p>
      <Tag v-for="(person, index) in chosen" :key="person.id" closable @close="chosen.splice(index, 1)">{{ person.username }}</Tag>
    </Modal>
    <Drawer :open="!!member" :title="member?.username + ' 的权限'" :width="540" @close="member = undefined">
      <Tabs v-model:active-key="kind" @change="resourceFilter = ''">
        <TabPane v-for="(label, key) in tabs" :key="key" :tab="label" />
      </Tabs>
      <Input v-model:value="resourceFilter" :placeholder="'搜索' + tabs[kind] + '名称'" allow-clear style="margin-bottom: 12px" />
      <Empty v-if="!current.length" :description="resourceFilter ? '没有匹配的资源' : '暂无' + tabs[kind]" />
      <template v-else>
        <div class="grant heading">
          <span>资源名称</span>
          <Checkbox v-for="(label, op) in operations" :key="op" :disabled="member?.id === 'root'"
            :checked="current.every(item => item.operate[op])"
            :indeterminate="current.some(item => item.operate[op]) && !current.every(item => item.operate[op])"
            @change="toggle(current, op, $event.target.checked)">{{ label }}</Checkbox>
        </div>
        <div v-for="row in current" :key="row.id" class="grant">
          <span>{{ row.name }}</span>
          <Checkbox v-for="(label, op) in operations" :key="op" :aria-label="row.name + label" :checked="row.operate[op]"
            :disabled="member?.id === 'root'" @change="toggle([row], op, $event.target.checked)" />
        </div>
      </template>
      <template #footer>
        <Space>
          <Button @click="member = undefined">关闭</Button>
          <Button v-if="member?.id !== 'root'" type="primary" :loading="saving" @click="applyGrants">保存</Button>
        </Space>
      </template>
    </Drawer>
  </section>
</template>

<style scoped>
.wk-toolbar { margin-bottom: 18px; flex-wrap: wrap; gap: 12px; }
.grant { display: grid; grid-template-columns: minmax(0,1fr) 76px 76px; border-bottom: 1px solid #eef1f3; padding: 14px 8px; overflow-wrap: anywhere; }
.heading { background: #f6f9f8; }
</style>
