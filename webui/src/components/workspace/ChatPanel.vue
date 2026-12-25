<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { CopyOutlined, DislikeOutlined, LikeOutlined, RedoOutlined, SendOutlined } from '@ant-design/icons-vue'
import { Button, DatePicker, Input, Select, Textarea, message } from 'ant-design-vue'
import { chatApi, copyText, streamAnswer, useJob, type AppInput, type ChatRecord, type Vote } from '@/api/application'
import type { Page } from '@/api/workspace'
import { ApiError } from '@/request'
import Answer from './Answer.vue'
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
const values = ref<Record<string, string>>({})
const formOpen = ref(true)

/** 每次新对话重新使用应用配置中的默认值。 */
function resetValues() {
  formOpen.value = true
  values.value = Object.fromEntries(fields.value.map(field => [field.field, field.default_value ?? '']))
}
watch(fields, resetValues, { immediate: true, deep: true })

/** 配置改变后不再复用旧的调试上下文。 */
function reset() {
  controller.abort()
  controller = new AbortController()
  window.clearInterval(timer)
  chatId.value = ''
  records.value = []
  paused.value = false
  prompt.value = ''
  resetValues()
}
watch(() => [
  props.config.model_id, props.config.dataset_id_list, props.config.multiple_rounds_dialogue,
  props.config.problem_optimization, props.config.dataset_setting, props.config.model_setting, props.config.work_flow,
  props.config.problem_optimization_prompt, props.config.model_params_setting, props.config.dialogue_number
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
        if (typeof value !== 'string') continue
        if (field.input_type === 'SingleSelect' && !field.option_list?.some(item => item.value === value)) continue
        values.value[field.field] = value
      }
      formOpen.value = fields.value.some(f => f.required && !values.value[f.field]?.trim())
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
async function play(turn: ChatRecord, signal: AbortSignal, regenerate: boolean) {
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
    await streamAnswer(chatId.value, turn.problem_text, turn, signal, props.token, regenerate, turn.form_data)
  } finally {
    ended = true
    await rendered
  }
}

/** 一个会话串行提交问题，避免重复发送和交错渲染。 */
function send(question = prompt.value, regenerate = false) {
  if (!question.trim() || busy.value || recording.value) return
  const missing = fields.value.find(f => f.required && !values.value[f.field]?.trim())
  if (missing) {
    formOpen.value = true
    message.warning('请填写' + (missing.label || missing.field))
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
      visible.value = 0
      follow = true
      const form_data = fields.value.length ? { ...values.value } : undefined
      records.value.push({ id: '', problem_text: question.trim(), answer_text: '', vote_status: '-1', form_data })
      current = last.value!
      formOpen.value = false
      prompt.value = ''
      await play(current, signal, regenerate)
    } catch (reason) {
      if (signal.aborted) return
      if (props.token && reason instanceof ApiError && [401, 403].includes(reason.status)) {
        emit('expired')
      }
      if (current) current.failed = true
      else if (fields.value.length) formOpen.value = true
    }
  })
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
    <div v-if="fields.length && formOpen" class="inputs">
      <label v-for="f in fields" :key="f.field">
        <span>{{ f.label || f.field }}{{ f.required ? ' *' : '' }}</span>
        <Select v-if="f.input_type === 'SingleSelect'" v-model:value="values[f.field]" :disabled="busy"
          :options="f.option_list?.map(x => ({ label: x.key, value: x.value }))" />
        <DatePicker v-else-if="f.input_type === 'DatePicker'" v-model:value="values[f.field]" :disabled="busy" value-format="YYYY-MM-DD" />
        <Input v-else v-model:value="values[f.field]" :disabled="busy" :placeholder="'请输入' + (f.label || f.field)" />
      </label>
    </div>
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
        <div class="response">
          <img :src="config.icon || brandIcon" width="28" height="28" alt="" />
          <div>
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
              <Button type="text" title="重新生成" :disabled="busy" @click="send(turn.problem_text, true)"><RedoOutlined /></Button>
              <SourceList v-if="config.show_source && !turn.paragraph_list?.length && turn.operate && turn.id && !turn.failed && appId"
                :record="turn" :token="token" :path="'/application/' + appId + '/chat/' + chatId + '/chat_record/' + turn.id" />
              <Button type="text" title="复制" @click="copyText(turn.answer_text)"><CopyOutlined /></Button>
              <SpeakAnswer v-if="speechId && config.tts_model_enable && turn.answer_text"
                :app-id="speechId" :token="token" :mode="config.tts_type" :text="turn.answer_text" />
              <ExecutionDetail v-if="!appId" :record="turn" />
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
    <div class="wk-prompt">
      <Textarea ref="editor" v-model:value="prompt" :maxlength="102400" placeholder="请输入问题" :auto-size="{ minRows: 2, maxRows: 6 }" @press-enter="onEnter" />
      <div class="wk-toolbar">
        <SpeechInput v-if="speechId && config.stt_model_enable" :app-id="speechId" :token="token" :disabled="busy"
          @recording="recording = $event" @text="fill((prompt + $event).slice(0, 102400))" />
        <Button type="primary" :disabled="!canSend" @click="send()"><SendOutlined /> 发送</Button>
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
.inputs { display:grid; grid-template-columns:repeat(auto-fit,minmax(165px,1fr)); gap:10px; max-height:36%; overflow:auto; background:#f5f8f8; padding:12px; border-radius:8px; margin-top:12px }
.inputs label { display:grid; gap:4px }
</style>
