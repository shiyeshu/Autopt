<template>
  <div class="page-wrap">
    <div class="page-head">
      <div>
        <h2>账号安全</h2>
        <p class="page-desc">修改登录账号的用户名与密码</p>
      </div>
    </div>

    <el-card shadow="never" class="settings-card">
      <el-form label-position="top">
        <div class="section-title">
          <el-icon color="#dc2626"><Lock /></el-icon>
          账号安全
        </div>
        <div class="form-grid">
          <el-form-item label="当前用户名">
            <el-input :model-value="username" disabled />
          </el-form-item>
          <el-form-item label="修改密码">
            <el-button @click="changePwdVisible = true">修改密码</el-button>
          </el-form-item>
          <el-form-item label="修改用户名">
            <el-button @click="changeNameVisible = true">修改用户名</el-button>
          </el-form-item>
        </div>
      </el-form>
    </el-card>

    <!-- 修改用户名 -->
    <el-dialog v-model="changeNameVisible" title="修改用户名" width="400px">
      <el-alert
        type="warning"
        :closable="false"
        title="修改成功后需要重新登录"
        style="margin-bottom: 12px"
      />
      <el-form label-position="top">
        <el-form-item label="当前密码" required>
          <el-input v-model="nameForm.password" type="password" show-password />
        </el-form-item>
        <el-form-item label="新用户名" required>
          <el-input v-model="nameForm.newUsername" placeholder="新的登录用户名" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="changeNameVisible = false">取消</el-button>
        <el-button
          type="primary"
          :disabled="!nameForm.password || !nameForm.newUsername.trim()"
          :loading="nameSaving"
          @click="changeName"
        >
          确认修改
        </el-button>
      </template>
    </el-dialog>

    <!-- 修改密码 -->
    <el-dialog v-model="changePwdVisible" title="修改密码" width="400px">
      <el-form label-position="top">
        <el-form-item label="旧密码">
          <el-input v-model="pwdForm.old" type="password" show-password />
        </el-form-item>
        <el-form-item label="新密码（至少 6 位）">
          <el-input v-model="pwdForm.n1" type="password" show-password />
        </el-form-item>
        <el-form-item label="确认新密码">
          <el-input v-model="pwdForm.n2" type="password" show-password />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="changePwdVisible = false">取消</el-button>
        <el-button type="primary" :disabled="!pwdForm.old || !pwdForm.n1" @click="changePwd">确认修改</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, onActivated } from 'vue'
import { authApi } from '../api'
import { appStore } from '../stores/app'

const username = ref(appStore.username || '')

const changePwdVisible = ref(false)
const pwdForm = ref({ old: '', n1: '', n2: '' })
const changeNameVisible = ref(false)
const nameForm = ref({ password: '', newUsername: '' })
const nameSaving = ref(false)

async function changePwd() {
  if (pwdForm.value.n1.length < 6) {
    ElMessage.warning('新密码至少 6 位')
    return
  }
  if (pwdForm.value.n1 !== pwdForm.value.n2) {
    ElMessage.warning('两次输入的新密码不一致')
    return
  }
  try {
    await authApi.changePassword(pwdForm.value.old, pwdForm.value.n1)
    ElMessage.success('密码已修改')
    changePwdVisible.value = false
    pwdForm.value = { old: '', n1: '', n2: '' }
  } catch (e) {
    /* 拦截器已提示 */
  }
}

async function changeName() {
  if (!nameForm.value.newUsername.trim()) {
    ElMessage.warning('请输入新用户名')
    return
  }
  nameSaving.value = true
  try {
    const res = await authApi.changeUsername(nameForm.value.password, nameForm.value.newUsername.trim())
    ElMessage.success(`用户名已修改为 ${res.data.username}，请重新登录`)
    changeNameVisible.value = false
    nameForm.value = { password: '', newUsername: '' }
    // 清 token 跳登录页（改名后旧 token 已失效）
    appStore.clearAuth()
    window.location.href = '/login'
  } catch (e) {
    /* 拦截器已提示 */
  } finally {
    nameSaving.value = false
  }
}

onActivated(async () => {
  try {
    const res = await authApi.me()
    if (res.data.username) {
      username.value = res.data.username
      appStore.username = res.data.username
    }
  } catch (e) {
    /* ignore */
  }
})
</script>

<style scoped>
.page-wrap {
  display: flex;
  flex-direction: column;
  gap: 16px;
  max-width: 1080px;
}
.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
}
.page-head h2 {
  margin: 0;
  font-size: 20px;
}
.page-desc {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--el-text-color-secondary);
}

.settings-card {
  border-radius: 10px;
}
.section-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 15px;
  font-weight: 700;
  margin: 0 0 14px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--el-border-color-lighter);
}
.form-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 0 16px;
}
</style>