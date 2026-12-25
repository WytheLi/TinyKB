import { expect, test } from '@playwright/test'

test('登录验证码随失败刷新，下一次登录使用新的验证码标识', async ({ page }) => {
  let revision = 0
  const attempts: {captcha_id:string;captcha:string}[] = []
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/user/login') {
      attempts.push(request.postDataJSON())
      return route.fulfill({ status: 400, json: { code: 400, message: '图形验证码错误或已过期' } })
    }
    const data = path === '/api/user/captcha'
      ? { captcha_id: String(++revision), captcha: 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aAfkAAAAASUVORK5CYII=' }
      : { login_captcha: true, allow_registration: false }
    return route.fulfill({ json: { code: 200, data } })
  })
  await page.goto('/login')
  await page.getByPlaceholder('请输入用户名或邮箱').fill('alice')
  await page.getByPlaceholder('请输入密码', { exact: true }).fill('password')
  const code = page.getByPlaceholder('输入图中字符')
  for (const value of ['first', 'later']) {
    await expect(page.getByRole('img', { name: '图形验证码' })).toBeVisible()
    await code.fill(value)
    await page.locator('button[type=submit]').click()
    await expect(code).toHaveValue('')
  }
  expect(attempts.map(row => [row.captcha_id, row.captcha])).toEqual([['1', 'first'], ['2', 'later']])
})

test('工具目录创建后分页查询使用选中的目录，内置工具可安装为私有副本', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('tinykb.token', 'user'))
  const preset = { id: 'preset', name: '网页查询', code: 'def main(): return 1', input_field_list: [] }
  const children: { id: string; name: string; children: unknown[] }[] = []
  let installed = false
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname
    let data: unknown = {}
    if (path === '/api/user') data = { username: 'alice', role: 'USER', id: 2 }
    if (path.endsWith('/tool/folder')) {
      if (request.method() === 'POST') {
        children.push({ id: 'group', name: request.postDataJSON().name, children: [] })
        data = children[0]
      } else data = { id: 'default', name: '根目录', resources: {}, children }
    }
    if (path === '/api/function_lib/1/10') data = { total: 0, records: [], size: 10, current: 1 }
    if (path === '/api/workspace/internal/tool') data = [preset]
    if (path.endsWith('/add_internal_tool')) {
      installed = request.postDataJSON().folder_id === 'group'
      data = { ...preset, id: 'new', is_active: false, user_id: 2, permission_type: 'PRIVATE' }
    }
    return route.fulfill({ json: { code: 200, data } })
  })
  await page.goto('/tool')
  await page.getByRole('button', { name: '新建目录' }).click()
  await page.getByRole('dialog').locator('input.ant-input').first().fill('常用')
  const selected = page.waitForRequest(r => r.url().includes('/function_lib/1/10?folder_id=group'))
  await page.locator('.ant-modal-footer button.ant-btn-primary').click()
  await selected
  await page.getByRole('button', { name: '内置工具' }).click()
  await page.getByRole('button', { name: '添加到工具库' }).click()
  await expect(page.getByPlaceholder('输入函数名称')).toHaveValue('网页查询')
  expect(installed).toBe(true)
})

test('切换语言后首页、菜单和刷新后的导航沿用账号设置', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('tinykb.token', 'user'))
  let language = 'zh-CN'
  await page.route('**/api/user', route => route.fulfill({
    json: { code: 200, data: { id: 2, username: 'alice', role: 'USER', language } }
  }))
  await page.route('**/api/user/language', route => {
    language = route.request().postDataJSON().language
    return route.fulfill({ json: { code: 200, data: true } })
  })
  await page.goto('/first')
  await page.locator('.profile').click()
  await page.getByText('语言 / Language').hover()
  await page.getByText('English', { exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Create an assistant' })).toBeVisible()
  await page.reload()
  await expect(page.getByRole('link', { name: 'Knowledge', exact: true })).toBeVisible()
  expect(language).toBe('en-US')
})
