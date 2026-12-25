<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { onBeforeRouteLeave, useRouter } from 'vue-router'
import { KeyOutlined, LockOutlined, MailOutlined, UserOutlined } from '@ant-design/icons-vue'
import { Button, Form, FormItem, Input, InputPassword, message } from 'ant-design-vue'
import type { FormInstance } from 'ant-design-vue'
import type { Rule } from 'ant-design-vue/es/form'
import type { Verification } from '@/api/user'
import * as api from '@/api/user'
import { reportAccountError } from '@/accountError'
import { useUserStore } from '@/stores/user'

/** 页面路由和已登录用户的改密弹窗使用相同的密码、验证码规则。 */
export type Mode = 'login' | 'register' | 'forgot_password' | 'reset_password' | 'initial_password' | 'current'
const { mode } = defineProps<{ mode: Mode }>()
const router = useRouter()
const session = useUserStore()
const form = ref<FormInstance>()
const sending = ref(false)
const submitting = ref(false)
// 注册开关由服务端决定，在配置返回前隐藏入口。
const registration = ref(false)
const challenge = ref<{captcha: string; captcha_id: string}>()
const captchaRequired = ref(false)
let captchaRevision = 0
/** 刷新或重试时废弃旧验证码，防止慢响应覆盖新图片。 */
async function reloadCaptcha() {
  const revision = ++captchaRevision
  challenge.value = undefined
  fields.captcha = ''
  try {
    const next = await api.captcha()
    if (revision === captchaRevision) challenge.value = next
  } catch (error) { reportAccountError(error) }
}
const fields = reactive({
  username: '',
  password: '',
  captcha: '',
  re_password: '',
  email: mode === 'current' ? session.user?.email ?? '' : '',
  code: ''
})

const actions = {
  login: '登录',
  register: '注册',
  forgot_password: '立即验证',
  reset_password: '确认修改',
  initial_password: '确认修改',
  current: '修改密码'
}

/** 校验确认密码，注册和两种改密入口保持一致。 */
async function confirmPassword(_: Rule, value: string) {
  if (value && value !== fields.password) throw new Error('密码不一致')
}

const rules: Record<string, Rule[]> = {
  username: [{ required: true, whitespace: true, message: '请输入用户名', trigger: 'blur' }],
  password: [
    { required: true, message: '请输入密码', trigger: 'blur' },
    { min: 6, max: 30, message: '密码长度为 6 到 30 个字符', trigger: 'blur' }
  ],
  re_password: [
    { required: true, message: '请再次输入密码', trigger: 'blur' },
    { validator: confirmPassword, trigger: 'blur' }
  ],
  email: [
    { required: true, message: '请输入邮箱', trigger: 'blur' },
    { type: 'email', message: '请输入有效的邮箱地址', trigger: 'blur' }
  ],
  captcha: [{ required: true, whitespace: true, message: '请输入图形验证码' }],
  code: [
    { required: true, message: '请输入验证码', trigger: 'blur' },
    { pattern: /^\d{6}$/, message: '请输入 6 位数字验证码', trigger: 'blur' }
  ]
}
if (mode === 'register') {
  // 登录允许邮箱，只有创建用户名时才限制用户名长度。
  rules.username.push({ min: 6, max: 20, message: '用户名长度为 6 到 20 个字符', trigger: 'blur' })
}

// 重置页刷新后从当前历史条目恢复数据，避免验证码写入新链接和服务器访问日志。
onMounted(() => {
  if (mode === 'login' || mode === 'register') {
    void api.systemProfile().then(profile => {
      registration.value = profile.allow_registration
      captchaRequired.value = mode === 'login' && !!profile.login_captcha
      if (captchaRequired.value) void reloadCaptcha()
      if (!registration.value && mode === 'register') void router.replace('/login')
    }).catch(() => { /* 配置请求失败时由注册接口判断是否允许开户。 */ })
  }
  if (mode !== 'reset_password') return
  const proof: Verification | undefined = history.state?.verification
  if (!proof?.code || !proof.email) {
    void router.replace({ name: 'forgot_password' })
    return
  }
  fields.code = proof.code
  fields.email = proof.email
})

// 离开重置页就丢弃验证信息，同时保留路由器的历史记录字段。
onBeforeRouteLeave(() => {
  if (mode === 'reset_password' && history.state?.verification) {
    history.replaceState({ ...history.state, verification: null }, '')
  }
})

/** 已登录改密只向账户绑定邮箱发信，其余入口先单独验证邮箱字段。 */
async function sendEmail() {
  if (sending.value || submitting.value) return
  sending.value = true
  try {
    if (mode === 'current') {
      await session.sendCurrentCode()
    } else {
      const valid = await form.value?.validateFields(['email']).catch(() => null)
      if (!valid) return
      await api.sendEmail(fields.email, mode === 'register' ? 'register' : 'reset_password')
    }
    message.success('发送验证码成功')
  } catch (error) {
    if (reportAccountError(error)) await router.replace({ name: 'login' })
  } finally {
    sending.value = false
  }
}

/** 只提交当前表单需要的字段，验证失败留在原页并保留表单。 */
async function submit() {
  if (submitting.value || sending.value) return
  submitting.value = true
  const { username, email, code, password, re_password } = fields
  try {
    switch (mode) {
      case 'login':
        if (captchaRequired.value && !challenge.value) return message.warning('请先刷新图形验证码')
        await session.login({ username, password, ...(challenge.value && { captcha_id: challenge.value.captcha_id, captcha: fields.captcha }) })
        await router.push({ name: 'home' })
        return
      case 'register':
        await api.register({ username, email, code, password, re_password })
        message.success('注册成功')
        break
      case 'initial_password':
        await api.initialPassword(session.token, { password, re_password })
        session.clear()
        message.success('密码已更新，请重新登录')
        break
      case 'forgot_password':
        await api.checkCode({ email, code }, 'reset_password')
        await router.push({ name: 'reset_password', state: { verification: { email, code } } })
        return
      case 'reset_password':
        await session.resetPassword({ email, code, password, re_password })
        message.success('修改密码成功')
        break
      case 'current':
        await session.resetCurrentPassword({ code, password, re_password })
        message.success('修改密码成功，请重新登录')
    }
    await router.push({ name: 'login' })
  } catch (error) {
    if (captchaRequired.value) void reloadCaptcha()
    if (reportAccountError(error)) await router.replace({ name: 'login' })
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <Form ref="form" :model="fields" :rules="rules" layout="vertical" :required-mark="false" @finish="submit">
    <FormItem v-if="mode === 'login' || mode === 'register'" name="username" label="用户名">
      <Input
        v-model:value.trim="fields.username"
        size="large"
        autocomplete="username"
        :placeholder="mode === 'login' ? '请输入用户名或邮箱' : '请输入用户名'"
      >
        <template #prefix><UserOutlined /></template>
      </Input>
    </FormItem>

    <FormItem v-if="mode !== 'forgot_password'" name="password" :label="mode === 'reset_password' || mode === 'current' ? '新密码' : '密码'">
      <InputPassword
        v-model:value="fields.password"
        size="large"
        :autocomplete="mode === 'login' ? 'current-password' : 'new-password'"
        placeholder="请输入密码"
      >
        <template #prefix><LockOutlined /></template>
      </InputPassword>
    </FormItem>
    <FormItem v-if="captchaRequired" name="captcha" label="图形验证码">
      <div style="display:flex;gap:10px;align-items:center">
        <Input v-model:value.trim="fields.captcha" size="large" :maxlength="8" placeholder="输入图中字符" autocomplete="off" />
        <button type="button" aria-label="刷新图形验证码" style="border:0;background:none;padding:0;cursor:pointer" @click="reloadCaptcha">
          <img v-if="challenge" :src="challenge.captcha" alt="图形验证码" width="132" height="42" />
          <span v-else style="white-space:nowrap">重新加载</span>
        </button>
      </div>
    </FormItem>
    <FormItem v-if="mode !== 'login' && mode !== 'forgot_password'" name="re_password" label="确认密码">
      <InputPassword v-model:value="fields.re_password" size="large" autocomplete="new-password" placeholder="请再次输入密码">
        <template #prefix><LockOutlined /></template>
      </InputPassword>
    </FormItem>

    <template v-if="mode === 'register' || mode === 'forgot_password' || mode === 'current'">
      <FormItem name="email" label="邮箱">
        <Input
          v-model:value.trim="fields.email"
          size="large"
          inputmode="email"
          autocomplete="email"
          placeholder="请输入邮箱"
          :disabled="mode === 'current'"
        >
          <template #prefix><MailOutlined /></template>
        </Input>
      </FormItem>
      <FormItem name="code" label="验证码">
        <div class="code-field">
          <Input
            v-model:value.trim="fields.code"
            size="large"
            autocomplete="one-time-code"
            inputmode="numeric"
            placeholder="请输入验证码"
          >
            <template #prefix><KeyOutlined /></template>
          </Input>
          <Button size="large" :loading="sending" :disabled="submitting" @click="sendEmail">获取验证码</Button>
        </div>
      </FormItem>
    </template>

    <div v-if="mode === 'login'" class="login-links">
      <RouterLink v-if="registration" to="/register">注册</RouterLink>
      <RouterLink to="/forgot_password">忘记密码</RouterLink>
    </div>
    <Button type="primary" html-type="submit" size="large" block :loading="submitting" :disabled="sending">
      {{ actions[mode] }}
    </Button>
  </Form>
</template>

<style scoped>
.code-field,
.login-links {
  display: flex;
  gap: 12px;
  justify-content: space-between;
}
.code-field .ant-input-affix-wrapper {
  min-width: 0;
}
.login-links {
  margin-bottom: 26px;
}
:deep(.ant-input-prefix) {
  color: #728481;
  margin-inline-end: 10px;
}
:deep(.ant-form-item-label > label) {
  font-weight: 500;
}
.ant-btn-primary {
  font-weight: 600;
}
</style>
