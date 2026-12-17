import { defineConfig } from '@playwright/test'

// 使用隔离的本地 Vite 端口，所有用例通过路由拦截提供模拟的用户接口。
export default defineConfig({
  testDir: './tests',
  use: {
    baseURL: 'http://127.0.0.1:5188',
    channel: process.env.PLAYWRIGHT_CHANNEL,
    screenshot: 'only-on-failure'
  },
  webServer: {
    command: 'npm run dev -- --host 127.0.0.1 --port 5188 --strictPort',
    url: 'http://127.0.0.1:5188'
  }
})
