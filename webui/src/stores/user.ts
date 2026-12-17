import { ref } from 'vue'
import { defineStore } from 'pinia'
import type { Credentials, PasswordPair, User, Verification } from '@/api/user'
import * as api from '@/api/user'

const tokenKey = 'tinykb.token'

/** 管理当前用户会话，只持久化令牌，刷新后重新读取资料。 */
export const useUserStore = defineStore('user', () => {
  const token = ref(localStorage.getItem(tokenKey) || '')
  const user = ref<User>()

  /** 认证和资料查询都完成后才允许进入工作区。 */
  async function login(credentials: Credentials) {
    const nextToken = await api.login(credentials)
    const profile = await api.profile(nextToken)
    localStorage.setItem(tokenKey, nextToken)
    token.value = nextToken
    user.value = profile
  }

  /** 从服务端恢复已登录用户。 */
  async function restore() {
    user.value = await api.profile(token.value)
  }

  /** 主动退出、改密或令牌失效时同时清除内存和持久化状态。 */
  function clear() {
    token.value = ''
    user.value = undefined
    localStorage.removeItem(tokenKey)
  }

  /** 只有服务端注销成功或已确认令牌失效时才清理本地状态。 */
  async function logout() {
    await api.logout(token.value)
    clear()
  }

  /** 仅使用当前令牌申请改密验证码，邮箱由服务端读取。 */
  function sendCurrentCode() {
    return api.sendEmailToCurrent(token.value)
  }

  /** 登录态改密成功后令牌已被服务端吊销，无需再次请求退出。 */
  async function resetCurrentPassword(body: PasswordPair & { code: string }) {
    await api.resetCurrentPassword(token.value, body)
    clear()
  }

  /** 通过邮箱找回密码时，只清理与该邮箱匹配的登录会话。 */
  async function resetPassword(body: PasswordPair & Verification) {
    await api.resetPassword(body)
    if (user.value?.email.toLowerCase() === body.email.toLowerCase()) clear()
  }

  return { token, user, login, restore, clear, logout, sendCurrentCode, resetCurrentPassword, resetPassword }
})
