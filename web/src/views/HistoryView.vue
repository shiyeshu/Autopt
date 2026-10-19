<template>
  <div class="page-wrap">
    <div class="page-head">
      <div>
        <h2>历史会话</h2>
        <p class="page-desc">所有任务的执行记录，支持查看上下文、恢复会话与删除</p>
      </div>
      <div class="head-actions">
        <el-select v-model="statusFilter" clearable placeholder="状态筛选" style="width: 140px">
          <el-option label="运行中" value="running" />
          <el-option label="已完成" value="completed" />
          <el-option label="已停止" value="stopped" />
          <el-option label="失败" value="failed" />
        </el-select>
        <el-button type="danger" plain :disabled="!selected.length" @click="batchRemove">
          <el-icon style="margin-right: 4px"><Delete /></el-icon>
          批量删除
        </el-button>
        <el-button @click="load">
          <el-icon style="margin-right: 4px"><Refresh /></el-icon>
          刷新
        </el-button>
      </div>
    </div>

    <!-- 统计 -->
    <div class="stat-row">
      <div v-for="s in statCards" :key="s.label" class="stat-card">
        <div class="stat-value" :style="{ color: s.color }">{{ s.value }}</div>
        <div class="stat-label">{{ s.label }}</div>
      </div>
    </div>

    <el-card shadow="never" class="table-card">
      <el-table :data="paged" v-loading="loading" empty-text="暂无任务记录" @selection-change="handleSelChange">
        <el-table-column type="selection" width="44" />
        <el-table-column prop="title" label="任务标题" min-width="220" show-overflow-tooltip />
        <el-table-column prop="target" label="目标" min-width="180" show-overflow-tooltip>
          <template #default="{ row }">
            <span class="mono">{{ row.target }}</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="statusTag(row.status)" size="small" effect="light">
              {{ statusText(row.status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="轮次" width="110" align="center">
          <template #default="{ row }">
            {{ row.current_round }} / {{ row.max_rounds }}
          </template>
        </el-table-column>
        <el-table-column prop="created_at" label="创建时间" width="170" />
        <el-table-column label="操作" width="220" fixed="right">
          <template #default="{ row }">
            <el-button size="small" @click="viewTask(row)">查看</el-button>
            <el-button size="small" type="primary" plain @click="resumeTask(row)">恢复</el-button>
            <el-button size="small" type="danger" plain @click="removeTask(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div class="pager-row">
        <el-pagination
          v-if="filtered.length > pageSize"
          v-model:current-page="page"
          v-model:page-size="pageSize"
          :total="filtered.length"
          :page-sizes="[10, 20, 50]"
          layout="total, sizes, prev, pager, next"
          background
        />
      </div>
    </el-card>

    <!-- 查看详情 -->
    <el-dialog v-model="viewVisible" :title="`会话记录 - ${currentTask?.title || ''}`" width="720px" top="5vh">
      <div class="msg-count">{{ messages.length }} 条消息</div>
      <el-scrollbar height="480px">
        <div class="msg-list">
          <div v-for="(m, i) in messages" :key="i" class="msg-item">
            <div class="msg-meta">
              <el-tag size="small" :type="roleTag(m.role)" effect="plain">
                {{ roleText(m.role) }}
              </el-tag>
              <span v-if="m.agent_name" class="msg-agent">{{ m.agent_name }}</span>
              <span v-if="m.round" class="msg-round">Round {{ m.round }}</span>
            </div>
            <el-collapse>
              <el-collapse-item :name="i">
                <template #title>
                  <span class="msg-preview">{{ preview(m.content) }}</span>
                </template>
                <pre class="msg-content" :class="'role-' + m.role">{{ m.content }}</pre>
              </el-collapse-item>
            </el-collapse>
          </div>
        </div>
      </el-scrollbar>
    </el-dialog>

    <!-- 恢复会话 -->
    <el-dialog v-model="resumeVisible" :title="`恢复会话 - ${currentTask?.title || ''}`" width="620px">
      <div class="resume-info">
        <div>目标: <span class="mono">{{ currentTask?.target }}</span></div>
        <div>状态: {{ statusText(currentTask?.status) }} · 测试单元 {{ currentTask?.current_round }}/{{ currentTask?.max_rounds || '不限制' }}</div>
      </div>
      <el-collapse style="margin: 10px 0">
        <el-collapse-item title="历史上下文预览（最近 20 条）">
          <div class="ctx-list">
            <div v-for="(m, i) in recentMessages" :key="i" class="ctx-item">
              <el-tag size="small" effect="plain" type="info">{{ roleText(m.role) }}</el-tag>
              <span class="ctx-text">{{ preview(m.content, 120) }}</span>
            </div>
          </div>
        </el-collapse-item>
      </el-collapse>
      <el-form label-position="top">
        <el-form-item label="新的需求（可选，将作为插话在任务中生效）">
          <el-input v-model="resumeReq" type="textarea" :rows="3" placeholder="例如: 继续深入挖掘 8080 端口服务漏洞" />
        </el-form-item>
        <el-form-item label="目标（可修改）">
          <el-input v-model="resumeTarget" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="resumeVisible = false">取消</el-button>
        <el-button type="primary" @click="doResume">确认恢复</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, computed, watch, onActivated } from 'vue'
import { useRouter } from 'vue-router'
import { taskApi } from '../api'
import { appStore } from '../stores/app'

const router = useRouter()
const loading = ref(false)
const tasks = ref([])
const statusFilter = ref('')

const filtered = computed(() => {
  if (!statusFilter.value) return tasks.value
  return tasks.value.filter((t) => t.status === statusFilter.value)
})

// 分页（作用在过滤后的数据上）
const page = ref(1)
const pageSize = ref(20)
const paged = computed(() => {
  const start = (page.value - 1) * pageSize.value
  return filtered.value.slice(start, start + pageSize.value)
})
function clampPage() {
  const maxPage = Math.max(1, Math.ceil(filtered.value.length / pageSize.value))
  if (page.value > maxPage) page.value = maxPage
}
watch(filtered, clampPage)

// 批量删除
const selected = ref([])
function handleSelChange(rows) {
  selected.value = rows
}
async function batchRemove() {
  if (!selected.value.length) return
  await ElMessageBox.confirm(`确定删除选中的 ${selected.value.length} 个项目？`, '批量删除', {
    type: 'warning',
  })
  await taskApi.batchRemove(selected.value.map((s) => s.id))
  ElMessage.success('已删除')
  selected.value = []
  await load()
}

const statCards = computed(() => {
  const t = tasks.value
  return [
    { label: '总任务', value: t.length, color: 'var(--el-text-color-primary)' },
    { label: '运行中', value: t.filter((x) => x.status === 'running').length, color: '#10b981' },
    { label: '已完成', value: t.filter((x) => x.status === 'completed').length, color: '#0ea5e9' },
    { label: '已停止', value: t.filter((x) => x.status === 'stopped').length, color: '#f59e0b' },
  ]
})

function statusText(s) {
  return { running: '运行中', completed: '已完成', stopped: '已停止', failed: '失败' }[s] || s || '-'
}
function statusTag(s) {
  return { running: 'success', completed: 'primary', stopped: 'warning', failed: 'danger' }[s] || 'info'
}
function roleText(r) {
  return { user: '用户', assistant: 'AI', system: '系统', tool: '工具', trace: '思考过程' }[r] || r
}
function roleTag(r) {
  return { user: 'primary', assistant: 'success', tool: 'warning', trace: 'warning' }[r] || 'info'
}
function preview(text, len = 80) {
  const t = String(text || '')
  return t.length > len ? t.slice(0, len) + '...' : t
}

async function load() {
  loading.value = true
  try {
    const res = await taskApi.list()
    tasks.value = res.data
  } finally {
    loading.value = false
  }
}

// 查看
const viewVisible = ref(false)
const currentTask = ref(null)
const messages = ref([])

async function viewTask(row) {
  currentTask.value = row
  viewVisible.value = true
  messages.value = []
  try {
    const res = await taskApi.messages(row.id)
    messages.value = res.data
  } catch (e) {
    /* ignore */
  }
}

// 恢复
const resumeVisible = ref(false)
const resumeReq = ref('')
const resumeTarget = ref('')
const recentMessages = ref([])

async function resumeTask(row) {
  currentTask.value = row
  resumeReq.value = ''
  resumeTarget.value = row.target || ''
  recentMessages.value = []
  resumeVisible.value = true
  try {
    const res = await taskApi.messages(row.id)
    recentMessages.value = res.data.slice(-20)
  } catch (e) {
    /* ignore */
  }
}

async function doResume() {
  try {
    const res = await taskApi.resume(currentTask.value.id, resumeReq.value, resumeTarget.value)
    ElMessage.success('已恢复会话，请在任务控制台点击 START 延续该任务')
    resumeVisible.value = false
    if (res.data.target) appStore.resumeTarget = res.data.target
    // 携带任务 id 与需求：MissionView 点 START 时延续历史上下文并注入需求
    appStore.resumeTaskId = currentTask.value.id
    appStore.resumeRequirement = resumeReq.value.trim()
    router.push('/mission')
  } catch (e) {
    /* ignore */
  }
}

// 删除
async function removeTask(row) {
  try {
    await ElMessageBox.confirm(`确定删除会话「${row.title}」？`, '删除会话', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
    await taskApi.remove(row.id)
    ElMessage.warning('会话已删除')
    await load()
  } catch (e) {
    /* 取消 */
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
  gap: 8px;
}
.mono {
  font-family: 'JetBrains Mono', Consolas, monospace;
  font-size: 12.5px;
}

.stat-row {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 12px;
}
.stat-card {
  padding: 14px 16px;
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-light);
  border-radius: 10px;
}
.stat-value {
  font-size: 22px;
  font-weight: 800;
}
.stat-label {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  margin-top: 2px;
}

.table-card {
  border-radius: 10px;
}
.pager-row {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}

.msg-count {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  margin-bottom: 8px;
}
.msg-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-right: 8px;
}
.msg-item {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  padding: 8px 12px;
}
.msg-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}
.msg-agent {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.msg-round {
  font-size: 11px;
  color: var(--el-text-color-secondary);
}
.msg-preview {
  font-size: 13px;
}
.msg-content {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 12.5px;
  font-family: 'JetBrains Mono', Consolas, monospace;
  max-height: 300px;
  overflow-y: auto;
  padding: 8px;
  border-radius: 6px;
  background: var(--el-fill-color-light);
}
.role-user {
  color: var(--el-color-primary);
}
.role-assistant {
  color: var(--el-color-success);
}
.role-trace {
  color: var(--el-color-warning);
}

.resume-info {
  font-size: 13px;
  line-height: 1.8;
  color: var(--el-text-color-regular);
}
.ctx-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 260px;
  overflow-y: auto;
}
.ctx-item {
  display: flex;
  align-items: center;
  gap: 8px;
}
.ctx-text {
  font-size: 12px;
  color: var(--el-text-color-regular);
}
</style>
