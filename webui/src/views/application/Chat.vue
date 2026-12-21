<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { Button, Result, Spin } from 'ant-design-vue'
import { chatApi, type Application } from '@/api/application'
import ChatPanel from '@/components/workspace/ChatPanel.vue'
import '@/workspace.css'

const route = useRoute()
const profile = ref<Application>()
const loading = ref(false)
const token = ref('')
let sequence = 0

/** 在当前页面内交换临时凭证，不读写管理端的持久化令牌。 */
async function connect() {
  const current = ++sequence
  loading.value = true
  profile.value = undefined
  try {
    const access_token = String(route.params.accessToken)
    const credential = await chatApi<string>('/application/authentication', '', { access_token })
    const app = await chatApi<Application>('/application/profile', credential)
    if (current !== sequence) return
    token.value = credential
    profile.value = app
  } catch { /* 显示公开链接不可用状态 */ }
  finally { if (current === sequence) loading.value = false }
}

watch(() => route.params.accessToken, connect, { immediate: true })
</script>

<template>
  <main class="public-chat">
    <Spin v-if="loading" size="large" />
    <ChatPanel v-else-if="profile" :app-id="profile.id" :config="profile" :token="token" @expired="connect" />
    <Result v-else status="warning" title="对话暂不可用" sub-title="请确认访问链接仍有效。">
      <template #extra><Button @click="connect">重新连接</Button></template>
    </Result>
  </main>
</template>

<style scoped>
.public-chat { width: min(100%, 900px); margin: auto; height: 100vh; height: 100dvh; padding: clamp(14px, 3vw, 36px); display: grid; grid-template-columns: minmax(0, 1fr); align-items: center }
</style>
