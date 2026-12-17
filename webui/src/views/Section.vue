<script setup lang="ts">
import { useRoute } from 'vue-router'
import { Empty } from 'ant-design-vue'

const route = useRoute()
</script>

<template>
  <!-- 保留初始化版本的四个独立导航入口，暂无业务数据。 -->
  <section>
    <h1>{{ route.meta.title }}</h1>
    <Empty description="暂无内容" />
  </section>
</template>

<style scoped>
section {
  text-align: center;
}
</style>
