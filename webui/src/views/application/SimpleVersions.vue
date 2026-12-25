<script setup lang="ts">
import { ref } from 'vue'
import { Button, Drawer, Empty, Input, Popconfirm, message } from 'ant-design-vue'
import { api } from '@/api/workspace'
import { useJob, type AppInput } from '@/api/application'

interface Version { id: string; name: string; create_time: string; publish_user_name: string }
const props = defineProps<{ id: string }>()
const emit = defineEmits<{ restore: [config: Partial<AppInput>] }>()
const open = ref(false)
const versions = ref<Version[]>([])
const name = ref('')
const { busy, run } = useJob()
const path = '/application/' + props.id

/** 快照只使用已经持久化的配置，不把尚未保存的内容发布上线。 */
function list(save = false) {
  void run(async () => {
    if (save) {
      await api(path + '/publish', 'PUT', { name: name.value.trim() })
      name.value = ''
    }
    versions.value = await api<Version[]>(path + '/application_version')
    open.value = true
  })
}

/** 回填到编辑区，允许重新绑定已被撤销的资源再保存。 */
function restore(id: string) {
  void run(async () => {
    const result = await api<{ snapshot: Partial<AppInput> }>(path + '/application_version/' + id)
    emit('restore', result.snapshot)
    open.value = false
    message.success('已恢复到编辑区，保存后生效')
  })
}
</script>

<template>
  <Button :loading="busy" @click="list()">版本管理</Button>
  <Drawer v-model:open="open" title="应用版本" width="min(480px,100vw)">
    <div class="wk-stack">
      <p class="wk-muted">基于已保存的应用配置创建版本，恢复时可以先预览再保存。</p>
      <div class="wk-toolbar">
        <Input v-model:value="name" placeholder="版本名称，留空使用当前时间" :maxlength="128" style="flex:1" />
        <Button type="primary" :loading="busy" @click="list(true)">创建版本</Button>
      </div>
      <Empty v-if="!versions.length" description="暂无版本" />
      <div v-for="row in versions" :key="row.id" class="wk-between">
        <div><strong class="wk-text">{{ row.name }}</strong><br/><small>{{ row.publish_user_name }} · {{ row.create_time }}</small></div>
        <Popconfirm title="替换编辑区尚未保存的配置？" @confirm="restore(row.id)">
          <Button :disabled="busy">恢复</Button>
        </Popconfirm>
      </div>
    </div>
  </Drawer>
</template>
