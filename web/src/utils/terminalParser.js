// utils/terminalParser.js
// 移植自 gui_app.py 的 LogPollingManager：ANSI 清理、调试行过滤、
// 前缀识别与角色着色规则（任务界面逻辑保持不变）。

const ANSI_RE = /\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])/g
const BOX_CHARS = ['│', '┌', '┐', '└', '┘', '─', '┤', '├', '┴', '┬']

// 角色 → 颜色（CSS 变量，随主题切换亮/暗变体；语义与原 NiceGUI 一致）
export const ROLE_COLORS = {
  agent: 'var(--term-agent)', // 绿
  thought: 'var(--term-thought)', // 紫（斜体）
  tool: 'var(--term-tool)', // 橙
  result: 'var(--term-result)', // 青
  reply: 'var(--term-reply)', // 蓝（REPLY 用 Markdown 渲染）
  error: 'var(--term-error)', // 红
  exec: 'var(--term-exec)', // 深灰底
  plain: 'var(--term-plain)', // 灰
}

export function cleanAnsi(text) {
  let t = String(text).replace(ANSI_RE, '')
  for (const ch of BOX_CHARS) {
    t = t.split(ch).join('')
  }
  return t.trim()
}

const DEBUG_KEYWORDS = [
  '[SYSTEM TOOL]',
  '[DEBUG]',
  'SYSTEM TOOL:',
  'DEBUG:',
  '完整内容：',
]

export function shouldFilterLine(msg) {
  if (!msg) return true
  if (DEBUG_KEYWORDS.some((k) => msg.includes(k))) return true
  if (msg.includes('文件读取成功') && msg.includes('文件大小:')) return true
  if (msg.includes('工具 [file_read_tool] 执行结果:') && msg.includes('文件读取成功')) return true
  return false
}

function sliceAfter(text, marker) {
  const idx = text.indexOf(marker)
  if (idx < 0) return ''
  return text.slice(idx + marker.length).trim()
}

// 解析单行日志 → { prefix, role, content } | null（与 Python 版逻辑一致）
export function parseLine(line) {
  if (!line || !line.trim()) return null
  const clean = cleanAnsi(line)
  if (!clean) return null
  if (shouldFilterLine(clean)) return null

  let prefix = ''
  let role = 'plain'
  let content = clean

  if (clean.includes('[AGENT]')) {
    prefix = '[AGENT]'
    role = 'agent'
    content = sliceAfter(clean, '[AGENT]')
  } else if (clean.includes('[THOUGHT]')) {
    prefix = '[THOUGHT]'
    role = 'thought'
    content = sliceAfter(clean, '[THOUGHT]')
  } else if (clean.includes('[REPLY]')) {
    prefix = '[REPLY]'
    role = 'reply'
    content = sliceAfter(clean, '[REPLY]')
  } else if (clean.includes('[TOOL]')) {
    prefix = '[TOOL]'
    role = 'tool'
    content = sliceAfter(clean, '[TOOL]')
  } else if (clean.includes('[RESULT]')) {
    prefix = '[RESULT]'
    role = 'result'
    content = sliceAfter(clean, '[RESULT]')
  } else if (clean.includes('[ERROR]')) {
    prefix = '[ERROR]'
    role = 'error'
    content = sliceAfter(clean, '[ERROR]')
  } else if (clean.includes('Thought:')) {
    prefix = '[THOUGHT]'
    role = 'thought'
    content = clean.replace('Thought:', '', 1).trim()
  } else if (clean.includes('CMD:')) {
    prefix = '[EXEC]'
    role = 'exec'
    content = clean.replace('CMD:', '', 1).trim()
  } else if (clean.includes('Error:') || clean.includes('ERROR:')) {
    prefix = '[ERROR]'
    role = 'error'
    content = clean.replace('Error:', '').replace('ERROR:', '').trim()
  }

  if (!content) return null
  return { prefix, role, content }
}

// REPLY 行剥离 '💬 角色名 返回:' 前缀（流式分段每段都带）
export function stripReplyPrefix(content) {
  return content
    .split('\n')
    .map((line) => {
      const m = line.match(/💬\s*[\u4e00-\u9fff]+\s*返回:\s*([\s\S]*)/)
      return m ? m[1] : line
    })
    .join('\n')
    .trim()
}

// 剥离 Markdown 标题语法（#/##/###），避免终端显示大字标题
export function stripMdHeadings(text) {
  return text
    .split('\n')
    .map((line) => line.replace(/^#{1,6}\s+/, ''))
    .join('\n')
}

export function decodeLineBreaks(text) {
  return String(text).replace(/⏎/g, '\n')
}
