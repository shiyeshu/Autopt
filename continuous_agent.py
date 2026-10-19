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
        decoder = json.JSONDecoder()
        candidates = []
        for match in __import__("re").finditer(r'\{\s*"decision"\s*:', raw):
            try:
                obj, end = decoder.raw_decode(raw[match.start():])
                candidates.append(validate_main_decision(obj))
            except (ValueError, TypeError):
                continue
        if len(candidates) == 1:
            return candidates[0]
        return {"decision": "continue", "reason": raw, "parse_error": True}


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
    if runtime is not None and getattr(runtime, "contract", None):
        from task_logging import get_scene_hint as scene_hint
        scene = scene_hint(include_completion_protocol=False)
    else:
        scene = get_scene_hint()

    system = (
        "你是 AutoPT 的连续主线安全测试 Agent。你拥有完整的观察、假设、"
        "测试、局部反例验证和转向能力；在一个测试单元内连续工作，不等待固定的"
        "指挥官/副官/执行专家交接。仅在授权范围内测试，所有目标动作必须通过工具。\n"
        + ("使用结构化工具，禁止旧式 action=script/角色交接协议。\n" if runtime is not None and getattr(runtime, "contract", None)
         else f"{get_batch_hint()}\n{get_work_dir_hint()}\n")
        + (scene + "\n" if scene else "")
        + "你可以自行完成 SQL 注入对照、认证状态确认、响应差异复测等局部验证。"
        "不要因为一次异常就把常规反例验证委派给另一个 Agent。\n"
        "若可用 complete_unit 工具，优先通过该工具提交单元结论；否则最终提供以下 JSON 决策（工具调用仍按工具协议执行）："
        '{"decision":"continue|redirect|stop|report",'
        '"hypothesis_updates":[{"id":"...","status":"open|supported|refuted|uncertain|blocked",'
        '"claim":"...","evidence_ids":[],"reason":"..."}],'
        '"next_intent":"...","expected":["..."],"stop_condition":"...",'
        '"findings":[] ,"reason":"...",'
        '"termination":{"kind":"scope_blocked|needs_credentials|target_unavailable","evidence_ids":[],"reason":"..."}}'
    )
    if runtime is not None and getattr(runtime, "contract", None):
        from agent_manager import agent_manager
        main_config = agent_manager.get_all_agent_configs().get("main", {})
        system += "\n" + str(main_config.get("goal", "")) + "\n" + str(main_config.get("backstory", ""))
        import database as db
        reviews = db.list_shadow_reviews(runtime.task_id, statuses=["completed"], limit=3)
        if reviews:
            system += "\n异步审查建议（仅供参考，不是必须执行的指令）：" + json.dumps([
                {"review_id": r["review_id"], "output": r.get("output", {})} for r in reviews
            ], ensure_ascii=False)[:8000]
    current_targets = runtime.contract.get('targets', [target]) if runtime is not None and getattr(runtime, 'contract', None) else [target]
    prompt = (
        f"任务目标: {json.dumps(current_targets, ensure_ascii=False)}\n当前测试单元: {current_round}/{total_rounds if total_rounds else '不限制，AI 自主结束'}\n"
        f"用户需求: {user_requirements or '无额外需求'}\n"
        "=== 近期任务记录 ===\n"
        f"{('沿用当前会话与证据，不重复注入完整历史。' if runtime is not None and runtime.session_messages else history[-8000:]) if history else '（首个测试单元）'}\n"
        "请推进一个有明确预期观察和停止条件的安全测试单元。"
        "若本单元内需要多次请求或脚本，请连续完成；不要输出未经工具执行的事实。"
    )
    execution = execution_tool
    extra = {}
    if runtime is not None:
        if getattr(runtime, "contract", None):
            from mission_tools import build_mission_tools
            from tool_catalog import catalog_index
            from mission_exploration import frontier
            tools = build_mission_tools(runtime)
            exploration = frontier(runtime.task_id, runtime.contract)
            runtime.checkpoint["exploration"] = exploration
            system += (
                "\n任务契约是授权范围与可选限制的唯一依据：" + json.dumps(runtime.contract, ensure_ascii=False)
                + "\n运行时实际累计用量（历史中的额度判断可能已过期，不得虚构耗尽）：" + json.dumps(runtime.usage, ensure_ascii=False)
                + "\n可执行工具短索引（不要重新列目录；参数从 tool_schema 读取）：" + json.dumps([t for t in catalog_index() if t["executable"]], ensure_ascii=False)
                + "\n基于完整已保存响应提取的探索线索（未请求不等于无价值，范围外只记录）：" + json.dumps(exploration, ensure_ascii=False)
                + "\n契约 targets 是全部初始目标，不是只测试第一个；按用户要求逐个覆盖，并沿范围内的域名、子域、业务入口继续探索。scope_roots 内发现的新主机可以直接验证，excluded_hosts 必须排除。"
                + "\n优先用 http_request 完成首次目标请求，不要为首页探测编写脚本。"
                "禁止在测试单元写报告；系统会在测试结束后自动生成报告。"
                "单元结束优先调用 complete_unit 工具提交结构化决策，summary 用中文说明实际观察和下一步；无需再输出 JSON 正文。"
                "执行工具前可简要说明正在验证的假设与预期结果，供用户理解工作过程。"
                "测试单元是调度边界，不是工具调用预算。未设置的累计资源限制为 null，表示不限制；"
                "剩余单元尚未执行时，不得把单元调用批次结束解释为任务额度耗尽。"
                + ("测试单元没有数量上限。根据用户的任务要求、实际观察和剩余覆盖，自主决定何时结束。完成时用 complete_unit 的 report 或 stop 提交具体结束依据；不要虚构额度耗尽，也不要为凑次数重复请求。"
                   if runtime.contract['budgets'].get('test_units') is None else
                   "未达到单元上限时，report/stop 仅是收尾建议，不能以未发现漏洞、静态SPA或价值不足跳过剩余验证。")
                + "静态前端托管不代表没有动态业务：分析主包、懒加载业务模块、Service和请求封装，关联实际路由、接口参数、认证及对象边界。"
                "优先沿证据中的业务线索深入，用具体假设、对照请求和反例说明验证结果，不以反复请求相同页面或枚举无关文件凑单元。"
                "使用 analyze_artifact 的 javascript 模式分析完整脚本，而不是只读前几千字符。"
                "requires_origin_resolution 的 API 路径尚未确认请求基址，应先关联请求封装和服务域名，不能直接拼到静态站点地址下猜测。"
                "业务 API 在 scope_hosts 或 scope_roots 覆盖的域名树内时可直接验证，不受最初单个主机限制；仅对超出两者的第三方域名记录线索并等待用户补充。"
                "只有确实受范围、登录态或目标不可用阻塞时才提供 termination（kind、reason、真实 evidence_ids）；正常推进可省略该字段。"
                "工具失败是平台诊断，不能写成目标漏洞。公开注册/API入口、缺响应头不能直接定为漏洞。"
                "findings 需包含 verification.kind、evidence_ids；未经实际验证的结论必须标 uncertain。"
                "需要复用历史经验、既有测试套路或踩坑记录时，可调用 knowledge_search 检索本地知识库；"
                "知识条目只是参考，不能替代本次任务的工具观察和证据。"
                "单元结束时给出假设、实际观察和剩余覆盖限制；不得自行虚构请求结果或轮数。"
            )
            extra = {"session_messages": runtime.session_messages,
                     "refresh_user_context": runtime.refresh_contract,
                     "before_model_call": runtime.before_model_call,
                     "after_model_call": runtime.record_model_response}
        else:
            from continuous_runtime import runtime_execution_tool
            execution = runtime_execution_tool(runtime)
            tools = [execution, list_custom_tool, file_read_tool, get_skill_content_tool]
    else:
        tools = [execution, list_custom_tool, file_read_tool, get_skill_content_tool]
    try:
        result = execute_agent_logic(
            "MAIN", tools,
            system, prompt, max_steps=max_steps, skill_mode="index",
            user_requirements_snapshot=user_requirements,
            **extra,
        )
    finally:
        if runtime is not None:
            runtime.save_session()
    parsed = _parse_result(result)
    if parsed.get("parse_error") and str(result).startswith(("SYSTEM ERROR:", "SYSTEM:")):
        parsed["decision"] = "stop"
        parsed["runtime_error"] = str(result)[:1000]
    if parsed.get("parse_error"):
        write_ui_log("[MAIN] 本次回复未包含有效结构化决策；正文已保留，下个单元将通过 complete_unit 提交，未据此认定任务完成。")
        if runtime is not None:
            import database as db
            db.append_mission_event(runtime.task_id, "diagnostic", payload={"type": "unstructured_main_output", "text": str(result)}, summary=str(result)[:1000])
    elif runtime is not None:
        import database as db
        invalid_refs = []
        for item in parsed.get("hypothesis_updates", []) + parsed.get("findings", []):
            refs = item.get("evidence_ids", [])
            missing = [ref for ref in refs if not db.get_mission_event(runtime.task_id, ref)]
            if missing:
                invalid_refs.extend(missing)
                item["evidence_ids"] = [ref for ref in refs if ref not in missing]
                item["status"] = "uncertain" if item in parsed.get("findings", []) else "open"
        if invalid_refs:
            db.append_mission_event(runtime.task_id, "diagnostic", summary="模型引用了不存在的证据，相关主张未被确认",
                payload={"invalid_evidence_ids": list(dict.fromkeys(invalid_refs))})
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

