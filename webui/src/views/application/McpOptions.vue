<script setup lang="ts">
import { computed, ref } from 'vue'
import { Button, FormItem, Select, Textarea, message } from 'ant-design-vue'
import { api } from '@/api/workspace'
import type { StepData } from './workflow'

interface McpTool {
  name: string
  server: string
  description?: string
  inputSchema?: { properties?: Record<string, unknown> }
}

const { config, appId, direct } = defineProps<{ config: StepData; appId: string; direct: boolean }>()
const loading = ref(false)
const list = ref<McpTool[]>([])
const serverText = computed(() => typeof config.mcp_servers === 'string' ? config.mcp_servers : JSON.stringify(config.mcp_servers || {}, null, 2))
const params = ref(typeof config.tool_params === 'string' ? config.tool_params : JSON.stringify(config.tool_params || {}, null, 2))
const chosen = computed(() => list.value.find(item => item.name === config.mcp_tool && item.server === config.mcp_server))

/** 工具描述由管理端已配置的服务提供，不在浏览器中访问 MCP 地址。 */
async function discover() {
  let servers
  try { servers = JSON.parse(serverText.value) }
  catch { message.warning('MCP 配置需要有效的 JSON 对象'); return }
  loading.value = true
  try {
    list.value = await api<McpTool[]>('/application/' + appId + '/mcp_tools', 'POST', { mcp_servers: servers })
    if (!list.value.length) message.info('当前服务无可用工具')
    else if (!direct) message.success('发现 ' + list.value.length + ' 个工具')
  } catch { /* 统一请求层展示接口错误 */ }
  finally { loading.value = false }
}

/** 变更服务配置后要求重新选择，避免使用失效的服务名称。 */
function updateServers(text: string) {
  config.mcp_servers = text
  list.value = []
  config.mcp_tool = config.mcp_server = undefined
}

/** 选择工具时按 JSON Schema 创建参数示例，之后允许手动编辑嵌套值。 */
function select(name: string) {
  const tool = list.value.find(item => item.name === name)
  if (!tool) return
  config.mcp_tool = tool.name
  config.mcp_server = tool.server
  config.tool_params = Object.fromEntries(Object.keys(tool.inputSchema?.properties || {}).map(key => [key, '']))
  params.value = JSON.stringify(config.tool_params, null, 2)
}

/** 配置不合法时移除旧参数，保存草稿保留未完成的 JSON 文本。 */
function updateParams(value: string) {
  params.value = value
  try {
    const parsed = JSON.parse(value)
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      config.tool_params = parsed
      return
    }
  } catch { /* 非法文本仍保存在草稿 */ }
  config.tool_params = value
}
</script>

<template>
  <FormItem label="MCP 服务" required>
    <Textarea :value="serverText" :rows="4" spellcheck="false" @update:value="updateServers" />
    <small>填写已登记的服务名称，例如 {"search": {}}。密钥由服务器保管。</small>
    <Button block type="dashed" :loading="loading" @click="discover">获取可用工具</Button>
  </FormItem>
  <template v-if="direct">
    <FormItem label="调用工具" required>
      <Select :value="config.mcp_tool" show-search option-filter-prop="label"
        :options="list.map(t => ({ label:t.server + ' / ' + t.name, value:t.name }))" @change="select(String($event))" />
      <small v-if="chosen">{{ chosen.description }}</small>
    </FormItem>
    <FormItem label="工具参数 (JSON)" :validate-status="typeof config.tool_params === 'string' ? 'error' : undefined">
      <Textarea :value="params" :rows="6" spellcheck="false" @update:value="updateParams" />
      <small v-pre>字符串可插入 {{开始.question}}，变量路径数组可传递结构化值。</small>
    </FormItem>
  </template>
</template>
