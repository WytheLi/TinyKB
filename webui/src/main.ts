import { createApp } from 'vue'
import { createPinia } from 'pinia'
import 'ant-design-vue/dist/reset.css'
import './styles.css'
import App from './App.vue'
import router from './router'

// 先注册 Pinia，确保首次导航时就能通过守卫恢复当前用户。
createApp(App).use(createPinia()).use(router).mount('#app')
