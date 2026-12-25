import type { Ref } from 'vue'
import type { Result } from './Result'

export { Result, type Page } from './Result'

type QueryValue = string | number | boolean
type Query = Record<string, QueryValue | QueryValue[] | undefined | null> | URLSearchParams
type Loading = Ref<boolean> | { start(): void; done(): void }
type Options = { token?: string; loading?: Loading }

/** API 仅接收相对于 /api 的路径，认证信息由调用方显式传入。 */
export interface RequestOptions extends Options {
  method?: 'GET' | 'POST' | 'PUT' | 'DELETE'
  params?: Query
  data?: unknown
}

/** 保留 HTTP 状态，区分失效会话、业务错误和网络错误。 */
export class ApiError extends Error {
  /** 为调用方提供可展示的错误消息和 HTTP 状态。 */
  constructor(message: string, readonly status: number) {
    super(message)
  }
}

/** 仅展示服务端业务消息，浏览器底层错误转换为网络提示。 */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message
  if (error instanceof DOMException && error.name === 'TimeoutError') return '请求超时，请稍后重试'
  return '网络异常，请检查连接后重试'
}

/** 保留原调用方式，允许直接传入 Vue 加载状态或进度条。 */
function options(value: Options | Loading = {}): Options {
  return 'value' in value || 'start' in value ? { loading: value } : value
}

/** 无论网络、解析还是业务校验失败，都结束当前加载状态。 */
async function withLoading<T>(loading: Loading | undefined, action: () => Promise<T>): Promise<T> {
  if (!loading) return action()
  if ('value' in loading) loading.value = true
  else loading.start()
  try {
    return await action()
  } finally {
    if ('value' in loading) loading.value = false
    else loading.done()
  }
}

/** 查询参数由 URLSearchParams 统一转义，数组以重复参数名传递。 */
function apiUrl(path: string, params?: Query) {
  const url = new URL('/api/' + path.replace(/^\/+/, ''), window.location.origin)
  if (!url.pathname.startsWith('/api/')) throw new TypeError('无效的 API 路径')
  const entries = params instanceof URLSearchParams ? params.entries() : Object.entries(params ?? {})
  for (const [name, value] of entries) {
    if (value == null) continue
    for (const item of Array.isArray(value) ? value : [value]) {
      url.searchParams.append(name, String(item))
    }
  }
  return url
}

/** 文件和 JSON 请求共用超时、认证头和同源限制，不附带浏览器会话 Cookie。 */
function send(path: string, config: RequestOptions, accept = 'application/json') {
  const { method = 'GET', token, data, params } = config
  const headers = new Headers({ Accept: accept })
  // FormData 的 Content-Type 和 boundary 由浏览器自动生成。
  if (data !== undefined && !(data instanceof FormData)) headers.set('Content-Type', 'application/json')
  if (token) headers.set('Authorization', (import.meta.env.VITE_JWT_AUTH_HEADER_PREFIX || 'JWT') + ' ' + token)
  return fetch(apiUrl(path, params), {
    method,
    headers,
    body: data instanceof FormData ? data : JSON.stringify(data),
    mode: 'same-origin',
    credentials: 'omit',
    signal: AbortSignal.timeout(60_000)
  })
}

/** 同时检查 HTTP 与业务状态，非 JSON 响应使用统一提示。 */
async function parseResult<T>(response: Response): Promise<Result<T>> {
  const result: Result<T> | null = await response.json().catch(() => null)
  if (!response.ok || result?.code !== 200) {
    const fallback = response.status === 403 ? '没有权限访问' : '请求失败，请稍后重试'
    throw new ApiError(result?.message || fallback, response.status)
  }
  return result
}

/** 返回完整标准响应，保留 message、code 与泛型 data。 */
export function request<T>(path: string, config: RequestOptions = {}) {
  return withLoading(config.loading, async () => parseResult<T>(await send(path, config)))
}

/** 读取资源。 */
export function get<T>(path: string, params?: Query, state?: Options | Loading) {
  return request<T>(path, { method: 'GET', params, ...options(state) })
}

/** 新建资源或执行业务操作。 */
export function post<T>(path: string, params?: Query, data?: unknown, state?: Options | Loading) {
  return request<T>(path, { method: 'POST', params, data, ...options(state) })
}

/** 更新资源。 */
export function put<T>(path: string, params?: Query, data?: unknown, state?: Options | Loading) {
  return request<T>(path, { method: 'PUT', params, data, ...options(state) })
}

/** 删除资源，兼容需要同时传递查询参数和正文的接口。 */
export function del<T>(path: string, params?: Query, data?: unknown, state?: Options | Loading) {
  return request<T>(path, { method: 'DELETE', params, data, ...options(state) })
}

/** 兼容现有导出入口，下载附件时复用鉴权和业务错误处理。 */
export const exportExcel = downloadFile
export function downloadFile(fileName: string, path: string, params?: Query, state?: Options | Loading) {
  const config = options(state)
  return withLoading(config.loading, async () => {
    const response = await send(path, { ...config, params }, '*/*')
    const contentType = response.headers.get('Content-Type') || ''
    if (!response.ok || (/json|text\/html/i.test(contentType) && !response.headers.get('Content-Disposition')?.startsWith('attachment'))) {
      await parseResult(response)
      throw new ApiError('未收到下载文件', response.status)
    }
    const link = document.createElement('a')
    link.download = fileName
    link.href = URL.createObjectURL(await response.blob())
    try {
      link.click()
    } finally {
      // 等浏览器开始读取文件后再释放临时地址。
      setTimeout(() => URL.revokeObjectURL(link.href), 0)
    }
  })
}

/** 在当前站点创建 WebSocket，HTTPS 页面自动使用加密连接。 */
export function socket(path: string) {
  const url = new URL(path, window.location.origin)
  if (url.origin !== window.location.origin) throw new TypeError('仅支持同源 WebSocket')
  url.protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  return new WebSocket(url)
}

export default request
