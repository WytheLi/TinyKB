import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

const username = 'tester'
const password = 'Test-password1'
const email = 'tester@example.org'
const code = '012345'
const credentials = { username, password }
const proof = { email, code }
const passwords = { password, re_password: password }

/** 记录提交内容以核对接口契约，所有测试均不发真实邮件。 */
async function mockApi(page: Page) {
  await page.route('**/api/profile', route => route.fulfill({ json: { code: 200, message: 'success', data: { allow_registration: true, version: 'test' } } }))
  const calls: { path: string; body: unknown; authorization?: string }[] = []
  // 导航页面会加载本人的应用、数据集和团队。账户测试期间不访问本机业务数据。
  await page.route(url => /^\/api\/(application|dataset|team)(\/|$)/.test(url.pathname), async route => {
    const data = route.request().url().includes('/team/') ? [] : { records: [], total: 0 }
    await route.fulfill({ json: { code: 200, data, message: 'success' } })
  })
  await page.route((url) => /^\/api\/user(?:\/|$)/.test(url.pathname), async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname.slice('/api/user'.length)
    const body = request.postDataJSON()
    const authorization = request.headers().authorization
    calls.push({ path, body, authorization })
    let data: unknown = true
    if (path === '/login') data = 'test-token'
    if (path === '') data = { username, email, id: 1 }
    await route.fulfill({ json: { code: 200, message: 'success', data } })
  })
  return calls
}

/** 填写新密码与确认密码。 */
async function fillPasswords(page: Page) {
  await page.getByPlaceholder('请输入密码').fill(password)
  await page.getByPlaceholder('请再次输入密码').fill(password)
}

/** 验证受保护路由重定向登录，完成登录后获取资料。 */
async function login(page: Page) {
  await page.goto('/dataset')
  await page.getByPlaceholder('请输入用户名或邮箱').fill(username)
  await page.getByPlaceholder('请输入密码').fill(password)
  await page.getByRole('button', { name: '登录' }).click()
  await expect(page).toHaveURL('/')
  await expect(page.getByTitle(username)).toBeVisible()
}

test('登录、刷新、四项导航及退出', async ({ page }) => {
  const calls = await mockApi(page)
  await login(page)
  expect(calls[0]).toMatchObject({ path: '/login', body: credentials })
  expect(calls[1]).toMatchObject({ path: '', authorization: 'JWT test-token' })
  await page.reload()
  await expect(page.getByTitle(username)).toBeVisible()
  expect(calls[2]).toMatchObject({ path: '', authorization: 'JWT test-token' })
  for (const [title, path] of [['首页', '/first'], ['应用', '/app'], ['数据集', '/dataset'], ['数据设置', '/setting']]) {
    await page.getByRole('link', { name: title }).click()
    await expect(page).toHaveURL(path)
    await expect(page.getByRole('heading', { name: title })).toBeVisible()
  }
  await page.getByTitle(username).click()
  await page.getByText('退出').click()
  await expect(page).toHaveURL('/login')
  expect(calls.at(-1)).toMatchObject({ path: '/logout', authorization: 'JWT test-token' })
  await page.goto('/')
  await expect(page).toHaveURL('/login')
})

test('注册校验、发信以及成功返回登录页', async ({ page }) => {
  const calls = await mockApi(page)
  await page.setViewportSize({ width: 375, height: 812 })
  await page.goto('/login')
  await page.getByText('注册').click()
  await page.getByText('获取验证码').click()
  await expect(page.getByText('请输入邮箱')).toBeVisible()
  expect(calls).toHaveLength(0)
  await page.getByPlaceholder('请输入邮箱').fill(email)
  await page.getByText('获取验证码').click()
  await expect(page.getByText('发送验证码成功')).toBeVisible()
  expect(calls[0]).toMatchObject({ path: '/send_email', body: { email, type: 'register' } })
  await page.getByPlaceholder('请输入用户名').fill(username)
  await fillPasswords(page)
  await page.getByPlaceholder('请输入验证码').fill(code)
  await page.getByPlaceholder('请再次输入密码').fill('oops')
  await page.getByRole('button', { name: '注册' }).click()
  await expect(page.getByText('密码不一致')).toBeVisible()
  expect(calls).toHaveLength(1)
  await page.getByPlaceholder('请再次输入密码').fill(password)
  await page.getByRole('button', { name: '注册' }).click()
  await expect(page).toHaveURL('/login')
  expect(calls[1]).toMatchObject({ path: '/register', body: { username, ...proof, ...passwords } })
})

test('找回密码校验成功后刷新页面仍可改密', async ({ page }) => {
  const calls = await mockApi(page)
  await page.goto('/login')
  await page.getByText('忘记密码').click()
  await page.getByPlaceholder('请输入邮箱').fill(email)
  await page.getByText('获取验证码').click()
  await expect(page.getByText('发送验证码成功')).toBeVisible()
  await page.getByPlaceholder('请输入验证码').fill(code)
  await page.getByText('立即验证').click()
  await expect(page).toHaveURL('/reset_password')
  expect(calls[0]).toMatchObject({ path: '/send_email', body: { email, type: 'reset_password' } })
  expect(calls[1]).toMatchObject({ path: '/check_code', body: { ...proof, type: 'reset_password' } })
  await page.reload()
  await fillPasswords(page)
  await page.getByText('确认修改').click()
  await expect(page).toHaveURL('/login')
  expect(calls[2]).toMatchObject({ path: '/re_password', body: { ...proof, ...passwords } })
  await page.goBack()
  await expect(page).toHaveURL('/forgot_password')
})

test('登录用户只能向绑定的邮箱发信，改密后清除登录状态', async ({ page }) => {
  const calls = await mockApi(page)
  await login(page)
  await page.getByTitle(username).click()
  await page.getByText('修改密码').click()
  await expect(page.getByPlaceholder('请输入邮箱')).toBeDisabled()
  await expect(page.getByPlaceholder('请输入邮箱')).toHaveValue(email)
  await page.getByText('获取验证码').click()
  await expect(page.getByText('发送验证码成功')).toBeVisible()
  await fillPasswords(page)
  await page.getByPlaceholder('请输入验证码').fill(code)
  await page.getByRole('button', { name: '修改密码' }).click()
  await expect(page).toHaveURL('/login')
  expect(calls[2]).toMatchObject({ path: '/current/send_email', authorization: 'JWT test-token' })
  expect(calls[3]).toEqual({ path: '/current/reset_password', authorization: 'JWT test-token', body: { code, ...passwords } })
  await page.goto('/')
  await expect(page).toHaveURL('/login')
})

test('失效令牌清理与 404 返回首页', async ({ page }) => {
  await mockApi(page)
  await login(page)
  let requests = 0
  await page.route('**/api/user', async (route) => {
    requests++
    await route.fulfill({ status: 401, json: { code: 401, message: '登录已失效' } })
  })
  await page.reload()
  await expect(page).toHaveURL('/login')
  await expect(page.getByText('登录已失效')).toBeVisible()
  await page.goto('/not-found')
  await page.getByText('返回首页').click()
  await expect(page).toHaveURL('/login')
  expect(requests).toBe(1)
})

test('兼容旧版重置链接，刷新后可以完成重置', async ({ page }) => {
  const calls = await mockApi(page)
  await page.goto('/reset_password/' + code + '/' + encodeURIComponent(email))
  await expect(page).toHaveURL('/reset_password')
  await page.reload()
  await fillPasswords(page)
  await page.getByText('确认修改').click()
  await expect(page).toHaveURL('/login')
  expect(calls[0]).toMatchObject({ path: '/re_password', body: { ...proof, ...passwords } })
})

test('通过浏览器后退进入找回密码，同账户改密后旧会话无法进入工作区', async ({ page }) => {
  await mockApi(page)
  await login(page)
  await page.goBack()
  await expect(page).toHaveURL('/login')
  await page.getByText('忘记密码').click()
  await page.getByPlaceholder('请输入邮箱').fill(email.toUpperCase())
  await page.getByPlaceholder('请输入验证码').fill(code)
  await page.getByText('立即验证').click()
  await fillPasswords(page)
  await page.getByText('确认修改').click()
  await expect(page).toHaveURL('/login')
  await page.goto('/dataset')
  await expect(page).toHaveURL('/login')
})
