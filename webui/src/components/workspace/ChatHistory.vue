<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { Button, Drawer, Empty, Input, Modal, Popconfirm, Spin } from 'ant-design-vue'
import { DeleteOutlined, EditOutlined, HistoryOutlined, MenuFoldOutlined } from '@ant-design/icons-vue'
import { chatApi, useJob } from '@/api/application'
import { mergePage, type Page } from '@/api/workspace'
import { ApiError } from '@/request'

interface Entry { id: string; abstract: string; create_time: string }
const props = defineProps<{ appId: string; token: string; active: string; disabled: boolean }>()
const emit = defineEmits<{ restore: [id: string]; reset: []; expired: [] }>()
const open = ref(false)
const editing = ref<Entry>()
const title = ref('')

/** 改名完成后保留侧栏选中状态，交由服务端校验会话归属。 */
function rename() {
  const row = editing.value
  const abstract = title.value.trim()
  if (!row || !abstract) return
  void run(async () => {
    await chatApi('/application/' + props.appId + '/chat/client/' + row.id, props.token, { abstract }, 'PUT')
    row.abstract = abstract
    editing.value = undefined
  })
}
const route = useRoute()
const desktop = matchMedia('(min-width: 960px)')
const wide = ref(desktop.matches)
const collapsed = ref(false)
const pinned = computed(() => wide.value && route.query.mode !== 'embed' && !collapsed.value)
const rows = ref<Entry[]>([])
const page = ref(1)
const total = ref(0)
const { busy, run } = useJob()

/** 桌面采用常驻侧栏，移动端和嵌入窗口按需打开抽屉。 */
function resize() { wide.value = desktop.matches; open.value = false }
desktop.addEventListener('change', resize)
onBeforeUnmount(() => desktop.removeEventListener('change', resize))
watch(pinned, enabled => { if (enabled) load() }, { immediate: true })
watch(() => props.disabled, disabled => {
  if (!disabled && pinned.value && props.active && !rows.value.some(row => row.id === props.active)) load()
})

/** 每次打开重新读取最近的对话，历史列表与删除操作仅使用当前访客凭证。 */
function load(next = 1, remove?: string) {
  const base = '/application/' + props.appId + '/chat/client/'
  if (!pinned.value) open.value = true
  void run(async () => {
    try {
      if (remove) {
        await chatApi(base + remove, props.token, undefined, 'DELETE')
        if (remove === props.active) emit('reset')
      }
      const result = await chatApi<Page<Entry>>(base + next + '/20', props.token)
      rows.value = mergePage(rows.value, result)
      page.value = result.current
      total.value = result.total
    } catch (error) {
      if (error instanceof ApiError && [401, 403].includes(error.status)) emit('expired')
    }
  })
}
</script>

<template>
  <Button v-if="!pinned" type="text" size="small" :disabled="disabled"
    @click="wide && route.query.mode !== 'embed' ? collapsed = false : load()"><HistoryOutlined /> 历史对话</Button>
  <component :is="pinned ? 'aside' : Drawer" v-bind="pinned ? { class: 'chat-history-pinned' } :
    { open, title: '历史对话', placement: 'left', width: 'min(340px, 100vw)' }" @close="open = false">
    <div v-if="pinned" class="wk-between">
      <Button type="text" :disabled="disabled" @click="load()"><HistoryOutlined /> 历史对话</Button>
      <Button type="text" title="收起侧栏" @click="collapsed = true"><MenuFoldOutlined /></Button>
    </div>
    <Button v-if="pinned" block type="primary" class="start" :disabled="busy || disabled || !active" @click="emit('reset')">新建对话</Button>
    <Spin :spinning="busy">
      <Empty v-if="!rows.length" description="暂无历史对话" />
      <div v-for="row in rows" :key="row.id" class="history-row">
        <Button :type="row.id === active ? 'primary' : 'text'" :disabled="busy || disabled" :title="row.abstract"
          @click="emit('restore', row.id); open = false">{{ row.abstract || '未命名对话' }}</Button>
        <Button type="text" title="重命名对话" :disabled="busy || disabled" @click="editing = row; title = row.abstract"><EditOutlined /></Button>
        <Popconfirm title="确定删除这段对话吗？" @confirm="load(1, row.id)">
          <Button type="text" title="删除对话" :disabled="busy || disabled" danger><DeleteOutlined /></Button>
        </Popconfirm>
      </div>
      <Button v-if="rows.length < total" block :loading="busy" @click="load(page + 1)">加载更多</Button>
    </Spin>
  </component>
  <Modal :open="!!editing" title="重命名对话" :ok-button-props="{ disabled: !title.trim() }"
    :confirm-loading="busy" @ok="rename" @cancel="editing = undefined">
    <Input v-model:value="title" :maxlength="1024" placeholder="会话标题" @press-enter="rename" />
  </Modal>
</template>

<style scoped>
.chat-history-pinned { position:fixed; inset:0 auto 0 0; width:264px; padding:26px 12px; overflow-y:auto; background:#f3f7f6; border-right:1px solid #dde9e6 }
.start { margin:18px 0 }
.history-row { display:grid; grid-template-columns:minmax(0,1fr) 33px 33px; margin-bottom:8px }
.history-row button { overflow:hidden; text-overflow:ellipsis; text-align:left }
</style>
