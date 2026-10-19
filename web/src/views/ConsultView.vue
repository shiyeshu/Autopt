<template>
  <div class="page-wrap">
    <div class="page-head">
      <div>
        <h2>任务咨询</h2>
        <p class="page-desc">选择一个任务，基于其完整上下文（资产/轮次记录/用户需求/日志）进行问答</p>
      </div>
    </div>

    <div class="consult-layout">
      <!-- 左侧：任务选择 -->
      <el-card shadow="never" class="task-panel">
        <template #header>
          <div class="panel-title">
            <span>选择任务</span>
            <el-button text size="small" @click="loadTasks">
              <el-icon><Refresh /></el-icon>
            </el-button>
          </div>
        </template>
        <el-input
          v-model="searchKw"
          class="task-search"
          placeholder="搜索标题 / 目标 / 状态"
          clearable
        >
          <template #prefix>
            <el-icon><Search /></el-icon>
          </template>
        </el-input>
        <div ref="taskListRef" v-loading="taskLoading" class="task-list" @scroll="onTaskListScroll">
          <el-empty v-if="!taskLoading && !tasks.length" description="暂无任务" :image-size="50" />
          <el-empty v-else-if="!taskLoading && !filteredTasks.length" description="未找到匹配任务" :image-size="50" />
          <div
            v-for="t in filteredTasks"
            :key="t.id"
            class="task-item"
            :class="{ active: selectedTask && selectedTask.id === t.id }"
            @click="selectTask(t)"
          >
            <div class="task-title">{{ t.title }}</div>
            <div class="task-meta">
              <el-tag :type="statusTag(t.status)" size="small" effect="light">{{ statusText(t.status) }}</el-tag>
              <span class="mono task-target">{{ t.target }}</span>
              <span class="task-round">{{ t.current_round || 0 }}/{{ t.max_rounds || '不限制' }}</span>
            </div>
          </div>
          <div v-if="!taskLoading && matchedTotal > 0" class="task-hint">
            <template v-if="visibleCount < matchedTotal">
              已加载 {{ filteredTasks.length }} / 共 {{ matchedTotal }} 条，滚动加载更多
            </template>
            <template v-else>
              已全部加载，共 {{ matchedTotal }} 条
            </template>
          </div>
        </div>
      </el-card>

      <!-- 右侧：问答 -->
      <el-card shadow="never" class="chat-panel">
        <template #header>
          <div class="panel-title">
            <span v-if="selectedTask">咨询: {{ selectedTask.title }}（#{{ selectedTask.id }}）</span>
            <span v-else>请先选择任务</span>
          </div>
        </template>

        <div ref="chatBodyRef" class="chat-body">
          <div v-if="!messages.length" class="chat-empty">
            <el-icon :size="30" color="var(--el-text-color-secondary)"><ChatDotRound /></el-icon>
            <p>选择任务后，可询问漏洞详情、复现步骤、当时的决策原因等</p>
          </div>
          <div v-for="(m, i) in messages" :key="i" class="chat-msg" :class="m.role">
            <div class="msg-avatar">
              <el-icon v-if="m.role === 'user'" :size="14"><User /></el-icon>
              <el-icon v-else :size="14"><Service /></el-icon>
            </div>
            <div class="msg-bubble">
              <div
                v-if="m.role === 'assistant' && m.content"
                class="msg-md"
                v-html="m.html"
              ></div>
              <div v-else class="msg-text">{{ m.content }}</div>
              <div v-if="m.loading" class="msg-typing">思考中...</div>
            </div>
          </div>
        </div>

        <div class="chat-input-row">
          <el-input
            v-model="question"
            type="textarea"
            :rows="2"
            :disabled="!selectedTask || asking"
            placeholder="例如: 任务中发现的 SQL 注入漏洞怎么复现？"
            @keydown.enter.exact.prevent="send"
          />
          <el-button
            type="primary"
            :loading="asking"
            :disabled="!selectedTask || !question.trim()"
            @click="send"
          >
            <el-icon style="margin-right: 4px"><Promotion /></el-icon>
            发送
          </el-button>
        </div>
      </el-card>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, watch, nextTick, onActivated } from 'vue'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import { taskApi, consultApi } from '../api'

function renderMarkdown(text) {
  try {
    return DOMPurify.sanitize(marked.parse(text, { gfm: true, breaks: true }))
  } catch (e) {
    return DOMPurify.sanitize(text)
  }
}

const tasks = ref([])
const taskLoading = ref(false)
const selectedTask = ref(null)
const messages = ref([])
const question = ref('')
const asking = ref(false)
const chatBodyRef = ref(null)

const MAX_TASKS = 50
const searchKw = ref('')

function matchTask(t, kw) {
  return [t.title, t.target, t.status].some((f) => f && String(f).toLowerCase().includes(kw))
}

// ---- 滚动加载更多：初始显示 MAX_TASKS 条，触底每次追加 PAGE_STEP 条 ----
const PAGE_STEP = 50
const visibleCount = ref(MAX_TASKS)
const taskListRef = ref(null)

const allMatched = computed(() => {
  const kw = searchKw.value.trim().toLowerCase()
  return kw ? tasks.value.filter((t) => matchTask(t, kw)) : tasks.value
})

const matchedTotal = computed(() => allMatched.value.length)

const filteredTasks = computed(() => allMatched.value.slice(0, visibleCount.value))

function onTaskListScroll() {
  const el = taskListRef.value
  if (!el) return
  // 距底部 40px 内且还有未加载数据 → 追加一页
  if (el.scrollTop + el.clientHeight >= el.scrollHeight - 40 && visibleCount.value < matchedTotal.value) {
    visibleCount.value += PAGE_STEP
  }
}

// 搜索关键词变化时：重置加载数量并回到列表顶部
watch(searchKw, () => {
  visibleCount.value = MAX_TASKS
  nextTick(() => {
    if (taskListRef.value) taskListRef.value.scrollTop = 0
  })
})

function statusText(s) {
  return { running: '运行中', completed: '已完成', stopped: '已停止', failed: '失败' }[s] || s
}
function statusTag(s) {
  return { running: 'success', completed: 'primary', stopped: 'warning', failed: 'danger' }[s] || 'info'
}

async function loadTasks() {
  taskLoading.value = true
  try {
    const res = await taskApi.list()
    tasks.value = res.data
  } finally {
    taskLoading.value = false
  }
}

function selectTask(t) {
  selectedTask.value = t
  messages.value = []
  question.value = ''
}

function scrollBottom() {
  nextTick(() => {
    if (chatBodyRef.value) chatBodyRef.value.scrollTop = chatBodyRef.value.scrollHeight
  })
}

async function send() {
  const q = question.value.trim()
  if (!q || !selectedTask.value || asking.value) return
  messages.value.push({ role: 'user', content: q })
  messages.value.push({ role: 'assistant', content: '', html: '', loading: true })
  question.value = ''
  asking.value = true
  scrollBottom()
  try {
    const res = await consultApi.ask(selectedTask.value.id, q)
    const last = messages.value[messages.value.length - 1]
    last.content = res.data.answer || '（无回答）'
    last.html = renderMarkdown(last.content)
    last.loading = false
  } catch (e) {
    const last = messages.value[messages.value.length - 1]
    last.content = '咨询失败，请稍后重试'
    last.html = ''
    last.loading = false
  } finally {
    asking.value = false
    scrollBottom()
  }
}

onActivated(loadTasks)
</script>

<style scoped>
.page-wrap {
  display: flex;
  flex-direction: column;
  gap: 16px;
  height: 100%;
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

.consult-layout {
  display: grid;
  grid-template-columns: 320px 1fr;
  gap: 14px;
  flex: 1;
  min-height: 0;
}
.task-panel,
.chat-panel {
  border-radius: 10px;
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.task-panel :deep(.el-card__body),
.chat-panel :deep(.el-card__body) {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.panel-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-weight: 700;
}

.task-search {
  margin-bottom: 10px;
  flex-shrink: 0;
}
.task-list {
  overflow-y: auto;
  flex: 1;
}
.task-hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  padding: 4px 2px;
  line-height: 1.5;
}
.task-item {
  padding: 10px 12px;
  border-radius: 8px;
  cursor: pointer;
  border: 1px solid transparent;
  margin-bottom: 6px;
  transition: background 0.15s, border-color 0.15s;
}
.task-item:hover {
  background: var(--el-fill-color-light);
}
.task-item.active {
  background: var(--el-color-primary-light-9);
  border-color: var(--el-color-primary-light-5);
}
.task-title {
  font-weight: 600;
  font-size: 13px;
  margin-bottom: 4px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.task-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.task-target {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
}
.task-round {
  white-space: nowrap;
}

.chat-body {
  flex: 1;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 4px 2px;
}
.chat-empty {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.chat-msg {
  display: flex;
  gap: 8px;
  align-items: flex-start;
}
.chat-msg.user {
  flex-direction: row-reverse;
}
.msg-avatar {
  width: 28px;
  height: 28px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--el-color-primary-light-8);
  color: var(--el-color-primary);
  flex-shrink: 0;
}
.chat-msg.user .msg-avatar {
  background: var(--el-fill-color);
  color: var(--el-text-color-secondary);
}
.msg-bubble {
  max-width: 78%;
  padding: 9px 12px;
  border-radius: 10px;
  background: var(--el-fill-color-light);
  font-size: 13px;
  line-height: 1.6;
}
.chat-msg.user .msg-bubble {
  background: var(--el-color-primary-light-9);
}
.msg-text {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-family: inherit;
}
.msg-md {
  line-height: 1.7;
  word-break: break-word;
}
.msg-md :deep(p) { margin: 6px 0; }
.msg-md :deep(h1), .msg-md :deep(h2), .msg-md :deep(h3) {
  margin: 10px 0 6px;
  font-size: 1.05em;
}
.msg-md :deep(code) {
  background: var(--el-fill-color-dark);
  padding: 1px 5px;
  border-radius: 4px;
  font-family: 'Cascadia Code', Consolas, monospace;
  font-size: 12px;
}
.msg-md :deep(pre) {
  background: var(--el-fill-color-dark);
  padding: 8px 10px;
  border-radius: 6px;
  overflow-x: auto;
}
.msg-md :deep(pre code) {
  background: none;
  padding: 0;
}
.msg-md :deep(ul), .msg-md :deep(ol) {
  padding-left: 20px;
  margin: 6px 0;
}
.msg-md :deep(table) {
  border-collapse: collapse;
  margin: 8px 0;
}
.msg-md :deep(td), .msg-md :deep(th) {
  border: 1px solid var(--el-border-color);
  padding: 4px 8px;
  font-size: 12px;
}
.msg-md :deep(a) {
  color: var(--el-color-primary);
}
.msg-typing {
  color: var(--el-text-color-secondary);
  font-size: 12px;
  margin-top: 4px;
}

.chat-input-row {
  display: flex;
  gap: 8px;
  padding-top: 12px;
  border-top: 1px solid var(--el-border-color-lighter);
}
.chat-input-row .el-button {
  align-self: flex-end;
}
.mono {
  font-family: 'Cascadia Code', Consolas, monospace;
}
</style>
