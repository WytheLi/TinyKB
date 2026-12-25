<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { Button, Input, InputPassword, Result, Spin } from 'ant-design-vue'
import { ApiError, request } from '@/request'
import { chatApi, type Application } from '@/api/application'
import ChatPanel from '@/components/workspace/ChatPanel.vue'
import '@/workspace.css'

const route = useRoute()
const profile = ref<Application>()
const loading = ref(false)
const token = ref('')
const password = ref('')
const captcha = ref('')
const challenge = ref<{ enabled: boolean; captcha_id?: string; captcha?: string }>()

/** 只有访问密码验证需要验证码，普通链接不额外发送请求。 */
async function refreshCode() {
  captcha.value = ''
  try {
    challenge.value = (await request<{ enabled: boolean; captcha_id?: string; captcha?: string }>('/user/captcha', { token: '' })).data
  } catch { challenge.value = undefined }
}
const protectedLink = ref(false)
const feedback = ref('')
let sequence = 0

/** 在当前页面内交换临时凭证，不读写管理端的持久化令牌。 */
async function connect() {
  const current = ++sequence
  loading.value = true
  profile.value = undefined
  try {
    const access_token = String(route.params.accessToken)
    const storageKey = 'tinykb.guest.' + access_token
    // 浏览器隐私模式或第三方 iframe 可能禁用持久化存储，仍允许在当前页对话。
    let previous = ''
    try { previous = localStorage.getItem(storageKey) ?? '' } catch { /* 本页独立会话 */ }
    const { data: credential } = await request<string>('/application/authentication', {
      method: 'POST', token: previous, data: {
        access_token, password: password.value || undefined,
        captcha_id: challenge.value?.captcha_id, captcha: captcha.value || undefined
      }
    })
    if (current !== sequence) return
    try { localStorage.setItem(storageKey, credential) } catch { /* 访客凭证仅保留在内存 */ }
    const app = await chatApi<Application>('/application/profile', credential)
    if (current !== sequence) return
    token.value = credential
    profile.value = app
    protectedLink.value = false
  } catch (error) {
    if (current !== sequence) return
    protectedLink.value = error instanceof ApiError && (error.status === 403 || (protectedLink.value && error.status === 400))
    if (protectedLink.value && (challenge.value?.enabled || (error instanceof ApiError && error.message.includes('验证码')))) {
      await refreshCode()
    }
    feedback.value = password.value && error instanceof ApiError ? error.message : ''
  } finally {
    if (current === sequence) {
      password.value = ''
      loading.value = false
    }
  }
}

watch(() => route.params.accessToken, () => {
  password.value = feedback.value = captcha.value = ''
  challenge.value = undefined
  protectedLink.value = false
  void connect()
}, { immediate: true })
</script>

<template>
  <main class="public-chat" :lang="profile?.language || undefined">
    <Spin v-if="loading" size="large" />
    <ChatPanel v-else-if="profile" :app-id="profile.id" :config="profile" :token="token" @expired="connect" />
    <form v-else-if="protectedLink" class="wk-panel wk-stack" @submit.prevent="connect">
      <h2>此对话需要访问密码</h2>
      <InputPassword v-model:value="password" autofocus autocomplete="current-password" placeholder="请输入访问密码" />
      <div v-if="challenge?.enabled" class="wk-toolbar">
        <Input v-model:value="captcha" placeholder="图形验证码" :maxlength="8" style="flex:1" />
        <button type="button" aria-label="刷新验证码" @click="refreshCode"><img :src="challenge.captcha" alt="验证码" /></button>
      </div>
      <span v-if="feedback" role="alert">{{ feedback }}</span>
      <Button type="primary" html-type="submit" :disabled="!password">进入对话</Button>
    </form>
    <Result v-else status="warning" title="对话暂不可用" sub-title="请确认访问链接仍有效。">
      <template #extra><Button @click="connect">重新连接</Button></template>
    </Result>
  </main>
</template>

<style scoped>
form { width: min(100%, 380px); margin: auto }
form h2 { margin: 0 }
[role="alert"] { color: #bc3939 }
.public-chat { width: min(100%, 900px); margin: auto; height: 100vh; height: 100dvh; padding: clamp(14px, 3vw, 36px); display: grid; grid-template-columns: minmax(0, 1fr); align-items: center }
:global(.public-chat:has(.chat-history-pinned)) { width:min(calc(100% - 264px),900px); margin-left:max(264px, calc(50% - 318px)) }
</style>
