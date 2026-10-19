<template>
  <div class="page-wrap">
    <div class="page-head">
      <div>
        <h2>模型配置</h2>
        <p class="page-desc">各 Agent 角色使用的模型/接口与运行参数，保存到数据库，重启应用后生效</p>
      </div>
      <el-button type="primary" :loading="saving" @click="save">
        <el-icon style="margin-right: 4px"><Check /></el-icon>
        保存设置
      </el-button>
    </div>

    <el-card shadow="never" class="settings-card" v-loading="loading">
      <el-form label-position="top">
        <el-tabs v-model="activeTab">
          <!-- 模型合金：全局 + 各 Agent 独立配置 -->
          <el-tab-pane label="模型合金" name="model">
            <div class="form-grid">
              <el-form-item label="全局 API Key（未单独配置的 Agent 使用）">
                <el-input v-model="env['OPENAI_API_KEY']" type="password" show-password />
              </el-form-item>
              <el-form-item label="全局 Base URL">
                <el-input v-model="env['OPENAI_BASE_URL']" placeholder="https://api.openai.com/v1" />
              </el-form-item>
              <el-form-item label="全局模型（未单独配置的 Agent 使用）">
                <el-input v-model="env['OPENAI_MODEL']" placeholder="如 deepseek-v4-flash / gpt-4o" />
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
          </el-tab-pane>

          <!-- RAG Embedding + 会话压缩（上下文优化） -->
          <el-tab-pane label="RAG 与压缩" name="rag">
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

            <div class="section-title">
              <el-icon color="#10b981"><DataAnalysis /></el-icon>
              MAIN 上下文窗口
            </div>
            <el-alert type="info" :closable="false" class="rag-tip"
              title="按实际使用模型的上下文窗口填写，支持 1M 时可填 1000000。仅接近窗口阈值才归档早期历史，近期原文保留；保存会话不会压缩。用量为估算，含工具参数；预留空间供工具定义和模型输出。此处与任务累计 Token 预算独立。" />
            <div class="form-grid">
              <el-form-item label="MAIN 上下文窗口（Token，默认 128000）">
                <el-input v-model="env['MAIN_CONTEXT_WINDOW_TOKENS']" type="number" :min="4096" :max="4000000" placeholder="128000" />
              </el-form-item>
              <el-form-item label="触发归档的窗口占比（%，默认 80）">
                <el-input v-model="env['MAIN_CONTEXT_TRIGGER_PCT']" type="number" :min="50" :max="90" placeholder="80" />
              </el-form-item>
              <el-form-item label="归档后保留的窗口占比（%，默认 50）">
                <el-input v-model="env['MAIN_CONTEXT_RETAIN_PCT']" type="number" :min="10" :max="80" placeholder="50" />
              </el-form-item>
            </div>
            <div class="section-title">传统多角色引擎：按轮次压缩</div>
            <el-alert
              type="info"
              :closable="false"
              class="rag-tip"
              title="长任务中 mission_history 会持续膨胀；超过阈值后把早期轮次压缩为要点摘要（策略/指令/结论首行 + 命令 + 结果摘要），近段轮次保留全文。指挥官仍能通过 mission.log 证据文件获取完整信息。"
            />
            <div class="compress-list">
              <div class="compress-item">
                <div class="compress-label">
                  <div class="compress-title">
                    <el-icon><Switch /></el-icon>
                    启用会话压缩
                  </div>
                  <div class="compress-desc">开启后长任务会将早期对话轮次自动压缩为要点摘要</div>
                </div>
                <div class="compress-control">
                  <el-switch
                    v-model="compressEnabled"
                    active-text="开"
                    inactive-text="关"
                    @change="syncCompressEnv"
                  />
                </div>
              </div>
              <div class="compress-item">
                <div class="compress-label">
                  <div class="compress-title">
                    <el-icon><Sort /></el-icon>
                    最小轮次阈值
                  </div>
                  <div class="compress-desc">累计轮次达到此值后开始压缩，并每此间隔滚动压缩一次（默认 5 轮）</div>
                </div>
                <div class="compress-control">
                  <el-input-number v-model="compressMinRounds" :min="1" :max="1000" style="width: 180px" @change="syncCompressEnv" />
                </div>
              </div>
              <div class="compress-item">
                <div class="compress-label">
                  <div class="compress-title">
                    <el-icon><PieChart /></el-icon>
                    压缩阈值百分比
                  </div>
                  <div class="compress-desc">每次压缩时保留的最近轮次窗口比例，更早轮次压缩为要点摘要（默认 40%）</div>
                </div>
                <div class="compress-control">
                  <el-input-number v-model="compressThresholdPct" :min="10" :max="90" :step="5" style="width: 180px" @change="syncCompressEnv" />
                </div>
              </div>
            </div>
          </el-tab-pane>

          <!-- 工具与路径 -->
          <el-tab-pane label="路径与工具" name="paths">
            <div class="section-title">
              <el-icon color="#f59e0b"><FolderOpened /></el-icon>
              工具与路径配置
            </div>
            <div class="form-grid">
              <el-form-item v-for="f in pathFields" :key="f.key" :label="f.label">
                <el-input v-model="env[f.key]" />
              </el-form-item>
            </div>
            <el-alert :closable="false" type="info" title="保存工具目录后自动建立本机能力档案；任务按需读取参数，帮助索引不等于已具备执行适配器。" />
            <div style="margin:16px 0">
              <el-button :loading="catalogJob.status === 'running'" @click="refreshCatalog">刷新工具目录</el-button>
              <span style="margin-left:12px">发现状态：{{ catalogJob.status || '未开始' }} {{ catalogJob.error || '' }}</span>
            </div>
            <el-table :data="catalogTools" size="small">
              <el-table-column prop="tool_id" label="工具" width="110" />
              <el-table-column prop="description" label="用途" />
              <el-table-column label="能力状态" width="150">
                <template #default="{ row }">{{ row.executable ? '执行就绪' : (row.status === 'ready' ? '帮助已索引' : row.status) }}</template>
              </el-table-column>
              <el-table-column prop="entrypoint" label="本机入口" show-overflow-tooltip />
            </el-table>
          </el-tab-pane>
        </el-tabs>
      </el-form>
    </el-card>
  </div>
</template>

<script setup>
import { ref, onActivated, onBeforeUnmount, onDeactivated } from 'vue'
import { settingsApi, agentApi } from '../api'

const env = ref({})
const loading = ref(false)
const saving = ref(false)
const activeTab = ref('model')
const catalogTools = ref([])
const catalogJob = ref({})
let catalogTimer
async function loadCatalog() {
  try {
    const { data } = await settingsApi.catalog()
    catalogTools.value = data.tools || []
    catalogJob.value = data.discovery || {}
    clearTimeout(catalogTimer)
    if (catalogJob.value.status === 'running') catalogTimer = setTimeout(loadCatalog, 2000)
  } catch (_) { /* global request handler displays failures */ }
}
async function refreshCatalog() {
  await settingsApi.discover()
  await loadCatalog()
}
onActivated(loadCatalog)
onDeactivated(() => clearTimeout(catalogTimer))
onBeforeUnmount(() => clearTimeout(catalogTimer))

// Agent 角色动态加载（含内置新角色 + 用户自定义角色）
const agentRoles = ref([])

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

// 会话压缩配置（持久化到 DB settings）
const compressEnabled = ref(true)
const compressMinRounds = ref(30)
const compressThresholdPct = ref(60)

function syncCompressEnv() {
  env.value['COMPRESS_ENABLED'] = compressEnabled.value ? 'true' : 'false'
  env.value['COMPRESS_MIN_ROUNDS'] = String(compressMinRounds.value || 5)
  env.value['COMPRESS_THRESHOLD_PCT'] = String(compressThresholdPct.value || 40)
}

// 所有需要收集的字段（含每个 Agent 的 MODEL/API_KEY/BASE_URL）
function allFields() {
  const fields = [
    'OPENAI_API_KEY', 'OPENAI_BASE_URL', 'OPENAI_MODEL',
    ...pathFields.map((f) => f.key),
    ...ragFields.map((f) => f.key),
    'COMPRESS_ENABLED', 'COMPRESS_MIN_ROUNDS', 'COMPRESS_THRESHOLD_PCT',
    'MAIN_CONTEXT_WINDOW_TOKENS', 'MAIN_CONTEXT_TRIGGER_PCT', 'MAIN_CONTEXT_RETAIN_PCT',
  ]
  for (const r of agentRoles.value) {
    fields.push(r.key + '_MODEL', r.key + '_API_KEY', r.key + '_BASE_URL')
  }
  return fields
}

async function loadAgents() {
  try {
    const res = await agentApi.list()
    // 后端 key 为小写（strategist），环境变量用大写（STRATEGIST_MODEL）
    agentRoles.value = (res.data || [])
      .filter((a) => a.enabled !== false)
      .map((a) => ({ key: String(a.key || '').toUpperCase(), label: a.role || a.key }))
  } catch (e) {
    // 拉取失败时回退内置角色，保证设置页可用
    agentRoles.value = [
      { key: 'MAIN', label: '连续主线 (MAIN)' },
      { key: 'SHADOW', label: '异步审查 (SHADOW)' },
      { key: 'STRATEGIST', label: '渗透指挥官' },
      { key: 'DEPUTY', label: '副指挥官' },
      { key: 'OPERATOR', label: '战术执行专家' },
      { key: 'AUDITOR', label: '执行引擎' },
      { key: 'INSPECTOR', label: '验证与进度官' },
      { key: 'HTML_REPORTER', label: '报告分析师' },
    ]
  }
}

async function load() {
  loading.value = true
  try {
    const res = await settingsApi.env()
    env.value = res.data
    // 初始化会话压缩配置（默认: 开启 / 30轮 / 60%）
    compressEnabled.value = String(env.value['COMPRESS_ENABLED'] ?? 'true').toLowerCase() !== 'false'
    compressMinRounds.value = Number(env.value['COMPRESS_MIN_ROUNDS'] || 5)
    compressThresholdPct.value = Number(env.value['COMPRESS_THRESHOLD_PCT'] || 40)
    syncCompressEnv()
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
    await loadCatalog()
  } finally {
    saving.value = false
  }
}

onActivated(async () => {
  load()
  loadAgents()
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
.form-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 0 16px;
}
.agent-table {
  margin-top: 8px;
}
.agent-table :deep(.el-input) {
  width: 100%;
}
.rag-tip {
  margin-bottom: 12px;
}
.compress-list {
  max-width: 640px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-bottom: 12px;
}
.compress-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 14px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  background: var(--el-fill-color-light);
}
.compress-label {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.compress-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 14px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}
.compress-title .el-icon {
  color: var(--el-color-primary);
}
.compress-desc {
  font-size: 12px;
  line-height: 1.5;
  color: var(--el-text-color-secondary);
}
.compress-control {
  flex-shrink: 0;
  display: flex;
  align-items: center;
}
.settings-card :deep(.el-tabs__header) {
  margin-bottom: 8px;
}
</style>
