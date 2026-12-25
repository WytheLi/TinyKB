import { createRouter, createWebHistory } from 'vue-router'
import { AppstoreOutlined, CodeOutlined, DatabaseOutlined, HomeOutlined, SettingOutlined } from '@ant-design/icons-vue'
import { reportAccountError } from '@/accountError'
import { useUserStore } from '@/stores/user'

/** 顶部导航和子路由共享唯一的页面列表。 */
export const sections = [
  { name: 'first', title: '首页', icon: HomeOutlined },
  { name: 'app', title: '应用', icon: AppstoreOutlined },
  { name: 'dataset', title: '数据集', icon: DatabaseOutlined },
  { name: 'functionLib', title: '函数库', icon: CodeOutlined },
  { name: 'setting', title: '数据设置', icon: SettingOutlined }
]

/** 按需载入共享的登录与密码管理页面。 */
const account = () => import('@/views/Account.vue')
const router = createRouter({
  history: createWebHistory('/'),
  routes: [
    { path: '/application/:id/workflow', name: 'Workflow', meta: { requiresAuth: true, title: '工作流编排' }, component: () => import('@/views/application/Workflow.vue') },
    { path: '/application/:id/:type(SIMPLE|WORK_FLOW)/:tab(overview|setting|hit-test|log)', redirect: to => ({
      path: '/application/' + to.params.id + '/' + (to.params.type === 'WORK_FLOW' && to.params.tab === 'setting' ? 'workflow' : to.params.tab),
      query: { ...to.query, type: to.params.type }
    }) },
    {
      path: '/',
      name: 'home',
      meta: { requiresAuth: true, title: '首页' },
      component: () => import('@/views/Home.vue'),
      children: [
        { path: 'function-lib', alias: ['/function_lib','/function','/tool','/workspace/default/tool'], name: 'functionLib', meta: { title: '函数库' }, component: () => import('@/views/Functions.vue') },
        { path: 'first', name: 'first', meta: { title: '首页' }, component: () => import('@/views/Section.vue') },
        { path: 'app', alias: ['/workspace/default/application'], name: 'app', meta: { title: '应用' }, component: () => import('@/views/application/Catalog.vue') },
        { path: 'application', name: 'application', meta: { title: '应用', menu: 'app' }, component: () => import('@/views/application/Catalog.vue') },
        { path: 'application/create', name: 'CreateApplication', meta: { title: '创建应用', menu: 'app' }, component: () => import('@/views/application/Editor.vue') },
        {
          path: 'application/:id',
          meta: { menu: 'app', detail: 'application' },
          children: [
            { path: '', redirect: { name: 'AppOverview' } },
            { path: 'overview', name: 'AppOverview', meta: { title: '概览' }, component: () => import('@/views/application/Overview.vue') },
            { path: 'setting', name: 'AppSetting', meta: { title: '应用设置' }, component: () => import('@/views/application/Editor.vue') },
            { path: 'hit-test', name: 'AppHitTest', meta: { title: '命中测试' }, component: () => import('@/views/workspace/HitTest.vue') },
            { path: 'log', name: 'Log', meta: { title: '对话日志' }, component: () => import('@/views/application/Logs.vue') }
          ]
        },
        { path: 'dataset', alias: ['/knowledge','/workspace/default/knowledge'], name: 'dataset', meta: { title: '数据集' }, component: () => import('@/views/dataset/Catalog.vue') },
        { path: 'dataset/:type(create|upload)', name: 'CreateDataset', meta: { title: '导入文档', menu: 'dataset' }, component: () => import('@/views/dataset/Import.vue') },
        {
          path: 'dataset/:id',
          meta: { menu: 'dataset', detail: 'dataset' },
          children: [
            { path: '', redirect: { name: 'Document' } },
            { path: 'document', name: 'Document', meta: { title: '文档' }, component: () => import('@/views/dataset/Documents.vue') },
            { path: 'problem', name: 'Problem', meta: { title: '问题' }, component: () => import('@/views/dataset/Problems.vue') },
            { path: 'setting', name: 'DatasetSetting', meta: { title: '知识库设置' }, component: () => import('@/views/dataset/Settings.vue') },
            { path: 'hit-test', name: 'DatasetHitTest', meta: { title: '命中测试' }, component: () => import('@/views/workspace/HitTest.vue') },
            { path: ':documentId', name: 'Paragraph', meta: { title: '分段' }, component: () => import('@/views/dataset/Paragraphs.vue') }
          ]
        },
        { path: 'setting', alias: '/setting/team', name: 'setting', meta: { title: '团队管理', detail: 'setting' }, component: () => import('@/views/Team.vue') },
        { path: 'setting/users', alias: '/user-manage', name: 'UserManage', meta: { title: '用户管理', detail: 'setting', menu: 'setting', admin: true }, component: () => import('@/views/Users.vue') },
        { path: 'setting/email', alias: '/email', name: 'EmailSetting', meta: { title: '邮箱设置', detail: 'setting', menu: 'setting', admin: true }, component: () => import('@/views/EmailSetting.vue') },
        { path: 'template', alias: '/setting/models', name: 'template', meta: { title: '模型管理', detail: 'setting', menu: 'setting' }, component: () => import('@/views/Models.vue') }
      ]
    },
    // 匿名访问链接使用应用自己的临时凭证，不走管理页面登录守卫。
    { path: '/chat/:accessToken', alias: '/ui/chat/:accessToken', name: 'Chat', meta: { title: '对话' }, component: () => import('@/views/application/Chat.vue') },
    { path: '/login', name: 'login', component: account, meta: { title: '登录' } },
    { path: '/initial_password', name: 'initial_password', component: account, meta: { requiresAuth: true, title: '首次登录，请修改初始密码' } },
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
  try {
    if (!session.user) await session.restore()
    if (session.user?.must_change_password) {
      if (to.name !== 'initial_password') return { name: 'initial_password' }
      return
    }
    if (to.name === 'initial_password' || (to.meta.admin && session.user?.role !== 'ADMIN')) return { name: 'home' }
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
