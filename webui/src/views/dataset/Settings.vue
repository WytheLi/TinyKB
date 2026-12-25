<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { Button, Form, FormItem, Input, InputNumber, Popconfirm, Select, Space, Spin, Textarea, message } from 'ant-design-vue'
import * as api from '@/api/datasets'
import type { ApplicationRef, Dataset } from '@/api/datasets'

import EmbeddingSelect from './EmbeddingSelect.vue'

const id = String(useRoute().params.id)
const data = ref<Dataset>()
const apps = ref<ApplicationRef[]>([])
const busy = ref(false)

onMounted(async () => {
  busy.value = true
  try { [data.value, apps.value] = await Promise.all([api.getDataset(id), api.applications(id)]) }
  catch { return } finally { busy.value = false }
})
/** 保存变更后再同步，避免使用过时的站点入口和正文选择器。 */
async function save(mode?: 'replace' | 'complete') {
  if (!data.value || busy.value) return
  const { name, desc, meta, embedding_mode_id, application_id_list, file_size_limit, file_count_limit } = data.value
  busy.value = true
  try {
    await api.save(id, { name, desc, embedding_mode_id, application_id_list, file_size_limit, file_count_limit, ...(data.value.type === '1' ? { meta } : {}) })
    if (mode) await api.sync(id, mode)
    message.success(mode ? '同步完成' : '数据集设置已保存')
  } catch { return } finally { busy.value = false }
}
</script>

<template>
  <section class="wk-panel">
    <RouterLink :to="'/dataset/' + id + '/document'">← 文档列表</RouterLink>
    <h1>数据集设置</h1>
    <Spin :spinning="busy">
      <Form v-if="data" layout="vertical" :model="data" style="max-width: 680px" @finish="save()">
        <FormItem label="数据集名称" name="name" :rules="[{ required: true, whitespace: true }]">
          <Input v-model:value="data.name" :maxlength="64" show-count />
        </FormItem>
        <FormItem label="描述" name="desc" :rules="[{ required: true, whitespace: true }]">
          <Textarea v-model:value="data.desc" :maxlength="256" :rows="3" show-count />
        </FormItem>
        <FormItem label="向量模型" extra="更换后将重新生成全部向量。同一应用内的知识库需使用同一向量模型。">
          <EmbeddingSelect v-model="data.embedding_mode_id" />
        </FormItem>
        <Space wrap>
          <FormItem label="每次上传文件数" name="file_count_limit" :rules="[{ required: true }]">
            <InputNumber v-model:value="data.file_count_limit" :min="1" :max="1000" :precision="0" addon-after="个" />
          </FormItem>
          <FormItem label="单个文件大小上限" name="file_size_limit" :rules="[{ required: true }]">
            <InputNumber v-model:value="data.file_size_limit" :min="1" :max="1000" :precision="0" addon-after="MB" />
          </FormItem>
        </Space>
        <FormItem label="关联应用">
          <Select v-model:value="data.application_id_list" mode="multiple" placeholder="选择可关联的应用"
            :options="apps.map(a => ({ label: a.name, value: a.id }))" option-filter-prop="label" />
        </FormItem>
        <template v-if="data.type === '1'">
          <FormItem label="站点地址"><Input v-model:value="data.meta.source_url" /></FormItem>
          <FormItem label="正文选择器"><Input v-model:value="data.meta.selector" placeholder="例如 .article 或 #content" /></FormItem>
        </template>
        <Space wrap>
          <Button type="primary" html-type="submit">保存</Button>
          <template v-if="data.type === '1'">
            <Button @click="save('replace')">保存并替换同步</Button>
            <Popconfirm title="完整同步会重建所有文档和段落，确认继续？" @confirm="save('complete')">
              <Button danger>保存并完整同步</Button>
            </Popconfirm>
          </template>
        </Space>
      </Form>
    </Spin>
  </section>
</template>
