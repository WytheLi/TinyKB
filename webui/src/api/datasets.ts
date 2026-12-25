import { api, reportError } from './workspace'
import { useUserStore } from '@/stores/user'
import { exportExcel } from '@/request'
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
export interface Preview { name: string; content: PreviewParagraph[] }
export interface ApplicationRef { id: string; name: string; desc: string }

/** 只有已保存的数据集使用资源路径，首次导入由后端在同一事务中创建。 */
export const list = (page: number, size: number, name: string) =>
  api<Page<Dataset>>('/dataset/' + page + '/' + size, 'GET', undefined, { name: name || undefined })
export const getDataset = (id: string) => api<Dataset>('/dataset/' + id)
export const remove = (id: string) => api<boolean>('/dataset/' + id, 'DELETE')
export const save = (id: string, body: Partial<Dataset>) => api<Dataset>('/dataset/' + id, 'PUT', body)
export const applications = (id: string) => api<ApplicationRef[]>('/dataset/' + id + '/application')
export const sync = (id: string, sync_type: 'replace' | 'complete') =>
  api<boolean>('/dataset/' + id + '/sync_web', 'PUT', {}, { sync_type, async: 'true' })
export const patterns = () => api<{key: string; value: string}[]>('/dataset/document/split_pattern')
export const split = (data: FormData) => api<Preview[]>('/dataset/document/split', 'POST', data)
export const createWeb = (body: object) => api<Dataset>('/dataset/web', 'POST', { ...body, async: true })
export const create = (name: string, desc: string, files: Preview[], titleAsProblem = false, embedding_mode_id?: string) =>
  api<Dataset>('/dataset', 'POST', { name, desc, embedding_mode_id, documents: documents(files, titleAsProblem) })
export const batch = (id: string, files: Preview[], titleAsProblem = false) =>
  api<ImportedDocument[]>('/dataset/' + id + '/document/_bach', 'POST', documents(files, titleAsProblem))

/** 将预览内容映射为批量写入接口使用的段落数组。 */
function documents(files: Preview[], titleAsProblem: boolean) {
  return files.map(file => ({
    name: file.name.trim(),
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

/** 提交整个知识库或已选文档的向量重建任务。 */
export const rebuild = (id: string, ids?: string[]) =>
  api<boolean>('/dataset/' + id + (ids ? '/document/batch_refresh' : '/re_embedding'), 'PUT',
    ids ? { id_list: ids } : undefined, { async: 'true' })

/** 整篇文档和手选分段使用不同的后端校验及资源层级。 */
export function generate(id: string, model_id: string, prompt: string, ids: string[], doc?: string) {
  const url = '/dataset/' + id + '/document' + (doc ? '/' + doc + '/paragraph' : '') + '/batch_generate_related'
  return api<boolean>(url, 'PUT', {
    model_id, prompt, ...(doc ? { paragraph_id_list: ids } : { document_id_list: ids })
  }, { async: 'true' })
}

export const createQA = (data: FormData) => api<Dataset>('/dataset/qa', 'POST', data)
export const uploadSheet = (id: string, kind: 'qa' | 'table', data: FormData) =>
  api<ImportedDocument[]>('/dataset/' + id + '/document/' + kind, 'POST', data)

/** 模板和导出均通过当前账号的授权请求获取二进制文件。 */
export async function downloadSheet(name: string, path: string, type?: 'excel' | 'csv') {
  const token = useUserStore().token
  const suffix = type === 'csv' ? '.csv' : '.xlsx'
  try {
    await exportExcel(name + suffix, path, type ? { type } : undefined, { token })
  } catch (error) { await reportError(error, token) }
}

/** 一次建立所选问题与多个文档内分段的关联。 */
export const batchRelate = (id: string, problem_id_list: string[], rows: Segment[]) =>
  api<boolean>('/dataset/' + id + '/problem/_batch', 'POST', {
    problem_id_list, paragraph_list: rows.map(row => ({ paragraph_id: row.id, document_id: row.document_id }))
  })
