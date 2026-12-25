<script setup lang="ts">
import { computed, ref } from 'vue'
import { Button, Collapse, CollapsePanel, Drawer, Tag } from 'ant-design-vue'
import type { ChatRecord } from '@/api/application'

const props = defineProps<{ record: ChatRecord }>()
const open = ref(false)
// 工作流可能并行执行，按服务端返回的执行序号排列节点。
const nodes = computed(() => Object.entries(props.record.execution_details || {})
  // 工作流的 search_step 是兼容旧引用接口的聚合结果，检索节点已展示对应正文。
  .filter(([id], _, entries) => id !== 'search_step' || !entries.some(([, node]) => node.type === 'start-node'))
  .sort(([, a], [, b]) => Number(a.index) - Number(b.index)))
</script>

<template>
  <Button v-if="nodes.length || record.form_data && Object.keys(record.form_data).length"
    size="small" type="link" @click="open = true">执行详情</Button>
  <Drawer v-model:open="open" title="执行详情" width="min(600px, 100vw)">
    <div v-if="record.form_data && Object.keys(record.form_data).length">
      <strong>输入参数</strong>
      <pre>{{ JSON.stringify(record.form_data, null, 2) }}</pre>
    </div>
    <Collapse>
      <CollapsePanel v-for="[id, node] in nodes" :key="id" :header="String(node.name || node.type || id)">
        <template #extra>
          <Tag v-if="node.status">{{ node.status }}</Tag>
          <span v-if="node.run_time != null">{{ Number(node.run_time).toFixed(2) }} 秒</span>
        </template>
        <pre>{{ JSON.stringify(node, null, 2) }}</pre>
      </CollapsePanel>
    </Collapse>
  </Drawer>
</template>

<style scoped>
pre { white-space:pre-wrap; overflow-wrap:anywhere; background:#f5f8f7; padding:12px; border-radius:8px }
</style>
