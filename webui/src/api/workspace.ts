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

type Job<T> = { status: 'queued' | 'running' } | { status: 'failed'; message: string } | { status: 'success'; result: T }

/** 后台采集不占用长连接。切换账号后停止轮询，避免旧会话结果混入新页面。 */
async function waitForJob<T>(id: string, token: string): Promise<T> {
  for (let attempt = 0; attempt < 120; attempt++) {
    await new Promise(resolve => setTimeout(resolve, attempt < 10 ? 750 : 2500))
    if (token !== useUserStore().token) throw new ApiError('登录状态已变更，已停止查询任务', 401)
    const { data } = await request<Job<T>>('/dataset/tasks/' + encodeURIComponent(id), { token })
    if (data.status === 'success') return data.result
    if (data.status === 'failed') throw new ApiError(data.message || '文档处理失败', 400)
  }
  throw new ApiError('任务尚未完成，请检查 Celery 工作进程，稍后刷新页面查看结果', 504)
}

/** 调用当前用户的业务接口，上传文件时保留浏览器生成的 multipart 边界。 */
export async function api<T>(path: string, method = 'GET', body?: unknown, params?: Params): Promise<T> {
  const token = useUserStore().token
  try {
    const response = await request<T>(path, { method: method as RequestOptions['method'], data: body, params, token })
    const data = response.data
    if (path.startsWith('/dataset/') && data && typeof data === 'object' && 'task_id' in data && typeof data.task_id === 'string') {
      return await waitForJob<T>(data.task_id, token)
    }
    return response.data
  } catch (error) {
    await reportError(error, token)
    throw error
  }
}
