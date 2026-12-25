<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { Select } from 'ant-design-vue'
import { embeddingModels, type DatasetModel } from '@/api/datasets'

const value = defineModel<string | null>()
const models = ref<DatasetModel[]>([])
const loading = ref(false)

/** 旧知识库默认使用内置方案，首次加载和下拉刷新时仅列出可用模型。 */
async function load() {
  if (loading.value) return
  loading.value = true
  try {
    const result = await embeddingModels()
    models.value = result.filter(item => item.is_active && item.status === 'SUCCESS')
  } catch { return } finally { loading.value = false }
}
onMounted(load)
</script>

<template>
  <Select aria-label="向量模型" :value="value || 'local'" show-search option-filter-prop="label"
    :loading="loading" :options="[
      { value: 'local', label: '内置向量模型' },
      ...models.map(item => ({ label: item.name + ' · ' + item.model_name, value: item.id }))
    ]" @change="id => value = id === 'local' ? null : String(id)" />
</template>
