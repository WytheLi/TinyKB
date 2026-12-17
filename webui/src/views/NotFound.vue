<script setup lang="ts">
import { useRouter } from 'vue-router'
import { Button, Result } from 'ant-design-vue'

const router = useRouter()
</script>

<template>
  <main>
    <Result status="404" title="404" sub-title="很抱歉，您要访问的页面地址有误，或者该页面不存在。">
      <template #extra>
        <Button type="primary" @click="router.push('/')">返回首页</Button>
      </template>
    </Result>
  </main>
</template>

<style scoped>
main {
  display: grid;
  min-height: 100vh;
  place-items: center;
}
</style>
