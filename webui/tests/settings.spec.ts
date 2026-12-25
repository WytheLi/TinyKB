import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'
import type { ModelInfo } from '../src/api/settings'

/** 用同一测试账户覆盖授权复选框、站点导入和批量上传的接口契约。 */
test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('tinykb.token', 'settings-test'))
  await page.route('**/api/user', route => route.fulfill({
    json: { code: 200, message: 'success', data: { id: 1, username: 'tester', email: 'tester@example.org' } }
  }))
})

test('成员管理权限包含使用，取消使用会一起撤销管理', async ({ page }) => {
  await page.route('**/api/team/member', route => route.fulfill({
    json: { code: 200, data: [{ id: 'team-id', type: 'member', email: 'reader@example.org', username: 'reader', user_id: 2 }] }
  }))
  const matrix = { APPLICATION: [], DATASET: [{ id: 'item', name: '指南', type: 'DATASET', operate: { USE: false, MANAGE: false } }] }
  await page.route('**/api/team/member/team-id', route => route.fulfill({ json: { code: 200, data: matrix } }))
  await page.goto('/setting')
  const members = page.getByPlaceholder('搜索用户名')
  await members.fill('unknown')
  await expect(page.getByText('权限设置', { exact: true })).toHaveCount(0)
  await members.fill('Reader')
  await page.getByText('权限设置', { exact: true }).click()
  const row = page.locator('.grant').filter({ hasText: '指南' })
  const [manage, use] = [row.getByRole('checkbox').nth(0), row.getByRole('checkbox').nth(1)]
  await manage.check()
  await expect(use).toBeChecked()
  const resources = page.getByPlaceholder('搜索数据集名称')
  await resources.fill('文档')
  await expect(row).toHaveCount(0)
  await resources.clear()
  await expect(manage).toBeChecked()
  await use.uncheck()
  await expect(manage).not.toBeChecked()
  await use.check()
  const sent = page.waitForRequest(req => req.method() === 'PUT' && req.url().endsWith('/team/member/team-id'))
  await page.locator('.permission-actions .ant-btn-primary').click()
  expect((await sent).postDataJSON().team_member_permission_list).toEqual([
    { target_id: 'item', type: 'DATASET', operate: { USE: true, MANAGE: false } }
  ])
})

test('Web 站点导入在提交时携带正文选择器', async ({ page }) => {
  // 创建页同时加载可用向量模型。本用例沿用内置方案，不访问实际模型服务。
  await page.route(url => url.pathname === '/api/model' && url.searchParams.get('model_type') === 'EMBEDDING',
    route => route.fulfill({ json: { code: 200, data: [] } }))
  await page.route('**/api/dataset/document/split_pattern', route => route.fulfill({ json: { code: 200, data: [] } }))
  await page.route('**/api/dataset/web', route => route.fulfill({ json: { code: 200, data: { task_id: 'import' } } }))
  let polls = 0
  await page.route('**/api/dataset/tasks/import', route => route.fulfill({
    json: { code: 200, data: ++polls === 1 ? { status: 'running' } : { status: 'success', result: { id: 'wiki' } } }
  }))
  await page.goto('/dataset/create')
  await page.getByPlaceholder('例如 产品使用手册').fill('产品手册')
  await page.locator('textarea').first().fill('帮助站')
  await page.getByText('Web 站点', { exact: true }).click()
  await page.getByRole('button', { name: '下一步' }).click()
  await page.getByPlaceholder('https://example.org/docs/').fill('https://example.org/docs/')
  await page.getByPlaceholder(/例如 article/).fill('main')
  const sent = page.waitForRequest(req => req.url().endsWith('/api/dataset/web'))
  await page.getByRole('button', { name: '确认创建' }).click()
  expect((await sent).postDataJSON()).toEqual({
    name: '产品手册', desc: '帮助站', url: 'https://example.org/docs/', selector: 'main', async: true
  })
  await expect(page.getByText('数据集已创建')).toBeVisible()
  expect(polls).toBe(2)
})

const provider = 'model_wenxin_provider'
const current = [
  { name: 'ernie-5.5-flash-preview', desc: 'ERNIE-5.5-Flash-Preview', model_type: 'LLM' },
  { name: 'ernie-5.1', desc: 'ERNIE 5.1', model_type: 'LLM' }
]
const saved = {
  id: 'old', name: '原配置', provider, model_type: 'LLM', model_name: 'qwen3.5-27b',
  credential: { api_key: '********' }, is_active: true
}

/** 模拟同步后的目录与可选的已保存配置，不向供应商发起连接。 */
async function mockCatalog(page: Page, existing?: ModelInfo) {
  const azure = existing?.provider === 'model_azure_provider'
  await page.route(url => url.pathname.startsWith('/api/provider'), route => {
    const { pathname } = new URL(route.request().url())
    const fields = [{ field: 'api_key', label: 'API Key' }]
    if (azure) fields.push({ field: 'api_base', label: 'API 域名' }, { field: 'deployment_name', label: '部署名' })
    const responses: Record<string, unknown> = {
      '/api/provider': [{ provider: existing?.provider ?? provider, name: azure ? 'Azure OpenAI' : '千帆大模型' }],
      '/api/provider/model_type_list': [{ key: '大语言模型', value: 'LLM' }],
      '/api/provider/model_list': azure ? [{ name: 'gpt-4.1', desc: 'Azure OpenAI', model_type: 'LLM' }] : current,
      '/api/provider/model_form': fields.map(field => ({
        ...field, input_type: field.field.endsWith('_key') ? 'PasswordInput' : 'TextInput', required: true
      }))
    }
    return route.fulfill({ json: { code: 200, data: responses[pathname] } })
  })
  await page.route(url => ['/api/model', '/api/model/old'].includes(url.pathname), route => {
    const request = route.request()
    const data = request.method() === 'GET' ? (existing ? [existing] : []) : {
      id: existing?.id ?? 'new', ...request.postDataJSON(), credential: existing?.credential ?? { api_key: '********' }
    }
    return route.fulfill({ json: { code: 200, data } })
  })
  await page.goto('/template')
}

/** 下拉框显示官方名称，接口始终接收模型 ID。 */
async function chooseBase(page: Page, modelName: string) {
  await page.getByRole('dialog').locator('.ant-select-selector').nth(1).click()
  const options = page.locator('.ant-select-item-option-content')
  await options.filter({ hasText: modelName }).click()
}

test('供应商未初始化时提示联系管理员并禁用添加入口', async ({ page }) => {
  await page.route(/\/api\/(provider|model)$/, route => route.fulfill({ json: { code: 200, data: [] } }))
  await page.goto('/template')
  await expect(page.getByText('尚未初始化模型供应商，请联系管理员。')).toBeVisible()
  await expect(page.getByRole('button', { name: '添加模型' })).toBeDisabled()
})

test('公开模型显示创建者，其他成员不能编辑参数和删除配置', async ({ page }) => {
  await mockCatalog(page, { ...saved, user_id: 2, username: 'reader', permission_type: 'PUBLIC' })
  const card = page.locator('.model-list .ant-card')
  await expect(card).toContainText('reader')
  await expect(card).toContainText('公开')
  await expect(card.getByRole('button')).toHaveCount(0)
})

test('模型所有者可以调整参数并提交受支持的字段', async ({ page }) => {
  const url = '**/api/model/old/model_params_form'
  const row = { label: '温度', field: 'temperature', default_value: 0.7, input_type: 'Slider', required: true, attrs: { min: 0, max: 1, step: 0.01 } }
  await page.route(url, route => route.fulfill({ json: { code: 200, data: route.request().method() === 'GET' ? [row] : true } }))
  await mockCatalog(page, { ...saved, user_id: 1, permission_type: 'PRIVATE' })
  await page.getByRole('button', { name: '参数' }).click()
  await page.getByPlaceholder('参数名称').fill('模型温度')
  const sent = page.waitForRequest(request => request.url().endsWith('/model_params_form') && request.method() === 'PUT')
  await page.getByRole('button', { name: '保存参数' }).click()
  expect((await sent).postDataJSON()).toEqual([{ ...row, label: '模型温度' }])
})

test('本地模型展示下载进度，轮询仅取状态，成功后允许编辑', async ({ page }) => {
  const local: ModelInfo = {
    ...saved, provider: 'model_ollama_provider', model_name: 'local:small', status: 'DOWNLOAD',
    meta: { down_model_chunk: [{ digest: 'layer', index: 0, progress: 25, status: 'pulling' }] }
  }
  let polls = 0
  await page.route('**/api/model/old/meta', route => {
    polls++
    return route.fulfill({ json: { code: 200, data: { id: 'old', meta: {}, status: 'SUCCESS' } } })
  })
  await mockCatalog(page, local)
  await expect(page.getByText('下载中', { exact: true })).toBeVisible()
  await expect(page.getByText('25%')).toBeVisible()
  const edit = page.getByRole('button', { name: '编辑' })
  await expect(edit).toBeDisabled()
  await expect(page.getByText('已启用', { exact: true })).toBeVisible({ timeout: 10000 })
  await expect(edit).toBeEnabled()
  expect(polls).toBe(1)
})

test('首次同步前给出等待提示，不请求空模型的凭据表单', async ({ page }) => {
  await mockCatalog(page)
  await page.route('**/api/provider/model_list*', route => route.fulfill({ json: { code: 200, data: [] } }))
  const formRequests: string[] = []
  page.on('request', req => { if (req.url().includes('/provider/model_form')) formRequests.push(req.url()) })
  await page.getByRole('button', { name: '添加模型' }).click()
  await page.getByRole('button', { name: '千帆大模型' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByText('暂无可用模型，请等待目录同步或联系管理员。')).toBeVisible()
  await expect(dialog.getByRole('button', { name: '保存' })).toHaveCount(0)
  expect(formRequests).toEqual([])
})

test('千帆模型未列入目录时保留原配置，切换其他模型可沿用原密钥', async ({ page }) => {
  await mockCatalog(page, saved)
  await page.getByRole('button', { name: '编辑' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByText(saved.model_name, { exact: true })).toBeVisible()
  await expect(dialog.getByText(/当前模型未列入千帆目录/)).toBeVisible()
  await expect(dialog.getByText(/已退役/)).toHaveCount(0)
  await chooseBase(page, current[1].desc)
  await expect(dialog.getByPlaceholder('保留原值或输入新密钥')).toHaveValue('********')
  await expect(dialog.getByText(/当前模型未列入千帆目录/)).toHaveCount(0)
  const sent = page.waitForRequest(req => req.method() === 'PUT' && req.url().endsWith('/api/model/old'))
  await dialog.getByRole('button', { name: '保存' }).click()
  expect((await sent).postDataJSON()).toMatchObject({ model_name: current[1].name, credential: saved.credential })
})

test('千帆新建使用官方 ID，切换新版模型保留同一把 API Key', async ({ page }) => {
  await mockCatalog(page)
  await page.getByRole('button', { name: '添加模型' }).click()
  await page.getByRole('button', { name: '千帆大模型' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByPlaceholder('为这个模型配置命名').fill('新配置')
  await expect(dialog.getByText(current[0].desc, { exact: false })).toBeVisible()
  const key = dialog.getByPlaceholder('请输入密钥')
  await key.fill('test-v2')
  await chooseBase(page, current[1].desc)
  await expect(key).toHaveValue('test-v2')
  const sent = page.waitForRequest(req => req.method() === 'POST' && req.url().endsWith('/api/model'))
  await dialog.getByRole('button', { name: '保存' }).click()
  expect((await sent).postDataJSON()).toEqual({
    name: '新配置', provider, model_type: 'LLM', model_name: current[1].name, is_active: true, credential: { api_key: 'test-v2' }
  })
})

test('Azure 目录变化不改写旧模型，手动切换也保留部署名和凭据', async ({ page }) => {
  const credential = { api_base: 'https://example.openai.azure.com', deployment_name: 'my-chat', api_key: '********' }
  const azure = { ...saved, provider: 'model_azure_provider', model_name: 'gpt-4-0613', credential }
  await mockCatalog(page, azure)
  const dialog = page.getByRole('dialog')
  // 先只改配置名称，再主动选择目录中的新模型，分别核对两次提交。
  for (const model_name of [azure.model_name, 'gpt-4.1']) {
    await page.getByRole('button', { name: '编辑' }).click()
    await expect(dialog.getByText(azure.model_name, { exact: true })).toBeVisible()
    await expect(dialog.getByText(/当前模型未列入 Azure 目录/)).toBeVisible()
    await expect(dialog.getByText(/千帆|已退役/)).toHaveCount(0)
    if (model_name === azure.model_name) await dialog.getByPlaceholder('为这个模型配置命名').fill('新名称')
    else await chooseBase(page, model_name)
    await expect(dialog.getByLabel('部署名')).toHaveValue(credential.deployment_name)
    const sent = page.waitForRequest(req => req.method() === 'PUT' && req.url().endsWith('/api/model/old'))
    await dialog.getByRole('button', { name: '保存' }).click()
    expect((await sent).postDataJSON()).toMatchObject({ name: '新名称', model_name, credential })
    await expect(dialog).toBeHidden()
  }
})
