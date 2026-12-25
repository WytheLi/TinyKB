<script setup lang="ts">
import { computed } from 'vue'
import { useUserStore } from '@/stores/user'
import enUS from 'ant-design-vue/es/locale/en_US'
import zhTW from 'ant-design-vue/es/locale/zh_TW'
import { ConfigProvider } from 'ant-design-vue'
import zhCN from 'ant-design-vue/es/locale/zh_CN'

import { theme } from '@/theme'
const session = useUserStore()
const locale = computed(() => {
  if (session.user?.language === 'en-US') return enUS
  if (session.user?.language === 'zh-Hant') return zhTW
  return zhCN
})
</script>

<template>
  <ConfigProvider :locale="locale" :theme="theme" :auto-insert-space-in-button="false">
    <RouterView />
  </ConfigProvider>
</template>
