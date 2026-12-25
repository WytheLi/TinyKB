<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Button, Card, Checkbox, Empty, Form, FormItem, Input, InputNumber, Pagination, RadioButton, RadioGroup, Result, Select, Space, Spin, Steps, Switch, Textarea, UploadDragger, message } from 'ant-design-vue'
import type { UploadFile } from 'ant-design-vue'
import { InboxOutlined } from '@ant-design/icons-vue'
import EmbeddingSelect from './EmbeddingSelect.vue'
import * as api from '@/api/datasets'
import type { ImportedDocument, Preview, PreviewParagraph } from '@/api/datasets'

const route = useRoute()
const router = useRouter()
const creating = route.params.type === 'create'
const folderId = creating && typeof route.query.folder === 'string' ? route.query.folder : undefined
const id = ref(creating ? '' : String(route.query.id || ''))
const step = ref(0)
const busy = ref(false)
const web = ref(false)
const embedding = ref<string | null>()
const format = ref<'text' | 'qa' | 'table'>('text')
const tabular = computed(() => !web.value && format.value !== 'text')
const template = computed(() => '/dataset/document/' + (format.value === 'table' ? 'table_template' : 'template') + '/export')
const templateName = computed(() => format.value === 'table' ? '表格模板' : '问答模板')

/** 切换文件类型时清除不兼容的上传与预览。 */
function resetFiles() {
  files.value = []
  previews.value = []
}
const limits = reactive({ count: 50, size: 100 })
const info = reactive({ name: '', desc: '', url: '', selector: '' })
const files = ref<UploadFile[]>([])
const previews = ref<Preview[]>([])
const active = ref(0)
const current = computed(() => previews.value[active.value])
const summary = ref<ImportedDocument[]>([])
const page = ref(1)
const pageSize = 20
const offset = computed(() => (page.value - 1) * pageSize)
const pageRows = computed(() => current.value?.content.slice(offset.value, offset.value + pageSize) || [])
const totals = computed(() => summary.value.reduce((acc, row) => ({
  paragraphs: acc.paragraphs + row.paragraph_count,
  chars: acc.chars + row.char_length
}), { paragraphs: 0, chars: 0 }))

/** 标题默认跟随编辑，用户手动调整后尊重自定义的问题列表。 */
function previewQuestions(row: PreviewParagraph) {
  const title = row.title?.trim()
  return row.problem_list ?? (title ? [title] : [])
}

/** 自定义问题去除首尾空白、空项和重复项。 */
function setQuestions(row: PreviewParagraph, values: string[]) {
  row.problem_list = [...new Set(values.map(value => value.trim()).filter(Boolean))]
}

/** 移除末页最后一项时返回上一页。 */
function removeRow(index: number) {
  current.value?.content.splice(offset.value + index, 1)
  if (page.value > 1 && !pageRows.value.length) page.value--
}

/** 新增分段后自动转到末页，方便继续录入。 */
function addRow() {
  if (!current.value) return
  current.value.content.push({ title: '', content: '' })
  page.value = Math.ceil(current.value.content.length / pageSize)
}

const titleAsProblem = ref(false)
const advanced = ref(false)
const options = ref<{key: string; value: string}[]>([])
const rules = reactive({ patterns: [] as string[], limit: 500, with_filter: true })
const steps = computed(() => [
  { title: creating ? '基本信息' : '上传文档' }, { title: web.value ? '同步设置' : tabular.value ? '核对文件' : '分段预览' }, { title: '完成' }
])
const destination = computed(() => id.value ? '/dataset/' + id.value + '/document' : '/dataset')
onMounted(async () => {
  if (!creating && !id.value) { await router.replace('/dataset'); return }
  try {
    const [patterns, dataset] = await Promise.all([api.patterns(), id.value ? api.getDataset(id.value) : undefined])
    options.value = patterns
    limits.count = dataset?.file_count_limit ?? 50
    limits.size = dataset?.file_size_limit ?? 100
  } catch { return }
})

/** 先预览再入库，预览编辑不会重新请求原始文件。 */
async function preview() {
  if (tabular.value && !files.value.length) return message.warning('请上传表格文件')
  if (web.value || !files.value.length) {
    if (!web.value && !creating) return message.warning('请选择文档')
    previews.value = []
    step.value = 1
    return
  }
  if (files.value.length > limits.count) return message.warning(`每次最多上传 ${limits.count} 个文件`)
  if (files.value.some(item => (item.size || 0) > limits.size * 1024 * 1024)) return message.warning(`单个文件最多 ${limits.size} MB`)
  if (tabular.value) {
    if (files.value.some(item => !/\.(csv|xlsx?|zip)$/i.test(item.name))) return message.warning('请选择 CSV、XLS、XLSX 或 ZIP 文件')
    step.value = 1
    return
  }
  const form = uploadBody()
  if (advanced.value) {
    for (const pattern of rules.patterns) form.append('patterns', pattern)
    form.append('limit', String(rules.limit))
    form.append('with_filter', String(rules.with_filter))
  }
  busy.value = true
  try {
    previews.value = await api.split(form, id.value)
    active.value = 0
    page.value = 1
    step.value = 1
  } catch { return } finally { busy.value = false }
}
/** 预览与直接上传均通过重复的 file 字段保留多文件顺序。 */
function uploadBody() {
  const form = new FormData()
  for (const item of files.value) form.append('file', item.originFileObj || item as unknown as File)
  return form
}

/** 追加使用原接口的批量路径；新建时提交完整的预览结果。 */
async function save() {
  if (busy.value) return
  if (web.value && !info.url.trim()) return message.warning('请填写站点地址')
  if (previews.value.some(doc => !doc.name.trim() || !doc.content.length || doc.content.some(row => !row.content.trim()))) {
    return message.warning('请检查文档名称和段落内容，每篇文档至少需要一个有效段落')
  }
  if (titleAsProblem.value && previews.value.some(doc =>
    doc.content.some(row => previewQuestions(row).some(value => value.length > 256)))) {
    return message.warning('每个关联问题最多 256 个字符')
  }
  busy.value = true
  try {
    if (tabular.value && !creating) {
      summary.value = await api.uploadSheet(id.value, format.value === 'qa' ? 'qa' : 'table', uploadBody())
    } else if (creating) {
      const model = embedding.value || undefined
      const body = uploadBody()
      body.append('name', info.name)
      if (folderId) body.append('folder_id', folderId)
      body.append('desc', info.desc)
      if (model) body.append('embedding_mode_id', model)
      const result = web.value
        ? await api.createWeb({ ...info, embedding_mode_id: model, folder_id: folderId })
        : tabular.value ? await api.createQA(body)
          : await api.create(info.name, info.desc, previews.value, titleAsProblem.value, model, folderId)
      id.value = result.id
      summary.value = result.document_list || []
    } else {
      const result = await api.batch(id.value, previews.value, titleAsProblem.value)
      summary.value = Array.isArray(result) ? result : []
    }
    step.value = 2
  } catch { return } finally { busy.value = false }
}
</script>

<template>
  <section class="wk-panel">
    <RouterLink :to="destination">← 返回</RouterLink>
    <h1>{{ creating ? '创建数据集' : '上传文档' }}</h1>
    <Steps :current="step" :items="steps" class="steps" />
    <Spin :spinning="busy" :tip="web ? '正在同步站点并建立索引' : '正在处理文档'">
      <Form v-if="step === 0" layout="vertical" class="narrow" :model="info" @finish="preview">
        <template v-if="creating">
          <FormItem label="数据集名称" name="name" :rules="[{ required: true, whitespace: true, message: '请填写数据集名称' }]">
            <Input v-model:value="info.name" :maxlength="64" show-count placeholder="例如 产品使用手册" />
          </FormItem>
          <FormItem label="描述" name="desc" :rules="[{ required: true, whitespace: true, message: '请填写描述' }]">
            <Textarea v-model:value="info.desc" :maxlength="256" :rows="3" show-count />
          </FormItem>
          <FormItem label="向量模型"><EmbeddingSelect v-model="embedding" /></FormItem>
          <FormItem label="来源">
            <RadioGroup v-model:value="web" button-style="solid">
              <RadioButton :value="false">通用文档</RadioButton><RadioButton :value="true">Web 站点</RadioButton>
            </RadioGroup>
          </FormItem>
        </template>
        <FormItem v-if="!web" label="导入方式">
          <RadioGroup v-model:value="format" @change="resetFiles">
            <RadioButton value="text">普通文档</RadioButton>
            <RadioButton value="qa">问答对</RadioButton>
            <RadioButton v-if="!creating" value="table">表格</RadioButton>
          </RadioGroup>
          <div v-if="tabular">
            <p class="wk-muted">{{ format === 'qa' ? '每行是一组问答，多个问题在单元格内用换行分隔。' : '首行作为列名，每行数据生成一个分段，合并单元格将自动填充。' }}</p>
            <Space>
              <Button size="small" @click="api.downloadSheet(templateName, template, 'excel')">下载 Excel 模板</Button>
              <Button size="small" @click="api.downloadSheet(templateName, template, 'csv')">下载 CSV 模板</Button>
            </Space>
          </div>
        </FormItem>
        <FormItem v-if="!web" label="本地文档">
          <UploadDragger v-model:file-list="files" :before-upload="() => false" multiple :accept="tabular ? '.csv,.xls,.xlsx,.zip' : '.md,.txt,.markdown,.csv,.xls,.xlsx,.html,.htm,.log,.docx,.pdf,.zip'">
            <p class="ant-upload-drag-icon"><InboxOutlined /></p>
            <p>拖入文件或点击选择文档</p>
            <p v-if="tabular" class="wk-muted">支持 CSV、XLS、XLSX 和表格 ZIP，每个工作表导入为一篇文档。</p>
            <p v-else class="wk-muted">支持 TXT、Markdown、表格、LOG、HTML、DOCX、PDF 和 ZIP。</p>
            <p class="wk-muted">每次最多 {{ limits.count }} 个文件，每个文件最多 {{ limits.size }} MB{{ creating ? '，也可以先创建空数据集' : '' }}</p>
          </UploadDragger>
        </FormItem>
        <Button type="primary" :loading="busy" html-type="submit">下一步</Button>
      </Form>

      <template v-else-if="step === 1">
        <div v-if="web" class="narrow">
          <Form layout="vertical">
            <FormItem label="公开站点地址" required><Input v-model:value.trim="info.url" placeholder="https://example.org/docs/" /></FormItem>
            <FormItem label="正文选择器"><Input v-model:value.trim="info.selector" placeholder="例如 article、#content 或 .main" /></FormItem>
          </Form>
          <p class="wk-muted">同步入口和同站链接。留空选择器会提取整页正文。</p>
        </div>
        <div v-else-if="tabular" class="narrow">
          <h3>待导入文件（{{ files.length }}）</h3>
          <Card v-for="file in files" :key="file.uid" size="small" class="part">{{ file.name }}</Card>
        </div>
        <div v-else-if="files.length" class="layout">
          <div>
            <h3>分段方式</h3>
            <RadioGroup v-model:value="advanced">
              <RadioButton :value="false">自动</RadioButton><RadioButton :value="true">高级</RadioButton>
            </RadioGroup>
            <Form v-if="advanced" layout="vertical" style="margin-top:16px">
              <FormItem label="分段标识">
                <Select v-model:value="rules.patterns" mode="tags" placeholder="选择标识或输入正则表达式" :options="options.map(o => ({ label: o.key, value: o.value }))" />
              </FormItem>
              <FormItem label="段落字符上限"><InputNumber v-model:value="rules.limit" :min="50" :max="100000" /></FormItem>
              <FormItem label="过滤多余空白"><Switch v-model:checked="rules.with_filter" /></FormItem>
            </Form>
            <p class="rebuild"><Checkbox v-model:checked="titleAsProblem">添加分段标题为关联问题</Checkbox></p>
            <Button block class="rebuild" :disabled="busy" @click="preview">重新预览</Button>
            <p class="wk-muted">重新预览会覆盖下方手动编辑的分段。</p>
          </div>
          <div class="preview">
            <Select v-model:value="active" @change="page = 1" style="width:100%" :options="previews.map((doc, index) => ({ label: doc.name, value: index }))" />
            <template v-if="current">
              <Input v-model:value="current.name" :maxlength="150" placeholder="文档名称" class="part" />
              <p class="wk-muted">共 {{ current.content.length }} 段，可直接编辑标题和正文。</p>
              <Card v-for="(row, index) in pageRows" :key="offset + index" size="small" class="part">
                <Input v-model:value="row.title" placeholder="段落标题" :maxlength="256" :bordered="false" />
                <Textarea v-model:value="row.content" :maxlength="102400" :auto-size="{ minRows: 2, maxRows: 9 }" />
                <Select v-if="titleAsProblem" mode="tags" placeholder="按回车添加关联问题" class="part" style="width:100%"
                  :value="previewQuestions(row)" @change="values => setQuestions(row, values as string[])" />
                <span class="wk-muted">{{ row.content.length }} 个字符</span>
                <Button danger type="link" size="small" @click="removeRow(index)">删除分段</Button>
              </Card>
              <Button @click="addRow">添加分段</Button>
              <Pagination v-model:current="page" :total="current.content.length" :page-size="pageSize"
                :show-size-changer="false" hide-on-single-page size="small" class="part" />
            </template>
          </div>
        </div>
        <Empty v-else description="将创建空数据集，稍后可在文档列表上传文件" />
        <Space class="footer">
          <Button :disabled="busy" @click="step = 0">上一步</Button>
          <Button type="primary" :loading="busy" @click="save">{{ creating ? '确认创建' : '确认导入' }}</Button>
        </Space>
      </template>
      <Result v-else status="success" :title="creating ? '数据集已创建' : '文档已导入'">
        <template v-if="summary.length" #subTitle>
          共 {{ summary.length }} 篇文档，{{ totals.paragraphs.toLocaleString() }} 个分段，{{ totals.chars.toLocaleString() }} 个字符
        </template>
        <div v-if="summary.length">
          <Card v-for="item in summary" :key="item.id" size="small" class="part">
            <strong>{{ item.name }}</strong>
            <span class="wk-muted"> · {{ item.paragraph_count }} 个分段 · {{ item.char_length.toLocaleString() }} 个字符 ·
              {{ item.status === '1' ? '已完成' : item.status === '2' ? '导入失败' : '导入中' }}
            </span>
          </Card>
        </div>
        <template #extra>
          <Button type="primary" @click="router.push(destination)">查看文档</Button>
          <Button @click="router.push('/dataset')">返回数据集</Button>
        </template>
      </Result>
    </Spin>
  </section>
</template>

<style scoped>
.steps,.narrow { max-width: 720px; margin: 24px auto 34px; }
.layout { display: grid; grid-template-columns: minmax(215px,28%) minmax(0,1fr); gap: 28px; }
.preview { max-height: 55vh; overflow: auto; padding: 0 8px 20px; }
.part { margin: 12px 0; }
.rebuild,.footer { margin-top: 22px; }
@media (max-width: 760px) { .layout { grid-template-columns: 1fr; } }
</style>
