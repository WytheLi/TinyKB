import { createRouter, createWebHistory } from 'vue-router'
import { AppstoreOutlined, DatabaseOutlined, HomeOutlined, SettingOutlined } from '@ant-design/icons-vue'
import { reportAccountError } from '@/accountError'
import { useUserStore } from '@/stores/user'

/** 顶部导航和子路由共享唯一的页面列表。 */
export const sections = [
  { name: 'first', title: '首页', icon: HomeOutlined },
  { name: 'app', title: '应用', icon: AppstoreOutlined },
  { name: 'dataset', title: '数据集', icon: DatabaseOutlined },
  { name: 'setting', title: '数据设置', icon: SettingOutlined }
]

/** 按需载入共享的登录与密码管理页面。 */
const account = () => import('@/views/Account.vue')
const router = createRouter({
  history: createWebHistory('/'),
  routes: [
    {
      path: '/',
      name: 'home',
      meta: { requiresAuth: true, title: '首页' },
      component: () => import('@/views/Home.vue'),
      children: sections.map(({ name, title }) => ({
        path: name,
        name,
        meta: { title },
        component: () => import('@/views/Section.vue')
      }))
    },
    { path: '/login', name: 'login', component: account, meta: { title: '登录' } },
    { path: '/register', name: 'register', component: account, meta: { title: '注册' } },
    { path: '/forgot_password', name: 'forgot_password', component: account, meta: { title: '忘记密码' } },
    {
      path: '/reset_password',
      name: 'reset_password',
      component: account,
      meta: { title: '修改密码' }
    },
    {
      // 兼容已有的重置链接，进入页面时立即从地址栏移除验证码。
      path: '/reset_password/:code/:email',
      redirect: ({ params }) => ({
        name: 'reset_password',
        state: { verification: { code: String(params.code), email: String(params.email) } }
      })
    },
    { path: '/:pathMatch(.*)*', name: '404', component: () => import('@/views/NotFound.vue'), meta: { title: '404' } }
  ]
})

// 登录、注册、找回密码和 404 页面公开，受保护页面在载入资料后渲染。
router.beforeEach(async (to) => {
  if (!to.meta.requiresAuth) return
  const session = useUserStore()
  if (!session.token) return { name: 'login' }
  if (session.user) return
  try {
    await session.restore()
  } catch (error) {
    reportAccountError(error)
    return { name: 'login' }
  }
})

// 页面标题与当前功能、浏览器历史记录保持一致。
router.afterEach((to) => {
  document.title = to.meta.title + ' · TinyKB'
})

export default router
