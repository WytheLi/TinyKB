import { api } from './workspace'

export interface Person {
  id: number
  username: string
  email: string
}
export interface Member extends Omit<Person, 'id'> {
  id: string
  user_id: number
  type: 'manage' | 'member'
}
export type Kind = 'DATASET' | 'APPLICATION' | 'TOOL' | 'MODEL'
export type Operation = 'MANAGE' | 'USE'
export interface Grant {
  id: string
  name: string
  type: Kind
  follow_role?: boolean
  operate: Record<Operation, boolean>
}
export type Matrix = Record<Kind, Grant[]>

/** 团队成员和资源级授权由当前账户的服务端身份决定。 */
export const listMembers = () => api<Member[]>('/team/member')
export const searchPeople = (term: string) =>
  api<Person[]>('/user/list', 'GET', undefined, { email_or_username: term })
export const invite = (ids: number[]) => api<Member[]>('/team/member/_batch', 'POST', ids)
export const removeMember = (id: string) => api<boolean>('/team/member/' + id, 'DELETE')
export const permissions = (id: string) => api<Matrix>('/team/member/' + id)
export const updatePermissions = (id: string, rows: Grant[]) =>
  api<Matrix>('/team/member/' + id, 'PUT', {
    team_member_permission_list: rows.map(row => ({ target_id: row.id, type: row.type, operate: row.operate, ...(row.follow_role !== undefined && { follow_role: row.follow_role }) }))
  })

export interface Provider { provider: string; name: string }
export interface Field { field: string; label: string; input_type: string; required: boolean; default_value?: string }
export interface Parameter {
  field: string
  label: string
  input_type: 'Slider' | 'SingleSelect' | 'TextInput' | 'NumberInput'
  default_value: string | number | boolean
  required: boolean
  attrs: { min?: number; max?: number; step?: number; options?: { label: string; value: string }[] }
}
export interface DownloadInfo {
  message?: string
  down_model_chunk?: { digest: string; index: number; progress: number; status: string }[]
}
export interface ModelInfo {
  id: string
  name: string
  model_type: string
  model_name: string
  provider: string
  credential: Record<string, string>
  is_active: boolean
  user_id?: number
  username?: string
  can_manage?: boolean
  permission_type?: 'PUBLIC' | 'PRIVATE'
  status?: 'SUCCESS' | 'DOWNLOAD' | 'ERROR' | 'PAUSE_DOWNLOAD'
  meta?: DownloadInfo
}

/** 模型管理页与应用编辑器共用模型列表。 */
export const listModels = (query?: Record<string, string | number>) => api<ModelInfo[]>('/model', 'GET', undefined, query)
export const listProviders = () => api<Provider[]>('/provider')
export const modelTypes = (provider: string) =>
  api<{ key: string; value: string }[]>('/provider/model_type_list', 'GET', undefined, { provider })
export const baseModels = (provider: string, model_type: string) =>
  api<{ name: string; desc: string }[]>('/provider/model_list', 'GET', undefined, { provider, model_type })
export const modelForm = (provider: string, model_type: string, model_name: string) =>
  api<Field[]>('/provider/model_form', 'GET', undefined, { provider, model_type, model_name })
/** 仅提交表单可写字段，任务进度由服务器管理。 */
export function saveModel({ id, name, provider, model_type, model_name, is_active, credential, permission_type }: ModelInfo) {
  const method = id || provider === 'model_ollama_provider' ? 'PUT' : 'POST'
  return api<ModelInfo>(id ? '/model/' + id : '/model', method, { name, provider, model_type, model_name, is_active, credential, permission_type })
}
export const modelParamsForm = (id: string) => api<Parameter[]>('/model/' + id + '/model_params_form')
export const saveModelParamsForm = (id: string, fields: Parameter[]) =>
  api<boolean>('/model/' + id + '/model_params_form', 'PUT', fields)
export const pauseDownload = (id: string) => api<boolean>('/model/' + id + '/pause_download', 'PUT')
export const modelMeta = (id: string) =>
  api<Pick<ModelInfo, 'id' | 'status' | 'meta'>>('/model/' + id + '/meta')
export const deleteModel = (id: string) => api<boolean>('/model/' + id, 'DELETE')
