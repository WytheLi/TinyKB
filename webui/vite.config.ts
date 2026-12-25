import { fileURLToPath } from 'node:url'
import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

// 构建产物由 Django 的 staticfiles 提供，页面路由始终挂在根目录。
export default defineConfig(({ command }) => ({
  base: command === 'build' ? '/static/webui/' : '/',
  plugins: [vue()],
  build: {
    rollupOptions: {
      output: {
        // 图表按需加载，底层绘图引擎独立缓存，避免修改回答组件导致绘图代码重复下载。
        manualChunks(id) {
          if (id.includes('/node_modules/zrender/')) return 'chart-renderer'
        }
      }
    }
  },
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) }
  },
  server: {
    proxy: {
      '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true }
    }
  }
}))
