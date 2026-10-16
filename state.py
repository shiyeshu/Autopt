# state.py (新建文件)
from typing import TypedDict, Annotated
from langgraph.graph.message import add_messages


class RuntimeState(TypedDict, total=False):
    """Observable runtime fields shared by continuous mode and API status."""
    contract: dict
    main_state: str
    event_cursor: int
    shadow_cursor: int
    active_action: dict | None
    budget_usage: dict
    hypotheses: list[dict]
    findings: list[dict]
    active_locks: list[dict]

class PenTestState(RuntimeState):
    """渗透测试全局状态"""
    # 输入参数
    target: str                    # 目标 IP/URL
    mission_history: str           # 全局战况历史（完整信息，不摘要不截断）
    user_requirements: str         # 用户需求（插话/继续统一持久化，strategist 每轮注入）
    max_debate: int                # 指挥官/副官谏言回炉重试上限
    current_round: int             # 当前轮次（指挥官/副官掌握进度用）
    total_rounds: int              # 总轮次/安全上限（判断收尾时机用）
    actions: list[dict]
    evidence_events: list[dict]

    # 中间结果
    strategy: str                  # Strategist 输出的战术
    deputy_requirement: str        # Deputy 输出的技术需求（一致后的放行指令）
    deputy_verdict: str            # Deputy 校验结论：agree / disagree
    deputy_advice: str             # Deputy 谏言内容（相左时）
    debate_count: int              # 谏言已重试次数（内循环计数）
    operator_command: str          # Operator 输出的结构化指令（JSON：{"action":"cmd"|"script",...}）
    script_request: str            # Operator 请求脚本的需求要点（action=script 时）
    script_engine_result: str      # 脚本引擎节点输出（JSON：{"file_path","run_cmd","usage"} 或 {"error"}）
    execution_result: str          # 执行器执行结果
    inspector_report: str          # Inspector 轮次验证结论（回传指挥官）
    progress_summary: str          # Inspector 单行进度摘要（前端"进度与资产图谱"展示）

    # 最终报告
    final_report: str              # 生成的报告（MD）
    final_html: str                # 生成HTML报告
    report_md_path: str            # 带时间戳的 MD 报告路径（问题3）
    report_html_path: str          # 带时间戳的 HTML 报告路径（问题3）
