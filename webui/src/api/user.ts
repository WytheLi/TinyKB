import { get, post } from '@/request'

export { ApiError, errorMessage } from '@/request'

/** 当前登录用户的基本资料。 */
export interface User {
  id: string | number
  username: string
  email: string
  role?: 'ADMIN' | 'USER' | 'SESSION'
  must_change_password?: boolean
  nick_name?: string
  phone?: string
  is_active?: boolean
  date_joined?: string
  language?: string
}

/** 公开配置只用于控制登录入口和显示版本，最终授权由后端完成。 */
export async function systemProfile() {
  return (await get<{ version: string; allow_registration: boolean; login_captcha?: boolean }>('/profile')).data
}

/** 首次登录只用当前的临时密码会话换取正式密码。 */
export function initialPassword(token: string, passwords: PasswordPair) {
  return request<boolean>('/current/initial_password', passwords, token)
}

/** 登录凭证，username 也可填写邮箱。 */
export interface Credentials {
  username: string
  password: string
  captcha?: string
  captcha_id?: string
}

/** 验证码按用途隔离，保留以 0 开头的数字。 */
export type Purpose = 'register' | 'reset_password'
export interface Verification {
  email: string
  code: string
}

/** 新密码及确认密码通过服务端再次比对。 */
export interface PasswordPair {
  password: string
  re_password: string
}

/** 账户接口统一使用 /user 前缀，对外仍直接返回标准响应中的业务数据。 */
async function request<T>(path: string, body?: object, token?: string): Promise<T> {
  const url = '/user' + path
  const result = body === undefined
    ? await get<T>(url, undefined, { token })
    : await post<T>(url, undefined, body, { token })
  return result.data
}

/** 图片和一次性标识必须成对刷新。 */
export function captcha() {
  return request<{ captcha: string; captcha_id: string }>('/captcha')
}

/** 登录并获取令牌。 */
export function login(body: Credentials) {
  return request<string>('/login', body)
}

/** 从当前令牌恢复登录资料。 */
export function profile(token: string) {
  return request<User>('', undefined, token)
}

/** 注销当前令牌。 */
export function logout(token: string) {
  return request<boolean>('/logout', {}, token)
}

/** 通过邮箱验证码创建账户。 */
export function register(body: Credentials & PasswordPair & Verification) {
  return request<string>('/register', body)
}

/** 为注册或重置密码发送验证码。 */
export function sendEmail(email: string, type: Purpose) {
  return request<boolean>('/send_email', { email, type })
}

/** 找回密码第一步，验证码将在最终改密时再次校验。 */
export function checkCode(body: Verification, type: Purpose) {
  return request<boolean>('/check_code', { ...body, type })
}

/** 找回密码第二步，连同新密码提交验证信息。 */
export function resetPassword(body: Verification & PasswordPair) {
  return request<boolean>('/re_password', body)
}

/** 当前用户的邮箱由后端从登录状态中读取。 */
export function sendEmailToCurrent(token: string) {
  return request<boolean>('/current/send_email', {}, token)
}

/** 登录态改密不允许传入其他用户的邮箱。 */
export function resetCurrentPassword(token: string, body: PasswordPair & { code: string }) {
  return request<boolean>('/current/reset_password', body, token)
}
