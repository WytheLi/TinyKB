<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { CopyOutlined, DislikeOutlined, LikeOutlined, RedoOutlined, SendOutlined } from '@ant-design/icons-vue'
import { Button, Textarea } from 'ant-design-vue'
import { chatApi, copyText, streamAnswer, useJob, type AppInput, type ChatRecord, type Vote } from '@/api/application'
import { ApiError } from '@/request'
import Answer from './Answer.vue'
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
const canSend = computed(() => prompt.value.trim() && !busy.value && (props.appId || props.config.name?.trim()))

/** 配置改变后不再复用旧的调试上下文。 */
function reset() {
  controller.abort()
  controller = new AbortController()
  window.clearInterval(timer)
  chatId.value = ''
  records.value = []
  paused.value = false
}
watch(() => [
  props.config.model_id, props.config.dataset_id_list, props.config.multiple_rounds_dialogue,
  props.config.problem_optimization, props.config.dataset_setting, props.config.model_setting
], reset, { deep: true })
onBeforeUnmount(reset)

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
  const { model_id, dataset_id_list, multiple_rounds_dialogue, dataset_setting, model_setting, problem_optimization } = props.config
  return chatApi<string>('/application/chat/open', undefined, {
    id: props.previewId, model_id, dataset_id_list, multiple_rounds_dialogue, dataset_setting, model_setting, problem_optimization
  })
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
    await streamAnswer(chatId.value, turn.problem_text, turn, signal, props.token, regenerate)
  } finally {
    ended = true
    await rendered
  }
}

/** 一个会话串行提交问题，避免重复发送和交错渲染。 */
function send(question = prompt.value, regenerate = false) {
  if (!question.trim() || busy.value) return
  const { signal } = controller
  void run(async () => {
    try {
      if (!chatId.value) {
        const opened = await openChat()
        if (signal.aborted) return
        chatId.value = opened
      }
      visible.value = 0
      follow = true
      records.value.push({ id: '', problem_text: question.trim(), answer_text: '', vote_status: '-1' })
      prompt.value = ''
      await play(last.value!, signal, regenerate)
    } catch (reason) {
      if (signal.aborted) return
      if (props.token && reason instanceof ApiError && [401, 403].includes(reason.status)) {
        emit('expired')
      }
      if (last.value) last.value.failed = true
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
      <Button type="text" size="small" :disabled="busy || !records.length" @click="reset">新对话</Button>
    </div>
    <div ref="viewport" class="messages" aria-live="polite" @scroll="onScroll">
      <div v-if="!records.length" class="greeting">
        <img :src="config.icon || brandIcon" width="48" height="48" alt="" />
        <h2>您好，我是 {{ config.name || '应用名称' }}</h2>
        <template v-for="(line, index) in greeting" :key="index">
          <Button v-if="line.question" class="example" :disabled="busy || !config.name" @click="send(line.text)">{{ line.text }}</Button>
          <Answer v-else :text="line.text" />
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
            <Answer :text="busy && turn === last ? turn.answer_text.slice(0, visible) : turn.answer_text" />
            <template v-if="busy && turn === last">
              <span v-if="!visible" class="wk-muted">回答中…</span>
              <Button type="link" @click="paused = !paused">{{ paused ? '继续' : '停止回答' }}</Button>
            </template>
            <div v-else class="tools">
              <span v-if="turn.failed" class="wk-muted">回答未完成</span>
              <span v-if="turn.padding_problem_text" class="wk-muted">优化后问题　{{ turn.padding_problem_text }}</span>
              <SourceList v-if="turn.paragraph_list?.length && !turn.failed" :record="turn" />
              <Button type="text" title="重新生成" :disabled="busy" @click="send(turn.problem_text, true)"><RedoOutlined /></Button>
              <SourceList v-if="config.show_source && turn.operate && turn.id && !turn.failed && appId"
                :record="turn" :token="token" :path="'/application/' + appId + '/chat/' + chatId + '/chat_record/' + turn.id" />
              <Button type="text" title="复制" @click="copyText(turn.answer_text)"><CopyOutlined /></Button>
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
      <Textarea ref="editor" v-model:value="prompt" :maxlength="1024" placeholder="请输入问题" :auto-size="{ minRows: 2, maxRows: 6 }" @press-enter="onEnter" />
      <Button type="primary" :disabled="!canSend" @click="send()"><SendOutlined /> 发送</Button>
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
</style>
