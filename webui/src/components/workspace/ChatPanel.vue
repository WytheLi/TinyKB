<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { CopyOutlined, DislikeOutlined, LikeOutlined, RedoOutlined, SendOutlined } from '@ant-design/icons-vue'
import { Button, Tag, Textarea, Upload, message } from 'ant-design-vue'
import { chatApi, copyText, streamAnswer, useJob, type AppInput, type ChatFile, type FormSubmission, type FieldValue, type InputField, type ChatRecord, type Vote } from '@/api/application'
import type { Page } from '@/api/workspace'
import { ApiError } from '@/request'
import Answer from './Answer.vue'
import ChatFields from './ChatFields.vue'
import ChatFiles from './ChatFiles.vue'
import ChatHistory from './ChatHistory.vue'
import ChatDownload from './ChatDownload.vue'
import ExecutionDetail from './ExecutionDetail.vue'
import SpeakAnswer from './SpeakAnswer.vue'
import SpeechInput from './SpeechInput.vue'
import SourceList from './SourceList.vue'
import brandIcon from '@/assets/tinykb.svg'

const props = defineProps<{ config: Partial<AppInput>; appId?: string; previewId?: string; token?: string }>()
const emit = defineEmits<{ expired: [] }>()
const prompt = ref('')
// 流式回复中途失败时，服务端不会保存本轮记录；即使重新生成成功也不能评价之前的半条回复。
const records = ref<(ChatRecord & { failed?: boolean })[]>([])
const chatId = ref('')
const viewport = ref<HTMLElement>()
const editor = ref<{ focus: () => void }>()
const { busy, run } = useJob()
const paused = ref(false)
const visible = ref(0)
let follow = true
let controller = new AbortController()
let timer: number | undefined
const last = computed(() => records.value.at(-1))
// 开场白中的列表项是一键提问，连续普通行作为 Markdown 统一渲染。
const greeting = computed(() => {
  const entries: { text: string; question: boolean }[] = []
  for (const line of props.config.prologue?.split('\n') ?? []) {
    const question = /^-\s+(.+)/.exec(line)?.[1]
    const prior = entries.at(-1)
    if (question) entries.push({ text: question, question: true })
    else if (prior && !prior.question) prior.text += '\n' + line
    else entries.push({ text: line, question: false })
  }
  return entries
})
const recording = ref(false)
const speechId = computed(() => props.appId || props.previewId)
const canSend = computed(() => prompt.value.trim() && !recording.value && !busy.value && (props.appId || props.config.name?.trim()))
// 访客不能覆盖调用方的 API 参数。调试时允许编辑两组参数。
const fields = computed(() => [
  ...props.config.user_input_field_list ?? [],
  ...props.appId ? [] : props.config.api_input_field_list ?? []
])
const values = ref<Record<string, FieldValue>>({})
const pendingValues = ref<Record<string, FieldValue>>({})
const pending = computed(() => last.value?.pending_form)
const files = ref<File[]>([])
const autoplayId = ref('')

/** 多选和开关保留各自的值类型，必填开关关闭仍是有效输入。 */
function initial(f: InputField) {
  return f.default_value ?? (f.input_type === 'MultiSelect' ? [] : f.input_type === 'SwitchInput' ? false : '')
}
function missing(field: InputField, data: Record<string, FieldValue>) {
  const value = data[field.field]
  return field.required && (value == null || (typeof value === 'string' && !value.trim()) || (Array.isArray(value) && !value.length))
}
watch(pending, form => {
  pendingValues.value = Object.fromEntries((form?.form_field_list ?? []).map(f => [f.field, form?.form_data?.[f.field] ?? initial(f)]))
})

/** 拖入、粘贴和文件框共用限制，真正上传在会话签发后发起。 */
function attach(file: File) {
  const rules = props.config.file_upload_setting
  if (!props.config.file_upload_enable || busy.value) return false
  if (files.value.length >= (rules?.maxFiles ?? 3)) message.warning('已达附件数量上限')
  else if (file.size > (rules?.fileLimit ?? 50) * 1024 * 1024) message.warning('文件超过大小限制')
  else files.value.push(file)
  return false
}

function paste(event: ClipboardEvent | DragEvent) {
  const data = 'clipboardData' in event ? event.clipboardData : event.dataTransfer
  if (!props.config.file_upload_enable || !data?.files.length) return
  event.preventDefault()
  for (const file of Array.from(data.files)) attach(file)
}

function transcribe(text: string) {
  fill((prompt.value + text).slice(0, 102400))
  if (props.config.stt_autosend) send()
}
const formOpen = ref(true)

/** 每次新对话重新使用应用配置中的默认值。 */
function resetValues() {
  formOpen.value = true
  values.value = Object.fromEntries(fields.value.map(field => [field.field, initial(field)]))
}
watch(fields, resetValues, { immediate: true, deep: true })

/** 配置改变后不再复用旧的调试上下文。 */
function reset() {
  controller.abort()
  controller = new AbortController()
  window.clearInterval(timer)
  chatId.value = ''
  records.value = []
  files.value = []
  autoplayId.value = ''
  paused.value = false
  prompt.value = ''
  resetValues()
}
watch(() => [
  props.config.model_id, props.config.dataset_id_list, props.config.multiple_rounds_dialogue,
  props.config.problem_optimization, props.config.dataset_setting, props.config.model_setting, props.config.work_flow,
  props.config.problem_optimization_prompt, props.config.model_params_setting, props.config.dialogue_number,
  props.config.file_upload_enable, props.config.file_upload_setting
], reset, { deep: true })
onBeforeUnmount(reset)

/** 分页取齐历史后一次切换上下文，失败仍保留当前会话。 */
function restore(id: string) {
  if (id === chatId.value) return
  const { signal } = controller
  void run(async () => {
    const turns: ChatRecord[] = []
    const base = '/application/' + props.appId + '/chat/' + id + '/chat_record/'
    try {
      for (let page = 1; ; page++) {
        const result = await chatApi<Page<ChatRecord>>(base + page + '/100', props.token)
        if (signal.aborted) return
        turns.push(...result.records)
        if (!result.records.length || turns.length >= result.total || result.current < page) break
      }
      reset()
      records.value = turns
      chatId.value = id
      follow = true
      // 发布新版本后只恢复仍在表单中的值，已删除的参数不再随续聊提交。
      const previous = turns.at(-1)?.form_data
      for (const field of fields.value) {
        const value = previous?.[field.field]
        if (value == null || field.input_type === 'PasswordInput') continue
        if (field.input_type === 'SingleSelect' && !field.option_list?.some(item => item.value === value)) continue
        values.value[field.field] = value
      }
      formOpen.value = fields.value.some(f => missing(f, values.value))
    } catch (error) {
      if (error instanceof ApiError && [401, 403].includes(error.status)) emit('expired')
    }
  })
}

/** 阅读历史内容时停止自动滚动，返回底部后恢复跟随。 */
function onScroll() {
  const el = viewport.value
  if (el) follow = el.scrollHeight - el.scrollTop - el.clientHeight < 80
}
watch([visible, busy], async () => {
  await nextTick()
  if (follow && viewport.value) viewport.value.scrollTop = viewport.value.scrollHeight
})

/** 预览只提交本次配置，不会创建持久化应用。 */
function openChat() {
  if (props.appId) return chatApi<string>('/application/' + props.appId + '/chat/open', props.token)
  if (props.config.type === 'WORK_FLOW') return chatApi<string>('/application/chat_workflow/open', undefined, {
    id: props.previewId, work_flow: props.config.work_flow
  })
  return chatApi<string>('/application/chat/open', undefined, { ...props.config, id: props.previewId })
}

/** 分片持续写入记录，暂停只影响逐字显示，继续时保留期间收到的内容。 */
async function play(turn: ChatRecord, signal: AbortSignal, regenerate: boolean, submission?: FormSubmission) {
  let ended = false
  const rendered = new Promise<void>((resolve) => {
    const finish = () => {
      window.clearInterval(timer)
      signal.removeEventListener('abort', finish)
      resolve()
    }
    signal.addEventListener('abort', finish)
    timer = window.setInterval(() => {
      if (paused.value) return
      const length = turn.answer_text.length
      visible.value = Math.min(length, visible.value + Math.max(1, Math.ceil((length - visible.value) / 30)))
      if (ended && visible.value >= length) finish()
    }, 25)
  })
  try {
    await streamAnswer(chatId.value, turn.problem_text, turn, signal, props.token, regenerate, turn.form_data,
      submission)
    if (props.config.tts_autoplay && !signal.aborted) autoplayId.value = turn.id
  } finally {
    ended = true
    await rendered
  }
}

/** 一个会话串行提交问题，避免重复发送和交错渲染。 */
function send(question = prompt.value, regenerate = false, previous?: ChatRecord) {
  if (!question.trim() || busy.value || recording.value) return
  const form = pending.value
  const submittedForm = { ...pendingValues.value }
  const invalid = form ? form.form_field_list.find(f => missing(f, pendingValues.value)) : fields.value.find(f => missing(f, values.value))
  if (invalid) {
    if (!form) formOpen.value = true
    message.warning('请填写' + (invalid.label || invalid.field))
    return
  }
  const { signal } = controller
  void run(async () => {
    let current: (typeof records.value)[number] | undefined
    try {
      if (!chatId.value) {
        const opened = await openChat()
        if (signal.aborted) return
        chatId.value = opened
      }
      const attachments = previous?.attachments?.filter(f => !f.generated) ?? []
      for (const file of files.value) {
        const upload = new FormData()
        upload.append('chat_id', chatId.value)
        upload.append('file', file)
        attachments.push(await chatApi<ChatFile>('/application/chat_file', props.token, upload))
        if (signal.aborted) return
      }
      files.value = []
      autoplayId.value = ''
      visible.value = 0
      follow = true
      const form_data = fields.value.length ? { ...values.value } : undefined
      records.value.push({ id: '', problem_text: question.trim(), answer_text: '', vote_status: '-1', form_data, attachments })
      current = last.value!
      formOpen.value = false
      prompt.value = ''
      // 追加新记录会改变 pending，发送前保留本次表单数据。
      await play(current, signal, regenerate, form ? { node_id: form.node_id, runtime_node_id: form.runtime_node_id, node_data: submittedForm } : undefined)
    } catch (reason) {
      if (signal.aborted) return
      if (props.token && reason instanceof ApiError && [401, 403].includes(reason.status)) {
        emit('expired')
      }
      if (form && current) { records.value.pop(); pendingValues.value = submittedForm }
      else if (current) current.failed = true
      else if (fields.value.length) formOpen.value = true
    } finally {
      if (current?.form_data) {
        for (const field of fields.value) if (field.input_type === 'PasswordInput') delete current.form_data[field.field]
      }
    }
  })
}

/** 放弃已过期的中间表单后，可以在原会话中直接开始新问题。 */
function discardForm() {
  if (last.value) delete last.value.pending_form
  pendingValues.value = {}
}

/** 输入法组词期间不提交。Ctrl 或 Shift 与回车组合可换行。 */
function onEnter(event: KeyboardEvent) {
  if (event.isComposing || event.shiftKey) return
  event.preventDefault()
  if (event.ctrlKey) prompt.value += '\n'
  else if (canSend.value) send()
}

/** 示例仅填入输入框，用户可以继续修改。 */
function fill(question: string) {
  prompt.value = question
  editor.value?.focus()
}

/** 同一反馈再次点击即撤销。 */
async function vote(row: ChatRecord, next: Vote) {
  const vote_status = row.vote_status === next ? '-1' : next
  const path = '/application/' + props.appId + '/chat/' + chatId.value + '/chat_record/' + row.id + '/vote'
  try {
    await chatApi(path, props.token, { vote_status }, 'PUT')
    row.vote_status = vote_status
  } catch { /* 保留已保存的反馈 */ }
}
</script>

<template>
  <section class="chat-panel">
    <div class="wk-between">
      <strong>{{ config.name || '应用名称' }}</strong>
      <div class="wk-toolbar">
        <ChatDownload v-if="appId && records.length && !busy" :name="config.name" :rows="records" />
        <Button v-if="fields.length" type="text" size="small" @click="formOpen = !formOpen">输入参数</Button>
        <ChatHistory v-if="config.show_history && appId && token" :app-id="appId" :token="token"
          :active="chatId" :disabled="busy || recording" @restore="restore" @reset="reset" @expired="emit('expired')" />
        <Button type="text" size="small" :disabled="busy || recording || !records.length" @click="reset">新对话</Button>
      </div>
    </div>
    <ChatFields v-if="fields.length && formOpen && !pending" :fields="fields" :values="values" :disabled="busy" />
    <div ref="viewport" class="messages" aria-live="polite" @scroll="onScroll">
      <div v-if="!records.length" class="greeting">
        <img :src="config.icon || brandIcon" width="48" height="48" alt="" />
        <h2>您好，我是 {{ config.name || '应用名称' }}</h2>
        <template v-for="(line, index) in greeting" :key="index">
          <Button v-if="line.question" class="example" :disabled="busy || !config.name" @click="send(line.text)">{{ line.text }}</Button>
          <Answer v-else :text="line.text" :interactive="!busy" @ask="send" />
        </template>
        <Button v-for="(example, index) in config.example?.filter(Boolean)" :key="index" class="example" @click="fill(example)">
          {{ example }}
        </Button>
      </div>
      <article v-for="(turn, index) in records" :key="index">
        <p class="question wk-text">{{ turn.problem_text }}</p>
        <ChatFiles v-if="turn.attachments?.length" :files="turn.attachments" :token="token" />
        <div class="response">
          <img :src="config.icon || brandIcon" width="28" height="28" alt="" />
          <div>
            <details v-if="turn.reasoning_content" class="thought">
              <summary>思考过程</summary>
              <p class="wk-text">{{ turn.reasoning_content }}</p>
            </details>
            <Answer :text="busy && turn === last ? turn.answer_text.slice(0, visible) : turn.answer_text"
              :interactive="!busy" @ask="send" />
            <template v-if="busy && turn === last">
              <span v-if="!visible" class="wk-muted">回答中…</span>
              <Button type="link" @click="paused = !paused">{{ paused ? '继续' : '停止回答' }}</Button>
            </template>
            <div v-else class="tools">
              <span v-if="turn.failed" class="wk-muted">回答未完成</span>
              <span v-if="turn.padding_problem_text" class="wk-muted">优化后问题　{{ turn.padding_problem_text }}</span>
              <SourceList v-if="turn.paragraph_list?.length && !turn.failed" :record="turn" />
              <Button type="text" title="重新生成" :disabled="busy || !!pending" @click="send(turn.problem_text, true, turn)"><RedoOutlined /></Button>
              <SourceList v-if="config.show_source && !turn.paragraph_list?.length && turn.operate && turn.id && !turn.failed && appId"
                :record="turn" :token="token" :path="'/application/' + appId + '/chat/' + chatId + '/chat_record/' + turn.id" />
              <Button type="text" title="复制" @click="copyText(turn.answer_text)"><CopyOutlined /></Button>
              <SpeakAnswer v-if="speechId && config.tts_model_enable && turn.answer_text"
                :app-id="speechId" :token="token" :mode="config.tts_type" :text="turn.answer_text" :autoplay="!!turn.id && autoplayId === turn.id" :language="config.language" />
              <ExecutionDetail v-if="!appId || config.show_exec" :record="turn" />
              <template v-if="appId && turn.id && !turn.failed">
                <Button v-if="turn.vote_status !== '1'" :type="turn.vote_status === '0' ? 'primary' : 'text'"
                  :title="turn.vote_status === '0' ? '取消赞同' : '赞同'" @click="vote(turn, '0')"><LikeOutlined /></Button>
                <Button v-if="turn.vote_status !== '0'" :type="turn.vote_status === '1' ? 'primary' : 'text'"
                  :title="turn.vote_status === '1' ? '取消反对' : '反对'" @click="vote(turn, '1')"><DislikeOutlined /></Button>
              </template>
            </div>
          </div>
        </div>
      </article>
    </div>
    <ChatFields v-if="pending" :fields="pending.form_field_list" :values="pendingValues" :disabled="busy" />
    <div v-if="files.length" class="wk-toolbar">
      <Tag v-for="(file,index) in files" :key="file.name + index" :closable="!busy" @close="files.splice(index, 1)">{{ file.name }}</Tag>
    </div>
    <div class="wk-prompt" @paste="paste" @dragover.prevent @drop="paste">
      <Textarea ref="editor" v-model:value="prompt" :maxlength="102400" placeholder="请输入问题" :auto-size="{ minRows: 2, maxRows: 6 }" @press-enter="onEnter" />
      <div class="wk-toolbar">
        <Upload v-if="config.file_upload_enable" :disabled="busy" :before-upload="attach" multiple :show-upload-list="false">
          <Button :disabled="busy" :title="'最多 ' + (config.file_upload_setting?.maxFiles ?? 3) + ' 个附件'">添加附件</Button>
        </Upload>
        <SpeechInput v-if="speechId && config.stt_model_enable" :app-id="speechId" :token="token" :disabled="busy"
          @recording="recording = $event" @text="transcribe" />
        <Button v-if="pending" :disabled="busy" @click="discardForm">放弃填写</Button>
        <Button v-if="pending" type="primary" :disabled="busy" @click="send(prompt || '提交表单')">提交表单</Button>
        <Button v-else type="primary" :disabled="!canSend" @click="send()"><SendOutlined /> 发送</Button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.chat-panel { display: flex; flex-direction: column; height: 100%; min-height: 360px; min-width: 0 }
.messages { flex: 1; overflow: auto; padding: 8px 10px; margin: 0 -10px 22px }
.greeting { margin: 8vh auto 0; text-align: center; max-width: 520px }
.greeting h2 { margin: 17px auto; font-size: 22px }
.example { display: block; margin: 12px auto; white-space: normal; max-width: 100%; overflow-wrap: anywhere; height: auto }
.question { background: #e0f3ec; width: fit-content; max-width: 85%; margin: 24px 0 20px auto; border-radius: 15px 15px 2px 15px; padding: 12px 18px }
.response { display: grid; grid-template-columns: 28px minmax(0,1fr); gap: 12px }
.tools { margin-top: 8px }
.thought { color:#64748b; border-left:2px solid #d9e5e2; padding:2px 12px; margin-bottom:8px }
.thought summary { cursor:pointer }
</style>
