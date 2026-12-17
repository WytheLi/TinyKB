<script setup lang="ts">
import { useRoute } from 'vue-router'
import { LeftOutlined } from '@ant-design/icons-vue'
import AccountForm, { type Mode } from '@/components/AccountForm.vue'

const route = useRoute()
</script>

<template>
  <main class="account">
    <div class="landscape" aria-hidden="true"></div>
    <section class="form-panel">
      <div class="form-content">
        <div class="brand"><img src="@/assets/tinykb.svg" alt="" />TinyKB</div>
        <h1>{{ route.name === 'login' ? '欢迎登录' : route.meta.title }}</h1>
        <!-- 路由切换时重建表单，避免验证码或密码出现在其他入口。 -->
        <AccountForm :key="route.path" :mode="route.name as Mode" />
        <RouterLink v-if="route.name !== 'login'" class="back" to="/login"><LeftOutlined /> 返回登录</RouterLink>
      </div>
    </section>
  </main>
</template>

<style scoped>
.account {
  display: grid;
  grid-template-columns: minmax(0, 7fr) minmax(510px, 5fr);
  min-height: 100vh;
  min-height: 100dvh;
}
.landscape {
  background: #cbe9df url('@/assets/landscape.svg') center / cover no-repeat;
}
.form-panel {
  display: grid;
  place-items: center;
  padding: 46px 48px;
}
.form-content {
  width: min(100%, 400px);
}
h1 {
  font-size: 26px;
  margin: 32px 0 26px;
  color: #132e30;
}
.back {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-top: 20px;
}
.back .anticon {
  font-size: 12px;
}
@media (max-width: 800px) {
  .account {
    grid-template-columns: 100%;
    grid-template-rows: clamp(90px, 20vh, 160px) auto;
  }
  .landscape {
    background-position: 50% 62%;
  }
  .form-panel {
    padding: 32px 24px;
    align-items: start;
    grid-template-columns: minmax(0, 1fr);
  }
  h1 {
    margin: 22px 0;
  }
}
</style>
