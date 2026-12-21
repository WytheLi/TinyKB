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
export type Kind = 'DATASET' | 'APPLICATION'
export type Operation = 'MANAGE' | 'USE'
export interface Grant {
  id: string
  name: string
  type: Kind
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
    team_member_permission_list: rows.map(row => ({ target_id: row.id, type: row.type, operate: row.operate }))
  })

export interface Provider { provider: string; name: string }
export interface Field { field: string; label: string; input_type: string; required: boolean }
export interface ModelInfo {
  id: string
  name: string
  model_type: string
  model_name: string
  provider: string
  credential: Record<string, string>
  is_active: boolean
}

/** 模型管理页与应用编辑器共用模型列表。 */
export const listModels = () => api<ModelInfo[]>('/model')
export const listProviders = () => api<Provider[]>('/provider')
export const modelTypes = (provider: string) =>
  api<{ key: string; value: string }[]>('/provider/model_type_list', 'GET', undefined, { provider })
export const baseModels = (provider: string, model_type: string) =>
  api<{ name: string; desc: string }[]>('/provider/model_list', 'GET', undefined, { provider, model_type })
export const modelForm = (provider: string, model_type: string, model_name: string) =>
  api<Field[]>('/provider/model_form', 'GET', undefined, { provider, model_type, model_name })
export const saveModel = ({ id, ...body }: ModelInfo) =>
  api<ModelInfo>(id ? '/model/' + id : '/model', id ? 'PUT' : 'POST', body)
export const deleteModel = (id: string) => api<boolean>('/model/' + id, 'DELETE')
