import { api, reportError } from './workspace'
import { useUserStore } from '@/stores/user'
import { exportExcel, request } from '@/request'
import type { Page } from './workspace'

export interface ImportedDocument {
  id: string
  name: string
  char_length: number
  paragraph_count: number
  status: '0' | '1' | '2' | '3' | '4'
}
export interface Dataset {
  document_list?: ImportedDocument[]
  embedding_mode_id?: string | null
  folder_id?: string | null
  username?: string
  nick_name?: string
  can_manage?: boolean
  file_size_limit?: number
  file_count_limit?: number
  id: string
  name: string
  desc: string
  type: '0' | '1'
  user_id: number
  document_count: number
  char_length: number
  application_mapping_count: number
  application_id_list: string[]
  meta: { source_url?: string; selector?: string }
}
export interface PreviewParagraph { title: string; content: string; problem_list?: string[] }
export interface Preview { name: string; source_file_id?: string; content: PreviewParagraph[] }
export interface ApplicationRef { id: string; name: string; desc: string }

/** 只有已保存的数据集使用资源路径，首次导入由后端在同一事务中创建。 */
export const list = (page: number, size: number, name: string) =>
  api<Page<Dataset>>('/dataset/' + page + '/' + size, 'GET', undefined, { name: name || undefined })
export const all = () => api<Dataset[]>('/dataset')
export const getDataset = (id: string) => api<Dataset>('/dataset/' + id)
export const remove = (id: string) => api<boolean>('/dataset/' + id, 'DELETE')
export const save = (id: string, body: Partial<Dataset>) => api<Dataset>('/dataset/' + id, 'PUT', body)
export const applications = (id: string) => api<ApplicationRef[]>('/dataset/' + id + '/application')
export const sync = (id: string, sync_type: 'replace' | 'complete') =>
  api<boolean>('/dataset/' + id + '/sync_web', 'PUT', {}, { sync_type, async: 'true' })
export const patterns = () => api<{key: string; value: string}[]>('/dataset/document/split_pattern')
export const split = (data: FormData, id = '') =>
  api<Preview[]>('/dataset' + (id ? '/' + id : '') + '/document/split', 'POST', data)
export const createWeb = (body: object) => api<Dataset>('/dataset/web', 'POST', { ...body, async: true })
export const create = (name: string, desc: string, files: Preview[], titleAsProblem = false, embedding_mode_id?: string, folder_id?: string) =>
  api<Dataset>('/dataset', 'POST', { name, desc, embedding_mode_id, folder_id, documents: documents(files, titleAsProblem) })
export const batch = (id: string, files: Preview[], titleAsProblem = false) =>
  api<ImportedDocument[]>('/dataset/' + id + '/document/_bach', 'POST', documents(files, titleAsProblem))

/** 将预览内容映射为批量写入接口使用的段落数组。 */
function documents(files: Preview[], titleAsProblem: boolean) {
  return files.map(file => ({
    name: file.name.trim(),
    source_file_id: file.source_file_id,
    paragraphs: file.content.map(row => {
      const title = row.title?.trim()
      // 使用编辑后的标题，同时保留已有问题，取消勾选时不污染预览。
      if (!titleAsProblem) return { title: row.title, content: row.content }
      return { ...row, problem_list: row.problem_list ?? (title ? [title] : []) }
    })
  }))
}

export interface Problem {
  id: string
  content: string
  paragraph_count: number
  create_time: string
  update_time: string
}
export interface Segment {
  id: string
  title: string
  content: string
  dataset_id: string
  document_id: string
  document_name?: string
  problem_list?: Problem[]
}
export interface NamedResource { id: string; name: string }

/** 问题选择器和管理页共用分页、搜索。 */
export const questions = (id: string, content: string, current = 1, size = 20) =>
  api<Page<Problem>>('/dataset/' + id + '/problem/' + current + '/' + size, 'GET', undefined, { content })

/** 通过同一层级路径操作关联，解除关联后仍可在问题库复用。 */
export function relate(item: Segment, problemId: string, remove = false) {
  return api<boolean>('/dataset/' + item.dataset_id + '/document/' + item.document_id + '/paragraph/' +
    item.id + '/problem/' + problemId + (remove ? '/un_association' : '/association'), 'PUT')
}

/** 下载浏览器本地生成的 UTF-8 文本，及时释放临时地址。 */
export function downloadText(name: string, body: string, mime = 'text/markdown') {
  const anchor = document.createElement('a')
  anchor.href = URL.createObjectURL(new Blob(['\uFEFF', body], { type: mime + ';charset=utf-8' }))
  anchor.download = name.replace(/[\\/:*?"<>|]/g, '_')
  anchor.click()
  setTimeout(() => URL.revokeObjectURL(anchor.href), 1000)
}

export interface DatasetModel extends NamedResource {
  model_name: string
  status: string
  is_active: boolean
}

/** 仅获取指定用途的候选模型，服务端提交时会再次检查归属。 */
export const embeddingModels = () => api<DatasetModel[]>('/model', 'GET', undefined, { model_type: 'EMBEDDING' })
export const generationModels = (id: string) => api<DatasetModel[]>('/dataset/' + id + '/model')

/** 可取消的长任务只需等待队列确认，文档页负责轮询实际进度。 */
export async function submitTask(path: string, data?: unknown) {
  const token = useUserStore().token
  try {
    await request(path, { token, method: 'PUT', params: { async: 'true' }, data })
  } catch (error) {
    await reportError(error, token)
    throw error
  }
}

/** 重建知识库全部向量或指定文档内满足条件的分段。 */
export const rebuild = (id: string, ids?: string[], state_list?: string[]) =>
  submitTask('/dataset/' + id + (ids ? '/document/batch_refresh' : '/re_embedding'),
    ids ? { id_list: ids, state_list } : undefined)

/** 全库、整篇文档和手选分段使用不同的校验与资源层级。 */
export function generate(id: string, model_id: string, prompt: string, ids: string[], doc?: string, state_list?: string[]) {
  const root = '/dataset/' + id
  const options = { model_id, prompt, state_list }
  if (!ids.length) return submitTask(root + '/generate_related', options)
  const url = root + '/document' + (doc ? '/' + doc + '/paragraph' : '') + '/batch_generate_related'
  if (doc) return api<boolean>(url, 'PUT', { ...options, paragraph_id_list: ids }, { async: 'true' })
  return submitTask(url, { ...options, document_id_list: ids })
}

export const createQA = (data: FormData) => api<Dataset>('/dataset/qa', 'POST', data)
export const uploadSheet = (id: string, kind: 'qa' | 'table', data: FormData) =>
  api<ImportedDocument[]>('/dataset/' + id + '/document/' + kind, 'POST', data)

/** 模板和导出均通过当前账号的授权请求获取二进制文件。 */
export async function downloadSheet(name: string, path: string, type?: 'excel' | 'csv') {
  const suffix = type === 'csv' ? '.csv' : '.xlsx'
  await downloadFile(name + suffix, path, type)
}

/** 原件和 ZIP 必须携带工作区令牌下载，不暴露固定公开链接。 */
export async function downloadFile(name: string, path: string, type?: 'excel' | 'csv') {
  const token = useUserStore().token
  try {
    await exportExcel(name, path, type ? { type } : undefined, { token })
  } catch (error) { await reportError(error, token) }
}

/** 一次建立所选问题与多个文档内分段的关联。 */
export const batchRelate = (id: string, problem_id_list: string[], rows: Segment[]) =>
  api<boolean>('/dataset/' + id + '/problem/_batch', 'POST', {
    problem_id_list, paragraph_list: rows.map(row => ({ paragraph_id: row.id, document_id: row.document_id }))
  })
