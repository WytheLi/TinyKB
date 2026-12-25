<script setup lang="ts">
import { computed, nextTick, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { Button, Form, FormItem, Input, InputSearch, Modal, Pagination, Space, Spin, Tag, Textarea, Tooltip, Upload, message } from 'ant-design-vue'
import { EditOutlined, PlusOutlined } from '@ant-design/icons-vue'
import { api } from '@/api/workspace'
import Answer from './Answer.vue'
import { questions, relate } from '@/api/datasets'

interface Paragraph {
  id: string
  dataset_id: string
  document_id: string
  title: string
  content: string
}
interface Problem { id?: string; content: string }

const emit = defineEmits<{ saved: [record: Paragraph]; relationsChanged: [] }>()
const route = useRoute()
const visible = ref(false)
const editing = ref(false)
const saving = ref(false)
const current = ref<Paragraph>()
const form = reactive({ title: '', content: '' })
const problems = ref<Problem[]>([])
const busy = ref(false)
const choosing = ref(false)
const query = ref('')
const choices = ref<Problem[]>([])
const page = ref(1)
const total = ref(0)
const loading = ref(false)
let request = 0

/** 打开问题库时仅加载当前页候选项，支持在新增分段时预先选择问题。 */
async function choose(next = 1) {
  choosing.value = true
  const id = current.value?.dataset_id || String(route.params.id)
  const pending = ++request
  loading.value = true
  try {
    const result = await questions(id, query.value.trim(), next, 10)
    if (pending !== request) return
    choices.value = result.records
    page.value = result.current
    total.value = result.total
  } catch { return } finally { if (request === pending) loading.value = false }
}

/** 已选择的问题不能被重复提交。 */
function includes(item: Problem) {
  return problems.value.some(value => value.content === item.content)
}

/** 新增时只维护本地列表，已有段落立即写入多对多关系。 */
async function associate(item: Problem) {
  if (busy.value || !item.id || includes(item)) return
  if (!current.value) problems.value.push({ id: item.id, content: item.content })
  else await refreshProblems('PUT', item)
}

/** 将校验通过的图片链接以 Markdown 语法追加到当前分段。 */
async function uploadImage(file: File) {
  if (form.content.length > 102346) {
    message.warning('分段剩余空间不足，请精简正文')
    return false
  }
  const opened = revision
  const data = new FormData()
  data.append('file', file)
  saving.value = true
  try {
    const url = await api<string>('/image', 'POST', data)
    if (opened === revision) form.content += '\n![](' + url + ')'
  } catch { return false } finally { saving.value = false }
  return false
}
let revision = 0
const adding = ref(false)
const question = ref('')
const questionInput = ref<{ focus: () => void }>()
const endpoint = computed(() => {
  const dataset = current.value?.dataset_id || route.params.id
  const document = current.value?.document_id || route.params.documentId
  return `/dataset/${dataset}/document/${document}/paragraph`
})

/** 从文档列表、命中测试或回答标注打开时，编辑始终以段落自身的归属为准。 */
function open(record?: Paragraph) {
  // 上次弹窗的网络请求可能晚于本次打开，不能沿用其加载状态和问题列表。
  revision++
  busy.value = false
  current.value = record
  form.title = record?.title || ''
  form.content = record?.content || ''
  editing.value = !record
  adding.value = false
  question.value = ''
  problems.value = []
  query.value = ''
  choosing.value = false
  choices.value = []
  request++
  visible.value = true
  if (record) void refreshProblems()
}

defineExpose({ open })

/** 已保存的分段通过独立问题接口更新，避免保存正文时覆盖其他人的修改。 */
async function refreshProblems(method = 'GET', data?: Problem) {
  const opened = revision
  const recordId = current.value?.id
  if (!recordId) return
  const url = endpoint.value + '/' + recordId + '/problem'
  busy.value = true
  try {
    if ((method === 'PUT' || method === 'DELETE') && current.value && data?.id) {
      await relate(current.value, data.id, method === 'DELETE')
    }
    if (method === 'POST') await api(url, method, data)
    const result = await api<Problem[]>(url)
    if (opened !== revision) return false
    problems.value = result
    if (method !== 'GET') emit('relationsChanged')
  } catch { return false } finally {
    if (opened === revision) busy.value = false
  }
  return true
}

function addQuestion() {
  adding.value = true
  nextTick(() => questionInput.value?.focus())
}

/** 新分段暂存关联问题，随正文一次提交。 */
async function saveQuestion() {
  const content = question.value.trim()
  if (!content || busy.value || !adding.value) return
  if (includes({ content })) {
    adding.value = false
    return
  }
  if (current.value) {
    if (!await refreshProblems('POST', { content })) return
  } else {
    problems.value.unshift({ content })
  }
  question.value = ''
  adding.value = false
}

function removeQuestion(item: Problem, index: number) {
  if (item.id && current.value) void refreshProblems('DELETE', item)
  else problems.value.splice(index, 1)
}

function cancel() {
  if (!current.value) visible.value = false
  else {
    form.title = current.value.title
    form.content = current.value.content
    editing.value = false
  }
}

/** 编辑成功后切回详情，新建成功后关闭弹窗。 */
async function save() {
  if (!form.content.trim() || saving.value) return
  saving.value = true
  try {
    const data = { title: form.title.trim(), content: form.content }
    if (current.value) {
      const result = await api<Paragraph>(endpoint.value + '/' + current.value.id, 'PUT', data)
      current.value = result
      editing.value = false
      emit('saved', result)
    } else {
      await saveQuestion()
      const result = await api<Paragraph>(endpoint.value, 'POST', { ...data, problem_list: problems.value })
      visible.value = false
      emit('saved', result)
    }
    message.success('保存成功')
  } catch { return } finally { saving.value = false }
}
</script>

<template>
  <Modal v-model:open="visible" :title="current ? '分段详情' : '添加分段'" :width="850"
    :footer="null" :mask-closable="!saving" :closable="!saving" destroy-on-close>
    <div class="paragraph-layout">
      <section>
        <div class="heading">
          <strong>分段内容</strong>
          <Button v-if="!editing" type="text" @click="editing = true"><EditOutlined /> 编辑</Button>
        </div>
        <Form v-if="editing" layout="vertical" :model="form" @finish="save">
          <FormItem label="分段标题" name="title">
            <Input v-model:value="form.title" placeholder="请输入分段标题" :maxlength="256" />
          </FormItem>
          <FormItem label="分段内容" name="content" :rules="[{ required: true, whitespace: true, message: '请输入分段内容' }]">
            <Textarea v-model:value="form.content" :rows="9" placeholder="请输入分段内容" :maxlength="102400" show-count />
          </FormItem>
          <Space class="actions">
            <Upload :show-upload-list="false" :before-upload="uploadImage" accept="image/png,image/jpeg,image/gif,image/webp">
              <Button :disabled="saving">插入图片</Button>
            </Upload>
            <Button :disabled="saving" @click="cancel">取消</Button>
            <Button type="primary" html-type="submit" :loading="saving">{{ current ? '保存' : '提交' }}</Button>
          </Space>
        </Form>
        <div v-else class="detail">
          <div class="wk-muted">分段标题</div>
          <p>{{ current?.title || '—' }}</p>
          <div class="wk-muted">分段内容</div>
          <Answer :text="current?.content || ''" />
        </div>
      </section>
      <section class="questions">
        <div class="heading">
          <strong>关联问题</strong>
          <Button type="link" size="small" :disabled="busy" @click="choose()">问题库</Button>
          <Tooltip title="添加问题">
            <Button type="text" aria-label="添加问题" :disabled="busy" @click="addQuestion"><PlusOutlined /></Button>
          </Tooltip>
        </div>
        <Spin :spinning="busy">
          <Input v-if="adding" ref="questionInput" v-model:value="question" placeholder="请输入问题，回车保存"
            :maxlength="256" @pressEnter="saveQuestion" @blur="saveQuestion" @keydown.esc.stop="adding = false" />
          <p v-if="!adding && !problems.length && !busy" class="wk-muted">暂无关联问题</p>
          <Tag v-for="(item, index) in problems" :key="item.id || index" :closable="!busy"
            @close.prevent="removeQuestion(item, index)">{{ item.content }}</Tag>
        </Spin>
      </section>
    </div>
  </Modal>
  <Modal v-model:open="choosing" title="从问题库选择" :footer="null" destroy-on-close>
    <InputSearch v-model:value="query" placeholder="搜索问题内容" allow-clear @search="choose()" />
    <Spin :spinning="loading">
      <p v-if="!choices.length && !loading" class="wk-muted">暂无匹配的问题</p>
      <div v-for="item in choices" :key="item.id" class="choice">
        <span>{{ item.content }}</span>
        <Button type="link" :disabled="busy || includes(item)" @click="associate(item)">
          {{ includes(item) ? '已关联' : '关联' }}
        </Button>
      </div>
      <Pagination v-if="total > 10" :current="page" :total="total" :show-size-changer="false" @change="choose" />
    </Spin>
  </Modal>
</template>

<style scoped>
.paragraph-layout { display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 1fr); gap: 22px;
  padding-top: 16px; border-top: 1px solid #e7edeb; margin-top: 16px; }
.heading { display: flex; align-items: center; justify-content: space-between; min-height: 32px; margin-bottom: 14px; }
.questions { border-left: 1px solid #e7edeb; padding-left: 22px; }
.questions, .detail { max-height: 420px; overflow-y: auto; overflow-wrap: anywhere; }
.questions :deep(.ant-tag) { display: flex; align-items: baseline; justify-content: space-between;
  white-space: normal; padding-block: 4px; margin: 8px 0 0; }
.detail p { white-space: pre-wrap; line-height: 1.75; margin-top: 6px; }
.choice { display: flex; align-items: center; justify-content: space-between; margin: 10px 0; overflow-wrap: anywhere; }
.actions { display: flex; justify-content: flex-end; padding-top: 6px; }
@media (max-width: 650px) {
  .paragraph-layout { grid-template-columns: 1fr; }
  .questions { border-left: 0; border-top: 1px solid #e7edeb; padding: 14px 0 0; }
}
</style>
