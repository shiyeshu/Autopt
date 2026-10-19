import assert from 'node:assert/strict'
import test from 'node:test'
import { simpleTerminalRows } from './terminalParser.js'

test('simple terminal keeps progress and conclusions without tool payloads or private process', () => {
  const rows = [
    { id: 1, role: 'thought', text: 'internal detail' },
    { id: 2, role: 'tool', content: 'MAIN 调用工具 [http_request] 参数: {"headers":{"Authorization":"secret"}}' },
    { id: 3, role: 'result', content: '工具 [http_request] 结果: massive raw body' },
    { id: 4, role: 'reply', mdBody: '{"decision":"continue","reason":"首页已检查，继续验证业务入口","evidence_ids":["evt_aaa"]}' },
    { id: 5, role: 'plain', content: '[SHADOW] 审查完成：rev_abcdef，3 条建议，结论：queue' },
    { id: 6, role: 'error', content: '网络请求失败，请检查代理' },
    { id: 7, role: 'result', content: 'Continuous unit 1 完成: continue' },
    { id: 8, role: 'result', content: '报告已生成；报告阶段不消耗测试单元' },
  ]
  const original = JSON.stringify(rows)
  const output = simpleTerminalRows(rows)
  assert.equal(JSON.stringify(rows), original)
  const text = output.map(row => row.content).join('\n')
  assert.match(text, /正在请求目标并检查响应/)
  assert.match(text, /首页已检查/)
  assert.match(text, /后台审查已完成，3 条建议/)
  assert.match(text, /网络请求失败/)
  assert.match(text, /测试单元 1 完成/)
  assert.match(text, /报告已更新/)
  assert.doesNotMatch(text, /secret|massive|internal|evidence_ids|rev_|decision|continue/)
})

test('partial structured replies stay hidden until a readable conclusion is available', () => {
  assert.deepEqual(simpleTerminalRows([{ id: 1, role: 'reply', mdBody: '{"decision":"con' }]), [])
  const output = simpleTerminalRows([{ id: 2, role: 'reply', mdBody: '正在检查登录入口。\n```json\n{"decision": "continue"}\n```' }])
  assert.equal(output[0].content, '正在检查登录入口。')
})
