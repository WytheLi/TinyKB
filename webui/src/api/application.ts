import { ref } from 'vue'
import { message } from 'ant-design-vue'
import { ApiError, request } from '@/request'
import { useUserStore } from '@/stores/user'
import { api, reportError } from './workspace'
import type { Flow } from '@/views/application/workflow'
import type { ModelInfo } from './settings'

export type ParametersMap = Record<string, string | number | boolean | null>
export type FieldValue = string | string[] | boolean
export interface ChatFile {
  id: string; name: string; type: 'image' | 'audio' | 'video' | 'document' | 'other'
  content_type: string; size: number; url: string; generated?: boolean
}
export interface ChatForm {
  node_id: string; runtime_node_id?: string; form_field_list: InputField[]; form_data: Record<string, FieldValue>
}
export type FormSubmission = Pick<ChatForm, 'node_id' | 'runtime_node_id'> & { node_data: Record<string, FieldValue> }
export interface InputField {
  field: string; label: string; input_type?: 'TextInput' | 'SingleSelect' | 'DatePicker' | 'MultiSelect' | 'PasswordInput' | 'SwitchInput' | 'RadioCard'
  default_value?: FieldValue; required: boolean; attrs?: Record<string, unknown>
  option_list?: { key: string; value: string }[]
}
export interface SpeechSettings {
  tts_type?: 'BROWSER' | 'TTS'
  tts_autoplay?: boolean
  stt_autosend?: boolean
  tts_model_id?: string | null
  stt_model_id?: string | null
  tts_model_enable?: boolean
  stt_model_enable?: boolean
  tts_model_params_setting?: ParametersMap
}
export type ModelKind = 'LLM' | 'STT' | 'TTS' | 'RERANKER' | 'IMAGE' | 'TTI'
export interface ModelChoice { label: string; value: string; disabled: boolean }

/** 按应用归属获取模型，保留已停用模型名称，避免编辑其他设置意外改变绑定。 */
export async function modelChoices(id: string | undefined, kind: ModelKind): Promise<ModelChoice[]> {
  const path = id ? '/application/' + id + '/model' : '/model'
  const result = await api<ModelInfo[]>(path, 'GET', undefined, kind === 'LLM' ? undefined : { model_type: kind })
  return result.filter(m => (m.model_type || 'LLM') === kind).map(m => {
    const status = !m.is_active ? '已停用' : m.status === 'DOWNLOAD' ? '下载中'
      : m.status === 'ERROR' ? '下载失败' : m.status && m.status !== 'SUCCESS' ? '下载暂停' : ''
    return { value: m.id, label: m.provider + ' · ' + m.name + (status ? '（' + status + '）' : ''), disabled: !!status }
  })
}

/** 语音与导出均返回二进制文件，失败时仍走项目标准 JSON 错误处理。 */
export async function applicationFile(path: string, body: unknown, token?: string, signal?: AbortSignal) {
  const auth = token ?? useUserStore().token
  try {
    const response = await fetch('/api' + path, {
      method: body === undefined ? 'GET' : 'POST', signal, credentials: 'omit',
      headers: { 'Content-Type': 'application/json', Authorization: (import.meta.env.VITE_JWT_AUTH_HEADER_PREFIX || 'JWT') + ' ' + auth },
      body: JSON.stringify(body)
    })
    if (!response.ok || /json|text\/html/i.test(response.headers.get('content-type') || '')) {
      const error = await response.json().catch(() => null)
      throw new ApiError(error?.message || '无法获取文件', response.status)
    }
    return await response.blob()
  } catch (error) {
    if (!signal?.aborted) await reportError(error, token === undefined ? auth : undefined)
    throw error
  }
}

export interface Resource { id: string; name: string; desc?: string; user_id?: string | number }
export interface RetrievalSettings {
  search_mode: 'embedding' | 'keywords' | 'blend'
  top_n: number
  similarity: number
  max_paragraph_char_number: number
  no_references_setting: { status: 'ai_questioning' | 'designated_answer'; value: string }
}

/** 新建应用与后端使用相同的检索和提示词默认值。 */
export function defaultRetrieval(): RetrievalSettings {
  return {
    search_mode: 'embedding', top_n: 3, similarity: 0.6, max_paragraph_char_number: 5000,
    no_references_setting: { status: 'ai_questioning', value: '{question}' }
  }
}

export const defaultPrompt = '已知信息：\n{data}\n回答要求：\n' +
  '请基于资料使用与问题相同的语言回答，不要提及 <data> 标签。未找到相关信息时请说明并建议咨询技术支持或查阅官方文档。' +
  '使用 Markdown 排版，完整保留相关图片、链接和代码。\n问题：\n{question}'

export interface AppInput extends SpeechSettings {
  type?: 'SIMPLE' | 'WORK_FLOW'
  work_flow?: Flow
  dialogue_number?: number
  problem_optimization_prompt?: string
  model_params_setting?: ParametersMap
  user_input_field_list?: InputField[]
  api_input_field_list?: InputField[]
  show_history?: boolean
  folder_id?: string | null
  file_upload_enable?: boolean
  file_upload_setting?: Record<string, any>
  show_exec?: boolean
  language?: string
  name: string
  desc: string
  model_id: string | null
  multiple_rounds_dialogue: boolean
  problem_optimization: boolean
  dataset_setting: RetrievalSettings
  model_setting: {
    prompt: string; system?: string; no_references_prompt?: string
    reasoning_content_enable?: boolean; reasoning_content_start?: string; reasoning_content_end?: string
  }
  icon?: string
  show_source?: boolean
  dataset_id_list: string[]
  prologue: string
  example: string[]
}
export interface Application extends AppInput {
  id: string; user_id: string | number; update_time: string; is_publish?: boolean
  stt_model?: string; tts_model?: string; clean_time?: number
}
export interface LinkInfo {
  authentication?: boolean; show_history?: boolean; password?: string; show_exec?: boolean; language?: string
  access_token: string; is_active: boolean; access_num: number; white_active: boolean; white_list: string[]; show_source: boolean
}
export interface KeyInfo {
  id: string; secret_key: string; is_active: boolean; create_time: string; allow_cross_domain: boolean; cross_domain_list: string[]
}
export type Vote = '-1' | '0' | '1'
export interface ChatRecord {
  id: string
  problem_text: string
  answer_text: string
  vote_status: Vote
  message_tokens?: number
  answer_tokens?: number
  improve_paragraph_id_list?: string[]
  paragraph_list?: Paragraph[]
  padding_problem_text?: string
  run_time?: number
  operate?: boolean
  execution_details?: Record<string, Record<string, unknown>>
  form_data?: Record<string, FieldValue>
  reasoning_content?: string
  attachments?: ChatFile[]
  pending_form?: ChatForm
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
    const result = await request<T>(path, { token, method: method as 'POST' | 'GET' | 'PUT' | 'DELETE', data: body })
    return result.data
  } catch (error) {
    await reportError(error)
    throw error
  }
}

/** 流消息以空行分隔。缓冲分片使中文多字节字符和跨网络包的事件可完整解析。 */
export async function streamAnswer(
  chatId: string, prompt: string, record: ChatRecord, signal: AbortSignal, publicToken?: string, regenerate = false,
  formData?: Record<string, FieldValue>, submission?: FormSubmission
) {
  const token = publicToken ?? useUserStore().token
  const files: Record<string, { id: string }[]> = {}
  for (const file of record.attachments ?? []) {
    if (!file.generated) (files[file.type + '_list'] ??= []).push({ id: file.id })
  }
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
      body: JSON.stringify({ message: prompt, stream: true, re_chat: regenerate, form_data: formData, ...files, ...submission })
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
          if (chunk.id) record.id = chunk.id
          // 失败帧也包含执行明细，调试抽屉应保留报错节点及已完成的上游步骤。
          if (chunk.execution_details && typeof chunk.execution_details === 'object') record.execution_details = chunk.execution_details
          if (chunk.error) throw new ApiError(chunk.error, 500)
          if (chunk.operate !== undefined) record.operate = chunk.has_sources ?? chunk.operate
          if (chunk.paragraph_list) record.paragraph_list = chunk.paragraph_list
          if (chunk.padding_problem_text) record.padding_problem_text = chunk.padding_problem_text
          if (chunk.reasoning_content) record.reasoning_content = (record.reasoning_content || '') + chunk.reasoning_content
          if (chunk.form) record.pending_form = chunk.form
          if (chunk.attachments) record.attachments = chunk.attachments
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
