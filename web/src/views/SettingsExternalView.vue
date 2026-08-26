<template>
  <div class="page-wrap">
    <div class="page-head">
      <div>
        <h2>外部调用</h2>
        <p class="page-desc">CI/CD、外部工具与 MCP 客户端的调用入口：API Key、网关策略与审计</p>
      </div>
    </div>

    <el-card shadow="never" class="settings-card">
      <el-tabs v-model="activeTab">
        <!-- API Key 管理 -->
        <el-tab-pane label="API Key" name="keys">
          <div class="pane-head">
            <el-alert
              type="info"
              :closable="false"
              class="rag-tip"
              title="外部工具通过 /api/v1/* 调用，MCP 客户端（Claude Desktop / Cursor）通过 /mcp 调用，两者使用同一把 Key。创建后立即生效，无需重启进程；明文只在创建时显示一次。接口文档见 docs/external_api.md、docs/mcp.md。"
            />
            <el-button type="primary" :loading="keyCreating" @click="openCreateKey">
              <el-icon style="margin-right: 4px"><Plus /></el-icon>
              新建 API Key
            </el-button>
          </div>

          <el-table :data="apiKeys" size="small" v-loading="keysLoading">
            <el-table-column prop="name" label="名称" min-width="120" />
            <el-table-column label="作用域" min-width="160">
              <template #default="{ row }">
                <el-tag
                  v-for="s in String(row.scopes || 'mission').split(',')"
                  :key="s"
                  size="small"
                  style="margin-right: 4px"
                >{{ s }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="prefix" label="前缀（识别用）" min-width="130" />
            <el-table-column label="状态" width="90">
              <template #default="{ row }">
                <el-switch :model-value="!!row.enabled" @change="(v) => toggleKey(row, v)" />
              </template>
            </el-table-column>
            <el-table-column label="最近使用" width="150">
              <template #default="{ row }">{{ row.last_used_at || '—' }}</template>
            </el-table-column>
            <el-table-column prop="created_at" label="创建时间" width="150" />
            <el-table-column label="操作" width="80" fixed="right">
              <template #default="{ row }">
                <el-button link type="danger" @click="deleteKey(row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <!-- 网关策略 -->
        <el-tab-pane label="网关策略" name="gate">
          <div class="gate-block">
            <div class="gate-row">
              <div class="gate-head">
                <el-icon color="#0ea5e9"><Share /></el-icon>
                <span>MCP 服务</span>
              </div>
              <div class="gate-body">
                <span class="gate-label">/mcp 端点开关（供 Claude Desktop / Cursor 等 MCP 客户端调用）</span>
                <el-switch v-model="gateMcpEnabled" active-text="开" inactive-text="关" />
              </div>
            </div>

            <div class="gate-row">
              <div class="gate-head">
                <el-icon color="#f59e0b"><Timer /></el-icon>
                <span>限流</span>
              </div>
              <div class="gate-body">
                <span class="gate-label">每分钟每 Key 请求上限（0 = 不限；REST v1 与 MCP 共享预算）</span>
                <el-input-number v-model="gateRateLimit" :min="0" :max="10000" style="width: 150px" />
              </div>
            </div>

            <div class="gate-row">
              <div class="gate-head">
                <el-icon color="#dc2626"><Lock /></el-icon>
                <span>IP 白名单</span>
              </div>
              <div class="gate-body">
                <span class="gate-label">逗号分隔允许来源 IP（空 = 不限制）</span>
                <el-input v-model="gateAllowedIps" placeholder="如 10.0.0.1, 203.0.113.5" style="width: 320px" />
              </div>
            </div>

            <div class="gate-actions">
              <el-button type="primary" :loading="gateSaving" @click="saveGate">
                保存网关配置
              </el-button>
              <span class="gate-tip">保存后立即生效</span>
            </div>
          </div>
        </el-tab-pane>

        <!-- 调用审计 -->
        <el-tab-pane label="调用审计" name="audit">
          <el-table :data="callLogs" size="small" max-height="520" v-loading="logsLoading">
            <el-table-column prop="created_at" label="时间" width="160" />
            <el-table-column prop="action" label="操作" width="200" />
            <el-table-column prop="task_id" label="任务" width="70" />
            <el-table-column prop="ip" label="来源 IP" width="120" />
            <el-table-column prop="path" label="路径" min-width="240" />
            <el-table-column prop="status" label="状态码" width="80" />
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </el-card>

    <!-- 新建 API Key -->
    <el-dialog v-model="createKeyVisible" title="新建 API Key" width="460px">
      <el-form label-position="top">
        <el-form-item label="名称（用途标识，如 jenkins-prod / gitlab-ci）" required>
          <el-input v-model="keyForm.name" placeholder="jenkins-prod" />
        </el-form-item>
        <el-form-item label="作用域（可多选；mission 包含 report/consult/cve/read）">
          <el-checkbox-group v-model="keyForm.scopes">
            <el-checkbox value="mission">mission（全部）</el-checkbox>
            <el-checkbox value="report">report（结果/报告）</el-checkbox>
            <el-checkbox value="consult">consult（任务咨询）</el-checkbox>
            <el-checkbox value="cve">cve（漏洞情报）</el-checkbox>
            <el-checkbox value="read">read（只读）</el-checkbox>
          </el-checkbox-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createKeyVisible = false">取消</el-button>
        <el-button type="primary" :disabled="!keyForm.name.trim()" :loading="keyCreating" @click="createKey">
          创建
        </el-button>
      </template>
    </el-dialog>

    <!-- 创建成功：明文只显示一次 -->
    <el-dialog v-model="showKeyVisible" title="API Key 创建成功" width="560px" :close-on-click-modal="false">
      <el-alert
        type="warning"
        :closable="false"
        class="rag-tip"
        title="明文 Key 只显示这一次，请立即复制保存；关闭后将无法再次查看（只能删除后重建）。"
      />
      <el-input :model-value="newKey" readonly type="textarea" :rows="3" class="key-textarea">
        <template #append>
          <el-button @click="copyKey">复制</el-button>
        </template>
      </el-input>
      <div class="key-hint">
        调用方式：Header 携带 <code>Authorization: Bearer {{ newKey }}</code>
      </div>
      <template #footer>
        <el-button type="primary" @click="showKeyVisible = false">我已保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, onActivated } from 'vue'
import { settingsApi, apiKeyApi } from '../api'

const activeTab = ref('keys')
const apiKeys = ref([])
const keysLoading = ref(false)
const callLogs = ref([])
const logsLoading = ref(false)
const createKeyVisible = ref(false)
const showKeyVisible = ref(false)
const keyCreating = ref(false)
const newKey = ref('')
const keyForm = ref({ name: '', scopes: ['mission'] })
// 网关策略配置（DB settings，立即生效）
const gateRateLimit = ref(60)
const gateAllowedIps = ref('')
const gateMcpEnabled = ref(true)
const gateSaving = ref(false)

async function loadGate() {
  try {
    const res = await settingsApi.env()
    gateRateLimit.value = Number(res.data['EXT_API_RATE_LIMIT'] ?? 60)
    gateAllowedIps.value = String(res.data['EXT_API_ALLOWED_IPS'] ?? '')
    gateMcpEnabled.value = String(res.data['EXT_MCP_ENABLED'] ?? 'true').toLowerCase() !== 'false'
  } catch (e) {
    /* ignore */
  }
}

async function saveGate() {
  gateSaving.value = true
  try {
    await settingsApi.save({
      EXT_API_RATE_LIMIT: String(gateRateLimit.value || 0),
      EXT_API_ALLOWED_IPS: gateAllowedIps.value.trim(),
      EXT_MCP_ENABLED: gateMcpEnabled.value ? 'true' : 'false',
    })
    ElMessage.success('网关配置已保存，立即生效')
  } catch (e) {
    /* 拦截器已提示 */
  } finally {
    gateSaving.value = false
  }
}

async function loadApiKeys() {
  keysLoading.value = true
  try {
    const res = await apiKeyApi.list()
    apiKeys.value = res.data || []
  } finally {
    keysLoading.value = false
  }
}

async function loadCallLogs() {
  logsLoading.value = true
  try {
    const res = await apiKeyApi.logs(50)
    callLogs.value = res.data || []
  } catch (e) {
    /* 拦截器已提示 */
  } finally {
    logsLoading.value = false
  }
}

function openCreateKey() {
  keyForm.value = { name: '', scopes: ['mission'] }
  createKeyVisible.value = true
}

async function createKey() {
  keyCreating.value = true
  try {
    const res = await apiKeyApi.create(keyForm.value.name.trim(), keyForm.value.scopes.join(','))
    newKey.value = res.data.key || ''
    createKeyVisible.value = false
    showKeyVisible.value = true
    await loadApiKeys()
  } catch (e) {
    /* 拦截器已提示 */
  } finally {
    keyCreating.value = false
  }
}

async function copyKey() {
  try {
    await navigator.clipboard.writeText(newKey.value)
    ElMessage.success('已复制')
  } catch (e) {
    ElMessage.warning('自动复制失败，请手动选择复制')
  }
}

async function toggleKey(row, enabled) {
  try {
    await apiKeyApi.toggle(row.id)
    row.enabled = enabled ? 1 : 0
    ElMessage.success(enabled ? '已启用' : '已禁用')
  } catch (e) {
    /* 拦截器已提示 */
  }
}

async function deleteKey(row) {
  await ElMessageBox.confirm(
    `确定删除 API Key「${row.name}」？使用该 Key 的调用将立即失效。`,
    '删除 API Key',
    { type: 'warning' }
  )
  await apiKeyApi.remove(row.id)
  ElMessage.success('已删除')
  await loadApiKeys()
}

onActivated(async () => {
  loadApiKeys()
  loadCallLogs()
  loadGate()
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
.settings-card :deep(.el-tabs__header) {
  margin-bottom: 8px;
}

.pane-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 12px;
}
.pane-head .rag-tip {
  flex: 1;
  margin-bottom: 0;
}
.pane-head .el-button {
  flex-shrink: 0;
}

.gate-block {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-width: 760px;
}
.gate-row {
  display: flex;
  align-items: flex-start;
  gap: 16px;
  padding: 14px 0;
  border-bottom: 1px dashed var(--el-border-color-lighter);
}
.gate-head {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 110px;
  flex-shrink: 0;
  font-size: 14px;
  font-weight: 600;
}
.gate-body {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  flex: 1;
}
.gate-label {
  font-size: 13px;
  color: var(--el-text-color-secondary);
}
.gate-actions {
  display: flex;
  align-items: center;
  gap: 12px;
  padding-top: 14px;
}
.gate-tip {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.key-textarea {
  margin-bottom: 8px;
}
.key-hint {
  font-size: 13px;
  color: var(--el-text-color-secondary);
  word-break: break-all;
}
.key-hint code {
  background: var(--el-fill-color-light);
  padding: 2px 6px;
  border-radius: 4px;
  font-size: 12px;
}
</style>