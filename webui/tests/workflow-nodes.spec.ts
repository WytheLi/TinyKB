import { expect, test } from '@playwright/test'

test('工作流编辑器可搜索表单节点，完成配置并按顺序发布', async ({ page }) => {
  const app = { id: 'flow', name: '客户登记', type: 'WORK_FLOW', work_flow: { nodes: [], edges: [] } }
  await page.addInitScript(() => localStorage.setItem('tinykb.token', 'management'))
  await page.route(url => url.pathname.startsWith('/api/'), route => {
    const path = new URL(route.request().url()).pathname
    const data = path === '/api/user' ? { id: 1, username: 'tester', email: 'test@example.org' } : app
    return route.fulfill({ json: { code: 200, data } })
  })
  await page.goto('/application/flow/workflow')
  await expect(page.getByRole('button', { name: '保存草稿' })).toBeEnabled()
  const palette = page.locator('.palette')
  const find = palette.getByPlaceholder('搜索节点')
  await find.fill('表单')
  await palette.getByRole('button', { name: '表单收集' }).click()
  await page.getByRole('button', { name: '添加输入字段' }).click()
  await page.getByPlaceholder('显示名称').fill('姓名')
  await page.getByPlaceholder('变量名称').fill('name')
  await find.fill('回复')
  await palette.getByRole('button', { name: '指定回复' }).click()
  await page.getByPlaceholder('请输入回复内容').fill('欢迎 {{表单收集.name}}')
  await page.getByTitle('自动布局', { exact: true }).click()
  const request = page.waitForRequest(r => r.url().endsWith('/application/flow/publish') && r.method() === 'PUT')
  await page.getByRole('button', { name: /^发\s*布$/ }).click()
  const graph = (await request).postDataJSON().work_flow
  expect(graph.nodes[2]).toMatchObject({
    type: 'form-node',
    properties: { node_data: { form_field_list: [{ label: '姓名', field: 'name', required: true }] } }
  })
  expect(graph.nodes[3].properties.node_data.content).toBe('欢迎 {{表单收集.name}}')
  expect(graph.edges).toMatchObject([
    { sourceNodeId: 'start-node', targetNodeId: graph.nodes[2].id },
    { sourceNodeId: graph.nodes[2].id, targetNodeId: graph.nodes[3].id }
  ])
})
