<script setup lang="ts">
import { computed, nextTick, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { Button, Form, FormItem, Input, Modal, Space, Spin, Tag, Textarea, Tooltip, message } from 'ant-design-vue'
import { EditOutlined, PlusOutlined } from '@ant-design/icons-vue'
import { api } from '@/api/workspace'

interface Paragraph {
  id: string
  dataset_id: string
  document_id: string
  title: string
  content: string
}
interface Problem { id?: string; content: string }

const emit = defineEmits<{ saved: [record: Paragraph] }>()
const route = useRoute()
const visible = ref(false)
const editing = ref(false)
const saving = ref(false)
const current = ref<Paragraph>()
const form = reactive({ title: '', content: '' })
const problems = ref<Problem[]>([])
const busy = ref(false)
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
    if (method === 'DELETE') await api(url + '/' + data?.id, method)
    if (method === 'POST') await api(url, method, data)
    const result = await api<Problem[]>(url)
    if (opened !== revision) return false
    problems.value = result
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
  if (current.value) {
    if (!await refreshProblems('POST', { content })) return
  } else {
    problems.value.unshift({ content })
  }
  question.value = ''
  adding.value = false
}

function removeQuestion(item: Problem, index: number) {
  if (item.id) void refreshProblems('DELETE', item)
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
            <Textarea v-model:value="form.content" :rows="9" placeholder="请输入分段内容" :maxlength="4096" show-count />
          </FormItem>
          <Space class="actions">
            <Button :disabled="saving" @click="cancel">取消</Button>
            <Button type="primary" html-type="submit" :loading="saving">{{ current ? '保存' : '提交' }}</Button>
          </Space>
        </Form>
        <div v-else class="detail">
          <div class="wk-muted">分段标题</div>
          <p>{{ current?.title || '—' }}</p>
          <div class="wk-muted">分段内容</div>
          <p>{{ current?.content }}</p>
        </div>
      </section>
      <section class="questions">
        <div class="heading">
          <strong>关联问题</strong>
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
.actions { display: flex; justify-content: flex-end; padding-top: 6px; }
@media (max-width: 650px) {
  .paragraph-layout { grid-template-columns: 1fr; }
  .questions { border-left: 0; border-top: 1px solid #e7edeb; padding: 14px 0 0; }
}
</style>
