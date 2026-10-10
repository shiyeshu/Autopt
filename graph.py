# graph.py (新建文件)
import json
from langgraph.graph import StateGraph, END
from state import PenTestState
from agents import (
    strategist_node,
    deputy_node,
    operator_node,
    script_engine_node,
    executor_node,
    inspector_node,
    html_reporter_node
)


def _route_after_operator(state: dict) -> str:
    """Operator 输出结构化 JSON（action=cmd/script）：action=script 时路由到脚本引擎节点。"""
    raw = state.get("operator_command") or ""
    if isinstance(raw, dict):
        return "script_engine" if str(raw.get("action") or "").lower() == "script" else "executor"
    text = str(raw)
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return "script_engine" if str(obj.get("action") or "").lower() == "script" else "executor"
    except Exception:
        pass
    if '"action": "script"' in text or '"action":"script"' in text:
        return "script_engine"
    return "executor"


# 创建 Assault Crew Graph
# 架构: 指挥官/副官内循环（谏言回炉）→ operator → (action=script ? 脚本引擎节点) → executor → inspector
#   strategist → deputy → (agree → operator | disagree → strategist 回炉, ≤ max_debate)
#   operator → script_engine（需要脚本时）→ executor；直接命令则 operator → executor
def create_assault_graph():
    workflow = StateGraph(PenTestState)

    workflow.add_node("strategist", strategist_node)
    workflow.add_node("deputy", deputy_node)
    workflow.add_node("operator", operator_node)
    workflow.add_node("script_engine", script_engine_node)
    workflow.add_node("executor", executor_node)
    workflow.add_node("inspector", inspector_node)

    workflow.set_entry_point("strategist")
    workflow.add_edge("strategist", "deputy")
    # 副官校验：一致放行，相左且未超限则回炉指挥官（结合谏言重新制定）
    workflow.add_conditional_edges(
        "deputy",
        lambda s: "operator" if s.get("deputy_verdict") != "disagree" or int(s.get("debate_count") or 0) >= int(s.get("max_debate") or 3) else "strategist",
        {"operator": "operator", "strategist": "strategist"},
    )
    # Operator 结构化输出路由：action=script → 脚本引擎节点；否则 → executor
    workflow.add_conditional_edges(
        "operator",
        _route_after_operator,
        {"executor": "executor", "script_engine": "script_engine"},
    )
    workflow.add_edge("script_engine", "executor")
    workflow.add_edge("executor", "inspector")
    workflow.add_edge("inspector", END)

    return workflow.compile()


# 创建 Reporting Crew Graph
# 架构: 唯一报告节点 html_reporter（读完整上下文 + 用户需求，同时生成 MD + HTML）
def create_reporting_graph():
    workflow = StateGraph(PenTestState)

    workflow.add_node("html_reporter", html_reporter_node)

    workflow.set_entry_point("html_reporter")
    workflow.add_edge("html_reporter", END)

    return workflow.compile()