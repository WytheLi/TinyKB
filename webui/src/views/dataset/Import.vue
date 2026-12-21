<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Button, Card, Empty, Form, FormItem, Input, InputNumber, RadioButton, RadioGroup, Result, Select, Space, Spin, Steps, Switch, Textarea, UploadDragger, message } from 'ant-design-vue'
import type { UploadFile } from 'ant-design-vue'
import { InboxOutlined } from '@ant-design/icons-vue'
import * as api from '@/api/datasets'
import type { Preview } from '@/api/datasets'

const route = useRoute()
const router = useRouter()
const creating = route.params.type === 'create'
const id = ref(creating ? '' : String(route.query.id || ''))
const step = ref(0)
const busy = ref(false)
const web = ref(false)
const info = reactive({ name: '', desc: '', url: '', selector: '' })
const files = ref<UploadFile[]>([])
const previews = ref<Preview[]>([])
const active = ref(0)
const current = computed(() => previews.value[active.value])
const advanced = ref(false)
const options = ref<{key: string; value: string}[]>([])
const rules = reactive({ patterns: [] as string[], limit: 500, with_filter: true })
const steps = computed(() => [
  { title: creating ? '基本信息' : '上传文档' }, { title: web.value ? '同步设置' : '分段预览' }, { title: '完成' }
])
const destination = computed(() => id.value ? '/dataset/' + id.value + '/document' : '/dataset')
onMounted(async () => {
  if (!creating && !id.value) { await router.replace('/dataset'); return }
  try { options.value = await api.patterns() } catch { return }
})

/** 先预览再入库，预览编辑不会重新请求原始文件。 */
async function preview() {
  if (web.value || !files.value.length) {
    if (!web.value && !creating) return message.warning('请选择文档')
    previews.value = []
    step.value = 1
    return
  }
  const form = new FormData()
  for (const item of files.value) form.append('file', item.originFileObj || item as unknown as File)
  if (advanced.value) {
    for (const pattern of rules.patterns) form.append('patterns', pattern)
    form.append('limit', String(rules.limit))
    form.append('with_filter', String(rules.with_filter))
  }
  busy.value = true
  try {
    previews.value = await api.split(form)
    active.value = 0
    step.value = 1
  } catch { return } finally { busy.value = false }
}
/** 追加使用原接口的批量路径；新建时提交完整的预览结果。 */
async function save() {
  if (busy.value) return
  if (web.value && !info.url.trim()) return message.warning('请填写站点地址')
  if (previews.value.some(doc => !doc.name.trim() || !doc.content.length || doc.content.some(row => !row.content.trim()))) {
    return message.warning('请检查文档名称和段落内容，每篇文档至少需要一个有效段落')
  }
  busy.value = true
  try {
    if (creating) {
      const result = web.value ? await api.createWeb(info) : await api.create(info.name, info.desc, previews.value)
      id.value = result.id
    } else {
      await api.batch(id.value, previews.value)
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
            <Input v-model:value="info.name" :maxlength="20" show-count placeholder="例如 产品使用手册" />
          </FormItem>
          <FormItem label="描述" name="desc" :rules="[{ required: true, whitespace: true, message: '请填写描述' }]">
            <Textarea v-model:value="info.desc" :maxlength="256" :rows="3" show-count />
          </FormItem>
          <FormItem label="来源">
            <RadioGroup v-model:value="web" button-style="solid">
              <RadioButton :value="false">通用文档</RadioButton><RadioButton :value="true">Web 站点</RadioButton>
            </RadioGroup>
          </FormItem>
        </template>
        <FormItem v-if="!web" label="本地文档">
          <UploadDragger v-model:file-list="files" :before-upload="() => false" multiple accept=".md,.txt,.markdown,.csv,.html">
            <p class="ant-upload-drag-icon"><InboxOutlined /></p>
            <p>拖入文件或点击选择文档</p>
            <p class="wk-muted">支持批量导入文本和 Markdown 文件{{ creating ? '，也可以先创建空数据集' : '' }}</p>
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
              <FormItem label="段落字符上限"><InputNumber v-model:value="rules.limit" :min="50" :max="4096" /></FormItem>
              <FormItem label="过滤多余空白"><Switch v-model:checked="rules.with_filter" /></FormItem>
            </Form>
            <Button block class="rebuild" :disabled="busy" @click="preview">重新预览</Button>
            <p class="wk-muted">重新预览会覆盖下方手动编辑的分段。</p>
          </div>
          <div class="preview">
            <Select v-model:value="active" style="width:100%" :options="previews.map((doc, index) => ({ label: doc.name, value: index }))" />
            <template v-if="current">
              <p class="wk-muted">共 {{ current.content.length }} 段，可直接编辑标题和正文。</p>
              <Card v-for="(row, index) in current.content" :key="index" size="small" class="part">
                <Input v-model:value="row.title" placeholder="段落标题" :maxlength="256" :bordered="false" />
                <Textarea v-model:value="row.content" :maxlength="4096" :auto-size="{ minRows: 2, maxRows: 9 }" />
                <Button danger type="link" size="small" @click="current?.content.splice(index, 1)">删除分段</Button>
              </Card>
              <Button @click="current.content.push({ title: '', content: '' })">添加分段</Button>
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
