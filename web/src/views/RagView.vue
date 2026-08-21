<template>
  <div class="page-wrap">
    <div class="page-head">
      <div>
        <h2>RAG 知识库</h2>
        <p class="page-desc">从历史会话选择任务收录经验，后续任务自动检索注入，提升 Agent 能力</p>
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
            导入知识库
          </el-button>
        </el-upload>
        <el-button @click="exportRag">
          <el-icon style="margin-right: 4px"><Download /></el-icon>
          导出知识库
        </el-button>
      </div>
    </div>

    <!-- 状态栏 -->
    <el-card shadow="never" class="status-card">
      <div class="status-row">
        <div class="status-left">
          <template v-if="ragStatus.loading">
            <el-icon class="is-loading" color="#10b981"><Loading /></el-icon>
            <span>正在检测 Embedding 状态...</span>
          </template>
          <template v-else-if="ragStatus.enabled && ragStatus.state === 'ok'">
            <el-icon color="#10b981"><CircleCheck /></el-icon>
            <span class="ok-text">● 语义检索已启用</span>
            <span class="muted">模型: {{ ragStatus.config?.EMBEDDING_MODEL || '' }}</span>
          </template>
          <template v-else-if="ragStatus.enabled && ragStatus.state === 'failed'">
            <el-icon color="#e6a23c"><Warning /></el-icon>
            <span class="warn-text">● 语义检索已配置但调用失败</span>
            <span class="muted">错误: {{ ragStatus.error }}</span>
          </template>
          <template v-else-if="ragStatus.enabled">
            <el-icon color="#0ea5e9"><Connection /></el-icon>
            <span class="info-text">已配置远程 Embedding（尚未验证，收录知识或重建向量时自动测试）</span>
            <span class="muted">模型: {{ ragStatus.config?.EMBEDDING_MODEL || '' }}</span>
          </template>
          <template v-else>
            <el-icon color="var(--el-text-color-secondary)"><InfoFilled /></el-icon>
            <span class="muted">○ 未配置远程 Embedding（使用本地关键词检索）</span>
            <span class="muted">可在 设置 → RAG Embedding 配置 中启用</span>
          </template>
        </div>
        <el-button size="small" :loading="rebuilding" @click="rebuild">
          <el-icon style="margin-right: 4px"><RefreshRight /></el-icon>
          重建全部向量
        </el-button>
      </div>
    </el-card>

    <!-- 从历史会话收录 -->
    <el-card shadow="never" class="block-card">
      <template #header>
        <div class="block-title">从历史会话收录（推荐）</div>
      </template>
      <el-empty v-if="!taskLoading && tasks.length === 0" description="暂无历史任务，请先执行任务" :image-size="60" />
      <el-table :data="pagedTasks" v-loading="taskLoading" size="small">
        <el-table-column prop="title" label="任务" min-width="200" show-overflow-tooltip />
        <el-table-column prop="target" label="目标" min-width="160" show-overflow-tooltip>
          <template #default="{ row }">
            <span class="mono">{{ row.target }}</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag :type="statusTag(row.status)" size="small" effect="light">
              {{ statusText(row.status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="created_at" label="时间" width="160" />
        <el-table-column label="操作" width="220" fixed="right">
          <template #default="{ row }">
            <div class="op-btns">
              <el-button text size="small" @click="showMsgs(row)">
                <el-icon><View /></el-icon>
                详情
              </el-button>
              <el-button text size="small" type="success" @click="collect(row)">
                <el-icon><CirclePlus /></el-icon>
                收录
              </el-button>
              <el-button text size="small" type="danger" @click="removeTask(row)">
                <el-icon><Delete /></el-icon>
                删除
              </el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="tasks.length > pageSize" class="task-pager">
        <el-pagination
          layout="prev, pager, next, sizes, total"
          :total="tasks.length"
          v-model:current-page="taskPage"
          v-model:page-size="pageSize"
          :page-sizes="[10, 20, 50]"
          background
          small
        />
      </div>
    </el-card>

    <div class="two-col">
      <!-- 手动收录 -->
      <el-card shadow="never" class="block-card">
        <template #header>
          <div class="block-title">手动收录知识（补充）</div>
        </template>
        <el-form label-position="top">
          <el-form-item label="标题">
            <el-input v-model="manual.title" placeholder="例如: sqlmap 常用绕过技巧" />
          </el-form-item>
          <el-form-item label="分类">
            <el-select v-model="manual.category" style="width: 100%">
              <el-option v-for="c in categories" :key="c" :label="c" :value="c" />
            </el-select>
          </el-form-item>
          <el-form-item label="内容">
            <el-input v-model="manual.content" type="textarea" :rows="4" />
          </el-form-item>
          <el-button type="primary" :disabled="!manual.title.trim() || !manual.content.trim()" @click="addManual">
            <el-icon style="margin-right: 4px"><CirclePlus /></el-icon>
            收录
          </el-button>
        </el-form>
      </el-card>

      <!-- 测试检索 -->
      <el-card shadow="never" class="block-card">
        <template #header>
          <div class="block-title">测试检索</div>
        </template>
        <div class="search-box">
          <el-input v-model="query" placeholder="查询关键词，例如: dirsearch 使用" @keyup.enter="doSearch" />
          <el-button type="primary" @click="doSearch">
            <el-icon style="margin-right: 4px"><Search /></el-icon>
            检索
          </el-button>
        </div>
        <div class="results" v-loading="searching">
          <div v-for="(r, i) in results" :key="i" class="result-item">
            <div class="result-title">
              <el-tag size="small" effect="plain">{{ r.category }}</el-tag>
              <span class="rt-name">{{ r.title }}</span>
            </div>
            <div class="result-content">{{ preview(r.content, 200) }}</div>
          </div>
          <el-empty v-if="!searching && searched && results.length === 0" description="无结果" :image-size="50" />
        </div>
      </el-card>
    </div>

    <!-- 知识条目列表 -->
    <el-card shadow="never" class="block-card">
      <template #header>
        <div class="block-title">
          知识条目（{{ entries.length }}）
          <el-select
            v-model="entryFilter"
            clearable
            placeholder="按分类筛选"
            size="small"
            style="width: 160px; margin-left: 12px"
            @change="loadEntries"
          >
            <el-option v-for="c in categories" :key="c" :label="c" :value="c" />
          </el-select>
        </div>
      </template>
      <el-empty v-if="!entryLoading && entries.length === 0" description="暂无知识条目" :image-size="60" />
      <div class="entry-list">
        <div v-for="e in entries" :key="e.id" class="entry-item">
          <div class="entry-head">
            <el-tag size="small" effect="plain" :type="catType(e.category)">
              {{ e.category }}
            </el-tag>
            <span class="entry-title">{{ e.title }}</span>
            <span class="entry-time">{{ e.created_at }}</span>
            <el-button text type="danger" size="small" @click="removeEntry(e)">
              <el-icon><Delete /></el-icon>
            </el-button>
          </div>
          <div class="entry-content">{{ preview(e.content, 160) }}</div>
        </div>
      </div>
    </el-card>

    <!-- 任务消息查看 -->
    <el-dialog v-model="msgsVisible" :title="`任务消息 - ${currentTask?.title || ''}`" width="640px" top="8vh">
      <el-scrollbar height="380px">
        <div class="msg-list">
          <div v-for="(m, i) in taskMsgs" :key="i" class="msg-item">
            <div class="msg-meta">
              <el-tag size="small" effect="plain" type="info">{{ roleText(m.role) }}</el-tag>
            </div>
            <el-collapse>
              <el-collapse-item :name="i">
                <template #title>
                  <span class="msg-preview">{{ preview(m.content, 80) }}</span>
                </template>
                <pre class="msg-content">{{ m.content }}</pre>
              </el-collapse-item>
            </el-collapse>
          </div>
        </div>
      </el-scrollbar>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, computed, onActivated } from 'vue'
import { ragApi, taskApi } from '../api'

const categories = ['strategy', 'tool', 'vuln', 'target', 'lesson', 'general']

const ragStatus = ref({ loading: true, enabled: false, ok: false, config: {}, error: '' })
const rebuilding = ref(false)

const tasks = ref([])
const taskLoading = ref(false)
const taskPage = ref(1)
const pageSize = ref(10)

// 前端分页：任务量级不大，全量加载后切片展示
const pagedTasks = computed(() => {
  const start = (taskPage.value - 1) * pageSize.value
  return tasks.value.slice(start, start + pageSize.value)
})

const manual = ref({ title: '', category: 'strategy', content: '' })

const query = ref('')
const results = ref([])
const searching = ref(false)
const searched = ref(false)

const entries = ref([])
const entryFilter = ref('')
const entryLoading = ref(false)

const msgsVisible = ref(false)
const currentTask = ref(null)
const taskMsgs = ref([])

function preview(text, len) {
  const t = String(text || '')
  return t.length > len ? t.slice(0, len) + '...' : t
}
function statusText(s) {
  return { running: '运行中', completed: '已完成', stopped: '已停止', failed: '失败' }[s] || s
}
function statusTag(s) {
  return { running: 'success', completed: 'primary', stopped: 'warning', failed: 'danger' }[s] || 'info'
}
function roleText(r) {
  return { user: '用户', assistant: 'AI', system: '系统', tool: '工具', trace: '思考过程' }[r] || r
}
function catType(c) {
  return { vuln: 'danger', tool: 'warning', strategy: 'primary', lesson: 'success' }[c] || 'info'
}

async function loadStatus() {
  try {
    const res = await ragApi.status()
    ragStatus.value = { ...res.data, loading: false }
  } catch (e) {
    ragStatus.value = { loading: false, enabled: false, ok: false, config: {}, error: '状态获取失败' }
  }
}

async function loadTasks() {
  taskLoading.value = true
  try {
    const res = await taskApi.list()
    tasks.value = res.data
    // 删除/刷新后修正页码（防止停留在空页）
    const maxPage = Math.max(1, Math.ceil(tasks.value.length / pageSize.value))
    if (taskPage.value > maxPage) taskPage.value = maxPage
  } finally {
    taskLoading.value = false
  }
}

async function loadEntries() {
  entryLoading.value = true
  try {
    const res = await ragApi.entries(entryFilter.value || undefined)
    entries.value = res.data
  } finally {
    entryLoading.value = false
  }
}

async function showMsgs(row) {
  currentTask.value = row
  msgsVisible.value = true
  taskMsgs.value = []
  try {
    const res = await taskApi.messages(row.id)
    taskMsgs.value = res.data
  } catch (e) {
    /* ignore */
  }
}

async function removeTask(row) {
  try {
    await ElMessageBox.confirm(`确定删除会话「${row.title}」？`, '删除会话', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
    await taskApi.remove(row.id)
    ElMessage.warning('会话已删除')
    await loadTasks()
  } catch (e) {
    /* 取消 */
  }
}

async function collect(row) {
  try {
    const res = await ragApi.collect(row.id, row.title)
    ElMessage.success(`已收录任务完整上下文（${res.data.chars} 字符，分类: ${res.data.category}）`)
    await loadEntries()
  } catch (e) {
    /* 拦截器已提示 */
  }
}

async function addManual() {
  try {
    await ragApi.addEntry(manual.value.title.trim(), manual.value.content.trim(), manual.value.category)
    ElMessage.success('已收录')
    manual.value = { title: '', category: 'strategy', content: '' }
    await loadEntries()
  } catch (e) {
    /* ignore */
  }
}

async function rebuild() {
  rebuilding.value = true
  try {
    const res = await ragApi.rebuild()
    if (res.data.ok) ElMessage.success(`已重建 ${res.data.count} 条向量`)
    else ElMessage.warning(res.data.message)
  } finally {
    rebuilding.value = false
  }
}

async function doSearch() {
  if (!query.value.trim()) return
  searching.value = true
  searched.value = true
  try {
    const res = await ragApi.search(query.value.trim(), 5, null)
    results.value = res.data
  } finally {
    searching.value = false
  }
}

async function removeEntry(e) {
  try {
    await ElMessageBox.confirm(`确定删除知识条目「${e.title}」？`, '删除条目', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
    await ragApi.removeEntry(e.id)
    ElMessage.warning('已删除')
    await loadEntries()
  } catch (err) {
    /* 取消 */
  }
}

function exportRag() {
  window.open(ragApi.exportUrl(), '_blank')
}

async function doImport({ file }) {
  try {
    const res = await ragApi.importFile(file)
    if (res.data.ok) ElMessage.success(`已导入 ${res.data.imported} 条知识`)
    else ElMessage.warning(res.data.message)
    await loadEntries()
  } catch (e) {
    /* 拦截器已提示 */
  }
}

onActivated(async () => {
  await Promise.all([loadStatus(), loadTasks(), loadEntries()])
})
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
.mono {
  font-family: 'JetBrains Mono', Consolas, monospace;
  font-size: 12.5px;
}

.status-card,
.block-card {
  border-radius: 10px;
}
.status-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.status-left {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 13px;
}
.ok-text {
  color: var(--el-color-success);
  font-weight: 600;
}
.warn-text {
  color: var(--el-color-warning);
  font-weight: 600;
}
.info-text {
  color: var(--el-color-primary);
  font-weight: 600;
}
.muted {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

/* 历史会话操作按钮：水平对齐、等宽 */
.op-btns {
  display: flex;
  align-items: center;
  gap: 2px;
  white-space: nowrap;
}
.op-btns .el-button {
  padding: 0 6px;
}

.task-pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}

.block-title {
  display: flex;
  align-items: center;
  font-weight: 700;
}

.two-col {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}
@media (max-width: 1100px) {
  .two-col {
    grid-template-columns: 1fr;
  }
}

.search-box {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
}
.results {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 60px;
}
.result-item {
  padding: 8px 10px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
}
.result-title {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}
.rt-name {
  font-weight: 600;
  font-size: 13px;
}
.result-content {
  font-size: 12px;
  color: var(--el-text-color-regular);
}

.entry-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.entry-item {
  padding: 10px 12px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
}
.entry-head {
  display: flex;
  align-items: center;
  gap: 8px;
}
.entry-title {
  font-weight: 600;
  font-size: 13.5px;
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.entry-time {
  font-size: 11px;
  color: var(--el-text-color-secondary);
}
.entry-content {
  font-size: 12px;
  color: var(--el-text-color-regular);
  margin-top: 6px;
}

.msg-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-right: 8px;
}
.msg-item {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  padding: 8px 10px;
}
.msg-meta {
  margin-bottom: 4px;
}
.msg-preview {
  font-size: 12.5px;
}
.msg-content {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 12px;
  font-family: 'JetBrains Mono', Consolas, monospace;
  padding: 8px;
  border-radius: 6px;
  background: var(--el-fill-color-light);
}
</style>
