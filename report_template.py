# report_template.py - HTML 报告模板（CSS 单一来源）
# html_reporter_node 与调试预览共用同一份 CSS，改样式只改这里。
# 注意: build_preview_html 为 DEBUG-ONLY 调试功能，后续删除。

REPORT_CSS = """
:root {
--bg: #f0f2f5;
--card: #ffffff;
--text: #1e293b;
--meta: #64748b;
--accent: #dc2626;
--accent-dark: #991b1b;
--border: #e2e8f0;
--header-bg: linear-gradient(135deg, #0f172a 0%, #1e293b 55%, #334155 100%);
--header-text: #ffffff;
--risk-high: #dc2626;
--risk-med: #d97706;
--risk-low: #2563eb;
}
* { box-sizing: border-box; }
body {
font-family: -apple-system, 'Helvetica Neue', 'PingFang SC', 'Microsoft YaHei', sans-serif;
background: var(--bg);
color: var(--text);
margin: 0;
padding: 28px 16px 48px;
line-height: 1.65;
font-size: 14.5px;
}
.container {
max-width: 960px;
margin: 0 auto;
background: var(--card);
border-radius: 16px;
overflow: hidden;
box-shadow: 0 16px 48px rgba(15, 23, 42, 0.14);
}
/* 页头 hero */
.header {
background: var(--header-bg);
color: var(--header-text);
padding: 40px 44px 34px;
}
.header .kicker {
font-size: 0.75rem;
letter-spacing: 2px;
text-transform: uppercase;
color: #94a3b8;
margin: 0 0 8px;
}
.header h1 {
margin: 0 0 10px;
font-size: 1.9rem;
font-weight: 800;
letter-spacing: 0.5px;
}
.header .meta {
font-size: 0.85rem;
color: #a8b6c8;
margin: 2px 0;
}
.header .meta b { color: #e2e8f0; font-weight: 600; }
/* 顶部横向导航（sticky） */
.navbar {
position: sticky;
top: 0;
z-index: 20;
display: flex;
flex-wrap: wrap;
gap: 6px;
padding: 10px 44px;
background: rgba(255, 255, 255, 0.94);
backdrop-filter: blur(10px);
border-bottom: 1px solid var(--border);
}
.navbar a {
padding: 5px 15px;
border-radius: 999px;
font-size: 0.8rem;
color: #475569;
text-decoration: none;
background: #f1f5f9;
border: 1px solid transparent;
transition: background 0.12s, color 0.12s, border-color 0.12s;
}
.navbar a:hover {
background: #e2e8f0;
color: #0f172a;
border-color: #cbd5e1;
}
/* 概览指标卡 */
.stats {
display: grid;
grid-template-columns: repeat(auto-fit, minmax(130px, 1fr));
gap: 12px;
margin: 26px 44px 6px;
}
.stat-card {
background: #f8fafc;
border: 1px solid var(--border);
border-radius: 12px;
padding: 16px 14px;
text-align: center;
}
.stat-num {
font-size: 1.7rem;
font-weight: 800;
color: var(--accent-dark);
line-height: 1.2;
}
.stat-label {
font-size: 0.76rem;
color: var(--meta);
margin-top: 4px;
letter-spacing: 0.5px;
}
/* 内容区 */
main {
padding: 10px 44px 40px;
}
section {
padding: 6px 0 18px;
scroll-margin-top: 64px;
}
h2 {
font-size: 1.2rem;
color: var(--accent-dark);
margin: 26px 0 12px;
padding-bottom: 8px;
border-bottom: 2px solid var(--accent);
font-weight: 700;
}
h3 {
font-size: 0.98rem;
margin: 18px 0 8px;
color: #334155;
scroll-margin-top: 64px;
}
p { margin: 6px 0; }
table {
width: 100%;
border-collapse: collapse;
margin: 12px 0;
font-size: 0.83rem;
}
th {
background: #f8fafc;
text-align: left;
color: #475569;
font-weight: 600;
}
th, td { padding: 9px 11px; border: 1px solid var(--border); }
tr:nth-child(even) td { background: #fcfdfe; }
pre {
background: #0f172a;
color: #e2e8f0;
padding: 12px 14px;
border-radius: 10px;
overflow-x: auto;
font-size: 0.8rem;
line-height: 1.5;
}
code {
background: #f1f5f9;
padding: 1px 5px;
border-radius: 4px;
font-size: 0.86em;
color: var(--accent-dark);
}
pre code { background: transparent; padding: 0; color: inherit; }
.risk-high { color: var(--risk-high); font-weight: 700; }
.risk-med { color: var(--risk-med); font-weight: 700; }
.risk-low { color: var(--risk-low); font-weight: 700; }
/* 风险等级胶囊标签（summary 右侧统一右对齐） */
.risk-badge {
margin-left: auto;
flex-shrink: 0;
padding: 2px 10px;
border-radius: 999px;
font-size: 0.72rem;
font-weight: 700;
color: #ffffff;
}
.risk-badge.risk-high { background: var(--risk-high); }
.risk-badge.risk-med { background: var(--risk-med); }
.risk-badge.risk-low { background: var(--risk-low); }
ul, ol { margin: 6px 0; padding-left: 20px; }
li { margin: 3px 0; }
.footer {
padding: 16px 44px;
border-top: 1px solid var(--border);
color: var(--meta);
font-size: 0.78rem;
text-align: right;
background: #f8fafc;
}
blockquote {
margin: 8px 0;
padding: 8px 14px;
border-left: 4px solid var(--accent);
background: #fef2f2;
color: #991b1b;
border-radius: 0 6px 6px 0;
}
/* 发现详情折叠面板（默认折叠） */
details {
margin: 8px 0;
border: 1px solid var(--border);
border-radius: 10px;
overflow: hidden;
background: #ffffff;
}
details summary {
cursor: pointer;
padding: 10px 14px;
font-weight: 600;
color: var(--accent-dark);
list-style: none;
display: flex;
align-items: center;
gap: 8px;
font-size: 0.9rem;
}
details summary::-webkit-details-marker { display: none; }
details summary::after {
content: '▾';
font-size: 0.75rem;
color: var(--meta);
transition: transform 0.15s;
}
details[open] summary::after { transform: rotate(180deg); }
details[open] summary { border-bottom: 1px solid var(--border); background: #fcfcfd; }
.detail-body { padding: 10px 14px; font-size: 0.86rem; }
@media (max-width: 640px) {
.header { padding: 28px 22px 24px; }
.navbar { padding: 8px 22px; }
.stats { margin: 20px 22px 4px; }
main { padding: 8px 22px 30px; }
.footer { padding: 14px 22px; }
}
"""

# 示例报告内容（DEBUG-ONLY：调试报告样式用，不依赖 LLM）
SAMPLE_BODY = """
<header class="header">
  <p class="kicker">PENTEST REPORT</p>
  <h1>渗透测试报告</h1>
  <p class="meta"><b>目标</b> http://192.168.68.17:5000 &nbsp;·&nbsp; <b>测试时间</b> 2026-08-19 16:00 &nbsp;·&nbsp; <b>执行轮次</b> 3</p>
</header>
<nav class="navbar">
  <a href="#sec-1">执行摘要</a>
  <a href="#sec-2">方法</a>
  <a href="#sec-3">发现详情</a>
  <a href="#sec-4">建议</a>
</nav>
<div class="stats">
  <div class="stat-card"><div class="stat-num">1</div><div class="stat-label">目标</div></div>
  <div class="stat-card"><div class="stat-num">12</div><div class="stat-label">开放端口</div></div>
  <div class="stat-card"><div class="stat-num">3</div><div class="stat-label">高危发现</div></div>
  <div class="stat-card"><div class="stat-num">3</div><div class="stat-label">执行轮次</div></div>
</div>
<main>
  <section>
    <h2 id="sec-1">执行摘要</h2>
    <p>本次测试针对目标 <code>http://192.168.68.17:5000</code> 共执行 3 轮扫描，确认 3 项高危漏洞。</p>
  </section>
  <section>
    <h2 id="sec-2">方法</h2>
    <ul>
      <li>nmap 端口与服务版本扫描</li>
      <li>dirsearch 目录爆破</li>
      <li>SQL 注入手工验证（万能密码绕过）</li>
    </ul>
  </section>
  <section>
    <h2 id="sec-3">发现详情</h2>
    <h3 id="f-1">发现1: SQL注入漏洞</h3>
    <details>
      <summary><span>SQL注入漏洞</span><span class="risk-badge risk-high">高危</span></summary>
      <div class="detail-body">
        <b>影响：</b>未授权访问后台，可绕过登录认证。<br>
        <b>证据：</b><pre><code>POST /login
username=admin' OR '1'='1'--&amp;password=anything
→ 302 FOUND → /dashboard（获得 session）</code></pre>
        <b>修复：</b>使用参数化查询替代字符串拼接。
      </div>
    </details>
    <h3 id="f-2">发现2: 信息泄露</h3>
    <details>
      <summary><span>信息泄露</span><span class="risk-badge risk-med">中危</span></summary>
      <div class="detail-body">
        <b>影响：</b>源码注释暴露 SQL 语句与调试信息。<br>
        <b>证据：</b><pre><code>GET / → 源码注释含 DEBUG: SELECT * FROM users</code></pre>
        <b>修复：</b>上线前移除调试注释。
      </div>
    </details>
    <h3 id="f-3">发现3: 弱口令</h3>
    <details>
      <summary><span>弱口令</span><span class="risk-badge risk-low">低危</span></summary>
      <div class="detail-body">
        <b>影响：</b>后台默认口令可登录。<br>
        <b>证据：</b><pre><code>admin / admin123 → 登录成功</code></pre>
        <b>修复：</b>强制修改默认口令。
      </div>
    </details>
  </section>
  <section>
    <h2 id="sec-4">建议</h2>
    <ul>
      <li>登录接口改为参数化查询，修复 SQL 注入</li>
      <li>清理生产环境调试注释与敏感信息</li>
      <li>重置所有默认口令并启用强密码策略</li>
    </ul>
  </section>
</main>
<footer class="footer">AutoPT 自动生成 · 2026-08-19 16:05</footer>
"""


def build_preview_html() -> str:
    """DEBUG-ONLY: 组装完整示例报告 HTML（调试样式用，后续删除）。"""
    return (
        "<!DOCTYPE html>\n<html lang='zh-CN'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        "<title>报告样式预览</title><style>"
        + REPORT_CSS
        + "</style></head><body><div class='container'>"
        + SAMPLE_BODY
        + "</div></body></html>"
    )
