# graph.py (新建文件)
from langgraph.graph import StateGraph, END
from state import PenTestState
from agents import (
    strategist_node,
    deputy_node,
    operator_node,
    auditor_node,
    inspector_node,
    html_reporter_node
)

# 创建 Assault Crew Graph
# 架构: 指挥官/副官内循环（谏言回炉）→ operator → auditor → inspector
#   strategist → deputy → (agree → operator | disagree → strategist 回炉, ≤ max_debate)
def create_assault_graph():
    workflow = StateGraph(PenTestState)

    workflow.add_node("strategist", strategist_node)
    workflow.add_node("deputy", deputy_node)
    workflow.add_node("operator", operator_node)
    workflow.add_node("auditor", auditor_node)
    workflow.add_node("inspector", inspector_node)

    workflow.set_entry_point("strategist")
    workflow.add_edge("strategist", "deputy")
    # 副官校验：一致放行，相左且未超限则回炉指挥官（结合谏言重新制定）
    workflow.add_conditional_edges(
        "deputy",
        lambda s: "operator" if s.get("deputy_verdict") != "disagree" or int(s.get("debate_count") or 0) >= int(s.get("max_debate") or 3) else "strategist",
        {"operator": "operator", "strategist": "strategist"},
    )
    workflow.add_edge("operator", "auditor")
    workflow.add_edge("auditor", "inspector")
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
