# AutoPT 外部调用 API（REST v1）

> 面向 CI/CD、脚本和其他服务端工具。任务是异步模型：提交 → 轮询 → 获取结果 → 下载报告。
> 任务语义见 [任务协议](protocol.md)，架构见 [架构](architecture.md)。

> **集成边界：** 这是 AutoPT 自己的任务 API，不是 GitLab API 封装。GitLab CI 可以调用它提交和查询任务；原生 GitLab Issue/MR 读取、评论和状态回写仍在计划中。

## 1. 鉴权

所有 `/api/v1/*` 接口（除 `/health`）使用 API Key：

```http
Authorization: Bearer apt_live_<key>
```

在 Web 的 **系统设置 → 外部调用** 创建 Key。明文只在创建时显示一次。Key 支持启用/禁用/删除和调用审计。

### 作用域

| 作用域 | 可调用接口 | 继承关系 |
| --- | --- | --- |
| `mission` | 提交、输入、停止 | 包含 `report`、`consult`、`cve`、`read` |
| `report` | 结果、报告下载 | 包含 `read` |
| `read` | 任务列表、状态 | — |
| `consult` | 任务咨询 | — |
| `cve` | CVE 查询 | — |

### 网关策略

- 每分钟每 Key 的请求上限，默认 `60`。
- 可选 IP 白名单；反向代理下读取 `X-Forwarded-For` 最左地址。
- 所有调用写入审计表。
- 鉴权失败：`401`；作用域不足：`403`；限流：`429`。

## 2. 健康检查

```http
GET /api/v1/health
```

```json
{"ok": true, "app": "AutoPT", "api": "v1", "version": "2.1.5"}
```

无需 API Key。

## 3. 提交任务

```http
POST /api/v1/missions
Content-Type: application/json
Authorization: Bearer <key>
```

### 请求字段

| 字段 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `target` | string | `""` | 单目标；与 `targets` 兼容 |
| `targets` | string[] | `null` | 初始目标列表，支持域名、IP、HTTP(S) URL |
| `start_mode` | string | `null` | `targets` 或 `language`；空值由服务端决定 |
| `max_rounds` | int | `50` | 测试单元上限；`0` = AI 自主结束；REST 上限 `200` |
| `requirement` | string | `""` | 任务目标、约束和完成要求 |
| `scene_id` | int | `null` | 场景 ID |
| `debate_limit` | int | `3` | 仅 `legacy` 使用的谏言上限 |
| `project_name` | string | `""` | 按名称归属项目，不存在时自动创建 |
| `task_title` | string | `""` | 任务标题；为空时使用目标 |
| `wait_ms` | int | `0` | 同步等待时间，`0` 立即返回；上限 300000 |
| `engine` | string | `"continuous"` | `continuous` 或 `legacy` |
| `shadow_review` | string | `"off"` | `off` 或 `async` |
| `budgets` | object | `null` | 见下节 |

### 预算字段

`budgets` 只放显式限制；`0` 或省略表示不限制。测试单元由 `max_rounds` 表达。

```json
{
  "preparation_calls": 30,
  "target_requests": 200,
  "repair_calls": 5,
  "tokens": 1000000,
  "wall_seconds": 7200,
  "scope_hosts": ["api.example.test"],
  "allow_unmetered_tools": false
}
```

支持的键：`tool_calls`、`target_requests`、`preparation_calls`、`repair_calls`、`model_calls`、`tokens`、`wall_seconds`、`scope_hosts`、`allow_unmetered_tools`。

### 示例

```json
{
  "targets": ["https://example.test", "https://api.example.test"],
  "start_mode": "targets",
  "requirement": "只读检查首页、登录流程和公开 API；排除支付接口。",
  "max_rounds": 20,
  "engine": "continuous",
  "shadow_review": "async",
  "project_name": "security-review",
  "budgets": {
    "preparation_calls": 30,
    "target_requests": 200,
    "tokens": 1000000,
    "wall_seconds": 7200
  }
}
```

### 响应

`202 Accepted`：

```json
{
  "ok": true,
  "task_id": 42,
  "status": "running",
  "target": "https://example.test",
  "targets": ["https://example.test", "https://api.example.test"],
  "start_mode": "targets",
  "current_round": 0,
  "max_rounds": 20,
  "report_files": [],
  "links": {
    "status": "/api/v1/missions/42",
    "result": "/api/v1/missions/42/result"
  }
}
```

## 4. 查询状态

```http
GET /api/v1/missions/{task_id}
```

返回 `task_id`、`status`、`current_round`、`max_rounds`、`targets`、`scope`、`report_files`、`result_url` 等。状态值：

- `running`
- `completed`
- `stopped`
- `failed`
- `idle`（历史或尚未启动）

## 5. 获取结果

```http
GET /api/v1/missions/{task_id}/result
```

未完成时返回 `200` 和当前进度；完成后返回结构化结果：

```json
{
  "task_id": 42,
  "status": "completed",
  "targets": ["https://example.test"],
  "report_md": "# 安全测试报告\n...",
  "cves": ["CVE-2024-1234"],
  "assets": [],
  "evidence_events": [],
  "actions": [],
  "findings": [],
  "hypotheses": [],
  "message_count": 12,
  "messages": [],
  "log_tail": "...",
  "report_download_urls": {
    "md": "/api/v1/missions/42/report?format=md",
    "html": "/api/v1/missions/42/report?format=html",
    "txt": "/api/v1/missions/42/report?format=txt",
    "pdf": "/api/v1/missions/42/report?format=pdf"
  }
}
```

`findings` 只包含结构化的候选或已确认项；人类可读报告只展示已确认项。

## 6. 下载报告

```http
GET /api/v1/missions/{task_id}/report?format=md
```

`format`：`md`、`html`、`txt`、`pdf`。报告尚未生成时返回 `404`。

## 7. 插话、继续与停止

### 统一输入

```http
POST /api/v1/missions/{task_id}/input
```

```json
{"content": "补充检查登录后的权限边界", "rounds": 5}
```

- 任务运行中：作为插话，在下一个模型调用检查点读取。
- 任务已停止：以原任务契约续跑，并追加需求。
- `rounds` 可选；仅用于续跑时的测试单元上限。

### 停止

```http
POST /api/v1/missions/{task_id}/stop
```

返回 `{"ok": true, "stopped": true, ...status}`。

## 8. 任务列表与咨询

```http
GET /api/v1/missions?limit=20&status=completed&project_id=1
POST /api/v1/consult/{task_id}
```

请求体：

```json
{"question": "为什么第 3 个测试单元停止？"}
```

## 9. 错误语义

| 状态码 | 含义 |
| --- | --- |
| `400` | 参数、目标、预算或范围无效 |
| `401` | API Key 缺失、无效或已禁用 |
| `403` | 作用域不足或来源 IP 不在白名单 |
| `404` | 任务或报告不存在 |
| `409` | 当前任务状态不允许该操作，例如报告生成中插话 |
| `429` | Key 请求频率超限 |

错误体统一为 `{"detail": "..."}`，不会返回模型原始响应或目标工件全文。

## 10. 调用建议

- CI 中使用短生命周期 Key，只授予所需作用域。
- 长任务使用轮询，不要依赖 `wait_ms` 阻塞流水线。
- 任务完成后保存 `result` JSON，再下载 MD/HTML 作为人类报告。
- 不要根据 `status=stopped` 自动推断“无漏洞”；读取停止原因和覆盖限制。
