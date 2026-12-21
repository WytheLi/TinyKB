import { api } from './workspace'
import type { Page } from './workspace'

export interface Dataset {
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
  api<boolean>('/dataset/' + id + '/sync_web', 'PUT', {}, { sync_type })
export const patterns = () => api<{key: string; value: string}[]>('/dataset/document/split_pattern')
export const split = (data: FormData) => api<Preview[]>('/dataset/document/split', 'POST', data)
export const createWeb = (body: object) => api<Dataset>('/dataset/web', 'POST', body)
export const create = (name: string, desc: string, files: Preview[]) =>
  api<Dataset>('/dataset', 'POST', { name, desc, documents: documents(files) })
export const batch = (id: string, files: Preview[]) =>
  api<unknown>('/dataset/' + id + '/document/_bach', 'POST', documents(files))

/** 将预览内容映射为批量写入接口使用的段落数组。 */
function documents(files: Preview[]) {
  return files.map(file => ({ name: file.name, paragraphs: file.content }))
}
