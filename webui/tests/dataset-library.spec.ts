import { expect, test, type Page } from '@playwright/test'

/** 页面测试只用内存中的文档与问题，拦截所有业务请求。 */
async function mockWorkspace(page: Page) {
  await page.addInitScript(() => localStorage.setItem('tinykb.token', 'dataset-e2e'))
  const writes: { method: string; path: string; data: unknown }[] = []
  const time = '2026-02-01T00:00:00Z'
  const document = {
    id: 'doc', name: '说明书', create_time: time, update_time: time, is_active: true, type: '0',
    char_length: 4, paragraph_count: 1, status: '1', hit_handling_method: 'optimization', directly_return_similarity: 0.9
  }
  const paragraph = { id: 'para', title: '安装', content: '启动服务', dataset_id: 'guide', document_id: 'doc' }
  const questions = [
    { id: 'q1', content: '如何安装', paragraph_count: 0, create_time: time, update_time: time }
  ]
  const result = (records: unknown[]) => ({ records, total: records.length, current: 1, size: 10 })
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const req = route.request()
    const path = new URL(req.url()).pathname.slice(4)
    const method = req.method()
    const upload = path === '/dataset/document/split'
    const data = upload ? null : req.postDataJSON()
    if (method !== 'GET' && !upload) writes.push({ method, path, data })
    const response: Record<string, unknown> = {
      '/user': { id: 1, username: 'tester', email: 'test@example.org' },
      '/dataset/guide': { id: 'guide', name: '手册', type: '0' },
      '/dataset/document/split_pattern': [],
      '/dataset/document/split': [{ name: '说明.md', content: [{ title: '安装', content: '启动服务' }] }],
      '/dataset/guide/document': [document],
      '/dataset/guide/document/1/10': result([document]),
      '/dataset/guide/document/doc/paragraph/1/10': result([paragraph]),
      '/dataset/guide/problem/1/10': result(questions),
      '/dataset/guide/problem/q1/paragraph': questions[0].paragraph_count ? [paragraph] : []
    }
    if (path === '/dataset/guide/problem' && method === 'POST') {
      questions.push({ ...questions[0], id: 'q2', content: data[0] })
      response[path] = questions.slice(1)
    }
    if (path.endsWith('/association')) questions[0].paragraph_count = 1
    if (path.endsWith('/un_association')) questions[0].paragraph_count = 0
    await route.fulfill({ json: { code: 200, data: response[path] ?? true } })
  })
  return writes
}

test('上传文档时按编辑后的标题关联问题', async ({ page }) => {
  const writes = await mockWorkspace(page)
  await page.goto('/dataset/upload?id=guide')
  await page.locator('input[type=file]').setInputFiles({
    name: '说明.md', mimeType: 'text/markdown', buffer: Buffer.from('# 安装\n启动服务')
  })
  await page.getByRole('button', { name: '下一步' }).click()
  await page.getByPlaceholder('段落标题').fill('如何安装')
  await page.getByText('添加分段标题为关联问题').click()
  await page.getByRole('button', { name: '确认导入' }).click()
  await expect(page.getByText('文档已导入')).toBeVisible()
  expect(writes).toContainEqual({
    method: 'POST', path: '/dataset/guide/document/_bach',
    data: [{ name: '说明.md', paragraphs: [{ title: '如何安装', content: '启动服务', problem_list: ['如何安装'] }] }]
  })
})

test('多行创建问题会去重，可以关联和解除指定分段', async ({ page }) => {
  const writes = await mockWorkspace(page)
  await page.goto('/dataset/guide/problem')
  await page.getByRole('button', { name: '创建问题' }).click()
  await page.getByPlaceholder('请输入问题，每行一个').fill('如何备份\n如何备份')
  await page.getByRole('dialog').getByRole('button', { name: /^创\s*建$/ }).click()
  await expect(page.getByText('如何备份', { exact: true })).toBeVisible()
  await page.getByRole('row').filter({ hasText: '如何安装' }).getByRole('button', { name: '关联分段' }).click()
  const modal = page.getByRole('dialog')
  await modal.getByRole('button', { name: /^关\s*联$/ }).click()
  await modal.getByRole('button', { name: '取消关联' }).click()
  await expect(modal.getByRole('button', { name: /^关\s*联$/ })).toBeVisible()
  expect(writes.map(item => item.path)).toEqual([
    '/dataset/guide/problem',
    '/dataset/guide/document/doc/paragraph/para/problem/q1/association',
    '/dataset/guide/document/doc/paragraph/para/problem/q1/un_association'
  ])
  expect(writes[0].data).toEqual(['如何备份'])
})

test('批量切换文档命中方式时提交所选编号与阈值', async ({ page }) => {
  const writes = await mockWorkspace(page)
  await page.goto('/dataset/guide/document')
  await page.getByRole('row').filter({ hasText: '说明书' }).getByRole('checkbox').check()
  await page.getByRole('button', { name: '设置命中方式' }).click()
  const modal = page.getByRole('dialog')
  await modal.locator('.ant-select-selector').click()
  await page.locator('.ant-select-item-option-content').filter({ hasText: '直接回答' }).click()
  await modal.getByRole('spinbutton').fill('1.25')
  await modal.getByRole('button', { name: /^保\s*存$/ }).click()
  await expect(modal).toBeHidden()
  expect(writes).toContainEqual({
    method: 'PUT', path: '/dataset/guide/document/batch_hit_handling',
    data: { id_list: ['doc'], hit_handling_method: 'directly_return', directly_return_similarity: 1.25 }
  })
})
