<template>
  <div class="login-page">
    <div class="login-card">
      <div class="login-logo">
        <el-icon :size="42" color="#10b981"><Shield /></el-icon>
        <div class="login-title">AutoPT</div>
        <div class="login-sub">AI 自动化渗透测试平台</div>
      </div>
      <el-form label-position="top" @keyup.enter="doLogin">
        <el-form-item>
          <el-input v-model="username" placeholder="用户名" size="large" clearable>
            <template #prefix><el-icon><User /></el-icon></template>
          </el-input>
        </el-form-item>
        <el-form-item>
          <el-input v-model="password" type="password" placeholder="密码" size="large" show-password>
            <template #prefix><el-icon><Lock /></el-icon></template>
          </el-input>
        </el-form-item>
        <el-button type="primary" size="large" class="login-btn" :loading="loading" @click="doLogin">
          登 录
        </el-button>
      </el-form>
      <div class="login-tip">默认账号 admin，登录后请在「设置 → 账号安全」修改密码</div>
    </div>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { authApi } from '../api'
import { appStore } from '../stores/app'

const router = useRouter()
const username = ref('')
const password = ref('')
const loading = ref(false)

async function doLogin() {
  if (!username.value.trim() || !password.value) {
    ElMessage.warning('请输入用户名和密码')
    return
  }
  loading.value = true
  try {
    const res = await authApi.login(username.value.trim(), password.value)
    appStore.setAuth(res.data.token, res.data.username)
    ElMessage.success(`欢迎回来，${res.data.username}`)
    // 登录成功后回到任务控制台
    router.push('/mission')
  } catch (e) {
    /* 拦截器已提示 */
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.login-page {
  height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: radial-gradient(1200px 600px at 50% -10%, rgba(16, 185, 129, 0.12), transparent),
    var(--el-bg-color-page);
}
.login-card {
  width: 380px;
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-light);
  border-radius: 16px;
  padding: 36px 32px 24px;
  box-shadow: 0 20px 60px rgba(0, 0, 0, 0.18);
}
.login-logo {
  text-align: center;
  margin-bottom: 24px;
}
.login-title {
  font-size: 26px;
  font-weight: 800;
  letter-spacing: 0.08em;
  margin-top: 8px;
  background: linear-gradient(120deg, #10b981, #0ea5e9);
  -webkit-background-clip: text;
  -webkit-text-fill-color: transparent;
}
.login-sub {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  margin-top: 4px;
}
.login-btn {
  width: 100%;
  height: 44px;
  font-size: 16px;
  letter-spacing: 0.3em;
  margin-top: 4px;
  background: linear-gradient(120deg, #059669, #10b981);
  border: none;
}
.login-tip {
  margin-top: 16px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
  text-align: center;
}
</style>
