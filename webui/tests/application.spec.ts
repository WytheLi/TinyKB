import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

const app = {
  id: 'assistant', name: '产品助手', desc: '示例应用', prologue: '欢迎提问',
  example: ['怎么导入文档？'], dataset_id_list: ['knowledge'], multiple_rounds_dialogue: true
}
const dataset = { id: 'knowledge', name: '产品知识库' }
const turn = { id: 'record', problem_text: '怎么导入文档？', answer_text: '选择上传文档', vote_status: '-1' }
const paragraph = {
  id: 'paragraph', title: '导入说明', content: '选择上传文档', similarity: 0.87,
  document_id: 'guide', dataset_id: 'knowledge', dataset_name: '产品知识库', document_name: '指南'
}

/** 模拟互相隔离的后台令牌和访客凭证，并记录实际 HTTP 调用。 */
async function workspace(page: Page) {
  const calls: { path: string; method: string; body: unknown; auth: string }[] = []
  await page.addInitScript(() => localStorage.setItem('tinykb.token', 'management'))
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname.substring(4)
    const method = request.method()
    const body = request.headers()['content-type']?.includes('multipart') ? undefined : request.postDataJSON()
    calls.push({ path: path + url.search, method, body, auth: request.headers().authorization })
    if (path === '/application/chat_message/chat') {
      const chunks = [
        { id: 'record', content: '请选择', is_end: false },
        { id: 'record', content: '**上传文档**', is_end: true, operate: true }
      ]
      return route.fulfill({
        contentType: 'text/event-stream',
        body: chunks.map(chunk => 'data: ' + JSON.stringify(chunk) + '\r\n\r\n').join('')
      })
    }
    const responses: Record<string, unknown> = {
      '/user': { id: 1, username: 'tester', email: 'test@example.org' },
      '/application/1/20': { records: [app], total: 1, current: 1, size: 20 },
      '/application/assistant': app,
      '/application/assistant/list_dataset': [dataset],
      '/application/assistant/model': [],
      '/application/assistant/statistics/chat_record_aggregate': { chat_record_count: 12, tokens_num: 60 },
      '/application/assistant/statistics/chat_record_aggregate_trend': [{ day: '2026-04-01', chat_record_count: 12 }],
      '/application/assistant/access_token': { access_token: 'shared', is_active: true },
      '/application/assistant/api_key': [{ id: 'key', secret_key: 'sample-key', is_active: true }],
      '/application/authentication': 'visitor',
      '/application/profile': { ...app, show_source: true },
      '/application/assistant/chat/chat/chat_record/record': { ...turn, paragraph_list: [paragraph] },
      '/application/chat/open': 'chat',
      '/application/chat_workflow/open': 'chat',
      '/application/assistant/work_flow_version': [{ id: 'first', name: '首次发布' }],
      '/application/assistant/chat/client/1/20': { records: [{ id: 'chat', abstract: '历史提问' }], total: 1, current: 1, size: 20 },
      '/application/assistant/chat/chat/chat_record/1/100': {
        records: [{ ...turn, form_data: { name: '小张', removed: '旧字段' } }], total: 1, current: 1, size: 100
      },
      '/application/assistant/chat/open': 'chat',
      '/application/assistant/chat/1/20': {
        records: [{ id: 'chat', abstract: '导入指南', chat_record_count: 1, mark_sum: 0 }], total: 1, current: 1, size: 20
      },
      '/application/assistant/chat/chat/chat_record/1/20': { records: [turn], total: 1, current: 1, size: 20 },
      '/application/assistant/chat/chat/chat_record/record/dataset/knowledge/document_id/guide/improve': {
        ...turn, improve_paragraph_id_list: [paragraph.id]
      },
      '/application/assistant/chat/chat/chat_record/record/improve': [paragraph],
      '/application/assistant/hit_test': [paragraph],
      '/dataset/knowledge/hit_test': [paragraph],
      '/dataset': [dataset],
      '/dataset/knowledge/document': [{ id: 'guide', name: '指南' }],
      '/dataset/knowledge/document/guide/paragraph/paragraph/problem': [],
      '/model': [{ id: 'model', name: '对话模型', provider: '服务商', is_active: true }]
    }
    await route.fulfill({ json: { code: 200, data: responses[path] ?? true, message: 'success' } })
  })
  return calls
}

test('创建应用前可用选择的知识库调试，保存后返回列表', async ({ page }) => {
  const calls = await workspace(page)
  await page.goto('/application/create')
  await page.getByPlaceholder('请输入应用名称').fill(app.name)
  await page.getByRole('button', { name: '添加关联知识库' }).click()
  await page.getByText(dataset.name, { exact: true }).click()
  await page.getByRole('dialog').getByRole('button', { name: /确\s*定/ }).click()
  await page.getByPlaceholder('请输入问题', { exact: true }).fill('如何上传？')
  await page.getByRole('button', { name: '发送' }).click()
  await expect(page.locator('.answer strong')).toHaveText('上传文档')
  expect(calls.find(c => c.path === '/application/chat/open')?.body).toMatchObject({ dataset_id_list: ['knowledge'] })
  await page.getByRole('button', { name: '创建', exact: true }).click()
  await expect(page).toHaveURL('/application')
  expect(calls.find(c => c.path === '/application')?.body).toMatchObject({ name: app.name, dataset_id_list: ['knowledge'] })
  await page.getByRole('link', { name: /产品助手/ }).click()
  await page.getByRole('button', { name: 'API Key' }).click()
  await expect(page.getByText('sample-key')).toBeVisible()
})

test('修改应用名称不会丢失第三条及后续提问示例', async ({ page }) => {
  const calls = await workspace(page)
  const example = ['如何上传？', '如何搜索？', '如何分享？']
  await page.route('**/api/application/assistant', route => route.request().method() === 'GET'
    ? route.fulfill({ json: { code: 200, data: { ...app, example } } })
    : route.fallback())
  await page.goto('/application/assistant/setting')
  const name = page.getByPlaceholder('请输入应用名称')
  await expect(name).toHaveValue(app.name)
  await name.fill('产品助手新版')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.getByText('保存成功')).toBeVisible()
  expect(calls.find(c => c.method === 'PUT')?.body).toMatchObject({ name: '产品助手新版', example })
})

test('滚动加载时数据减少，服务端返回末页后列表不会重复', async ({ page }) => {
  await workspace(page)
  const records = Array.from({ length: 20 }, (_, i) => ({ ...app, id: String(i), name: '助手' + i }))
  await page.route('**/api/application/*/20', route => {
    const first = route.request().url().endsWith('/1/20')
    const data = { current: 1, size: 20, total: first ? 21 : 19, records: first ? records : records.slice(0, 19) }
    return route.fulfill({ json: { code: 200, data, message: 'success' } })
  })
  await page.goto('/application')
  await expect(page.getByRole('article')).toHaveCount(20)
  await page.getByRole('button', { name: '加载更多' }).scrollIntoViewIfNeeded()
  await expect(page.getByRole('article')).toHaveCount(19)
  await expect(page.getByText('助手19', { exact: true })).toHaveCount(0)
})

test('公开会话使用访客令牌，合并流式回答，支持投票和撤销', async ({ page }) => {
  const calls = await workspace(page)
  await page.goto('/chat/shared')
  await page.getByRole('button', { name: app.example[0] }).click()
  await page.getByRole('button', { name: '发送' }).click()
  await expect(page.locator('.answer')).toHaveText('请选择上传文档')
  await page.getByTitle('赞同', { exact: true }).click()
  await page.getByTitle('取消赞同').click()
  await expect(page.getByTitle('赞同', { exact: true })).toBeVisible()
  expect(calls[0]).toMatchObject({ path: '/application/authentication', body: { access_token: 'shared' } })
  expect(calls.slice(1).every(c => c.auth === 'JWT visitor')).toBe(true)
  expect(calls.filter(c => c.path.endsWith('/vote')).map(c => c.body)).toEqual([{ vote_status: '0' }, { vote_status: '-1' }])
})

test('重新生成成功后，先前中断且未保存的回答不能投票', async ({ page }) => {
  await workspace(page)
  await page.route('**/api/application/chat_message/chat', route => route.fulfill({
    contentType: 'text/event-stream',
    body: 'data: {"id":"partial","content":"未完成"}\n\ndata: {"id":"partial","error":"流中断","is_end":true}\n\n'
  }), { times: 1 })
  await page.goto('/chat/shared')
  await page.getByPlaceholder('请输入问题', { exact: true }).fill('如何导入？')
  await page.getByRole('button', { name: '发送' }).click()
  const first = page.getByRole('article').first()
  await expect(first.getByText('回答未完成')).toBeVisible()
  await first.getByTitle('重新生成').click()
  await expect(page.getByRole('article').nth(1).getByTitle('赞同', { exact: true })).toBeVisible()
  await expect(first.getByTitle('赞同', { exact: true })).toHaveCount(0)
  await expect(first.getByText('回答未完成')).toBeVisible()
})

test('预览与保存共用检索方式、问题优化、提示词和未命中设置', async ({ page }) => {
  const calls = await workspace(page)
  await page.goto('/application/create')
  await page.getByPlaceholder('请输入应用名称').fill('助手')
  await page.getByPlaceholder('请输入提示词').fill('仅根据 {data} 回答 {question}')
  await page.getByRole('switch').nth(1).click()
  await page.getByRole('button', { name: '参数设置' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByText('全文检索', { exact: true }).click()
  await dialog.getByText('指定回答', { exact: true }).click()
  await dialog.getByPlaceholder('请输入指定回答').fill('请联系帮助台')
  await dialog.getByRole('button', { name: /确\s*定/ }).click()
  await page.getByPlaceholder('请输入问题', { exact: true }).fill('流程是什么？')
  await page.getByRole('button', { name: '发送' }).click()
  await expect(page.locator('.answer strong')).toHaveText('上传文档')
  await page.getByRole('button', { name: '创建', exact: true }).click()
  await expect(page).toHaveURL('/application')
  for (const path of ['/application/chat/open', '/application']) {
    expect(calls.find(call => call.path === path)?.body).toMatchObject({
      problem_optimization: true, model_setting: { prompt: '仅根据 {data} 回答 {question}' },
      dataset_setting: { search_mode: 'keywords', similarity: 0, no_references_setting: {
        status: 'designated_answer', value: '请联系帮助台'
      } }
    })
  }
})

test('公开聊天查看引用、重新生成并在刷新后沿用访客身份', async ({ page }) => {
  const calls = await workspace(page)
  await page.goto('/ui/chat/shared')
  await page.getByPlaceholder('请输入问题', { exact: true }).fill('怎么导入？')
  await page.getByRole('button', { name: '发送' }).click()
  await page.getByRole('button', { name: '知识来源' }).click()
  await expect(page.getByRole('dialog').getByText('导入说明')).toBeVisible()
  await page.getByRole('dialog').locator('.ant-modal-close').click()
  await expect(page.getByRole('dialog')).toBeHidden()
  await page.getByTitle('重新生成').click()
  await expect(page.getByTitle('重新生成')).toHaveCount(2)
  expect(calls.filter(c => c.path.includes('/chat_message/')).map(c => c.body)).toEqual([
    { message: '怎么导入？', stream: true, re_chat: false }, { message: '怎么导入？', stream: true, re_chat: true }
  ])
  await page.reload()
  await expect(page.getByPlaceholder('请输入问题', { exact: true })).toBeVisible()
  expect(calls.filter(c => c.path === '/application/authentication').at(-1)?.auth).toBe('JWT visitor')
})

test('概览按时间加载统计并可配置独立的嵌入白名单', async ({ page }) => {
  const calls = await workspace(page)
  await page.goto('/application/assistant/overview')
  await expect(page.getByText('2026-04-01', { exact: true }).first()).toBeVisible()
  expect(calls.find(c => c.path.includes('/statistics/chat_record_aggregate_trend'))?.path).toContain('start_time=')
  await page.getByRole('button', { name: '访问限制' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('switch').first().click()
  await dialog.getByRole('switch').last().click()
  await dialog.getByPlaceholder('每行一个嵌入来源', { exact: false }).fill('https://example.com')
  await dialog.getByRole('button', { name: /确\s*定/ }).click()
  await expect(page.getByText('访问设置已更新')).toBeVisible()
  expect(calls.find(c => c.method === 'PUT')?.body).toMatchObject({
    access_num: 100, white_active: true, show_source: true, white_list: ['https://example.com']
  })
})

test('应用和知识库命中测试提交相似度并能查看分段', async ({ page }) => {
  const calls = await workspace(page)
  for (const path of ['/application/assistant', '/dataset/knowledge']) {
    await page.goto(path + '/hit-test')
    await page.getByPlaceholder('输入问题，测试匹配的知识库分段').fill('上传')
    await page.getByRole('button', { name: /测试$/ }).click()
    await page.getByText('87.00%').click()
    await expect(page.getByRole('dialog')).toBeVisible()
    const call = calls.find(c => c.path.startsWith(path + '/hit_test?'))
    expect(call?.path).toContain('similarity=0.6')
    expect(call?.path).toContain('top_number=5')
  }
})

test('全文和混合检索使用独立的模式和阈值', async ({ page }) => {
  const calls = await workspace(page)
  await page.goto('/dataset/knowledge/hit-test')
  for (const [label, mode, limit] of [['全文检索', 'keywords', '0'], ['混合检索', 'blend', '130']]) {
    await page.getByText(label, { exact: true }).click()
    const threshold = page.getByRole('spinbutton').first()
    if (mode === 'blend') await threshold.fill(limit)
    await expect(threshold).toHaveValue(limit)
    await page.getByPlaceholder('输入问题，测试匹配的知识库分段').fill('系统用户角色')
    await page.getByRole('button', { name: /测试$/ }).click()
    await expect.poll(() => calls.filter(c => c.path.includes('search_mode=' + mode)).length).toBe(1)
    expect(calls.find(c => c.path.includes('search_mode=' + mode))?.path).toContain('similarity=' + Number(limit) / 100)
  }
})

test('从日志选择问答并将改进内容保存至指定知识库文档', async ({ page }) => {
  const calls = await workspace(page)
  await page.goto('/application/assistant/log')
  // 点击摘要以外的单元格同样会打开对话。
  await page.getByRole('row').filter({ hasText: '导入指南' }).getByRole('cell', { name: '1', exact: true }).click()
  await page.getByRole('button', { name: '修改内容' }).click()
  await page.getByPlaceholder('请输入内容').fill('更新后的内容')
  // Ant Design 的占位文字不接收指针事件，点击实际的两个下拉框。
  const fields = page.locator('.ant-modal').getByRole('combobox')
  await fields.nth(0).click()
  await page.getByTitle('产品知识库', { exact: true }).click()
  await fields.nth(1).click()
  await page.getByTitle('指南', { exact: true }).click()
  // 保存期间其他人发起新会话，正在操作的会话会移至第二行。
  await page.route('**/api/application/assistant/chat/1/20*', route => route.fulfill({
    json: { code: 200, data: { total: 2, current: 1, size: 20, records: [
      { id: 'new', abstract: '新会话' }, { id: 'chat', abstract: '导入指南', mark_sum: 1 }
    ] } }
  }))
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.getByText('保存成功')).toBeVisible()
  expect(calls.find(c => c.path.endsWith('/improve'))).toMatchObject({
    method: 'PUT', path: '/application/assistant/chat/chat/chat_record/record/dataset/knowledge/document_id/guide/improve',
    body: { content: '更新后的内容' }
  })
  await expect(page.getByText('新会话', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '修改标注' }).click()
  await expect.poll(() => calls.find(c => c.method === 'GET' && c.path.endsWith('/improve'))?.path)
    .toBe('/application/assistant/chat/chat/chat_record/record/improve')
})

test('工作流点击接入节点，调试与发布使用同一张图，查看历史不会覆盖草稿', async ({ page }) => {
  const calls = await workspace(page)
  const data = { ...app, type: 'WORK_FLOW', work_flow: { nodes: [], edges: [] } }
  await page.route('**/api/application/assistant', route => route.request().method() === 'GET'
    ? route.fulfill({ json: { code: 200, data } }) : route.fallback())
  await page.route('**/api/application/assistant/work_flow_version/first', route =>
    route.fulfill({ json: { code: 200, data: { ...data, name: '历史应用' } } }))
  await page.goto('/application/assistant/workflow')
  await expect(page.getByRole('button', { name: '保存草稿' })).toBeEnabled()
  await page.getByRole('button', { name: '指定回复' }).click()
  await page.getByPlaceholder('请输入回复内容').fill('收到：{{开始.question}}')
  await page.getByRole('button', { name: '保存草稿' }).click()
  await expect(page.getByText('草稿已保存')).toBeVisible()
  const draft = calls.find(c => c.path === '/application/assistant' && c.method === 'PUT')?.body
  expect(draft).toMatchObject({ work_flow: {
    nodes: [{ type: 'base-node' }, { type: 'start-node' }, { type: 'reply-node', properties: {
      node_data: { reply_type: 'content', content: '收到：{{开始.question}}' }
    } }],
    edges: [{ sourceNodeId: 'start-node', sourceAnchorId: 'start-node_right' }]
  } })
  await page.getByRole('button', { name: '调试' }).click()
  await page.getByPlaceholder('请输入问题', { exact: true }).fill('测试')
  await page.getByRole('button', { name: '发送' }).click()
  await expect(page.locator('.answer strong')).toHaveText('上传文档')
  expect(calls.find(c => c.path === '/application/chat_workflow/open')?.body).toMatchObject(draft as Record<string, unknown>)
  await page.locator('.ant-drawer-close:visible').click()
  await page.getByRole('button', { name: /^发\s*布$/ }).click()
  await expect(page.getByText('发布成功')).toBeVisible()
  expect(calls.find(c => c.path.endsWith('/publish'))?.body).toEqual(draft)
  await page.getByRole('button', { name: '发布历史' }).click()
  await page.getByRole('button', { name: '首次发布' }).click()
  await expect(page.locator('.workflow header')).toContainText('历史应用')
  await page.getByRole('button', { name: '返回草稿' }).click()
  await expect(page.locator('.workflow .node').filter({ hasText: '收到' })).toBeVisible()
})

test('访问密码、历史续聊和清除记录全程使用访客凭证', async ({ page }) => {
  const calls = await workspace(page)
  await page.route('**/api/application/authentication', route =>
    route.fulfill({ status: 403, json: { code: 403, message: '需要密码' } }), { times: 1 })
  await page.route('**/api/application/profile', route => route.fulfill({
    json: { code: 200, data: { ...app, show_history: true, user_input_field_list: [
      { label: '姓名', field: 'name', input_type: 'TextInput', required: true }
    ] } }
  }))
  await page.goto('/chat/shared')
  await page.getByPlaceholder('请输入访问密码').fill('1234')
  await page.getByRole('button', { name: '进入对话' }).click()
  await page.getByRole('button', { name: '历史对话' }).click()
  await page.getByRole('button', { name: '历史提问' }).click()
  await expect(page.locator('.answer')).toHaveText(turn.answer_text)
  await page.getByRole('button', { name: '输入参数' }).click()
  await expect(page.getByPlaceholder('请输入姓名')).toHaveValue('小张')
  await page.getByPlaceholder('请输入姓名').fill('小林')
  await page.getByPlaceholder('请输入问题', { exact: true }).fill('继续')
  await page.getByRole('button', { name: '发送' }).click()
  await expect(page.locator('.answer strong')).toHaveText('上传文档')
  expect(calls.find(c => c.path.endsWith('/authentication'))?.body).toEqual({ access_token: 'shared', password: '1234' })
  const sent = calls.find(c => c.path.endsWith('/chat_message/chat'))?.body as { form_data: Record<string, string> }
  expect(sent.form_data).toEqual({ name: '小林' })
  expect(calls.some(c => c.path.endsWith('/chat/open'))).toBe(false)
  await page.getByRole('button', { name: '历史对话' }).click()
  await page.getByTitle('删除对话').click()
  await page.locator('.ant-popconfirm').getByRole('button', { name: /确\s*定/ }).click()
  await expect.poll(() => calls.some(c => c.method === 'DELETE' && c.path.endsWith('/client/chat'))).toBe(true)
  expect(calls.slice(1).every(c => c.auth === 'JWT visitor')).toBe(true)
})

test('日志勾选仅导出指定会话并可关闭自动清理', async ({ page }) => {
  const calls = await workspace(page)
  await page.route('**/api/application/assistant/chat/export*', route => route.fulfill({
    contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', body: 'sample'
  }))
  await page.goto('/application/assistant/log')
  await page.getByRole('row').filter({ hasText: '导入指南' }).getByRole('checkbox').check()
  const request = page.waitForRequest(req => req.url().includes('/chat/export'))
  await page.getByRole('button', { name: '导出选中 (1)' }).click()
  expect((await request).postDataJSON()).toEqual({ select_ids: ['chat'] })
  await page.getByRole('button', { name: '自动清理' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('spinbutton').fill('0')
  await dialog.getByRole('button', { name: /确\s*定/ }).click()
  await expect(page.getByText('日志保留时间已更新')).toBeVisible()
  expect(calls.find(c => c.method === 'PUT')?.body).toEqual({ clean_time: 0 })
})

test('公开对话上传附件并续填工作流表单，分开显示模型思考过程', async ({ page }) => {
  await workspace(page)
  const file = { id: 'upload', type: 'document', name: 'guide.txt', size: 5 }
  await page.route('**/api/application/profile', route => route.fulfill({
    json: { code: 200, data: { ...app, file_upload_enable: true, file_upload_setting: { maxFiles: 2, fileLimit: 1 } } }
  }))
  await page.route('**/api/application/chat_file', route => {
    expect(route.request().headers().authorization).toBe('JWT visitor')
    return route.fulfill({ json: { code: 200, data: file } })
  })
  const sent: Record<string, unknown>[] = []
  await page.route('**/api/application/chat_message/chat', route => {
    sent.push(route.request().postDataJSON())
    const result = sent.length === 1
      ? { id: 'one', content: '请选择收件人', reasoning_content: '查阅文档', attachments: [file],
          form: { node_id: 'form', form_field_list: [{ input_type: 'TextInput', field: 'recipient', label: '收件人', required: true }] } }
      : { id: 'two', content: '已确认' }
    return route.fulfill({ contentType: 'text/event-stream', body: 'data: ' + JSON.stringify({ ...result, is_end: true }) + '\n\n' })
  })
  await page.goto('/chat/shared')
  await page.locator('input[type=file]').setInputFiles({ name: 'guide.txt', mimeType: 'text/plain', buffer: Buffer.from('guide') })
  await page.getByPlaceholder('请输入问题', { exact: true }).fill('查看说明')
  await page.getByRole('button', { name: '发送' }).click()
  await expect(page.getByText('思考过程')).toBeVisible()
  await page.getByText('思考过程').click()
  await expect(page.getByText('查阅文档')).toBeVisible()
  expect(sent[0].document_list).toEqual([{ id: 'upload' }])
  await page.getByPlaceholder('请输入收件人').fill('小李')
  await page.getByRole('button', { name: '提交表单' }).click()
  await expect(page.getByText('已确认')).toBeVisible()
  expect(sent[1]).toMatchObject({ node_id: 'form', node_data: { recipient: '小李' } })
})
