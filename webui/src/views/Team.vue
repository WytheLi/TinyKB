<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Button, Checkbox, Empty, Input, InputSearch, List, ListItem, Modal, Popconfirm, Space, Spin, Tabs, TabPane, Tag, message } from 'ant-design-vue'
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
const grants = ref<Matrix>({ DATASET: [], APPLICATION: [], TOOL: [], MODEL: [] })
const tabs: Record<Kind, string> = { DATASET: '数据集', APPLICATION: '应用', TOOL: '工具', MODEL: '模型' }
const operations: Record<Operation, string> = { MANAGE: '管理', USE: '查看' }
const resourceFilter = ref('')
// 批量操作只作用于筛选结果，提交时保留另一标签和隐藏资源的勾选状态。
const current = computed(() => (grants.value[kind.value] || []).filter(row =>
  row.name.toLowerCase().includes(resourceFilter.value.trim().toLowerCase())))
const savedGrants = ref('')

/** 请求错误由工作区请求层显示，保留当前弹窗以便重试。 */
async function run(action: () => Promise<void>) {
  if (saving.value) return
  saving.value = true
  try { await action() } catch { return } finally { saving.value = false }
}
onMounted(async () => {
  busy.value = true
  try {
    rows.value = await listMembers()
    if (rows.value[0]) configure(rows.value[0])
  } catch { return } finally { busy.value = false }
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
    if (member.value?.id === row.id) member.value = undefined
    message.success('已移除成员并收回权限')
  })
}
function configure(row: Member) {
  if (saving.value || row.id === member.value?.id) return
  if (member.value && savedGrants.value !== JSON.stringify(grants.value)) {
    Modal.confirm({ title: '切换成员并放弃未保存的权限修改？', onOk: () => loadPermissions(row) })
    return
  }
  loadPermissions(row)
}
/** 成员之间各自保留完整权限矩阵，加载完成后再切换，避免显示旧授权。 */
function loadPermissions(row: Member) {
  void run(async () => {
    grants.value = await permissions(row.id)
    savedGrants.value = JSON.stringify(grants.value)
    resourceFilter.value = ''
    kind.value = 'DATASET'
    member.value = row
  })
}

/** 管理包含使用，取消使用时同步收回管理权限。 */
function toggle(items: Grant[], key: Operation, checked: boolean) {
  for (const item of items) {
    if (item.follow_role) item.follow_role = false
    item.operate[key] = checked
    if (key === 'MANAGE' && checked) item.operate.USE = true
    if (key === 'USE' && !checked) item.operate.MANAGE = false
  }
}
function applyGrants() {
  const id = member.value?.id
  if (!id) return
  void run(async () => {
    grants.value = await updatePermissions(id, Object.values(grants.value).flat())
    savedGrants.value = JSON.stringify(grants.value)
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
    <Spin :spinning="busy">
    <div class="team-grid">
      <aside class="members">
        <Empty v-if="!filteredMembers.length" description="没有匹配的成员" />
        <div v-for="row in filteredMembers" :key="row.id" class="person" :class="{ active: row.id === member?.id }">
          <button class="person-name" @click="configure(row)">
            <strong>{{ row.username }}</strong>
            <Tag v-if="row.id === 'root'" color="cyan">所有者</Tag>
            <small>{{ row.email }}</small>
          </button>
          <div class="person-actions">
            <Button type="link" size="small" @click="configure(row)">{{ row.id === 'root' ? '查看权限' : '权限设置' }}</Button>
            <Popconfirm v-if="row.id !== 'root'" title="移除成员并收回全部权限？" @confirm="remove(row)">
              <Button type="link" danger size="small">移除</Button>
            </Popconfirm>
          </div>
        </div>
      </aside>
      <Empty v-if="!member" description="选择成员查看权限" />
      <section v-else class="permissions">
      <strong>{{ member.username }} 的权限</strong>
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
          <span>跟随角色</span>
        </div>
        <div v-for="row in current" :key="row.id" class="grant">
          <span>{{ row.name }}</span>
          <Checkbox v-for="(label, op) in operations" :key="op" :aria-label="row.name + label" :checked="row.operate[op]"
            :disabled="member?.id === 'root'" @change="toggle([row], op, $event.target.checked)" />
          <Checkbox v-model:checked="row.follow_role" :aria-label="row.name + '跟随角色'" :disabled="member.id === 'root'" />
        </div>
      </template>
      <footer class="permission-actions">
        <Space>
          <Button v-if="member.id !== 'root'" :disabled="saving" @click="grants = JSON.parse(savedGrants)">撤销修改</Button>
          <Button v-if="member?.id !== 'root'" type="primary" :loading="saving" @click="applyGrants">保存</Button>
        </Space>
      </footer>
      </section>
    </div>
    </Spin>
  </section>
</template>

<style scoped>
.wk-toolbar { margin-bottom: 18px; flex-wrap: wrap; gap: 12px; }
.grant { display: grid; grid-template-columns: minmax(0,1fr) 76px 76px 90px; border-bottom: 1px solid #eef1f3; padding: 14px 8px; overflow-wrap: anywhere; }
.heading { position: sticky; z-index: 1; top: 0; background: #f6f9f8; }
.team-grid { display: grid; grid-template-columns: minmax(240px, 28%) minmax(0, 1fr); gap: 28px; }
.members, .permissions { max-height: 65vh; overflow: auto; }
.person { padding: 12px; border-radius: 8px; margin-bottom: 6px; border: 1px solid #eef1f3; }
.person.active { background: #edf8f7; border-color: #9dd8d1; }
.person-name { cursor: pointer; text-align: left; color: inherit; font: inherit; width: 100%; border: none; background: none; overflow-wrap: anywhere; }
.person-name small { display: block; color: #52606e; }
.person-actions, .permission-actions { display: flex; justify-content: space-between; margin-top: 8px; }
.permission-actions { position: sticky; bottom: 0; background: white; justify-content: flex-end; padding: 10px 0; }
@media (max-width: 760px) { .team-grid { grid-template-columns: 1fr; } .members { max-height: 26vh; } }
</style>
