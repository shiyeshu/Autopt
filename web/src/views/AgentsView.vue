<template>
  <div class="page-wrap">
    <div class="page-head">
      <div>
        <h2>Agent 角色管理</h2>
        <p class="page-desc">管理各 AI 代理的角色、目标、行为准则与可用工具</p>
      </div>
      <div class="head-actions">
        <el-upload
          :show-file-list="false"
          accept=".json"
          :http-request="doImport"
          style="display: inline-block; margin-right: 8px"
        >
          <el-button>
            <el-icon style="margin-right: 4px"><Upload /></el-icon>
            导入模板
          </el-button>
        </el-upload>
        <el-button @click="exportTemplate">
          <el-icon style="margin-right: 4px"><Download /></el-icon>
          导出模板
        </el-button>
        <el-button type="primary" @click="openCreate">
          <el-icon style="margin-right: 4px"><Plus /></el-icon>
          新建角色
        </el-button>
      </div>
    </div>

    <!-- 可用工具参考 -->
    <el-alert type="info" :closable="false" class="tools-tip">
      <template #title>
        可用工具：<span class="mono">{{ AVAILABLE_TOOLS.join('、') }}</span>
      </template>
    </el-alert>

    <el-card shadow="never" class="table-card">
      <el-table :data="agents" v-loading="loading" empty-text="暂无角色">
        <el-table-column label="角色" min-width="160">
          <template #default="{ row }">
            <div class="role-cell">
              <span class="role-name">{{ row.role }}</span>
              <span class="role-key">{{ row.key }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="工具" min-width="240">
          <template #default="{ row }">
            <template v-if="row.tools && row.tools.length">
              <el-tag
                v-for="t in row.tools"
                :key="t"
                size="small"
                type="info"
                effect="plain"
                style="margin-right: 4px"
              >
                {{ t }}
              </el-tag>
            </template>
            <span v-else class="muted">无</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="row.enabled ? 'success' : 'info'" size="small" effect="light">
              {{ row.enabled ? '激活' : '停用' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="类型" width="90">
          <template #default="{ row }">
            <el-tag :type="row.is_builtin ? 'warning' : 'primary'" size="small" effect="plain">
              {{ row.is_builtin ? '内置' : '自定义' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="updated_at" label="更新时间" width="170" />
        <el-table-column label="操作" width="230" fixed="right">
          <template #default="{ row }">
            <el-button size="small" @click="openEdit(row)">编辑</el-button>
            <el-button size="small" :disabled="row.key === 'main'" :type="row.enabled ? 'warning' : 'success'" plain @click="toggle(row)">
              {{ row.enabled ? '停用' : '激活' }}
            </el-button>
            <el-button v-if="!row.is_builtin" size="small" type="danger" plain @click="remove(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- 新建 / 编辑 -->
    <el-dialog
      v-model="editVisible"
      :title="editing ? `编辑: ${editing.role} (${editing.key})` : '新建角色'"
      width="560px"
    >
      <el-form label-position="top">
        <el-form-item v-if="!editing" label="角色 Key（英文，如 scanner）" required>
          <el-input v-model="form.key" placeholder="scanner" />
        </el-form-item>
        <el-form-item label="角色名（中文）" required>
          <el-input v-model="form.role" placeholder="漏洞扫描专家" />
        </el-form-item>
        <el-form-item label="目标 (Goal)">
          <el-input v-model="form.goal" type="textarea" :rows="2" />
        </el-form-item>
        <el-form-item label="背景/行为准则 (Backstory)">
          <el-input v-model="form.backstory" type="textarea" :rows="5" />
        </el-form-item>
        <el-form-item label="工具列表（逗号分隔）">
          <el-input v-model="form.toolsText" :disabled="['main', 'shadow'].includes(editing?.key)" placeholder="file_read_tool, execution_tool" />
          <div class="form-tip">连续主线通过工具目录选择能力；审查角色只读。兼容角色可用工具：{{ AVAILABLE_TOOLS.join('、') }}</div>
        </el-form-item>
        <el-form-item label="启用">
          <el-switch v-model="form.enabled" :disabled="editing?.key === 'main'" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" :disabled="!form.role.trim()" @click="saveForm">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, onActivated } from 'vue'
import { agentApi } from '../api'

const AVAILABLE_TOOLS = [
  'file_read_tool', 'file_write_tool', 'execution_tool', 'list_custom_tool',
  'get_skill_content_tool',
]

const agents = ref([])
const loading = ref(false)
const editVisible = ref(false)
const editing = ref(null)
const form = ref({ key: '', role: '', goal: '', backstory: '', toolsText: '', enabled: true })

async function load() {
  loading.value = true
  try {
    const res = await agentApi.list()
    agents.value = res.data
  } finally {
    loading.value = false
  }
}

function toolsToText(tools) {
  if (!tools) return ''
  if (Array.isArray(tools)) return tools.join(', ')
  if (typeof tools === 'string') {
    try {
      const parsed = JSON.parse(tools)
      if (Array.isArray(parsed)) return parsed.join(', ')
    } catch (e) {
      /* not json */
    }
    return tools
  }
  return String(tools)
}

function openCreate() {
  editing.value = null
  form.value = { key: '', role: '', goal: '', backstory: '', toolsText: '', enabled: true }
  editVisible.value = true
}

function openEdit(ag) {
  editing.value = ag
  form.value = {
    key: ag.key,
    role: ag.role,
    goal: ag.goal || '',
    backstory: ag.backstory || '',
    toolsText: toolsToText(ag.tools),
    enabled: !!ag.enabled,
  }
  editVisible.value = true
}

async function saveForm() {
  const payload = {
    role: form.value.role.trim(),
    goal: form.value.goal,
    backstory: form.value.backstory,
    tools: form.value.toolsText.split(',').map((t) => t.trim()).filter(Boolean),
    enabled: form.value.enabled,
  }
  try {
    if (editing.value) {
      await agentApi.update(editing.value.key, payload)
      ElMessage.success('已保存')
    } else {
      await agentApi.create({ key: form.value.key.trim(), ...payload })
      ElMessage.success('角色已创建')
    }
    editVisible.value = false
    await load()
  } catch (e) {
    /* 拦截器已提示 */
  }
}

async function toggle(row) {
  try {
    await agentApi.toggle(row.key)
    await load()
  } catch (e) {
    /* ignore */
  }
}

async function remove(row) {
  try {
    await ElMessageBox.confirm(`确定删除角色「${row.role}」？`, '删除角色', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
    await agentApi.remove(row.key)
    ElMessage.warning('已删除')
    await load()
  } catch (e) {
    /* 取消 */
  }
}

function exportTemplate() {
  window.open(agentApi.templateUrl(), '_blank')
}

async function doImport({ file }) {
  try {
    const res = await agentApi.importFile(file)
    ElMessage.success(`已导入 ${res.data.imported} 个角色`)
    await load()
  } catch (e) {
    /* 拦截器已提示 */
  }
}

onActivated(load)
</script>

<style scoped>
.page-wrap {
  display: flex;
  flex-direction: column;
  gap: 16px;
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
.head-actions {
  display: flex;
  align-items: center;
}
.tools-tip {
  margin-bottom: 0;
}
.mono {
  font-family: 'JetBrains Mono', Consolas, monospace;
}
.table-card {
  border-radius: 10px;
}
.role-cell {
  display: flex;
  flex-direction: column;
}
.role-name {
  font-weight: 600;
}
.role-key {
  font-size: 11px;
  color: var(--el-text-color-secondary);
  font-family: 'JetBrains Mono', Consolas, monospace;
}
.muted {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.form-tip {
  font-size: 11px;
  color: var(--el-text-color-secondary);
  margin-top: 4px;
}
</style>
