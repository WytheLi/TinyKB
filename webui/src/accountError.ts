import { message } from 'ant-design-vue'
import { ApiError, errorMessage } from '@/request'
import { useUserStore } from '@/stores/user'

/** 统一展示账户操作错误。仅在登录失效时清理会话，由当前页面决定跳转方式。 */
export function reportAccountError(error: unknown): boolean {
  message.error(errorMessage(error))
  if (!(error instanceof ApiError) || error.status !== 401) return false
  useUserStore().clear()
  return true
}
