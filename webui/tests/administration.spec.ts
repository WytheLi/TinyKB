import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

/** 浏览器只访问模拟接口，不向实际账户或外部邮件服务发起请求。 */
async function session(page: Page, role: 'USER' | 'ADMIN', first = false) {
  await page.addInitScript(() => localStorage.setItem('tinykb.token', 'test-only'))
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const path = new URL(route.request().url()).pathname
    let data: unknown = true
    if (path === '/api/user') data = { id: 1, role, username: 'operator', email: 'test@example.org', must_change_password: first }
    if (path === '/api/profile') data = { version: 'test', allow_registration: false }
    if (path.startsWith('/api/user_manage/')) data = { records: [], total: 0, current: 1, size: 10 }
    if (path === '/api/email_setting') data = {
      email_host: 'smtp.example.org', email_port: 587, email_host_user: 'test@example.org',
      email_host_password: '********', email_use_ssl: false, email_use_tls: true, from_email: 'test@example.org'
    }
    return route.fulfill({ json: { code: 200, message: 'success', data } })
  })
}

test('普通用户不能打开管理页面，未开放注册时隐藏入口', async ({ page }) => {
  await session(page, 'USER')
  await page.goto('/setting/users')
  await expect(page).toHaveURL('/')
  await page.goto('/setting/email')
  await expect(page).toHaveURL('/')
  const profile = page.waitForResponse('**/api/profile')
  await page.goto('/login')
  expect((await (await profile).json()).data.allow_registration).toBe(false)
  await expect(page.getByText('忘记密码')).toBeVisible()
  await expect(page.getByRole('link', { name: '注册' })).toHaveCount(0)
})

test('临时密码只能进入首次改密页，成功后清空会话', async ({ page }) => {
  await session(page, 'USER', true)
  await page.goto('/dataset')
  await expect(page).toHaveURL('/initial_password')
  await page.getByPlaceholder('请输入密码').fill('Fresh-password1')
  await page.getByPlaceholder('请再次输入密码').fill('Fresh-password1')
  const sent = page.waitForRequest(req => req.url().endsWith('/user/current/initial_password'))
  await page.getByRole('button', { name: '确认修改' }).click()
  expect((await sent).postDataJSON()).toEqual({ password: 'Fresh-password1', re_password: 'Fresh-password1' })
  await expect(page).toHaveURL('/login')
  expect(await page.evaluate(() => localStorage.getItem('tinykb.token'))).toBeNull()
})

test('管理员开通账户，测试并保存邮件配置', async ({ page }) => {
  await session(page, 'ADMIN')
  await page.goto('/setting/users')
  await page.getByRole('button', { name: '新建用户' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.locator('input').first().fill('new-reader')
  await dialog.locator('input[type=email]').fill('reader@example.org')
  for (const input of await dialog.locator('input[type=password]').all()) await input.fill('New-reader1')
  const sent = page.waitForRequest(req => req.method() === 'POST' && req.url().endsWith('/user_manage'))
  await dialog.locator('.ant-modal-footer .ant-btn-primary').click()
  expect((await sent).postDataJSON()).toMatchObject({ username: 'new-reader', email: 'reader@example.org', password: 'New-reader1' })
  await expect(dialog).toBeHidden()
  await page.goto('/setting/email')
  await expect(page.getByPlaceholder('smtp.example.com')).toHaveValue('smtp.example.org')
  const password = page.locator('input[type=password]')
  await password.fill('replacement')
  await page.getByRole('button', { name: '测试连接' }).click()
  await expect(page.getByText('SMTP 连接成功')).toBeVisible()
  const saved = page.waitForRequest(req => req.method() === 'PUT' && req.url().endsWith('/email_setting'))
  await page.locator('button[type=submit]').click()
  expect((await saved).postDataJSON()).toMatchObject({ email_host_password: 'replacement', email_use_tls: true, email_use_ssl: false })
  await expect(password).toHaveValue('********')
})
