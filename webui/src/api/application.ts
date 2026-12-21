import { ref } from 'vue'
import { message } from 'ant-design-vue'
import { ApiError, request } from '@/request'
import { useUserStore } from '@/stores/user'
import { api, reportError } from './workspace'

export interface Resource { id: string; name: string; desc?: string; user_id?: string | number }
export interface AppInput {
  name: string
  desc: string
  model_id: string | null
  multiple_rounds_dialogue: boolean
  dataset_id_list: string[]
  prologue: string
  example: string[]
}
export interface Application extends AppInput { id: string; user_id: string | number; update_time: string }
export interface LinkInfo { access_token: string; is_active: boolean }
export interface KeyInfo { id: string; secret_key: string; is_active: boolean; create_time: string }
export type Vote = '-1' | '0' | '1'
export interface ChatRecord {
  id: string
  problem_text: string
  answer_text: string
  vote_status: Vote
  message_tokens?: number
  answer_tokens?: number
  improve_paragraph_id_list?: string[]
}
export interface Paragraph {
  id: string
  title: string
  content: string
  dataset_id: string
  document_id: string
  dataset_name: string
  document_name: string
  similarity: number
  star_num?: number
  trample_num?: number
  is_active?: boolean
}

/** 对操作按钮防重，API 已统一展示失败原因，失败时保留表单内容。 */
export function useJob() {
  const busy = ref(false)

  /** 异步任务结束后始终恢复按钮。 */
  async function run(action: () => Promise<void>) {
    if (busy.value) return
    busy.value = true
    try {
      await action()
    } catch (error) {
      // 业务错误已由请求层展示，其他异常保留诊断信息。
      if (!(error instanceof ApiError)) console.error(error)
    } finally {
      busy.value = false
    }
  }
  return { busy, run }
}

/** 复制链接、代码片段或对话结果，提示无法访问剪贴板的浏览器。 */
export async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    message.success('复制成功')
  } catch {
    message.warning('浏览器无法访问剪贴板，请手动复制')
  }
}

/** 对外分享始终使用当前站点的页面根路径。 */
export function chatURL(link: LinkInfo) {
  return location.origin + '/chat/' + encodeURIComponent(link.access_token)
}

/** 预览使用登录态，分享窗口显式传入独立令牌，空字符串表示尚未交换凭证。 */
export async function chatApi<T>(path: string, token?: string, body?: unknown, method = body ? 'POST' : 'GET') {
  if (token === undefined) return api<T>(path, method, body)
  try {
    const result = await request<T>(path, { token, method: method as 'POST' | 'GET' | 'PUT', data: body })
    return result.data
  } catch (error) {
    await reportError(error)
    throw error
  }
}

/** 流消息以空行分隔。缓冲分片使中文多字节字符和跨网络包的事件可完整解析。 */
export async function streamAnswer(
  chatId: string, prompt: string, record: ChatRecord, signal: AbortSignal, publicToken?: string
) {
  const token = publicToken ?? useUserStore().token
  try {
    const response = await fetch('/api/application/chat_message/' + encodeURIComponent(chatId), {
      method: 'POST',
      credentials: 'omit',
      signal,
      headers: {
        'Content-Type': 'application/json',
        Accept: 'text/event-stream',
        Authorization: (import.meta.env.VITE_JWT_AUTH_HEADER_PREFIX || 'JWT') + ' ' + token
      },
      body: JSON.stringify({ message: prompt })
    })
    if (!response.ok || !response.body || response.headers.get('content-type')?.includes('json')) {
      const data = await response.json().catch(() => null)
      throw new ApiError(data?.message || '对话连接失败', response.status)
    }
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
    let buffer = ''
    try {
      while (true) {
        const { value, done } = await reader.read()
        buffer += done ? '\n\n' : value
        const events = buffer.split(/\r?\n\r?\n/)
        buffer = events.pop() || ''
        for (const block of events) {
          const payload = block.split(/\r?\n/).filter(line => line.startsWith('data:'))
            .map(line => line.slice(5).trimStart()).join('\n')
          if (!payload) continue
          const chunk = JSON.parse(payload)
          if (chunk.error) throw new ApiError(chunk.error, 500)
          if (chunk.id) record.id = chunk.id
          record.answer_text += chunk.content || ''
          if (chunk.is_end) return
        }
        if (done) throw new ApiError('对话意外中断，请重试', 502)
      }
    } finally {
      await reader.cancel().catch(() => undefined)
    }
  } catch (error) {
    if (!signal.aborted) {
      await reportError(error, publicToken === undefined ? token : undefined)
      throw error
    }
  }
}
