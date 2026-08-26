# AutoPT MCP Server（Model Context Protocol 调用）

> 让 MCP 客户端（Claude Desktop / Cursor / 兼容 的 Agent 工具）以标准 MCP 协议调用 AutoPT：启动任务、查状态、取结果、CVE 查询、任务咨询等。底层复用 REST v1（同一套鉴权 / 审计 / 限流 / IP 白名单），任务在 AutoPT 主进程执行。

## 1. 开启方式

MCP 依赖 `mcp>=2.0`（已写入 `requirements.txt`，装好后重启服务即可）：

```bash
venv\Scripts\python.exe -m pip install "mcp>=2.0"
```

启动服务（`start.bat` / `venv\Scripts\python.exe server.py`），启动日志出现
`[MCP] MCP Server 已挂载: /mcp` 即成功。未安装 SDK 时仅 `/mcp` 不可用，其余功能不受影响。

## 2. 两种接入方式

### 方式 A：stdio（本地，推荐给 Claude Desktop / Cursor）

客户端本地拉起 `mcp_server.py` 进程，凭据走环境变量。先在 Web「系统设置 → 外部调用 API」建一个 Key（作用域含 `mission`）。

**Claude Desktop**（`claude_desktop_config.json`）：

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

**Cursor**：Settings → MCP → Add new MCP server，类型 Stdio，命令同上。

### 方式 B：streamable HTTP（远程 / 局域网）

服务端已把 MCP 服务挂载到 `http://<host>:8080/mcp`，直接连该地址并携带 `Authorization: Bearer <Key>` 即可（与 REST v1 同一个 Key）。

```bash
# 用官方 SDK 客户端连
python -c "
import asyncio
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

async def main():
    c = create_mcp_http_client(headers={'Authorization': 'Bearer apt_live_xxx'})
    async with streamable_http_client('http://127.0.0.1:8080/mcp', http_client=c) as s:
        read, write = s
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            print([t.name for t in tools.tools])
asyncio.run(main())
"
```

> 提示：`/mcp` 裸路径会被服务端自动补尾斜杠，两种写法皆可用。

## 3. 工具清单

| 工具 | 参数 | 说明 |
|---|---|---|
| `autopt_start_mission` | `target`（必填）, `max_rounds`(默认50), `requirement`, `scene_id`, `debate_limit`, `project_name` | 启动渗透任务（异步，立即返回 `task_id`） |
| `autopt_mission_status` | `task_id` | 查询状态 `running/completed/stopped/failed` + 当前轮次 + 报告文件 |
| `autopt_mission_result` | `task_id`, `wait_seconds`(默认60,上限300) | 最终结果：报告 MD 全文 + 资产 + 轮次记录 + 日志尾部 + CVE；未完成时内部等待 |
| `autopt_mission_input` | `task_id`, `content` | 运行中=插话 / 已停止=继续 |
| `autopt_mission_stop` | `task_id` | 停止任务 |
| `autopt_list_missions` | `limit`(默认20) | 最近任务列表 |
| `autopt_cve_lookup` | `cve` | CVE 漏洞情报 |
| `autopt_consult` | `task_id`, `question` | 基于任务上下文问答 |

**异步语义**：`start` 立即返回；`result` 默认在服务端等待至多 `wait_seconds` 秒（避免客户端工具超时），超时返回 `status=running` 的进度快照，可再次调用轮询。

## 4. 安全

- `/mcp` 与 `/api/v1/*` 共用同一把 API Key 及网关策略（限流、IP 白名单）。
- stdio 模式下 Key 走环境变量（不进命令行参数，防进程列表泄露）；HTTP 模式走请求头。
- 全部调用写入 `call_logs` 审计表（Web「系统设置 → 外部调用 API → 调用审计日志」可查）。
- 仅限授权目标；MCP 工具同样受作用域与授权边界约束。

## 5. 独立进程模式（调试用，一般不推荐）

```bash
venv\Scripts\python.exe mcp_server.py --transport http --port 8090
# 端点: http://127.0.0.1:8090/mcp
```

生产环境请用方法 A（stdio）或 B（由 server.py 主进程挂载 /mcp），不要另开独立进程。

## 6. 端到端测试脚本

仓库 `data/` 下保留了回归测试脚本（均为只读、不含真实攻击）：

- `mcp_e2e_test.py`：HTTP / stdio / 无鉴权拒绝 / 工具错误语义
- `mcp_lifecycle_test.py`：启动任务 → 轮询 → 取结果 全流程
