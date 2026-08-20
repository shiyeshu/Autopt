<template>
  <div class="page-wrap">
    <div class="page-head">
      <div>
        <h2>系统设置</h2>
        <p class="page-desc">修改保存到 .env 文件，重启应用后生效</p>
      </div>
      <el-button type="primary" :loading="saving" @click="save">
        <el-icon style="margin-right: 4px"><Check /></el-icon>
        保存设置
      </el-button>
    </div>

    <el-card shadow="never" class="settings-card" v-loading="loading">
      <el-form label-position="top">
        <!-- 模型合金：全局 + 各 Agent 独立配置 -->
        <div class="section-title">
          <el-icon color="#0ea5e9"><Key /></el-icon>
          模型合金配置（全局 + 各 Agent 独立）
        </div>
        <div class="form-grid">
          <el-form-item label="全局 API Key（未单独配置的 Agent 使用）">
            <el-input v-model="env['OPENAI_API_KEY']" type="password" show-password />
          </el-form-item>
          <el-form-item label="全局 Base URL">
            <el-input v-model="env['OPENAI_BASE_URL']" placeholder="https://api.openai.com/v1" />
          </el-form-item>
        </div>

        <el-table :data="agentRoles" size="small" class="agent-table">
          <el-table-column prop="label" label="Agent 角色" width="130" />
          <el-table-column label="模型">
            <template #default="{ row }">
              <el-input v-model="env[row.key + '_MODEL']" placeholder="如 deepseek-chat / gpt-4o" />
            </template>
          </el-table-column>
          <el-table-column label="API Key（留空继承全局）">
            <template #default="{ row }">
              <el-input v-model="env[row.key + '_API_KEY']" type="password" show-password placeholder="继承全局" />
            </template>
          </el-table-column>
          <el-table-column label="Base URL（留空继承全局）">
            <template #default="{ row }">
              <el-input v-model="env[row.key + '_BASE_URL']" placeholder="继承全局" />
            </template>
          </el-table-column>
        </el-table>

        <!-- 工具与路径 -->
        <div class="section-title">
          <el-icon color="#f59e0b"><FolderOpened /></el-icon>
          工具与路径配置
        </div>
        <div class="form-grid">
          <el-form-item v-for="f in pathFields" :key="f.key" :label="f.label">
            <el-input v-model="env[f.key]" />
          </el-form-item>
        </div>

        <!-- RAG Embedding -->
        <div class="section-title">
          <el-icon color="#8b5cf6"><Connection /></el-icon>
          RAG Embedding 配置（远程语义检索）
        </div>
        <el-alert
          type="info"
          :closable="false"
          class="rag-tip"
          title="配置后 RAG 使用远程 embedding 做语义检索（效果远好于关键词）；留空则回退本地关键词检索。推荐硅基流动 SiliconFlow（OpenAI 兼容）"
        />
        <div class="form-grid">
          <el-form-item v-for="f in ragFields" :key="f.key" :label="f.label">
            <el-input v-model="env[f.key]" :placeholder="f.placeholder" />
          </el-form-item>
        </div>

        <!-- 账号安全 -->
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
        </div>
      </el-form>
    </el-card>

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
import { settingsApi, authApi } from '../api'
import { appStore } from '../stores/app'

const env = ref({})
const loading = ref(false)
const saving = ref(false)
const username = ref(appStore.username || '')

const agentRoles = [
  { label: '渗透指挥官', key: 'STRATEGIST' },
  { label: '副指挥官', key: 'DEPUTY' },
  { label: '战术执行专家', key: 'OPERATOR' },
  { label: '执行引擎', key: 'AUDITOR' },
  { label: '日志摘要专家', key: 'REPORTER' },
  { label: '报告分析师', key: 'HTML_REPORTER' },
]

const pathFields = [
  { key: 'TOOLS_ROOT_DIR', label: '工具根目录 (aptools)' },
  { key: 'LOG_FILE_PATH', label: '日志文件路径' },
  { key: 'REPORT_FILE_PATH', label: '报告路径' },
]

const ragFields = [
  { key: 'EMBEDDING_BASE_URL', label: 'Embedding Base URL', placeholder: 'https://api.siliconflow.cn/v1' },
  { key: 'EMBEDDING_API_KEY', label: 'Embedding API Key', placeholder: 'sk-...' },
  { key: 'EMBEDDING_MODEL', label: 'Embedding 模型', placeholder: 'BAAI/bge-m3' },
  { key: 'RAG_EMBEDDING_ENABLED', label: '启用开关 (true/false)', placeholder: 'true' },
]

const changePwdVisible = ref(false)
const pwdForm = ref({ old: '', n1: '', n2: '' })

// 所有需要收集的字段（含每个 Agent 的 MODEL/API_KEY/BASE_URL）
function allFields() {
  const fields = ['OPENAI_API_KEY', 'OPENAI_BASE_URL', ...pathFields.map((f) => f.key), ...ragFields.map((f) => f.key)]
  for (const r of agentRoles) {
    fields.push(r.key + '_MODEL', r.key + '_API_KEY', r.key + '_BASE_URL')
  }
  return fields
}

async function load() {
  loading.value = true
  try {
    const res = await settingsApi.env()
    env.value = res.data
  } finally {
    loading.value = false
  }
}

async function save() {
  const updates = {}
  const cur = { ...env.value }
  for (const key of allFields()) {
    const val = String(cur[key] ?? '').trim()
    updates[key] = val
  }
  saving.value = true
  try {
    const res = await settingsApi.save(updates)
    ElMessage.success(`已保存 ${res.data.saved.length} 项设置，重启生效`)
    await load()
  } finally {
    saving.value = false
  }
}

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

onActivated(async () => {
  load()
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
  margin: 22px 0 14px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--el-border-color-lighter);
}
.section-title:first-child {
  margin-top: 0;
}
.form-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 0 16px;
}
.agent-table {
  margin-bottom: 8px;
}
.agent-table :deep(.el-input) {
  width: 100%;
}
.rag-tip {
  margin-bottom: 12px;
}
</style>
