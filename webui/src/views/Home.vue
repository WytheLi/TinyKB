<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { DownOutlined, LockOutlined, LogoutOutlined } from '@ant-design/icons-vue'
import { Avatar, Dropdown, Layout, LayoutContent, LayoutHeader, Menu, MenuItem, SubMenu, Modal } from 'ant-design-vue'
import WorkspaceNav from '@/components/workspace/WorkspaceNav.vue'
import '@/workspace.css'
import AccountForm from '@/components/AccountForm.vue'
import { sections } from '@/router'
import { reportAccountError } from '@/accountError'
import { useUserStore } from '@/stores/user'
import { api } from '@/api/workspace'
import { systemProfile } from '@/api/user'
import { useWorkspaceLabels } from '@/workspaceLabels'

const labelOf = useWorkspaceLabels()

const route = useRoute()
const router = useRouter()
const session = useUserStore()
const passwordOpen = ref(false)
const loggingOut = ref(false)

const languages = { 'zh-CN': '简体中文', 'zh-Hant': '繁體中文', 'en-US': 'English' }
/** 个人偏好由服务端保存，组件语言随当前账号切换。 */
async function changeLanguage(language: string) {
  try {
    await api('/user/language', 'POST', { language })
    if (session.user) session.user.language = language
  } catch { return }
}

/** 打开时读取部署版本，前端包可以在不同环境共用。 */
async function about() {
  try {
    const profile = await systemProfile()
    Modal.info({ title: labelOf('关于 TinyKB'), content: labelOf('当前版本') + ' ' + profile.version, okText: labelOf('关闭') })
  } catch (error) { reportAccountError(error) }
}

/** 主动退出，令牌已过期时仍返回登录页，其他失败允许重试。 */
async function logout() {
  if (loggingOut.value) return
  loggingOut.value = true
  try {
    await session.logout()
  } catch (error) {
    if (!reportAccountError(error)) return
  } finally {
    loggingOut.value = false
  }
  await router.push({ name: 'login' })
}
</script>

<template>
  <Layout class="workspace">
    <LayoutHeader class="topbar">
      <RouterLink to="/" class="brand"><img src="@/assets/tinykb.svg" alt="" />TinyKB</RouterLink>
      <Menu class="navigation" mode="horizontal" :selected-keys="[String(route.meta.menu || route.name)]">
        <MenuItem v-for="section in sections" :key="section.name">
          <template #icon><component :is="section.icon" /></template>
          <RouterLink :to="{ name: section.name }">{{ labelOf(section.name === 'functionLib' ? '工具库' : section.title) }}</RouterLink>
        </MenuItem>
      </Menu>
      <Dropdown :trigger="['click']" placement="bottomRight">
        <button class="profile" type="button" :title="session.user?.username">
          <Avatar class="avatar">{{ session.user?.username.slice(0, 1) }}</Avatar>
          <span class="username">{{ session.user?.username }}</span>
          <DownOutlined />
        </button>
        <template #overlay>
          <Menu>
            <SubMenu key="language" title="语言 / Language">
              <MenuItem v-for="(label, value) in languages" :key="value" @click="changeLanguage(value)">
                {{ label }} {{ value === (session.user?.language || 'zh-CN') ? '✓' : '' }}
              </MenuItem>
            </SubMenu>
            <MenuItem key="password" @click="passwordOpen = true">
              <template #icon><LockOutlined /></template>
              {{ labelOf('修改密码') }}
            </MenuItem>
            <MenuItem key="about" @click="about">{{ labelOf('关于 TinyKB') }}</MenuItem>
            <MenuItem key="logout" :disabled="loggingOut" @click="logout">
              <template #icon><LogoutOutlined /></template>
              {{ labelOf('退出') }}
            </MenuItem>
          </Menu>
        </template>
      </Dropdown>
    </LayoutHeader>
    <LayoutContent class="main-panel">
      <WorkspaceNav v-if="route.meta.detail" />
      <RouterView v-if="route.name !== 'home'" :key="route.fullPath" />
      <div v-else class="welcome">
        <img src="@/assets/tinykb.svg" alt="" />
        <h1>{{ labelOf('欢迎使用 TinyKB') }}</h1>
        <div class="wk-toolbar">
          <RouterLink to="/application">{{ labelOf('查看应用') }} →</RouterLink>
          <RouterLink to="/dataset">{{ labelOf('管理知识库') }} →</RouterLink>
        </div>
      </div>
    </LayoutContent>
    <!-- 关闭即销毁输入内容，下次打开重新从当前用户读取邮箱。 -->
    <Modal v-model:open="passwordOpen" :title="labelOf('修改密码')" :footer="null" :width="460" destroy-on-close>
      <AccountForm mode="current" />
    </Modal>
  </Layout>
</template>

<style scoped>
.workspace {
  min-height: 100vh;
  background-color: #f6f9f8;
}
.topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 clamp(16px, 4vw, 64px);
  gap: 4vw;
  height: auto;
  background: white;
  border-bottom: 1px solid #e3ebe9;
}
.topbar .brand {
  font-size: 23px;
}
.brand img {
  width: 34px;
}
.navigation {
  flex: 1;
  min-width: 0;
  border-bottom: none;
}
.profile {
  display: flex;
  gap: 9px;
  align-items: center;
  background: none;
  padding: 4px;
  line-height: 1.5;
  border: none;
  cursor: pointer;
}
.avatar {
  background-color: var(--primary);
}
.username {
  max-width: 14vw;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.profile .anticon {
  font-size: 10px;
}
.main-panel {
  width: min(100%, 1480px);
  margin-inline: auto;
  padding: clamp(18px, 3.4vw, 48px);
  min-width: 0;
}
.welcome .wk-toolbar {
  justify-content: center;
  gap: 30px;
}
.welcome {
  padding-top: 20vh;
  text-align: center;
}
.welcome img {
  width: 66px;
}
.welcome h1 {
  margin: 20px 0;
}
@media (max-width: 820px) {
  .topbar {
    flex-wrap: wrap;
    gap: 0;
    line-height: 54px;
  }
  .navigation {
    flex-basis: 100%;
    order: 3;
    line-height: 46px;
  }
  .username {
    max-width: 38vw;
  }
}
</style>
