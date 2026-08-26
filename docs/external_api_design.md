# AutoPT 外部调用能力设计方案（REST API + MCP Server）

> 版本：v1（已实现）
> 目标：让 AutoPT 的能力可被 **其他工具 / CI-CD 流程 / MCP 客户端（Agent、IDE）** 以标准化方式调用，并在任务结束时**结构化输出最终结果**。

> **实现状态**：
> - ✅ Phase 1 REST 外部 API（`/api/v1/*` + API Key 管理，Web 设置页可配）
> - ✅ Phase 2 MCP Server（`/mcp`，stdio + streamable HTTP 双传输，见 [mcp.md](./mcp.md)）
> - ✅ Phase 3 部分：Web 设置页 Key 管理 + 调用审计 + 限流 + IP 白名单
> - ⏸️ Phase 3 其余（Webhook 回调）——按方案确认"暂不需要，轮询即可"，未实现

---

## 1. 结论

**可行，且与现有架构低耦合。** 现有后端已是 FastAPI（`server.py`），多任务并发由 `MissionManager` 线程化执行，任务状态/报告/资产/日志均有持久化来源，外部调用层只需：

1. 新增加一套**独立的 API Key 鉴权**（现有登录 token 是内存态、7 天过期、重启即失效，不适合 CI/CD 长任务）；
2. 新增一个 **`/api/v1/*` 外部 API 路由**（异步任务模型：提交 → 轮询 → 取结果）；
3. 新增一个 **MCP Server**（复用同一套服务函数，单点安全边界）。

不改动原有 UI API 与任务引擎，风险可控。

---

## 2. 现状分析（关键约束）

| 现状 | 对外部调用的影响 |
|---|---|
| 鉴权：内存 token + 7 天过期 + 重启失效 | ❌ 不适合服务端调用 → 需持久化 API Key |
| 任务异步化：worker 线程 + `mission_manager`，启动即返回 `task_id` | ✅ 天然适合"提交-轮询"模型 |
| 报告：`reports/*.md / *.html` + 导出 txt/pdf | ✅ 结果可直接复用 |
| 资产/消息/轮次全量入库（`tasks/messages/assets` 表） | ✅ 结构化结果来源齐全 |
| 环境：Python 3.10.11（venv），FastAPI 0.141 | ✅ 官方 `mcp` SDK（≥3.10）兼容 |

---

## 3. 总体架构

```
外部调用方
 ├─ CI/CD（curl / 脚本 / Jenkins / GitLab CI）
 │       │  POST /api/v1/missions ──▶ 202 {task_id}
 │       │  GET  /api/v1/missions/{id} 轮询
 │       │  GET  /api/v1/missions/{id}/result ──▶ 结构化最终结果（报告全文+资产+轮次+日志）
 │       └─ Webhook（可选，Phase 3）：任务完成时回调调用方 URL
 ├─ MCP 客户端（Claude Desktop / Cursor / 其他 Agent）
 │       ├─ stdio：本地拉起 `python mcp_server.py`（进程持有 API Key 环境变量）
 │       └─ streamable HTTP：连 http://host:8080/mcp（Header 带 API Key）
 │            工具：start_mission / mission_status / mission_result / ...
 └─ 运维管理（Web 设置页 / CLI）
        创建/吊销 API Key、查看调用审计 call_logs
                        │
                        ▼
        ┌────────────────────────────────────────┐
        │  external_api.py  （/api/v1/* 路由）      │
        │  共享服务函数：start/status/result/...    │
        │  mission_manager / db / agents           │
        │  鉴权：API Key（持久化、哈希存储、作用域）  │
        │  审计：call_logs                          │
        └────────────────────────────────────────┘
```

核心设计原则：**REST 与 MCP 共用同一套服务函数/同一条鉴权链**，不出现两套业务逻辑。

---

## 4. 方案 A：REST 外部 API（CI/CD 优先，Phase 1）

### 4.1 鉴权：持久化 API Key

新增 SQLite 表 `api_keys`：

```sql
CREATE TABLE IF NOT EXISTS api_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,               -- 用途标识：如 jenkins-prod / gitlab-sec
    key_hash TEXT NOT NULL UNIQUE,    -- sha256(完整 key)，不存明文
    prefix TEXT NOT NULL,             -- "apt_" + 8 位，仅用于后台展示识别
    scopes TEXT DEFAULT 'mission',    -- mission / report / consult / cve / read
    created_by TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    last_used_at TEXT DEFAULT '',
    enabled INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS call_logs (       -- 审计
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    api_key_id INTEGER, action TEXT, task_id INTEGER,
    ip TEXT, path TEXT, status INTEGER, created_at TEXT NOT NULL
);
```

- Key 格式：`apt_live_<64位hex>`，**只在创建时明文显示一次**，库内仅存哈希。
- 传递：`Authorization: Bearer apt_live_...`。
- 管理方式：
  - CLI：`venv\Scripts\python.exe api_keys.py create jenkins-prod`（打印 key 一次）
  - Web：设置页新增"外部 API"管理（Phase 3 可做，MVP 先 CLI）
- 与现有 UI 登录鉴权互不干扰：全局中间件对 `/api/v1/*` 放行，由路由内 `Depends(verify_api_key)` 校验。

### 4.2 接口清单（异步任务模型）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/missions` | 提交任务（异步）：`target / max_rounds(默认50) / requirement / scene_id / debate_limit / project_name` → `202 {task_id, status_url, result_url}`；支持可选 `wait_ms`（同步短等待） |
| GET | `/api/v1/missions/{task_id}` | 查询状态：`status(running/completed/stopped/failed) / current_round / max_rounds / error` |
| GET | `/api/v1/missions/{task_id}/result` | **最终结果**（见 4.3） |
| GET | `/api/v1/missions/{task_id}/report?format=md\|html\|txt\|pdf` | 下载单个报告文件 |
| POST | `/api/v1/missions/{task_id}/input` | 运行中=插话 / 已停=继续（复用现有逻辑） |
| POST | `/api/v1/missions/{task_id}/stop` | 停止任务 |
| GET | `/api/v1/missions?limit=20&status=&project_id=` | 任务列表 |
| POST | `/api/v1/consult/{task_id}` | 任务咨询（基于任务上下文问答） |
| GET | `/api/v1/cve/{cve}` | 漏洞情报查询（已有 `_fetch_cve_detail` 复用） |
| GET | `/api/v1/health` | 连通性检查（不校验 Key，仅报 ok/version） |

> 安全边界：v1 只暴露"任务执行/结果/只读查询"类操作，**不开放**设置、Agent、Skill、RAG 修改等管理接口。

### 4.3 最终结果输出（CI/CD 消费的"返回结果"）

`GET /api/v1/missions/{id}/result` 返回：

```json
{
  "task_id": 12,
  "status": "completed",
  "target": "example.com",
  "current_round": 8,
  "max_rounds": 50,
  "started_at": "2025-01-01 10:00:00",
  "finished_at": "2025-01-01 10:45:00",
  "report_md": "## 渗透测试报告\n...（报告全文内联）",
  "report_files": [{"name":"report_example_xxx.md","type":"md","size":10240},
                   {"name":"report_example_xxx.html","type":"html","size":51200}],
  "report_download_url": "/api/v1/missions/12/report?format=md",
  "assets": [{"asset_type":"ip","value":"1.2.3.4","detail":""}, ...],
  "messages": [{"role":"assistant","round":1,"content":"策略..."}, ...],
  "log_tail": "最后 2000 字符执行证据链",
  "cves": ["CVE-2024-1234", ...]
}
```

- **报告全文内联**（md）+ 文件可下载（md/html/txt/pdf）——CI 拿到 JSON 即可入库/推送/生成工单；
- 未完成时返回 `200` + `status=running`（或 `409`），调用方轮询即可；
- 失败时返回 `status=failed` + `error` + 已产生的日志/资产。

### 4.4 CI/CD 最小示例（文档中附完整版）

```bash
# 提交任务
TASK=$(curl -s -X POST http://127.0.0.1:8080/api/v1/missions \
  -H "Authorization: Bearer apt_live_xxx" \
  -H "Content-Type: application/json" \
  -d '{"target":"auth.example.com","max_rounds":30,"requirement":"重点测登录绕过"}' \
  | python -c "import sys,json;print(json.load(sys.stdin)['task_id'])")

# 轮询
until [ "$(curl -s http://127.0.0.1:8080/api/v1/missions/$TASK \
  -H 'Authorization: Bearer apt_live_xxx' | python -c "import sys,json;print(json.load(sys.stdin)['status'])")" = "completed" ]; do sleep 10; done

# 取最终结果
curl -s http://127.0.0.1:8080/api/v1/missions/$TASK/result \
  -H "Authorization: Bearer apt_live_xxx" > result.json
```

---

## 5. 方案 B：MCP Server（Phase 2）

使用官方 Python SDK（`mcp>=1.0`，Python 3.10 兼容 ✓），新增 `mcp_server.py`。同进程内直接复用服务函数，**不经过 HTTP 回环**。

### 5.1 暴露的 MCP 工具

| 工具 | 参数 | 返回 |
|---|---|---|
| `autopt_start_mission` | `target, max_rounds=50, requirement="", scene_id=null, debate_limit=3` | `task_id`（立即返回，任务异步执行） |
| `autopt_mission_status` | `task_id` | 状态 + 轮次 + 错误 |
| `autopt_mission_result` | `task_id, wait_seconds=60` | 与 4.3 同构的最终结果（wait 内完成后才返回） |
| `autopt_mission_input` | `task_id, content` | 插话/继续 |
| `autopt_mission_stop` | `task_id` | 停止 |
| `autopt_list_missions` | `limit=20` | 最近任务 |
| `autopt_cve_lookup` | `cve` | 漏洞情报 |
| `autopt_consult` | `task_id, question` | 任务问答 |

> MCP 客户端（工具调用有超时上限）：`start` 类立即返回；`result` 类入参 `wait_seconds` 控制内部等待，超时先返回"仍在运行"的状态快照，由客户端再次轮询——文档中会明确说明这一异步语义。

### 5.2 两种传输方式

- **stdio（本地工具/脚本）**：MCP 客户端配置
  ```json
  {
    "mcpServers": {
      "autopt": {
        "command": "D:/project/autopt/venv/Scripts/python.exe",
        "args": ["D:/project/autopt/mcp_server.py"],
        "env": { "AUTOPT_API_KEY": "apt_live_xxx" }
      }
    }
  }
  ```
- **streamable HTTP（远程 / 局域网）**：FastAPI 挂载 `app.mount("/mcp", ...)`，客户端通过 URL + Header 鉴权连接。同一端口，无额外进程。

---

## 6. 安全设计

1. **Key 哈希存储**：库内只存 sha256，失库不泄 Key；
2. **作用域 scopes**：默认 `mission`，可收缩到只读；
3. **审计**：全部 v1 调用写 `call_logs`（谁、何时、调了什么、结果码）；
4. **接口白名单**：v1 不收管理类接口（设置/Agent/Skill/RAG 修改）；
5. **限流**（Phase 3）：按 Key 的简单令牌桶（如 60 req/min），防误配置的 CI 脚本打爆服务；
6. **IP 白名单**（Phase 3，可选）：settings 配 `EXT_API_ALLOWED_IPS`；
7. **MCP HTTP 必须带 Key**；stdio 本地进程视为可信（Key 走 env，不进命令行参数，防进程列表泄露）；
8. 沿用平台安全声明：仅限**授权目标**，外部 API 不改变该约束。

---

## 7. 数据库变更

- 新增 `api_keys`、`call_logs` 两表（`init_db` 幂等迁移，风格与现有轻量迁移一致）；
- 不改 `tasks / messages / assets` 结构（任务引擎零改动）。

---

## 8. Webhook 回调（Phase 3，可选）

任务完成/失败时向调用方注册的 `callback_url` POST 结果摘要：

```
Authorization: Bearer <调用方约定的 token>
X-AutoPT-Signature: HMAC-SHA256(body, secret)   # 防伪造
body: { task_id, status, result_url, report_files, summary }
```

用于 CI 免轮询、平台主动推送（如推送告警群）。

---

## 9. 开发计划（分阶段，MVP 先行）

### Phase 1 —— REST 外部 API（MVP，推荐首做）
- [ ] `database.py`：新增 `api_keys` / `call_logs` 表（幂等迁移）
- [ ] 新增 `api_keys.py`：Key 生成/哈希/校验/启用禁用 + `api_keys.py create` CLI
- [ ] 新增 `external_api.py`：`/api/v1/*` 全部路由 + API Key 鉴权依赖 + 审计写入
- [ ] `server.py`：全局中间件放行 `/api/v1/*`，注册路由
- [ ] 文档：`docs/external_api.md`（接口说明 + CI/CD curl 示例 + 错误码）
- 验收：curl 全流程（建 Key → 提交 → 轮询 → 取结果 → 下载报告）；重启进程后 Key 仍有效

### Phase 2 —— MCP Server
- [ ] `requirements.txt` 增加 `mcp>=1.0`（venv 装依赖）
- [ ] 新增 `mcp_server.py`：8 个工具 + stdio + streamable HTTP 双传输
- [ ] `server.py` 挂载 `/mcp`
- [ ] 文档：Claude Desktop / Cursor 配置示例 + 工具说明
- 验收：Claude Desktop 或 curl MCP 握手 `initialize → tools/list → tools/call` 全流程可用

### Phase 3 —— 增强（可选，按需）
- [ ] Webhook 回调 + HMAC 签名
- [ ] Web 设置页：API Key 管理（建/吊销/作用域）+ 调用审计查看
- [ ] 按 Key 限流 + IP 白名单
- [ ] 前端外部 API 页面（可选）

---

## 10. 风险与对策

| 风险 | 对策 |
|---|---|
| 长任务超时（CI 等待过久） | 提供 `wait_ms` + 明确轮询语义；CI 侧给出推荐轮询间隔与超时上限 |
| MCP 工具被 LLM 误调（引发真实扫描） | 所有扫描类工具参数强制 `target` + `max_rounds` 上限；授权声明保持；审计可查 |
| 新依赖 `mcp` 安装失败 | stdio 最小化回退方案：手写 JSON-RPC 2.0 stdio 桥（无新依赖），HTTP 传输依赖 FastAPI 已具备 |
| v1 与 UI 鉴权混淆 | 路径前缀隔离 `/api/v1/*` + 独立依赖注入，测试覆盖 |
| Key 泄露 | 哈希存储 + 一次性明文 + 可吊销 + 审计定位 |

---

## 11. 待你确认的决策点

1. **范围**：是否按 Phase 1 → 2 → 3 全部做，还是先只做某一阶段？（推荐：先 Phase 1 REST，确认 CI 消费形态后再上 MCP）
2. **外部调用方形态**：主要给"脚本/CI"还是"Agent/MCP 客户端"？比例如何，决定两个方案的优先级。
3. **Webhook** 是否需要（Phase 3）？
4. **报告返回**：默认返回 MD 内联文本即可，还是也需要 HTML 内联/PDF？

确认后我按确认的范围开始开发。