# AutoPT MCP Server

> 让 Claude Desktop、Cursor 或其他 MCP 客户端通过标准协议提交任务、查询状态、获取结果和咨询。MCP 复用 REST v1 的 API Key、作用域、限流、IP 白名单和审计链。

## 1. 安装与启动

`mcp>=2.0` 已包含在 `requirements.txt`。启动主服务：

```bash
venv\Scripts\python.exe server.py
```

日志出现 `[MCP] MCP Server 已挂载: /mcp` 即表示 HTTP 模式可用。未安装 SDK 时只有 `/mcp` 不可用，其他功能不受影响。

## 2. 两种传输

### stdio

客户端本地拉起 `mcp_server.py`：

```json
{
  "mcpServers": {
    "autopt": {
      "command": "D:/project/autopt/venv/Scripts/python.exe",
      "args": ["D:/project/autopt/mcp_server.py"],
      "env": {
        "AUTOPT_API_KEY": "apt_live_xxx",
        "AUTOPT_URL": "http://127.0.0.1:8080"
      }
    }
  }
}
```

### streamable HTTP

连接 `http://<host>:8080/mcp`，携带：

```http
Authorization: Bearer apt_live_<key>
```

`/mcp` 与 `/api/v1/*` 共用同一把 Key。

## 3. 工具

| 工具 | 关键参数 | 说明 |
| --- | --- | --- |
| `autopt_start_mission` | `target`, `targets`, `start_mode`, `max_rounds`, `requirement`, `scene_id`, `engine`, `shadow_review`, `budgets`, `project_name` | 异步提交任务，立即返回 `task_id` |
| `autopt_mission_status` | `task_id` | 状态、轮次、报告文件和结果链接 |
| `autopt_mission_result` | `task_id`, `wait_seconds` | 结果；未完成时最多等待 300 秒 |
| `autopt_mission_input` | `task_id`, `content` | 运行中插话；停止后继续 |
| `autopt_mission_stop` | `task_id` | 停止任务 |
| `autopt_list_missions` | `limit` | 最近任务列表 |
| `autopt_cve_lookup` | `cve` | CVE 情报 |
| `autopt_consult` | `task_id`, `question` | 基于任务上下文咨询 |

### 启动参数

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `engine` | `continuous` | `continuous` 或 `legacy` |
| `shadow_review` | `off` | `off` 或 `async` |
| `max_rounds` | `50` | 测试单元上限；`0` 表示 AI 自主结束 |
| `start_mode` | `targets` | `targets` 或 `language` |
| `budgets` | `null` | 与 REST v1 相同的预算对象 |

`budgets` 示例：

```json
{
  "preparation_calls": 30,
  "target_requests": 200,
  "tokens": 1000000,
  "wall_seconds": 7200
}
```

## 4. 调用时序

```text
autopt_start_mission
        │
        ▼
   task_id + running
        │
        ├─ autopt_mission_status（轮询）
        ├─ autopt_mission_input（插话/继续）
        ├─ autopt_mission_stop（停止）
        ▼
autopt_mission_result（结果 + 报告链接）
```

`autopt_mission_result` 内部轮询，超时返回当前快照，不视为任务失败。

## 5. 安全

- stdio 模式的 Key 走环境变量，不走命令行参数。
- HTTP 模式携带 Bearer Key，与 REST 共用作用域和限流。
- 任务仍受持久化范围、预算和工具网关约束。
- 所有调用写入审计表，Web 设置页可查。

## 6. 独立进程模式

仅用于调试：

```bash
venv\Scripts\python.exe mcp_server.py --transport http --port 8090
```

生产环境优先使用主进程挂载的 `/mcp`，或 stdio 本地拉起。

## 7. 相关文档

- [任务协议](protocol.md)
- [外部调用 API](external_api.md)
- [架构](architecture.md)
