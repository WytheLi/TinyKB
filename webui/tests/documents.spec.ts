import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

/** 只模拟本页面依赖的当前用户、文档、段落及问题接口。 */
async function mockDocument(page: Page) {
  const base = '/api/dataset/guide/document'
  const doc = {
    id: 'manual', dataset_id: 'guide', name: '', status: '1', is_active: true, char_length: 0, paragraph_count: 0,
    create_time: '2026-01-01T00:00:00Z', update_time: '2026-01-01T00:00:00Z'
  }
  const paragraph = { id: 'start', document_id: doc.id, dataset_id: doc.dataset_id, title: '', content: '', is_active: true }
  const problems: { id: string; content: string }[] = []
  const writes: { path: string; body: unknown }[] = []
  await page.addInitScript(() => localStorage.setItem('tinykb.token', 'document-test-token'))
  await page.route('**/api/user', route => route.fulfill({
    json: { code: 200, message: 'success', data: { id: 1, username: 'reader', email: 'reader@example.org' } }
  }))
  await page.route(url => url.pathname.startsWith(base), async route => {
    const request = route.request()
    const path = new URL(request.url()).pathname.slice(base.length)
    const body = request.postDataJSON()
    if (request.method() !== 'GET') writes.push({ path, body })
    let data: unknown
    if (path === '/1/10') {
      data = { total: doc.name ? 1 : 0, records: doc.name ? [doc] : [], current: 1, size: 10 }
    } else if (path === '/_bach') {
      doc.name = body[0].name
      data = [doc]
    } else if (path === '/manual') {
      if (body) Object.assign(doc, body)
      data = doc
    } else if (path === '/manual/paragraph/1/20') {
      data = { total: paragraph.content ? 1 : 0, records: paragraph.content ? [paragraph] : [], current: 1, size: 20 }
    } else if (path === '/manual/paragraph' || path === '/manual/paragraph/start') {
      Object.assign(paragraph, body)
      if (body.problem_list?.length) problems.push({ ...body.problem_list[0], id: 'initial' })
      data = paragraph
    } else if (path === '/manual/paragraph/start/problem') {
      if (body) problems.push({ ...body, id: 'extra' })
      data = body ? problems.at(-1) : problems
    } else {
      await route.abort()
      return
    }
    await route.fulfill({ json: { code: 200, message: 'success', data } })
  })
  return writes
}

test('快速创建文档后可以行内改名、停用并查看分段', async ({ page }) => {
  const writes = await mockDocument(page)
  await page.goto('/dataset/guide/document')
  await page.getByRole('button', { name: '快速创建空白文档' }).click()
  await page.getByPlaceholder('请输入文档名称').fill('手册')
  await page.getByPlaceholder('请输入文档名称').press('Enter')
  await page.getByRole('button', { name: '重命名' }).click()
  await page.getByPlaceholder('请输入文档名称').fill('使用手册')
  await page.getByRole('button', { name: '保存' }).click()
  const toggle = page.getByRole('switch', { name: '启用文档' })
  await toggle.click()
  await expect(toggle).not.toBeChecked()
  await page.getByRole('link', { name: '使用手册' }).click()
  await expect(page).toHaveURL('/dataset/guide/manual')
  await expect(page.getByRole('heading', { name: '使用手册' })).toBeVisible()
  expect(writes).toEqual([
    { path: '/_bach', body: [{ name: '手册', paragraphs: [] }] },
    { path: '/manual', body: { name: '使用手册' } },
    { path: '/manual', body: { is_active: false } }
  ])
})

test('上一次问题列表未返回时，新建分段仍可添加问题', async ({ page }) => {
  await mockDocument(page)
  const row = { id: 'start', document_id: 'manual', dataset_id: 'guide', title: '旧分段', content: '说明', is_active: true }
  await page.route('**/manual/paragraph/1/20', route => route.fulfill({
    json: { code: 200, data: { total: 1, records: [row], current: 1, size: 20 } }
  }))
  let release!: () => void
  const pending = new Promise<void>(resolve => { release = resolve })
  await page.route('**/start/problem', async route => {
    await pending
    await route.fulfill({ json: { code: 200, data: [{ content: '旧问题' }] } })
  })
  await page.goto('/dataset/guide/manual')
  await page.getByText('旧分段').click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByRole('button', { name: '添加问题' })).toBeDisabled()
  await dialog.locator('.ant-modal-close').click()
  await expect(dialog).toBeHidden()
  await page.getByRole('button', { name: '添加分段' }).click()
  const oldResponse = page.waitForResponse('**/start/problem')
  release()
  await oldResponse
  await expect(dialog.getByRole('button', { name: '添加问题' })).toBeEnabled()
  await expect(dialog.getByText('旧问题')).toHaveCount(0)
})

test('新建分段附带问题，修改正文后仍能独立添加问题', async ({ page }) => {
  const writes = await mockDocument(page)
  await page.goto('/dataset/guide/manual')
  await page.getByRole('button', { name: '添加分段' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByPlaceholder('请输入分段标题').fill('入门')
  await dialog.getByPlaceholder('请输入分段内容').fill('打开手册')
  await dialog.getByRole('button', { name: '添加问题' }).click()
  const input = dialog.getByPlaceholder('请输入问题，回车保存')
  await input.fill('如何入门？')
  await input.press('Enter')
  await dialog.getByRole('button', { name: '提交' }).click()
  await expect(dialog).toBeHidden()
  await page.getByText('打开手册', { exact: true }).click()
  await expect(dialog.getByText('如何入门？')).toBeVisible()
  await dialog.getByRole('button', { name: '编辑' }).click()
  await dialog.getByPlaceholder('请输入分段内容').fill('打开最新版手册')
  await dialog.getByRole('button', { name: '保存' }).click()
  await expect(dialog.getByText('打开最新版手册')).toBeVisible()
  await dialog.getByRole('button', { name: '添加问题' }).click()
  await input.fill('手册在哪里？')
  await input.press('Enter')
  await expect(dialog.getByText('手册在哪里？')).toBeVisible()
  expect(writes).toEqual([
    { path: '/manual/paragraph', body: { title: '入门', content: '打开手册', problem_list: [{ content: '如何入门？' }] } },
    { path: '/manual/paragraph/start', body: { title: '入门', content: '打开最新版手册' } },
    { path: '/manual/paragraph/start/problem', body: { content: '手册在哪里？' } }
  ])
})
