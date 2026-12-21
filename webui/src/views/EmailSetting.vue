<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { Button, Form, FormItem, Input, InputNumber, InputPassword, Radio, RadioGroup, Space, Spin, message } from 'ant-design-vue'
import { api } from '@/api/workspace'

const busy = ref(true)
const action = ref<'POST' | 'PUT'>()
const form = reactive({
  email_host: '', email_port: 587, email_host_user: '', email_host_password: '',
  email_use_tls: true, email_use_ssl: false, from_email: ''
})
const security = ref('tls')

/** 回填脱敏后的服务器配置。 */
function fill(settings: Partial<typeof form>) {
  Object.assign(form, settings)
  security.value = form.email_use_tls ? 'tls' : form.email_use_ssl ? 'ssl' : 'none'
}

onMounted(async () => {
  try { fill(await api('/email_setting')) } catch { return } finally { busy.value = false }
})

/** 测试不会保存或发送邮件。保存后用脱敏值替换浏览器中的密码。 */
async function submit(method: 'POST' | 'PUT') {
  if (busy.value || action.value) return
  action.value = method
  try {
    const data = { ...form, email_use_tls: security.value === 'tls', email_use_ssl: security.value === 'ssl' }
    const result = await api<typeof form>('/email_setting', method, data)
    if (method === 'PUT') fill(result)
    message.success(method === 'POST' ? 'SMTP 连接成功' : '邮箱设置已保存')
  } catch { return } finally { action.value = undefined }
}
</script>

<template>
  <section class="wk-panel">
    <h1>邮箱设置</h1>
    <p class="wk-muted">用于注册、找回密码和修改密码的验证码。未保存时使用部署环境中的邮件配置。</p>
    <Spin :spinning="busy">
      <Form :model="form" layout="vertical" style="max-width: 560px" @finish="submit('PUT')">
        <FormItem name="email_host" label="SMTP 主机" required><Input v-model:value.trim="form.email_host" placeholder="smtp.example.com" /></FormItem>
        <FormItem name="email_port" label="端口" required><InputNumber v-model:value="form.email_port" :min="1" :max="65535" :precision="0" /></FormItem>
        <FormItem label="连接安全">
          <RadioGroup v-model:value="security">
            <Radio value="tls">STARTTLS</Radio>
            <Radio value="ssl">SSL/TLS</Radio>
            <Radio value="none">无加密</Radio>
          </RadioGroup>
        </FormItem>
        <FormItem name="email_host_user" label="SMTP 用户名" required><Input v-model:value.trim="form.email_host_user" /></FormItem>
        <FormItem name="email_host_password" label="密码或授权码" required>
          <InputPassword v-model:value="form.email_host_password" autocomplete="new-password" />
          <span class="wk-muted">修改服务器、用户名、端口或加密方式后请重新输入。</span>
        </FormItem>
        <FormItem name="from_email" label="发件人邮箱" required><Input v-model:value.trim="form.from_email" type="email" /></FormItem>
        <Space>
          <Button type="primary" html-type="submit" :loading="action === 'PUT'" :disabled="busy || action === 'POST'">保存</Button>
          <Button :loading="action === 'POST'" :disabled="busy || action === 'PUT'" @click="submit('POST')">测试连接</Button>
        </Space>
      </Form>
    </Spin>
  </section>
</template>
