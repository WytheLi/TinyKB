<script setup lang="ts">
import { useRoute } from 'vue-router'
import { computed, ref, watch } from 'vue'
import { api } from '@/api/workspace'
import { useUserStore } from '@/stores/user'
import { ArrowLeftOutlined } from '@ant-design/icons-vue'
import { useWorkspaceLabels } from '@/workspaceLabels'

const labelOf = useWorkspaceLabels()

const route = useRoute()
const session = useUserStore()
const workflow = ref(false)

// 从收藏夹直接打开日志页时也按应用类型决定设置入口。
watch(() => [route.meta.detail, route.params.id, route.query.type], async ([detail,id,type]) => {
  workflow.value = type === 'WORK_FLOW'
  if (detail !== 'application' || !id || type) return
  try {
    const app = await api<{ type?:string }>('/application/' + id)
    if (id === route.params.id) workflow.value = app.type === 'WORK_FLOW'
  } catch { return }
}, { immediate:true })

/** 详情页切换时保留同一个资源 ID，文档分段归入文档选项卡。 */
const menus = computed(() => ({
  application: workflow.value ? [['AppOverview','概览'], ['Workflow','编排'], ['Log','对话日志']]
    : [['AppOverview', '概览'], ['AppSetting', '设置'], ['AppHitTest', '命中测试'], ['Log', '对话日志']],
  dataset: [['Document', '文档'], ['Problem', '问题'], ['DatasetSetting', '设置'], ['DatasetHitTest', '命中测试']],
  setting: [['setting', '团队管理'], ['template', '模型管理'],
    ...(session.user?.role === 'ADMIN' ? [['UserManage', '用户管理'], ['EmailSetting', '邮箱设置']] : [])]
}))
</script>

<template>
  <nav class="wk-tabs" aria-label="工作区导航">
    <h1 v-if="route.meta.detail === 'setting'">{{ labelOf('数据设置') }}</h1>
    <RouterLink v-else :to="route.meta.detail === 'application' ? '/application' : '/dataset'">
      <ArrowLeftOutlined /> {{ labelOf(route.meta.detail === 'application' ? '应用列表' : '知识库列表') }}
    </RouterLink>
    <RouterLink
      v-for="[name, label] in menus[route.meta.detail as 'application' | 'dataset' | 'setting']" :key="name"
      :to="{ name, params: route.params.id ? { id: route.params.id } : {} }"
      :class="{ active: route.name === name || (route.name === 'Paragraph' && name === 'Document') }"
    >{{ labelOf(label) }}</RouterLink>
  </nav>
</template>
