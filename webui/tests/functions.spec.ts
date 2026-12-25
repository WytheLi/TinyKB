import { expect, test } from '@playwright/test'

test('函数可先校验、调试再保存，复制不会覆盖原定义', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('tinykb.token', 'function-user'))
  const records: Record<string, unknown>[] = []
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    let data: unknown = {}
    if (path === '/api/user') data = { id: 7, role: 'USER', username: 'tester' }
    if (path === '/api/function_lib/1/10') data = { records, current: 1, size: 10, total: records.length }
    if (path === '/api/function_lib/pylint') data = []
    if (path === '/api/function_lib/debug') data = req.postDataJSON().debug_field_list[0].value.trim()
    if (path === '/api/function_lib' && req.method() === 'POST') {
      data = { ...req.postDataJSON(), id: 'fn-' + records.length, user_id: 7 }
      records.push(data as Record<string, unknown>)
    }
    return route.fulfill({ json: { code: 200, data } })
  })
  await page.goto('/function-lib')
  await page.getByRole('button', { name: /新建函数/ }).click()
  const name = page.getByPlaceholder('输入函数名称')
  await name.fill('清理空白')
  await page.getByRole('button', { name: '代码校验' }).click()
  await expect(page.getByText('代码校验通过')).toBeVisible()
  await page.getByPlaceholder('输入 text 的调试值').fill('  test  ')
  await page.getByRole('button', { name: /运行调试/ }).click()
  await expect(page.locator('pre')).toHaveText('"test"')
  await page.getByRole('button', { name: '保存函数' }).click()
  const row = page.getByRole('row').filter({ hasText: '清理空白' })
  await row.getByRole('button', { name: /复\s*制/ }).click()
  await expect(name).toHaveValue('清理空白 副本')
  await page.getByRole('button', { name: '保存函数' }).click()
  await expect.poll(() => records.length).toBe(2)
  expect(records[1]).toMatchObject({ permission_type: 'PRIVATE', name: '清理空白 副本', id: 'fn-1' })
})
