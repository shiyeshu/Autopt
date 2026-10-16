"""Continuous 主线 Agent。

这是 legacy strategist/deputy/operator 链的可切换替代，不在这里实现影子审查。
一个测试单元内保留同一模型会话的工具调用上下文；runtime 只在单元边界
恢复、追加用户输入和触发后续调度。
"""
from __future__ import annotations

import json
from typing import Any
from contracts import validate_main_decision


def _parse_result(text: str) -> dict:
    raw = str(text or "").strip()
    try:
        obj = json.loads(raw)
        return validate_main_decision(obj)
    except Exception:
        # 兼容模型偶尔包裹 JSON 代码块；不再从解释文本中猜命令。
        if "```" in raw:
            for block in raw.split("```")[1::2]:
                candidate = block.strip()
                if candidate.lower().startswith("json"):
                    candidate = candidate[4:].strip()
                try:
                    obj = json.loads(candidate)
                    if isinstance(obj, dict):
                        return validate_main_decision(obj)
                except Exception:
                    continue
        return {"decision": "continue", "reason": raw[:2000], "parse_error": True}


def run_main_unit(target: str, user_requirements: str, history: str,
                  current_round: int, total_rounds: int,
                  max_steps: int = 12, runtime=None) -> dict:
    """执行一个连续测试单元，返回与 legacy 报告阶段兼容的 state 片段。"""
    # 延迟导入，避免 agents -> continuous_agent 循环导入。
    from agents import (
        execute_agent_logic, get_batch_hint, get_scene_hint, get_work_dir_hint,
        get_role_display_name, write_ui_log,
    )
    from tools.custom_tools import execution_tool, list_custom_tool
    from tools.system_tools import file_read_tool, get_skill_content_tool

    system = (
        "你是 AutoPT 的连续主线安全测试 Agent。你拥有完整的观察、假设、"
        "测试、局部反例验证和转向能力；在一个测试单元内连续工作，不等待固定的"
        "指挥官/副官/执行专家交接。仅在授权范围内测试，所有目标动作必须通过工具。\n"
        f"{get_batch_hint()}\n{get_work_dir_hint()}\n"
        + (get_scene_hint() + "\n" if get_scene_hint() else "")
        + "你可以自行完成 SQL 注入对照、认证状态确认、响应差异复测等局部验证。"
        "不要因为一次异常就把常规反例验证委派给另一个 Agent。\n"
        "最终必须输出一行 JSON（工具调用仍按工具协议执行）："
        '{"decision":"continue|redirect|stop|report",'
        '"hypothesis_updates":[{"id":"...","status":"open|supported|refuted|uncertain|blocked",'
        '"claim":"...","evidence_ids":[],"reason":"..."}],'
        '"next_intent":"...","expected":["..."],"stop_condition":"...",'
        '"findings":[] ,"reason":"..."}'
    )
    prompt = (
        f"目标: {target}\n当前测试单元: {current_round}/{total_rounds}\n"
        f"用户需求: {user_requirements or '无额外需求'}\n"
        "=== 近期任务记录 ===\n"
        f"{history[-24000:] if history else '（首个测试单元）'}\n"
        "请推进一个有明确预期观察和停止条件的安全测试单元。"
        "若本单元内需要多次请求或脚本，请连续完成；不要输出未经工具执行的事实。"
    )
    execution = execution_tool
    if runtime is not None:
        from continuous_runtime import runtime_execution_tool
        execution = runtime_execution_tool(runtime)
    result = execute_agent_logic(
        "MAIN", [execution, list_custom_tool, file_read_tool, get_skill_content_tool],
        system, prompt, max_steps=max_steps, skill_mode="index",
    )
    parsed = _parse_result(result)
    if parsed.get("parse_error"):
        write_ui_log(f"[MAIN] ⚠️ 连续主线输出未通过 JSON 校验，已保留为观察文本")
    elif runtime is not None:
        evidence_ids = list(dict.fromkeys(
            ref for item in parsed.get("hypothesis_updates", []) + parsed.get("findings", [])
            for ref in item.get("evidence_ids", [])
        ))
        runtime.commit_decision(parsed, evidence_ids=evidence_ids)
    return {
        "strategy": parsed.get("reason") or str(result or ""),
        "operator_command": "",
        "deputy_requirement": parsed.get("next_intent") or "",
        "execution_result": "由主线工具调用产生，详见 EvidenceEvent",
        "inspector_report": json.dumps(parsed, ensure_ascii=False),
        "progress_summary": str(parsed.get("next_intent") or parsed.get("decision") or "")[:80],
        "main_decision": parsed,
        "raw_main_output": str(result or ""),
    }

