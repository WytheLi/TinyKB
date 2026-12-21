<script setup lang="ts">
import { useRoute } from 'vue-router'
import { useUserStore } from '@/stores/user'
import { ArrowLeftOutlined } from '@ant-design/icons-vue'

const route = useRoute()
const session = useUserStore()

/** 详情页切换时保留同一个资源 ID，文档分段归入文档选项卡。 */
const menus = {
  application: [['AppOverview', '概览'], ['AppSetting', '设置'], ['AppHitTest', '命中测试'], ['Log', '对话日志']],
  dataset: [['Document', '文档'], ['Problem', '问题'], ['DatasetSetting', '设置'], ['DatasetHitTest', '命中测试']],
  setting: [['setting', '团队管理'], ['template', '模型管理'],
    ...(session.user?.role === 'ADMIN' ? [['UserManage', '用户管理'], ['EmailSetting', '邮箱设置']] : [])]
}
</script>

<template>
  <nav class="wk-tabs" aria-label="工作区导航">
    <h1 v-if="route.meta.detail === 'setting'">数据设置</h1>
    <RouterLink v-else :to="route.meta.detail === 'application' ? '/application' : '/dataset'">
      <ArrowLeftOutlined /> {{ route.meta.detail === 'application' ? '应用列表' : '知识库列表' }}
    </RouterLink>
    <RouterLink
      v-for="[name, label] in menus[route.meta.detail as keyof typeof menus]" :key="name"
      :to="{ name, params: route.params.id ? { id: route.params.id } : {} }"
      :class="{ active: route.name === name || (route.name === 'Paragraph' && name === 'Document') }"
    >{{ label }}</RouterLink>
  </nav>
</template>
