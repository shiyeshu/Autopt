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
      const m = line.match(/💬\s*[^:]+?\s*(?:最终)?返回:\s*([\s\S]*)/)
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

const SIMPLE_ACTIONS = {
  http_request: '正在请求目标并检查响应',
  read_artifact: '正在读取已保存的测试证据',
  analyze_artifact: '正在分析测试证据',
  tool_schema: '正在确认工具用法',
  run_catalog_tool: '正在执行测试工具',
  execution_tool: '正在执行测试脚本',
  file_read_tool: '正在读取文件',
}

function brief(text) {
  const clean = String(text || '').replace(/```[\s\S]*?(?:```|$)/g, '')
    .replace(/rev_[a-f0-9]+/g, '').replace(/evt_[a-f0-9]+/g, '')
    .replace(/[*`#]/g, '').replace(/\s+/g, ' ').trim()
  return clean.length > 280 ? clean.slice(0, 280) + '…' : clean
}

// Project existing log rows without losing the detailed stream on mode changes.
export function simpleTerminalRows(rows) {
  const output = []
  for (const row of rows) {
    let content = row.content || ''
    let role = row.role
    let prefix = ''
    if (role === 'thought' || role === 'exec') continue
    if (role === 'reply') {
      const text = (row.mdBody || '').trim()
      if (/^(?:```(?:json)?\s*)?\{/.test(text)) {
        try {
          const decision = JSON.parse(text.replace(/^```(?:json)?\s*/, '').replace(/```\s*$/, ''))
          content = decision.reason || decision.summary || ''
        } catch (_) { continue }
      } else {
        content = text.replace(/\{\s*"decision"[\s\S]*$/, '')
      }
      role = 'agent'
      prefix = '主线'
    } else if (role === 'tool') {
      const name = content.match(/调用工具 \[([^\]]+)\]/)?.[1]
      if (name === 'complete_unit') continue
      content = SIMPLE_ACTIONS[name] || '正在执行任务动作'
      role = 'agent'
      prefix = '动作'
    } else if (role === 'error' || /^\[WARN\]/.test(content)) {
      prefix = '异常'
      role = 'error'
    } else if (/^\[USER\]/.test(content)) {
      content = content.replace(/^\[USER\]\s*/, '')
      prefix = '人工指令'
      role = 'result'
    } else if (/^\[MAIN\]/.test(content)) {
      if (!/单元结论|下一步|失败|未通过|不扣/.test(content)) continue
      content = content.replace(/^\[MAIN\]\s*/, '')
      if (content.includes('输出未通过 JSON 校验')) content = '本次回复格式不规范，原文已保留'
      prefix = '主线'
      role = 'agent'
    } else if (/^\[SHADOW\]/.test(content)) {
      if (/已排队|审查开始|开始审查/.test(content)) content = '后台审查正在进行'
      else if (/审查完成/.test(content)) content = '后台审查已完成' + (content.match(/，(\d+) 条建议/) ? `，${content.match(/，(\d+) 条建议/)[1]} 条建议` : '')
      else if (/失败|过期/.test(content)) content = /失败/.test(content) ? '后台审查失败，详情见异步审查' : '后台审查快照已过期'
      else continue
      prefix = '审查'
      role = 'result'
    } else if (/Continuous unit \d+/.test(content)) {
      content = content.replace(/Continuous unit (\d+(?:\/\d+)?)/, '测试单元 $1').replace(/完成: \w+/, '完成')
      prefix = '进度'
      role = 'result'
    } else if (/报告.*(?:生成|失败)|任务启动|任务完成|任务失败|任务已停止/.test(content)) {
      content = /报告已生成/.test(content) ? '报告已更新，可在报告中心查看' : content
      prefix = '任务'
    } else if (role === 'agent') {
      if (/正在调用模型 API/.test(content)) continue
      content = content.replace(/MAIN 已接管任务，开始分析.*/, '正在分析目标并规划测试')
      prefix = '主线'
    } else continue
    content = brief(content)
    if (!content) continue
    const previous = output.at(-1)
    if (previous?.content === content && previous.prefix === prefix) continue
    output.push({ id: row.id, role, prefix, content })
  }
  return output
}
