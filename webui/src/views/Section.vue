<script setup lang="ts">
import { ImportOutlined, RobotOutlined, TeamOutlined } from '@ant-design/icons-vue'
import { useWorkspaceLabels } from '@/workspaceLabels'

const labelOf = useWorkspaceLabels()

// 保留原首页入口，使用已注册路由进入新建、调试与协作流程。
const shortcuts = [
  { title: '导入知识', description: '上传文档或同步网页，检查分段和问题。', path: '/dataset', icon: ImportOutlined },
  { title: '创建助手', description: '关联知识库，在发布前调试对话。', path: '/application/create', icon: RobotOutlined },
  { title: '管理团队', description: '添加成员，设置可访问的资源。', path: '/setting', icon: TeamOutlined }
]
</script>

<template>
  <section class="wk-stack">
    <h1>{{ labelOf('首页') }}</h1>
    <div class="wk-grid">
      <RouterLink v-for="item in shortcuts" :key="item.path" class="wk-panel wk-tile" :to="item.path">
        <component :is="item.icon" class="shortcut-icon" />
        <h2>{{ labelOf(item.title) }}</h2>
        <span class="wk-muted">{{ labelOf(item.description) }}</span>
      </RouterLink>
    </div>
  </section>
</template>

<style scoped>
.shortcut-icon {
  font-size: 26px;
  color: var(--primary);
}
h2 { margin: 18px 0 8px; font-size: 18px }
</style>
