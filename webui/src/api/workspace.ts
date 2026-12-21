import { message } from 'ant-design-vue'
import type { RequestOptions } from '@/request'
import { ApiError, errorMessage, request } from '@/request'
import { useUserStore } from '@/stores/user'
import router from '@/router'

export type Params = Record<string, string | number | undefined>
export interface Page<T> { records: T[]; total: number; current: number; size: number }

/** 按服务端实际页码更新滚动列表，避免记录减少后重复追加末页。 */
export function mergePage<T>(rows: T[], { current, size, records }: Page<T>) {
  return rows.slice(0, (current - 1) * size).concat(records)
}

/** 统一展示请求错误。公开聊天使用独立凭证，不影响后台登录状态。 */
export async function reportError(error: unknown, token?: string) {
  const session = useUserStore()
  message.error(errorMessage(error))
  if (error instanceof ApiError && error.status === 401 && token && token === session.token) {
    session.clear()
    await router.replace('/login')
  }
}

/** 调用当前用户的业务接口，上传文件时保留浏览器生成的 multipart 边界。 */
export async function api<T>(path: string, method = 'GET', body?: unknown, params?: Params): Promise<T> {
  const token = useUserStore().token
  try {
    const response = await request<T>(path, { method: method as RequestOptions['method'], data: body, params, token })
    return response.data
  } catch (error) {
    await reportError(error, token)
    throw error
  }
}
