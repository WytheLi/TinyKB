<script setup lang="ts">
import { ref } from 'vue'
import { useRoute } from 'vue-router'
import { Button, Empty, InputNumber, RadioButton, RadioGroup, Tag, Textarea } from 'ant-design-vue'
import { SearchOutlined } from '@ant-design/icons-vue'
import { api } from '@/api/workspace'
import { useJob, type Paragraph } from '@/api/application'
import ParagraphDialog from '@/components/workspace/ParagraphDialog.vue'

const route = useRoute()
const path = '/' + route.meta.detail + '/' + route.params.id + '/hit_test'
const query = ref('')
const mode = ref<'embedding' | 'keywords' | 'blend'>('embedding')
const similarity = ref(60)
const top = ref(5)
const results = ref<(Paragraph & { position?: number })[]>([])
const lastQuery = ref('')
const details = ref<InstanceType<typeof ParagraphDialog>>()
const { busy, run } = useJob()

/** 界面显示百分比，混合模式允许两路得分相加，接口最大阈值为 2。 */
function search(text = query.value.trim()) {
  if (!text || !top.value || similarity.value == null || busy.value) return
  void run(async () => {
    results.value = await api<Paragraph[]>(path, 'GET', undefined, {
      query_text: text, top_number: top.value, similarity: similarity.value / 100, search_mode: mode.value
    })
    lastQuery.value = text
    if (query.value.trim() === text) query.value = ''
  })
}

/** 支持直接回车测试，组合键保留多行提问。 */
function onEnter(event: KeyboardEvent) {
  if (event.isComposing || event.shiftKey) return
  event.preventDefault()
  if (event.ctrlKey) query.value += '\n'
  else search()
}
</script>

<template>
  <div class="wk-stack">
    <section class="wk-panel">
      <div class="wk-between">
        <h1>命中测试</h1>
        <div class="wk-toolbar">
          <RadioGroup v-model:value="mode" :disabled="busy" @change="similarity = mode === 'keywords' ? 0 : 60">
            <RadioButton value="embedding">向量检索</RadioButton>
            <RadioButton value="keywords">全文检索</RadioButton>
            <RadioButton value="blend">混合检索</RadioButton>
          </RadioGroup>
          <label>相似度 <InputNumber v-model:value="similarity" :min="0" :max="mode === 'blend' ? 200 : 100" :precision="0" /> %</label>
          <label>返回 Top <InputNumber v-model:value="top" :min="1" :max="100" :precision="0" /> 个分段</label>
        </div>
      </div>
      <p v-if="mode === 'blend'" class="wk-muted">混合得分为向量相似度与全文得分之和，范围为 0–200%。</p>
      <div class="wk-prompt">
        <Textarea v-model:value="query" :rows="3" placeholder="输入问题，测试匹配的知识库分段" @press-enter="onEnter" />
        <Button type="primary" :loading="busy" :disabled="!query.trim() || !top || similarity == null" @click="search()">
          <SearchOutlined /> 测试
        </Button>
      </div>
    </section>
    <template v-if="lastQuery">
      <div class="wk-toolbar">
        <strong class="wk-text">{{ lastQuery }}</strong>
        <span class="wk-muted">{{ results.length }} 个匹配分段</span>
        <Button type="link" @click="query = lastQuery">再次编辑</Button>
      </div>
      <Empty v-if="!results.length" description="未匹配到分段，请调整相似度或更换问题" />
      <div class="wk-grid">
        <button v-for="item in results" :key="item.id" class="wk-panel wk-tile" @click="details?.open(item)">
          <div class="wk-between wk-block">
            <strong>{{ item.title || '无标题' }}</strong>
            <Tag color="cyan">{{ (item.similarity * 100).toFixed(2) }}%</Tag>
          </div>
          <p class="wk-text">{{ item.content }}</p>
          <span class="wk-muted">{{ item.dataset_name }} / {{ item.document_name }}<template v-if="item.position"> / 第 {{ item.position }} 段</template></span>
        </button>
      </div>
    </template>
  </div>
  <ParagraphDialog ref="details" @saved="search(lastQuery)" />
</template>

<style scoped>
button.wk-tile { text-align: left; cursor: pointer; overflow-wrap: anywhere }
button .wk-between { width: 100%; display: flex; margin: 0 }
button p { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 6; overflow: hidden }
</style>
