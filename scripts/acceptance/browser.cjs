/* Real browser + real API + local OpenAI-protocol fixture + target subprocess. */
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const net = require('node:net');
const { spawn, spawnSync } = require('node:child_process');
const root = path.resolve(__dirname, '..', '..');
const { chromium } = require(path.join(root, 'web', 'node_modules', 'playwright-core'));
const output = path.join(root, 'data', 'acceptance', 'browser-' + Date.now());
fs.mkdirSync(output, { recursive: true });
const python = process.env.AUTOPT_TEST_PYTHON || path.join(root, 'venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

async function main() {
  let backend, browser, fixture;
  let releaseFirstModel, heldFirstModel = false, humanInstructionObserved = false, initialInstructionObserved = false;
  const firstModelGate = new Promise(resolve => { releaseFirstModel = resolve; });
    const errors = [], targetCalls = [], targetHosts = [];
  try {
    fixture = http.createServer(async (req, res) => {
      if (req.method === 'POST' && req.url === '/v1/chat/completions') {
        await delay(250);
        let content = ''; for await (const part of req) content += part;
        const input = JSON.parse(content);
        if (String(input.messages[0]?.content).includes('AUTOPT_SCOPE_INTERPRETER')) {
          const specification = JSON.parse(input.messages.at(-1).content);
          const instruction = specification.instruction;
          const targets = [...new Set(instruction.match(/https?:\/\/(?:127\.0\.0\.1|localhost):\d+\//g) || [])];
          const value = { targets, excluded_hosts: [], expansion: instruction.includes('仅限') ? 'exact' : 'domain_family', replace_scope: instruction.includes('仅限'), changes_scope: true };
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ id: 'scope-fixture', object: 'chat.completion', created: 1, model: 'local-fixture', choices: [{ index: 0, message: { role: 'assistant', content: JSON.stringify(value) }, finish_reason: 'stop' }], usage: { prompt_tokens: 10, completion_tokens: 10, total_tokens: 20 } }));
          return;
        }
        if (input.messages.some(message => message.role === 'user' && String(message.content).includes('新任务验收：只读检查首页和注册校验，不提交数据'))) initialInstructionObserved = true;
        if (!heldFirstModel && input.tools?.some(tool => tool.function.name === 'http_request')) {
          heldFirstModel = true;
          await firstModelGate;
        }
        if (input.messages.some(message => message.role === 'user' && String(message.content).includes('人工插话验收：仅检查公开入口'))) humanInstructionObserved = true;
        const last = input.messages.at(-1);
        let message, finish;
        if (last.role === 'tool') {
          const result = JSON.parse(last.content);
          message = { role: 'assistant', content: JSON.stringify({ decision: 'report', reason: '本地目标已请求，公开注册不构成已验证漏洞',
            hypothesis_updates: [{ id: 'homepage', claim: '首页可访问', status: 'supported', evidence_ids: [result.event_id] }],
            findings: [{ id: 'register', title: '可批量注册', status: 'confirmed', severity: 'high', evidence_ids: [result.event_id], verification: { kind: 'registration_endpoint' } }] }) };
          finish = 'stop';
        } else {
          const urls = input.messages.some(message => String(message.content).includes(aliasURL)) ? [targetURL, aliasURL] : [targetURL];
          message = { role: 'assistant', content: '', tool_calls: urls.map((url, index) => ({ id: `fixture_http_${input.messages.length}_${index}`, type: 'function', function: { name: 'http_request', arguments: JSON.stringify({ url }) } })) };
          finish = 'tool_calls';
        }
        const base = { id: 'chatcmpl-autopt-fixture', created: 1, model: 'local-fixture' };
        if (input.stream) {
          res.writeHead(200, { 'Content-Type': 'text/event-stream' });
          const delta = { ...message };
          if (delta.tool_calls) delta.tool_calls = delta.tool_calls.map((call, index) => ({ ...call, index }));
          res.write('data: ' + JSON.stringify({ ...base, object: 'chat.completion.chunk', choices: [{ index: 0, delta, finish_reason: null }] }) + '\n\n');
          res.write('data: ' + JSON.stringify({ ...base, object: 'chat.completion.chunk', choices: [{ index: 0, delta: {}, finish_reason: finish }] }) + '\n\n');
          res.write('data: ' + JSON.stringify({ ...base, object: 'chat.completion.chunk', choices: [], usage: { prompt_tokens: 10, completion_tokens: 10, total_tokens: 20 } }) + '\n\n');
          res.end('data: [DONE]\n\n');
        } else {
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ...base, object: 'chat.completion', choices: [{ index: 0, message, finish_reason: finish }], usage: { prompt_tokens: 10, completion_tokens: 10, total_tokens: 20 } }));
        }
        return;
      }
      targetCalls.push(req.url);
      targetHosts.push(req.headers.host);
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
      res.end('<html><title>Local release fixture</title><a href="/merchant/register">注册</a><input name="sms_code" required></html>');
    });
    await new Promise(resolve => fixture.listen(0, '127.0.0.1', resolve));
    const targetURL = `http://127.0.0.1:${fixture.address().port}/`;
    const aliasURL = `http://localhost:${fixture.address().port}/`;
    const socket = net.createServer();
    await new Promise(resolve => socket.listen(0, '127.0.0.1', resolve));
    const port = socket.address().port;
    await new Promise(resolve => socket.close(resolve));
    const env = { ...process.env, AUTOPT_DB_PATH: path.join(output, 'browser.db'), AUTOPT_INITIAL_ADMIN_PASSWORD: 'browser-fixture-password',
      OPENAI_API_KEY: 'offline-browser-fixture', OPENAI_BASE_URL: targetURL + 'v1', OPENAI_MODEL: 'local-fixture',
      AUTOPT_REPORTS_DIR: path.join(output, 'reports'), PYTHONIOENCODING: 'utf-8' };
    const seed = spawnSync(python, ['-c', "import os,database as d; [d.set_setting(k,os.environ[k]) for k in ('OPENAI_API_KEY','OPENAI_BASE_URL','OPENAI_MODEL')]; d.set_setting('TOOLS_ROOT_DIR',os.path.join(os.getcwd(),'aptools'))"], { cwd: root, env, encoding: 'utf8', windowsHide: true });
    if (seed.status !== 0) throw new Error('fixture DB initialization failed: ' + seed.stderr);
    const log = fs.openSync(path.join(output, 'server.log'), 'w');
    backend = spawn(python, ['-m', 'uvicorn', 'server:app', '--host', '127.0.0.1', '--port', String(port)], { cwd: root, env, windowsHide: true, stdio: ['ignore', log, log] });
    const baseURL = `http://127.0.0.1:${port}`;
    for (let attempt = 0; attempt < 60; attempt++) {
      try { if ((await fetch(baseURL + '/api/health')).ok) break; } catch (_) { }
      if (backend.exitCode !== null) throw new Error('backend exited during startup');
      if (attempt === 59) throw new Error('backend startup timeout');
      await delay(500);
    }
    const candidates = [process.env.AUTOPT_BROWSER_PATH,
      'C:/Program Files/Google/Chrome/Application/chrome.exe',
      'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
      '/usr/bin/chromium', '/usr/bin/google-chrome'].filter(Boolean);
    const executablePath = candidates.find(candidate => fs.existsSync(candidate));
    if (!executablePath) throw new Error('Set AUTOPT_BROWSER_PATH to installed Chromium/Chrome/Edge');
    browser = await chromium.launch({ headless: true, executablePath });
    const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
    await context.addInitScript(() => {
      const NativeWebSocket = window.WebSocket;
      window.__acceptanceSockets = [];
      window.WebSocket = class extends NativeWebSocket {
        constructor(...args) { super(...args); window.__acceptanceSockets.push(this); }
      };
    });
    const page = await context.newPage();
    const socketUrls = [];
    page.on('websocket', socket => socketUrls.push(socket.url()));
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(baseURL + '/mission');
    await page.getByPlaceholder('用户名').fill('admin');
    await page.getByPlaceholder('密码', { exact: true }).fill('browser-fixture-password');
    await page.getByRole('button', { name: '登 录', exact: true }).click();
    await page.getByRole('textbox', { name: '自然语言任务', exact: true }).waitFor();
    await page.getByText('多目标', { exact: true }).click();
    if (await page.getByText('谏言上限(次)', { exact: true }).isVisible()) throw new Error('legacy debate field visible in continuous mode');
    await page.getByRole('textbox', { name: '任务目标列表', exact: true }).fill(targetURL + '\n' + aliasURL);
    await page.getByRole('textbox', { name: '新任务指令', exact: true }).fill('新任务验收：只读检查首页和注册校验，不提交数据');
    await page.locator('.el-form-item').filter({ hasText: '测试单元上限' }).getByRole('spinbutton').fill('1');
    const startResponse = page.waitForResponse(response => response.url().endsWith('/api/mission/start') && response.request().method() === 'POST');
    await page.getByRole('button', { name: 'START', exact: true }).click();
    const start = await startResponse;
    const created = await start.json();
    if (created.effective_config?.budgets?.tokens != null || created.effective_config?.budgets?.preparation_calls != null || created.effective_config?.budgets?.wall_seconds != null) throw new Error('UI added an implicit resource limit');
    if (!start.ok() || created.engine !== 'continuous') throw new Error('UI did not create continuous task: ' + JSON.stringify(created));
    const token = await page.evaluate(() => localStorage.getItem('autopt-token'));
    async function api(url, options = {}) {
      const response = await fetch(baseURL + url, { ...options, headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' } });
      if (!response.ok) throw new Error(url + ': ' + response.status);
      return response.json();
    }
    await page.getByRole('textbox', { name: '人工任务指令', exact: true }).fill(`人工插话验收：仅检查公开入口，不提交数据；范围仅限 ${targetURL} 和 ${aliasURL}`);
    const inputResponse = page.waitForResponse(response => response.url().endsWith(`/tasks/${created.task_id}/input`) && response.request().method() === 'POST');
    await page.getByRole('button', { name: '发送插话', exact: true }).click();
    const amended = await (await inputResponse).json();
    if (amended.mode !== 'interrupt' || !amended.scope_updated) throw new Error('human scope amendment was not applied');
    releaseFirstModel();
    let status;
    for (let attempt = 0; attempt < 100; attempt++) {
      status = await api('/api/mission/status?task_id=' + created.task_id);
      if (!status.running) break;
      await delay(200);
    }
    if (status.status !== 'completed' || status.budget_usage.test_units !== 1 || status.budget_usage.report_runs !== 1) throw new Error('Mission failed: ' + JSON.stringify(status));
    if (status.findings.some(f => f.status === 'confirmed')) throw new Error('registration false positive');
    if (!humanInstructionObserved) throw new Error('MAIN did not receive mid-unit human input');
    if (!initialInstructionObserved) throw new Error('MAIN did not receive initial task instruction');
    if (created.targets?.length !== 2 || !targetHosts.includes(new URL(aliasURL).host)) throw new Error('second target was not actually tested');
    const firstReport = status.report.md;
    const initialReports = await api('/api/reports');
    if (initialReports.length !== 1) throw new Error('isolated report center has extra reports');
    const terminal = page.locator('.terminal-root');
    await terminal.getByText('报告已更新，可在报告中心查看', { exact: true }).waitFor();
    if (await terminal.innerText().then(text => /参数:|"decision"/.test(text))) throw new Error('simple mode exposes raw parameters');
    await page.screenshot({ path: path.join(output, 'terminal-simple.png'), fullPage: true });
    await terminal.getByText('详细', { exact: true }).click();
    await terminal.locator('.md-body').filter({ hasText: 'decision' }).waitFor();
    await page.screenshot({ path: path.join(output, 'terminal-detailed.png'), fullPage: true });
    await terminal.getByText('简约', { exact: true }).click();
    async function injectTerminal(lines) {
      await page.evaluate(lines => {
        const socket = window.__acceptanceSockets.filter(socket => socket.readyState === 1).at(-1);
        for (const text of lines) socket.dispatchEvent(new MessageEvent('message', { data: JSON.stringify({ type: 'log', seq: 9000, text }) }));
      }, lines);
    }
    await injectTerminal(Array.from({ length: 100 }, (_, i) => `[MAIN] 单元结论：滚动验收行 ${i}`));
    const scroll = terminal.locator('.terminal-scroll');
    await page.waitForFunction(() => { const el = document.querySelector('.terminal-scroll'); return el.scrollHeight - el.scrollTop - el.clientHeight < 5; });
    await scroll.evaluate(el => { el.scrollTop = 0; el.dispatchEvent(new Event('scroll')); });
    await injectTerminal(['[MAIN] 单元结论：上翻期间新增消息']);
    await terminal.getByRole('button', { name: '回到最新', exact: true }).waitFor();
    if (await scroll.evaluate(el => el.scrollTop) > 10) throw new Error('new logs pulled reader away from history');
    await terminal.getByRole('button', { name: '回到最新', exact: true }).click();
    await injectTerminal(['[MAIN] 单元结论：恢复自动跟随 ' + '较长内容 '.repeat(300)]);
    await page.waitForFunction(() => { const el = document.querySelector('.terminal-scroll'); return el.scrollHeight - el.scrollTop - el.clientHeight < 5; });
    await scroll.evaluate(el => { el.scrollTop = 0; el.dispatchEvent(new Event('scroll')); });
    await terminal.getByRole('button', { name: '回到最新', exact: true }).waitFor();
    await scroll.evaluate(el => { el.scrollTop = el.scrollHeight; el.dispatchEvent(new Event('scroll')); });
    await injectTerminal(['[MAIN] 单元结论：手动返回底部后继续自动跟随']);
    await page.waitForFunction(() => { const el = document.querySelector('.terminal-scroll'); return el.scrollHeight - el.scrollTop - el.clientHeight < 5; });
    await page.screenshot({ path: path.join(output, 'terminal-follow.png'), fullPage: true });
    const reportResponse = await fetch(baseURL + '/api/reports/file?name=' + encodeURIComponent(path.basename(status.report.html)), { headers: { Authorization: 'Bearer ' + token } });
    if (/HTTP 响应概览|待验证与加固观察|目标测试证据索引/.test(await reportResponse.text())) throw new Error('report includes routine observations');
    const seedReview = spawnSync(python, ['-c', `import database as d; r=d.create_shadow_review(${created.task_id},0,1,{}); d.update_shadow_review(r['review_id'],'completed',{'items':[{'claim':'本地审查结果可见','impact':'medium','covered':False,'suggested_check':{'intent':'**对照验证**：检查未登录与已登录的业务响应，核实访问控制是否生效，再判断是否存在目标侧问题。'}},{'claim':'**注册入口存在短信校验步骤。** 仅凭发现注册页面不足以证明可批量注册，应记录实际观察并保留验证边界。<script>window.__reviewXss=true</script>','impact':'low','covered':True,'suggested_check':{'intent':'主线已检查短信验证码要求，无需重复访问同一入口。'}}],'overall':'queue'}); r=d.create_shadow_review(${created.task_id},1,2,{}); d.update_shadow_review(r['review_id'],'failed',{'error':'本地审查失败示例'})`], { cwd: root, env, encoding: 'utf8', windowsHide: true });
    if (seedReview.status !== 0) throw new Error('review fixture failed: ' + seedReview.stderr);
    await page.getByRole('tab', { name: /异步审查/ }).click();
    await page.getByText('本地审查结果可见', { exact: true }).waitFor();
    await page.getByText('本地审查失败示例', { exact: true }).waitFor();
    await page.locator('.review-status').filter({ hasText: '失败' }).waitFor();
    await page.locator('.review-status').filter({ hasText: '已完成' }).waitFor();
    await page.locator('.suggestion-check strong').filter({ hasText: '对照验证' }).waitFor();
    if (await page.locator('.review-markdown script').count() || await page.evaluate(() => !!window.__reviewXss)) throw new Error('review markup was not sanitized');
    await page.screenshot({ path: path.join(output, 'shadow-results.png'), fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator('.task-composer').scrollIntoViewIfNeeded();
    await page.screenshot({ path: path.join(output, 'mission-mobile.png'), fullPage: true });
    if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)) throw new Error('mobile mission overflow');
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.getByRole('tab', { name: /进度与资产/ }).click();
    await page.locator('.graph-chart canvas').waitFor({ state: 'visible', timeout: 10000 });
    await page.screenshot({ path: path.join(output, 'mission-graph.png'), fullPage: true });
    const assets = await api('/api/tasks/' + created.task_id + '/assets');
    if (!assets.length || !assets.every(a => a.source.startsWith('evt_'))) throw new Error('assets missing evidence');
    const evidence = await api('/api/tasks/' + created.task_id + '/evidence/' + assets[0].source);
    if (!evidence.preview.includes('Local release fixture')) throw new Error('artifact evidence missing');
    const resumed = await api('/api/tasks/' + created.task_id + '/input', { method: 'POST', body: JSON.stringify({ content: '继续一次本地只读观测后收尾', rounds: 1 }) });
    if (resumed.task.task_id !== created.task_id || resumed.task.engine !== 'continuous') throw new Error('resume changed engine/task id');
    for (let attempt = 0; attempt < 100; attempt++) {
      status = await api('/api/mission/status?task_id=' + created.task_id);
      if (!status.running) break;
      await delay(200);
    }
    if (status.budget_usage.test_units !== 2 || status.budget_usage.report_runs !== 2) throw new Error('resume counters wrong: ' + JSON.stringify(status.budget_usage));
    if (status.report.md !== firstReport || (await api('/api/reports')).length !== 1) throw new Error('resume created duplicate reports');
    await page.goto(baseURL + '/mission');
    await page.getByText('多目标', { exact: true }).click();
    await page.getByRole('textbox', { name: '任务目标列表', exact: true }).fill(targetURL);
    await page.locator('.el-form-item').filter({ hasText: '测试单元上限' }).getByRole('spinbutton').fill('1');
    await page.getByText('目标范围与可选限制', { exact: true }).click();
    const tokenInput = page.locator('.el-form-item').filter({ hasText: 'MAIN 累计 Token 上限' }).locator('input');
    await tokenInput.fill('1');
    await tokenInput.blur();
    const budgetResponse = page.waitForResponse(response => response.url().endsWith('/api/mission/start') && response.request().method() === 'POST');
    await page.getByRole('button', { name: 'START', exact: true }).click();
    const budgetTask = await (await budgetResponse).json();
    await page.waitForTimeout(200);
    if (!socketUrls.some(url => url.includes('task_id=' + budgetTask.task_id))) throw new Error('WebSocket did not follow task selection');
    let budgetStatus;
    for (let attempt = 0; attempt < 100; attempt++) {
      budgetStatus = await api('/api/mission/status?task_id=' + budgetTask.task_id);
      if (!budgetStatus.running) break;
      await delay(200);
    }
    if (budgetStatus.status !== 'stopped' || budgetStatus.stop_reason?.budget !== 'tokens' ||
        budgetStatus.budget_usage.tokens !== 20 || budgetStatus.budget_usage.target_requests !== 1 ||
        budgetStatus.budget_usage.test_units !== 1 || budgetStatus.budget_usage.report_runs !== 1)
      throw new Error('budget stop wrong: ' + JSON.stringify(budgetStatus));
    await page.locator('.el-alert').filter({ hasText: '累计 Token达到手动设置的上限' }).waitFor();
    await page.screenshot({ path: path.join(output, 'token-budget-stop.png'), fullPage: true });
    await page.getByRole('button', { name: '继续任务', exact: true }).click();
    const resumeDialog = page.getByRole('dialog');
    await resumeDialog.locator('.el-form-item').filter({ hasText: '本次继续执行的轮次数' }).getByRole('spinbutton').fill('1');
    const continueTokenInput = resumeDialog.locator('.el-form-item').filter({ hasText: '本次续跑 Token' }).locator('input');
    await continueTokenInput.fill('0');
    await continueTokenInput.blur();
    const continueResponse = page.waitForResponse(response => response.url().endsWith('/api/tasks/' + budgetTask.task_id + '/input') && response.request().method() === 'POST');
    await resumeDialog.getByRole('button', { name: '开始继续', exact: true }).click();
    const continued = await (await continueResponse).json();
    if (continued.task.effective_config?.budgets?.tokens != null) throw new Error('UI resume did not remove token limit: ' + JSON.stringify(continued));
    for (let attempt = 0; attempt < 100; attempt++) {
      const resumedStatus = await api('/api/mission/status?task_id=' + budgetTask.task_id);
      if (!resumedStatus.running) {
        if (resumedStatus.status !== 'completed') throw new Error('budget resume failed: ' + JSON.stringify(resumedStatus));
        break;
      }
      await delay(200);
    }
    await page.goto(baseURL + '/mission');
    await page.getByText('多目标', { exact: true }).click();
    await page.getByRole('textbox', { name: '任务目标列表', exact: true }).fill(targetURL);
    await page.getByRole('textbox', { name: '新任务指令', exact: true }).fill('只读检查本地入口，由 AI 根据实际观察决定结束。');
    await page.locator('.control-card .completion-mode').getByText('AI 自主结束', { exact: true }).click();
    const autonomousStart = page.waitForResponse(response => response.url().endsWith('/api/mission/start') && response.request().method() === 'POST');
    await page.getByRole('button', { name: 'START', exact: true }).click();
    const autonomousCreated = await (await autonomousStart).json();
    if (autonomousCreated.max_rounds !== 0 || autonomousCreated.effective_config.budgets.test_units !== null) throw new Error('autonomous mode was converted to a numeric limit');
    let autonomousStatus;
    for (let attempt = 0; attempt < 100; attempt++) {
      autonomousStatus = await api('/api/mission/status?task_id=' + autonomousCreated.task_id);
      if (!autonomousStatus.running) break;
      await delay(200);
    }
    if (autonomousStatus.status !== 'completed' || autonomousStatus.stop_reason?.kind !== 'autonomous_complete') throw new Error('autonomous completion failed: ' + JSON.stringify(autonomousStatus));
    await page.screenshot({ path: path.join(output, 'autonomous-task.png'), fullPage: true });
    const autonomousResume = await api(`/api/tasks/${autonomousCreated.task_id}/input`, { method: 'POST', body: JSON.stringify({ content: '继续一次只读观测，然后自主结束', rounds: 0 }) });
    if (autonomousResume.task.max_rounds !== 0) throw new Error('zero resume allowance was lost');
    for (let attempt = 0; attempt < 100; attempt++) {
      autonomousStatus = await api('/api/mission/status?task_id=' + autonomousCreated.task_id);
      if (!autonomousStatus.running) break;
      await delay(200);
    }
    if (autonomousStatus.status !== 'completed' || autonomousStatus.budget_usage.test_units !== 2) throw new Error('autonomous resume failed');
    await page.goto(baseURL + '/mission');
    const languageInput = page.getByRole('textbox', { name: '自然语言任务', exact: true });
    await languageInput.fill(`只读测试 ${targetURL} 和 ${aliasURL}，探索关联站点与子域，由 AI 根据实际证据结束。`);
    if (await page.getByRole('textbox', { name: '任务目标列表', exact: true }).count()) throw new Error('natural language mode still requires a target field');
    await page.locator('.control-card .completion-mode').getByText('AI 自主结束', { exact: true }).click();
    const languageStart = page.waitForResponse(response => response.url().endsWith('/api/mission/start') && response.request().method() === 'POST');
    await page.getByRole('button', { name: 'START', exact: true }).click();
    const languageCreated = await (await languageStart).json();
    if (languageCreated.start_mode !== 'language' || languageCreated.targets?.length !== 2) throw new Error('natural language targets were not resolved: ' + JSON.stringify(languageCreated));
    for (let attempt = 0; attempt < 100; attempt++) {
      const languageStatus = await api('/api/mission/status?task_id=' + languageCreated.task_id);
      if (!languageStatus.running) {
        if (languageStatus.status !== 'completed') throw new Error('language task failed');
        break;
      }
      await delay(200);
    }
    await page.getByText(/当前任务范围/).click();
    await page.locator('.scope-section strong').filter({ hasText: '初始目标' }).waitFor();
    await page.screenshot({ path: path.join(output, 'language-task.png'), fullPage: true, animations: 'disabled' });
    await page.goto(baseURL + '/settings/model');
    await page.getByRole('tab', { name: 'RAG 与压缩' }).click();
    const contextInput = page.locator('.el-form-item').filter({ hasText: 'MAIN 上下文窗口（Token' }).locator('input');
    await contextInput.fill('1000000');
    const contextSave = page.waitForResponse(response => response.url().endsWith('/api/settings/env') && response.request().method() === 'POST');
    await page.getByRole('button', { name: '保存设置' }).click();
    if (!(await contextSave).ok()) throw new Error('context settings save failed');
    const savedSettings = await api('/api/settings/env');
    if (savedSettings.MAIN_CONTEXT_WINDOW_TOKENS !== '1000000') throw new Error('context window not persisted');
    await page.reload();
    await page.getByRole('tab', { name: 'RAG 与压缩' }).click();
    await contextInput.waitFor();
    if (await contextInput.inputValue() !== '1000000') throw new Error('context window not restored');
    await page.screenshot({ path: path.join(output, 'context-window.png'), fullPage: true });
    await page.getByRole('tab', { name: '路径与工具' }).click();
    await page.getByRole('button', { name: '刷新工具目录' }).waitFor();
    await page.screenshot({ path: path.join(output, 'tool-catalog.png'), fullPage: true });
    let reportRows = Array.from({ length: 25 }, (_, i) => ({ group: 'fixture-' + i, target: 'https://fixture' + i + '.test', time: '2026-10-17 06:00:00',
      md: 'fixture-' + i + '.md', html: 'fixture-' + i + '.html', files: [{ name: 'fixture-' + i + '.md', size: 200 }, { name: 'fixture-' + i + '.html', size: 500 }] }));
    let deletedFiles = [];
    await page.route('**/api/reports', async route => {
      if (route.request().method() === 'DELETE') {
        deletedFiles = route.request().postDataJSON().names;
        reportRows = reportRows.filter(r => !r.files.some(f => deletedFiles.includes(f.name)));
        return route.fulfill({ json: { deleted: deletedFiles } });
      }
      return route.fulfill({ json: reportRows });
    });
    await page.goto(baseURL + '/reports');
    await page.getByPlaceholder('搜索目标或报告名称').waitFor();
    await page.locator('.table-toolbar .el-checkbox').click();
    await page.getByText('已选 20 项', { exact: true }).waitFor();
    await page.getByRole('button', { name: '全选筛选结果', exact: true }).click();
    await page.getByText('已选 25 项', { exact: true }).waitFor();
    await page.getByTitle('列表视图', { exact: true }).click();
    await page.locator('.report-list').waitFor();
    await page.screenshot({ path: path.join(output, 'reports-list.png'), fullPage: true });
    await page.reload();
    await page.locator('.report-list').waitFor();
    await page.getByPlaceholder('搜索目标或报告名称').fill('fixture24.test');
    await page.getByRole('button', { name: '全选筛选结果', exact: true }).click();
    await page.getByText('已选 1 项', { exact: true }).waitFor();
    await page.getByRole('button', { name: '批量删除', exact: true }).click();
    await page.getByRole('button', { name: '确定', exact: true }).click();
    await page.getByText('已选 0 项', { exact: true }).waitFor();
    if (deletedFiles.length !== 2 || !deletedFiles.every(name => name.startsWith('fixture-24.'))) throw new Error('bulk selection deleted wrong reports');
    await page.getByPlaceholder('搜索目标或报告名称').fill('');
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByTitle('卡片视图', { exact: true }).click();
    await page.screenshot({ path: path.join(output, 'reports-mobile.png'), fullPage: true });
    if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)) throw new Error('mobile reports overflow');
    if (errors.length) throw new Error('browser errors: ' + errors.join('; '));
    const summary = { passed: true, engine: created.engine, targetRequests: targetCalls.length, testUnits: status.budget_usage.test_units,
      reportRuns: status.budget_usage.report_runs, tokenBudgetStop: budgetStatus, assets: assets.length, browserErrors: errors, output };
    fs.writeFileSync(path.join(output, 'summary.json'), JSON.stringify(summary, null, 2));
    console.log(JSON.stringify(summary));
  } finally {
    releaseFirstModel();
    if (browser) await browser.close();
    if (backend) { backend.kill(); await new Promise(resolve => { if (backend.exitCode !== null) resolve(); else backend.once('exit', resolve); }); }
    if (fixture) await new Promise(resolve => fixture.close(resolve));
  }
}
main().catch(error => { console.error(error.stack); process.exitCode = 1; });
