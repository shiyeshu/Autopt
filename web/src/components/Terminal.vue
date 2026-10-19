<template>
  <div class="terminal-root">
    <div class="terminal-toolbar">
      <el-button v-if="!atBottom" size="small" :icon="Bottom" @click="followLatest">回到最新</el-button>
      <el-radio-group v-model="displayMode" size="small" aria-label="终端显示模式">
        <el-radio-button value="simple">简约</el-radio-button>
        <el-radio-button value="detailed">详细</el-radio-button>
      </el-radio-group>
    </div>
    <!-- 滚动区（默认为空；挂载时跳过历史日志，只显示之后的新日志） -->
    <div ref="scrollRef" class="terminal-scroll" @scroll="onScroll">
      <div class="terminal-body" ref="bodyRef">
        <div
          v-for="row in visibleRows"
          :key="row.id"
          class="term-row"
          :class="{ 'reply-row': row.role === 'reply', 'exec-row': row.role === 'exec' }"
        >
          <template v-if="row.role === 'reply'">
            <span class="term-prefix" :style="{ color: rowColor('reply') }">[REPLY]</span>
            <span
              class="md-body"
              :style="{ color: rowColor('reply') }"
              v-html="row.mdHtml"
            ></span>
            <span v-if="row.typing" class="typewriter-caret"></span>
          </template>
          <template v-else-if="row.role === 'thought'">
            <span class="term-prefix" :style="{ color: rowColor('thought') }">[THOUGHT]</span>
            <span
              v-if="row.collapsed"
              class="thought-toggle"
              :style="{ color: rowColor('thought') }"
              @click="row.collapsed = false"
              :title="'点击展开思考（' + row.text.length + '字）'"
            >💭 思考已折叠 · {{ row.text.length }} 字 · 点击展开</span>
            <template v-else>
              <span class="term-content thought-toggle" :style="contentStyle('thought')" @click="row.collapsed = true">
                {{ row.text }}
              </span>
              <span v-if="row.typing" class="typewriter-caret"></span>
            </template>
          </template>
          <template v-else>
            <span v-if="row.prefix" class="term-prefix" :style="{ color: rowColor(row.role) }">
              {{ row.prefix }}
            </span>
            <span class="term-content" :style="contentStyle(row.role)">{{ row.content }}</span>
          </template>
        </div>
      </div>
    </div>

    <!-- 状态栏 -->
    <div class="terminal-statusbar">
      <span>{{ visibleRows.length }} 条</span>
      <span
        v-if="displayMode === 'detailed'"
        class="thought-toggle-btn"
        :title="thoughtCollapsed ? '点击展开全部思考' : '点击折叠全部思考'"
        @click="toggleThoughtCollapsed"
      >💭 {{ thoughtCollapsed ? '思考已折叠' : '思考展开中' }}</span>
      <span class="flex-spacer"></span>
      <span v-if="streamError" class="err">{{ streamError }}</span>
      <span v-else-if="degraded" class="warn">● 降级轮询 ({{ (props.pollIntervalMs / 1000).toFixed(1) }}s)</span>
      <span v-else-if="reconnecting" class="warn">● 重连中...</span>
      <span v-else-if="connected" class="ok">● 实时推送 (WebSocket)</span>
      <span v-else class="muted">○ 连接中...</span>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, toRef, watch, nextTick, onBeforeUnmount } from 'vue'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import { Bottom } from '@element-plus/icons-vue'
import { missionApi } from '../api'
import { useTerminalSocket } from '../composables/useTerminalSocket'
import {
  parseLine,
  stripReplyPrefix,
  stripMdHeadings,
  decodeLineBreaks,
  ROLE_COLORS,
  simpleTerminalRows,
} from '../utils/terminalParser'

const props = defineProps({
  pollIntervalMs: { type: Number, default: 2000 },
  paused: { type: Boolean, default: false },
  maxRows: { type: Number, default: 1000 },
  taskId: { type: Number, default: null }, // 多任务: 订阅指定任务的日志流
})

const emit = defineEmits(['mission'])

const AUTO_SCROLL_THRESHOLD = 24

const scrollRef = ref(null)
const bodyRef = ref(null)
const rows = ref([])
const displayMode = ref(localStorage.getItem('autopt-terminal-mode') === 'detailed' ? 'detailed' : 'simple')
const visibleRows = computed(() => displayMode.value === 'detailed' ? rows.value : simpleTerminalRows(rows.value))
watch(displayMode, value => {
  localStorage.setItem('autopt-terminal-mode', value)
  scheduleScroll()
})
const streamError = ref('')
const atBottom = ref(true)
const currentReply = ref(null)
const currentThought = ref(null)
const thoughtCollapsed = ref(true) // 思考默认折叠：单行快速浏览，点击展开恢复查看
let idSeq = 0

function toggleThoughtCollapsed() {
  thoughtCollapsed.value = !thoughtCollapsed.value
  for (const r of rows.value) {
    if (r.role === 'thought') r.collapsed = thoughtCollapsed.value
  }
}

function rowColor(role) {
  return ROLE_COLORS[role] || ROLE_COLORS.plain
}

function contentStyle(role) {
  const base = { color: rowColor(role) }
  if (role === 'thought') {
    base.fontStyle = 'italic'
  }
  if (role === 'exec') {
    base.background = 'var(--term-exec-bg)'
    base.padding = '2px 8px'
    base.borderRadius = '4px'
    base.border = '1px solid var(--term-exec-border)'
    base.display = 'inline-block'
  }
  return base
}

function renderMarkdown(text) {
  try {
    const raw = marked.parse(text, { gfm: true, breaks: false })
    return DOMPurify.sanitize(raw)
  } catch (e) {
    return DOMPurify.sanitize(text)
  }
}

function trimRows() {
  while (rows.value.length > props.maxRows) {
    const oldest = rows.value.shift()
    if (currentReply.value === oldest) currentReply.value = null
    if (currentThought.value === oldest) currentThought.value = null
  }
}

// 与 gui_app.ColoredLogDisplay.push 一致的组装逻辑
function pushLine(line) {
  const parsed = parseLine(line)
  if (!parsed) return

  // THOUGHT 组装（与 REPLY 相同：连续流式分段拼成一条）
  if (parsed.prefix === '[THOUGHT]') {
    // 若正在组装 REPLY，先关闭它
    if (currentReply.value) {
      currentReply.value.typing = false
      currentReply.value = null
    }
    let piece = decodeLineBreaks(parsed.content)
    piece = stripMdHeadings(piece)
    if (!piece) return

    const cur = currentThought.value
    if (cur) {
      const prev = cur.text
      if (prev.endsWith('\n') || piece.startsWith('\n')) {
        cur.text = prev + piece
      } else {
        cur.text = prev ? prev + ' ' + piece : piece
      }
      cur.typing = true
      scheduleScroll()
      return
    }
    const row = {
      id: ++idSeq,
      prefix: '[THOUGHT]',
      role: 'thought',
      text: piece,
      typing: true,
      collapsed: thoughtCollapsed.value,
    }
    rows.value.push(row)
    currentThought.value = row
    trimRows()
    scheduleScroll()
    return
  }

  if (parsed.prefix === '[REPLY]') {
    // 若正在组装 THOUGHT，先关闭它
    if (currentThought.value) {
      currentThought.value.typing = false
      currentThought.value = null
    }
    // 解码换行标记 + 剥离前缀与标题语法（打字机式追加）
    let piece = stripReplyPrefix(parsed.content)
    piece = decodeLineBreaks(piece)
    piece = stripMdHeadings(piece)
    if (!piece) return

    const cur = currentReply.value
    if (cur) {
      const prev = cur.mdBody
      if (prev.endsWith('\n') || piece.startsWith('\n')) {
        cur.mdBody = prev + piece
      } else {
        cur.mdBody = prev ? prev + ' ' + piece : piece
      }
      cur.mdHtml = renderMarkdown(cur.mdBody)
      cur.typing = true
      scheduleScroll()
      return
    }
    const row = {
      id: ++idSeq,
      prefix: '[REPLY]',
      role: 'reply',
      mdBody: piece,
      mdHtml: renderMarkdown(piece),
      typing: true,
    }
    rows.value.push(row)
    currentReply.value = row
    trimRows()
    scheduleScroll()
    return
  }

  // 非 THOUGHT/REPLY 行：关闭当前组装
  if (currentReply.value) {
    currentReply.value.typing = false
    currentReply.value = null
  }
  if (currentThought.value) {
    currentThought.value.typing = false
    currentThought.value = null
  }
  const content = decodeLineBreaks(parsed.content)
  rows.value.push({
    id: ++idSeq,
    prefix: parsed.prefix,
    role: parsed.role,
    content,
  })
  trimRows()
  scheduleScroll()
}

let previousScrollTop = 0

function onScroll() {
  const el = scrollRef.value
  if (!el) return
  const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight <= AUTO_SCROLL_THRESHOLD
  // Added rows and toolbar resizing can emit scroll events without user movement.
  if (!atBottom.value || el.scrollTop < previousScrollTop - 1 || nearBottom) {
    atBottom.value = nearBottom
  }
  previousScrollTop = el.scrollTop
}

function followLatest() {
  atBottom.value = true
  scheduleScroll()
}

// 滚动合并（性能优化: 连续日志行时用 RAF 合并滚动，避免逐行 nextTick 导致卡顿）
let scrollRaf = null

async function scheduleScroll() {
  if (scrollRaf) return
  scrollRaf = requestAnimationFrame(async () => {
    scrollRaf = null
    await nextTick()
    const el = scrollRef.value
    if (!el || !atBottom.value) return
    el.scrollTop = el.scrollHeight
    previousScrollTop = el.scrollTop
  })
}

// 仅清空已显示的行（不重置连接/游标：任务运行中清屏后继续接收新日志）
function clear() {
  rows.value = []
  currentReply.value = null
  currentThought.value = null
  atBottom.value = true
  previousScrollTop = 0
}

// ---------- 方案D: WebSocket 实时接收（带降级轮询） ----------
const pausedBuffer = []

function handleLog(msg) {
  if (props.paused) {
    // 暂停期间缓冲行，恢复后一次性渲染（保持"暂停期间内容不丢"的语义）
    pausedBuffer.push(msg.text)
    if (pausedBuffer.length > 5000) pausedBuffer.shift()
    return
  }
  pushLine(msg.text)
}

function handleMission(msg) {
  if (msg.type_reset) {
    clear()
  }
  emit('mission', msg)
}

// resync：缺口滚出内存缓冲 → 用文件轮询拉一次全量补齐
async function handleResync() {
  try {
    const res = await missionApi.pollLogs(0, 0, 0, props.taskId)
    if (res.data.content) {
      const lines = String(res.data.content).split('\n')
      for (const line of lines) {
        pushLine(line)
      }
    }
    if (res.data.mission) emit('mission', res.data.mission)
  } catch (e) {
    streamError.value = e?.message || '补齐失败'
  }
}

// 切换任务时清空终端（新订阅从当前开始）
watch(
  () => props.taskId,
  () => {
    clear()
    streamError.value = ''
  }
)

const { connected, reconnecting, degraded } = useTerminalSocket({
  taskId: toRef(props, 'taskId'),
  onLog: handleLog,
  onMission: handleMission,
  onResync: handleResync,
})

watch(
  () => props.paused,
  (val) => {
    if (!val && pausedBuffer.length) {
      const lines = pausedBuffer.splice(0)
      for (const line of lines) {
        pushLine(line)
      }
    }
  }
)

onBeforeUnmount(() => {
  if (scrollRaf) cancelAnimationFrame(scrollRaf)
})

defineExpose({ clear })
</script>

<style scoped>
.terminal-root {
  display: flex;
  flex-direction: column;
  height: 100%;
  flex: 1;
  min-height: 0;
  background: var(--term-bg);
  border-radius: 10px;
  overflow: hidden;
  font-family: 'JetBrains Mono', 'Cascadia Code', Consolas, 'Courier New', monospace;
  transition: background 0.2s;
}

/* 滚动区 */
.terminal-toolbar {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 6px 12px;
  border-bottom: 1px solid var(--term-border);
  flex-shrink: 0;
}
.terminal-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 12px 16px;
}
.terminal-scroll::-webkit-scrollbar {
  width: 8px;
}
.terminal-scroll::-webkit-scrollbar-track {
  background: transparent;
}
.terminal-scroll::-webkit-scrollbar-thumb {
  background: var(--term-scrollbar);
  border-radius: 4px;
}
.terminal-scroll::-webkit-scrollbar-thumb:hover {
  background: var(--term-scrollbar-hover);
}

.terminal-body {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

/* 行 */
.term-row {
  font-size: 13px;
  line-height: 1.55;
  word-break: break-word;
  white-space: pre-wrap;
  color: var(--term-text);
  animation: rowFadeIn 0.22s ease-out;
}
@keyframes rowFadeIn {
  from { opacity: 0; transform: translateY(4px); }
  to { opacity: 1; transform: translateY(0); }
}

.term-prefix {
  font-weight: 700;
  margin-right: 6px;
  opacity: 0.92;
  letter-spacing: 0.02em;
}
.term-content {
  white-space: pre-wrap;
}

/* 思考折叠：默认单行摘要，点击展开/收起 */
.thought-toggle {
  cursor: pointer;
  user-select: none;
  border-radius: 4px;
  transition: background 0.15s;
  padding: 0 1px;
}
.thought-toggle:hover {
  background: var(--term-thought-hover, rgba(128, 128, 128, 0.12));
}
.thought-toggle-btn {
  cursor: pointer;
  user-select: none;
  font-size: 11px;
  color: var(--term-faint);
  padding: 1px 6px;
  border: 1px solid var(--term-border);
  border-radius: 8px;
}
.thought-toggle-btn:hover {
  color: var(--term-text);
  border-color: var(--term-scrollbar-hover);
}

/* REPLY 行 Markdown 渲染 */
.reply-row {
  padding: 4px 0;
}
.md-body {
  line-height: 1.7;
  font-size: 13px;
}
.md-body :deep(p) { margin: 4px 0; }
.md-body :deep(code) {
  background: var(--term-md-code-bg);
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 0.9em;
  color: var(--term-md-code-color);
}
.md-body :deep(pre) {
  background: var(--term-md-pre-bg);
  border: 1px solid var(--term-md-pre-border);
  padding: 8px 12px;
  border-radius: 6px;
  overflow-x: auto;
  margin: 6px 0;
}
.md-body :deep(pre code) {
  background: transparent;
  padding: 0;
  color: var(--term-text);
}
.md-body :deep(table) {
  border-collapse: collapse;
  margin: 6px 0;
}
.md-body :deep(th), .md-body :deep(td) {
  border: 1px solid var(--term-md-table-border);
  padding: 4px 8px;
}
.md-body :deep(a) { color: var(--term-md-link); }
.md-body :deep(ul), .md-body :deep(ol) {
  margin: 4px 0;
  padding-left: 20px;
}
.md-body :deep(blockquote) {
  border-left: 3px solid var(--term-md-table-border);
  margin: 4px 0;
  padding-left: 8px;
  color: var(--term-md-blockquote);
}
.md-body :deep(h1), .md-body :deep(h2), .md-body :deep(h3),
.md-body :deep(h4), .md-body :deep(h5), .md-body :deep(h6) {
  font-size: 1em;
  margin: 6px 0 4px;
  color: var(--term-md-heading);
}

/* 打字机光标 */
.typewriter-caret::after {
  content: '|';
  margin-left: 2px;
  animation: caretBlink 0.9s infinite;
  color: var(--term-reply);
}

/* EXEC 行（命令执行，浅/深灰底） */
.exec-row {
  margin: 2px 0;
}

/* 状态栏 */
.terminal-statusbar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 5px 14px;
  background: var(--term-statusbar-bg);
  border-top: 1px solid var(--term-border);
  font-size: 11px;
  color: var(--term-faint);
  flex-shrink: 0;
}
.flex-spacer { flex: 1; }
.ok { color: var(--term-ok); }
.err { color: var(--term-err); }
.warn { color: var(--term-tool); }
.muted { color: var(--term-faint); }

@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.3; }
}
@keyframes caretBlink {
  0%, 100% { opacity: 1; }
  50% { opacity: 0; }
}
</style>
