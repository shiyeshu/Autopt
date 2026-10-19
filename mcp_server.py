# mcp_server.py - AutoPT MCP Server（Model Context Protocol 服务）
# ============================================================
# 让 MCP 客户端（Claude Desktop / Cursor / 其他 Agent）以标准协议调用 AutoPT：
#   - 8 个工具：启动任务 / 查状态 / 取结果 / 插话 / 停止 / 任务列表 / CVE 查询 / 任务咨询
#   - 双传输：
#       * stdio（默认）：由 MCP 客户端本地拉起本进程，环境变量提供凭据
#         env: AUTOPT_API_KEY（必填）  AUTOPT_URL（可选，默认 http://127.0.0.1:8080）
#       * streamable HTTP：由 server.py 挂载到 /mcp，鉴权中间件校验 API Key 后放行
#   - 工具内部转发到 AutoPT REST v1 API（同一条鉴权/审计/限流链），
#     任务在 AutoPT 主进程内执行，不在 MCP 客户端进程内。
# ============================================================
import argparse
import asyncio
import contextlib
import contextvars
import json
import os
import time
from typing import Any

import httpx

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

# 请求上下文：HTTP 模式下由 server.py 鉴权中间件注入 (api_key, base_url)；
# stdio 模式下为空，工具回退读取环境变量。
_AUTH_CTX: contextvars.ContextVar = contextvars.ContextVar("autopt_mcp_auth", default=None)

DEFAULT_URL = "http://127.0.0.1:8080"
_TOOL_TIMEOUT = 300  # 秒；覆盖长任务结果等待

mcp = MCPServer(
    name="autopt",
    title="AutoPT",
    version="2.1.5",
    description="AutoPT 智能自动化渗透测试平台（仅限授权目标）。",
    instructions=(
        "通过 MCP 调用 AutoPT 启动渗透测试任务并获取结果。"
        "任务为异步执行：autopt_start_mission 提交后立即返回 task_id，"
        "再用 autopt_mission_status / autopt_mission_result 轮询。"
        "请务必遵守授权边界，只对用户明确授权且已授权的目标执行测试。"
    ),
)


def set_auth_context(request) -> None:
    """HTTP 挂载模式下由鉴权中间件调用：注入 API Key 与访问基址。"""
    base = str(request.base_url).rstrip("/") + "/"
    token = (
        request.headers.get("authorization", "").replace("Bearer ", "").strip()
        or request.query_params.get("token", "")
    )
    _AUTH_CTX.set((token, base))


def _endpoint() -> tuple[str, str]:
    """解析 (api_key, base_url)。优先级：中间件注入 > 环境变量。"""
    injected = _AUTH_CTX.get()
    if injected:
        return injected[0], injected[1]
    key = os.environ.get("AUTOPT_API_KEY", "").strip()
    base = os.environ.get("AUTOPT_URL", DEFAULT_URL).strip().rstrip("/") + "/"
    return key, base


def _call(method: str, path: str, payload: dict | None = None,
          timeout: float = _TOOL_TIMEOUT) -> dict:
    """转发 REST v1 请求；4xx/5xx 抛 ToolError（MCP 工具错误语义）。"""
    key, base = _endpoint()
    if not key:
        raise ToolError(
            "未配置 API Key：stdio 模式请在 MCP 客户端 env 中设置 AUTOPT_API_KEY；"
            "streamable HTTP 模式请携带 Authorization: Bearer <Key>"
        )
    url = base + path.lstrip("/")
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.request(
                method, url,
                headers={"Authorization": f"Bearer {key}"},
                json=payload,
            )
    except Exception as e:
        raise ToolError(f"无法连接 AutoPT（{url}）：{e}")
    try:
        data = resp.json()
    except Exception:
        data = {"raw": resp.text[:500]}
    if resp.status_code >= 400:
        detail = data.get("detail") if isinstance(data, dict) else data
        raise ToolError(f"AutoPT API {resp.status_code}: {detail}")
    return data


def _dump(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


# ============================================================
# MCP 工具
# ============================================================
@mcp.tool(name="autopt_start_mission",
          description="启动一个 AutoPT 渗透测试任务（异步执行，立即返回 task_id）。"
                      "仅限授权范围的安全测试。请用 autopt_mission_status / autopt_mission_result 轮询结果。")
def autopt_start_mission(target: str = '', max_rounds: int = 50, requirement: str = "",
                         scene_id: int | None = None, debate_limit: int = 3,
                         project_name: str = "", start_mode: str = 'targets', targets: list[str] | None = None,
                         engine: str = 'continuous', shadow_review: str = 'off',
                         budgets: dict | None = None) -> str:
    """启动渗透测试任务。

    参数:
        target: 兼容单目标或逐行多个目标；自然语言模式可留空
        targets: 初始目标数组（域名/IP/URL），可代替 target
        start_mode: language=自然语言任务，targets=多目标输入
        max_rounds: 测试单元上限（默认 50，正数最多 200，0 表示 AI 自主结束）
        requirement: 本次测试的用户需求/重点方向
        scene_id: 场景编号（企业自测/SRC/攻防/CTF，可传 null）
        debate_limit: 指挥官/副官谏言回炉重试上限（默认 3）
        project_name: 结果归属项目（不存在自动创建）
        engine: continuous=连续主线（默认），legacy=旧流程兼容
        shadow_review: off=关闭（默认），async=异步影子审查
        budgets: 可选预算字典，字段见 docs/protocol.md
    """
    payload = {
        "target": target,
        "targets": targets,
        "start_mode": start_mode,
        "max_rounds": max_rounds,
        "requirement": requirement,
        "scene_id": scene_id,
        "debate_limit": debate_limit,
        "project_name": project_name,
        "engine": engine,
        "shadow_review": shadow_review,
        "budgets": budgets,
    }
    return _dump(_call("POST", "/api/v1/missions", payload))


@mcp.tool(name="autopt_mission_status",
          description="查询 AutoPT 任务状态（running/completed/stopped/failed、当前轮次、报告文件）。")
def autopt_mission_status(task_id: int) -> str:
    """查询任务状态。

    参数:
        task_id: 任务编号（autopt_start_mission 返回）
    """
    return _dump(_call("GET", f"/api/v1/missions/{task_id}"))


@mcp.tool(name="autopt_mission_result",
          description="获取任务最终结果：报告 MD 全文、资产、轮次记录、日志尾部、CVE 列表。"
                      "未完成时按 wait_seconds（上限 300）内部等待，超时返回当前进度快照（status=running），可再次调用轮询。")
def autopt_mission_result(task_id: int, wait_seconds: int = 60) -> str:
    """获取任务最终结果。

    参数:
        task_id: 任务编号
        wait_seconds: 内部等待秒数（0-300，默认 60）
    """
    wait = max(0, min(int(wait_seconds), 300))
    deadline = time.time() + wait
    while True:
        st = _call("GET", f"/api/v1/missions/{task_id}")
        if st.get("status") not in ("running",) or time.time() >= deadline:
            break
        time.sleep(2)
    return _dump(_call("GET", f"/api/v1/missions/{task_id}/result"))


@mcp.tool(name="autopt_mission_input",
          description="向任务追加用户输入：运行中=插话（追加需求）；已停止=以原任务继续执行。")
def autopt_mission_input(task_id: int, content: str) -> str:
    """追加任务输入。

    参数:
        task_id: 任务编号
        content: 追加的需求/指令内容
    """
    return _dump(_call("POST", f"/api/v1/missions/{task_id}/input", {"content": content}))


@mcp.tool(name="autopt_mission_stop",
          description="请求停止任务（运行中的子进程将被终止）。")
def autopt_mission_stop(task_id: int) -> str:
    """停止任务。

    参数:
        task_id: 任务编号
    """
    return _dump(_call("POST", f"/api/v1/missions/{task_id}/stop"))


@mcp.tool(name="autopt_list_missions",
          description="列出最近任务（含状态与结果链接），用于确认历史任务或选择续跑对象。")
def autopt_list_missions(limit: int = 20) -> str:
    """任务列表。

    参数:
        limit: 返回条数（默认 20，上限 100）
    """
    return _dump(_call("GET", f"/api/v1/missions?limit={int(limit)}"))


@mcp.tool(name="autopt_cve_lookup",
          description="按 CVE 编号查询漏洞情报（CVSS、CWE、描述、神龙漏洞库与阿里云 AVD 链接）。")
def autopt_cve_lookup(cve: str) -> str:
    """查询 CVE 漏洞情报。

    参数:
        cve: CVE 编号，如 CVE-2024-1234
    """
    return _dump(_call("GET", f"/api/v1/cve/{cve.strip().upper()}"))


@mcp.tool(name="autopt_consult",
          description="基于任务完整上下文咨询问题（如漏洞复现步骤、某轮决策原因）。")
def autopt_consult(task_id: int, question: str) -> str:
    """任务咨询。

    参数:
        task_id: 任务编号
        question: 咨询的问题
    """
    return _dump(_call("POST", f"/api/v1/consult/{task_id}", {"question": question}))


# ============================================================
# 入口
# ============================================================
_inner_app = None
_session_manager = None


def streamable_app():
    """返回挂载用 Starlette 应用（只构建一次）。

    server.py 用法：
        app.mount("/mcp", mcp_server.streamable_app())
        并在 FastAPI lifespan 中调用 mcp_server.lifespan()
    客户端 URL 为 http://host:8080/mcp
    """
    global _inner_app, _session_manager
    if _inner_app is None:
        _inner_app = mcp.streamable_http_app(streamable_http_path="/")
        # mcp SDK 的挂载场景要求 session manager 在宿主事件循环中先初始化
        # （见 streamable_http_manager.StreamableHTTPSessionManager.run 的文档）
        _session_manager = mcp._lowlevel_server._session_manager
    return _inner_app


@contextlib.asynccontextmanager
async def lifespan():
    """宿主 FastAPI lifespan 中使用：初始化 MCP session manager 生命周期。

    server.py 的 lifespan 中调用：async with mcp_server.lifespan(): yield
    """
    global _session_manager
    if _session_manager is None:
        yield
        return
    async with _session_manager.run():
        yield


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(prog="mcp_server", description="AutoPT MCP Server")
    parser.add_argument("--transport", choices=["stdio", "http"], default="stdio",
                        help="传输方式：stdio（MCP 客户端本地拉起，默认）/ http（独立进程服务）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8090)
    args = parser.parse_args(argv)

    if args.transport == "http":
        print(f"AutoPT MCP Server (streamable HTTP) http://{args.host}:{args.port}/mcp", flush=True)
        asyncio.run(mcp.run_streamable_http_async(
            host=args.host, port=args.port, streamable_http_path="/mcp"))
    else:
        asyncio.run(mcp.run_stdio_async())


if __name__ == "__main__":
    main()
