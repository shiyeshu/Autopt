"""只读异步影子审查调度基础设施。

本阶段只负责确定性触发、快照和建议生命周期，不自动调用模型、不执行目标动作。
后续 ShadowReviewSession 可消费 ``build_review_batch`` 返回的批次。
"""
from __future__ import annotations

import hashlib
import json
import time
import threading
from datetime import datetime
from dataclasses import dataclass

import database as db


@dataclass(frozen=True)
class ReviewPolicy:
    min_test_events: int = 3
    min_interval_seconds: float = 60.0
    repeat_threshold: int = 2
    max_staleness_events: int = 10
    max_shadow_tokens: int | None = None


def _action_fingerprint(event: dict) -> str:
    payload = event.get("payload") or {}
    if not isinstance(payload, dict):
        payload = {"value": str(payload)}
    # 去掉输出与随机 token；仅用于识别是否重复调用，不作为安全等价证明。
    stable = {
        "tool": payload.get("tool_id") or payload.get("tool_name"),
        "command": payload.get("command", ""),
        "args": payload.get("args", {}),
        "url": payload.get("url", ""),
        "method": payload.get("method", ""),
    }
    raw = json.dumps(stable, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def trigger_reasons(events: list[dict], last_review_at: float | None = None,
                    policy: ReviewPolicy = ReviewPolicy()) -> list[str]:
    """只根据事件判断是否值得启动审查；不调用模型。"""
    tests = [e for e in events if e.get("kind") == "test"]
    reasons: list[str] = []
    if len(tests) >= policy.min_test_events:
        reasons.append("event_interval")
    fingerprints = [_action_fingerprint(e) for e in tests]
    if fingerprints:
        for fp in set(fingerprints):
            if fingerprints.count(fp) >= policy.repeat_threshold:
                reasons.append("repeated_action")
                break
    for event in events:
        payload = event.get("payload") or {}
        if not isinstance(payload, dict):
            continue
        if payload.get("review_trigger") in {
            "important_finding", "finish", "high_impact", "conflict", "user_request",
        }:
            reasons.append(str(payload["review_trigger"]))
    # 保持顺序并去重，方便 UI 展示与测试断言。
    return list(dict.fromkeys(reasons))


def schedule_if_needed(task_id: int, policy: ReviewPolicy = ReviewPolicy(),
                       force: bool = False) -> dict | None:
    """为新事件创建一个 queued review；同一任务只允许一个 queued/running 批次。"""
    if policy.max_shadow_tokens is not None and db.shadow_token_usage(task_id) >= policy.max_shadow_tokens:
        return None
    reviews = db.list_shadow_reviews(task_id, statuses=["queued", "running"], limit=1)
    if reviews:
        return None
    if not force and policy.min_interval_seconds > 0:
        recent = db.list_shadow_reviews(task_id, limit=1)
        if recent:
            stamp = str(recent[0].get("created_at") or "")
            try:
                then = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                now = datetime.now(then.tzinfo) if then.tzinfo else datetime.now()
                if (now - then).total_seconds() < policy.min_interval_seconds:
                    return None
            except (TypeError, ValueError):
                pass
    consumed = db.shadow_review_cursor(task_id)
    events = db.list_mission_events(task_id, after_cursor=consumed, limit=1000)
    if not events:
        return None
    current = events[-1]["cursor"]
    reasons = trigger_reasons(events, policy=policy)
    if not reasons and not force:
        return None
    review = db.create_shadow_review(
        task_id, consumed, current,
        {"reasons": reasons or ["forced"], "event_count": len(events),
         "policy": policy.__dict__},
    )
    return {**review, "events": events}


def mark_review_output(review_id: str, output: dict, shadow_tokens: int | None = None) -> bool:
    """保存结构化审查结果；不在这里授予阻塞权限。"""
    review = db.get_shadow_review(review_id)
    if not review or review["status"] not in {"queued", "running"}:
        return False
    limit = (review.get("trigger") or {}).get("policy", {}).get("max_staleness_events", 10)
    current = db.mission_event_cursor(review["task_id"])
    if current - review["to_cursor"] > limit:
        db.update_shadow_review(review_id, "expired", {"reason": "snapshot_stale", "current_cursor": current}, shadow_tokens)
        return False
    return db.update_shadow_review(review_id, "completed", output, shadow_tokens)


def expire_stale_reviews(task_id: int, current_cursor: int,
                         max_staleness_events: int = 10) -> int:
    """批次快照远落后时标记过期，避免旧意见阻塞新动作。"""
    count = 0
    for review in db.list_shadow_reviews(task_id, statuses=["queued", "running"], limit=1000):
        if int(current_cursor) - int(review.get("to_cursor") or 0) > max_staleness_events:
            if db.update_shadow_review(review["review_id"], "expired", {
                "reason": "snapshot_stale", "current_cursor": current_cursor,
            }):
                count += 1
    return count


def covered_item(item: dict, covered_fingerprints: set[str]) -> bool:
    """标记影子建议是否已被主线覆盖，避免重复自检计入收益。"""
    suggested = item.get("suggested_check") or {}
    raw = json.dumps(suggested, ensure_ascii=False, sort_keys=True, default=str)
    fp = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    item["covered"] = bool(item.get("covered") or fp in covered_fingerprints)
    item["suggestion_fingerprint"] = fp
    return item["covered"]


def apply_shadow_suggestions(task_id: int, review_id: str, items: list[dict]) -> list[dict]:
    """Apply only narrowly valid block requests; other suggestions remain advisory."""
    applied: list[dict] = []
    task = db.get_task(task_id) or {}
    advisory_only = task.get("engine") == "continuous"
    review = db.get_shadow_review(review_id)
    valid_review = bool(review and review["task_id"] == task_id and review["status"] in {"queued", "running", "completed"})
    if valid_review:
        policy = (review.get("trigger") or {}).get("policy", {})
        valid_review = db.mission_event_cursor(task_id) - int(review["to_cursor"]) <= policy.get("max_staleness_events", 10)
    for raw in items:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        item["lock_ids"] = []
        hypothesis_id = item.get("hypothesis_id")
        if hypothesis_id:
            current = next((h for h in db.list_hypotheses(task_id) if h.get("hypothesis_id") == hypothesis_id), None)
            expected_version = item.get("hypothesis_version")
            item["stale_hypothesis"] = (
                not current or type(expected_version) is not int
                or current.get("version", 0) != expected_version
            )
        else:
            item["stale_hypothesis"] = False
        if (not advisory_only and valid_review and not item.get("covered") and item.get("requested_block") is True and item.get("impact") == "high"
                and not item["stale_hypothesis"]
                and isinstance(item.get("evidence_ids"), list)):
            for action_id in item.get("affected_action_ids") or []:
                action = db.get_action(task_id, str(action_id))
                if not action or action.get("status") != "planned":
                    continue
                lock = db.create_decision_lock(task_id, str(action_id), {
                    "review_id": review_id, "evidence_ids": item["evidence_ids"],
                    "claim": item.get("claim", ""), "impact": item.get("impact"),
                }, requested_by="shadow")
                if db.activate_decision_lock(task_id, lock["lock_id"]):
                    item["lock_ids"].append(lock["lock_id"])
        item["requested_block"] = bool(item["lock_ids"])
        applied.append(item)
    return applied


def run_review_async(review: dict, target: str = "", task_contract: dict | None = None,
                     current_hypotheses: list[dict] | None = None,
                     main_decision: dict | None = None, max_chars: int = 24000) -> threading.Thread:
    """启动只读影子模型；模型没有执行工具，结果异步落库。

    该函数只接收事件快照和结构化主线状态，不读取主线隐藏推理。
    """
    review_id = review["review_id"]
    events = review.get("events") or db.list_mission_events(
        int(review["task_id"]), after_cursor=int(review.get("from_cursor") or 0), limit=1000,
    )
    from task_logging import get_ui_path, get_core_path, get_work_dir
    log_context = {"task_id": int(review["task_id"]), "ui_path": get_ui_path(""),
                   "core_path": get_core_path(""), "work_dir": get_work_dir()}

    def worker():
        from task_logging import set_task_context
        from agents import write_ui_log
        set_task_context(**log_context)
        tokens = None
        try:
            if not db.update_shadow_review(review_id, "running"):
                return
            write_ui_log(f"[SHADOW] 审查开始：{review_id}")
            from langchain_core.messages import HumanMessage, SystemMessage
            from agents import create_llm
            max_tokens = (review.get("trigger") or {}).get("policy", {}).get("max_shadow_tokens")
            previous_tokens = db.shadow_token_usage(int(review["task_id"]))
            if max_tokens is not None and previous_tokens >= max_tokens:
                db.update_shadow_review(review_id, "failed", {"reason": "shadow_budget_exhausted"})
                return
            compact = []
            for event in events:
                compact.append({
                    "event_id": event.get("event_id"), "cursor": event.get("cursor"),
                    "kind": event.get("kind"), "summary": event.get("summary", ""),
                    "payload": {
                        k: v for k, v in (event.get("payload") or {}).items()
                        if k not in {"output", "stdout", "stderr", "command"}
                    },
                })
            prompt = {
                "target": target,
                "task_contract": task_contract or {},
                "events": compact,
                "hypotheses": current_hypotheses or [],
                "main_decision": main_decision or {},
            }
            while len(json.dumps(prompt, ensure_ascii=False)) > max_chars and len(compact) > 1:
                compact.pop(0)
            prompt_text = json.dumps(prompt, ensure_ascii=False)
            system = (
                "你是安全测试的异步影子审查 Agent。你没有执行权限，只审查共享测试事件。"
                "寻找主线没有覆盖的高影响盲点、证据冲突、过早收尾和工具问题；"
                "主线已经计划的对照测试必须标记 covered，不要重复建议。"
                "只输出 JSON，不要输出命令，不要把推测写成已确认漏洞："
                '{"items":[{"type":"blind_spot|premature_close|duplicate|evidence_conflict|tool_issue",'
                '"claim":"...","evidence_ids":[],"covered":false,"impact":"low|medium|high",'
                '"hypothesis_id":"","hypothesis_version":0,'
                '"suggested_check":{"kind":"read_evidence|action|none","intent":"..."},'
                '"affected_action_ids":[],"requested_block":false}],"overall":"no_action|queue|block_local_decision"}'
            )
            llm = create_llm("SHADOW", temperature=0.0)
            from agent_manager import agent_manager
            cfg = agent_manager.get_all_agent_configs().get("shadow", {})
            system += "\n" + str(cfg.get("goal", "")) + "\n" + str(cfg.get("backstory", ""))
            response = llm.invoke([
                SystemMessage(content=system),
                HumanMessage(content=prompt_text),
            ])
            usage = getattr(response, "usage_metadata", None) or {}
            tokens = usage.get("total_tokens")
            if tokens is not None:
                tokens = max(0, int(tokens))
                db.record_shadow_tokens(review_id, tokens)
            if max_tokens is not None and tokens is not None and previous_tokens + tokens > max_tokens:
                db.update_shadow_review(review_id, "failed", {
                    "reason": "shadow_budget_exhausted", "shadow_tokens": tokens,
                    "previous_shadow_tokens": previous_tokens, "max_shadow_tokens": max_tokens,
                }, tokens)
                return
            raw = getattr(response, "content", response)
            raw = str(raw or "{}").strip()
            if raw.startswith('```') and raw.endswith('```'):
                raw = raw[3:-3].strip()
                if raw.startswith('json'):
                    raw = raw[4:].strip()
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError("shadow output must be object")
            items = parsed.get("items") if isinstance(parsed.get("items"), list) else []
            covered = set((main_decision or {}).get("covered_fingerprints") or [])
            for item in items:
                if isinstance(item, dict):
                    covered_item(item, covered)
            output = {"review_id": review_id, "snapshot_cursor": review.get("to_cursor"),
                      "items": items, "overall": parsed.get("overall", "no_action")}
            if mark_review_output(review_id, output, shadow_tokens=tokens):
                output["items"] = apply_shadow_suggestions(int(review["task_id"]), review_id, items)
                db.merge_shadow_review_output(review_id, output)
                db.append_mission_event(
                    int(review["task_id"]), "observation", actor="shadow",
                    payload={"review_id": review_id, "status": "completed", "output": output},
                    summary=f"shadow review {review_id} completed",
                )
                write_ui_log(f"[SHADOW] 审查完成：{review_id}，{len(items)} 条建议，结论：{output['overall']}")
                for item in output["items"]:
                    if isinstance(item, dict):
                        write_ui_log("[SHADOW] " + ("已覆盖：" if item.get("covered") else "建议：") + str(item.get("claim", ""))
                                     + "；验证方式：" + str((item.get("suggested_check") or {}).get("intent", "")))
        except Exception as exc:
            db.update_shadow_review(review_id, "failed", {"error": str(exc)[:500]}, tokens)
        finally:
            saved = db.get_shadow_review(review_id) or {}
            if saved.get("status") in {"failed", "expired"}:
                write_ui_log(f"[SHADOW] 审查{'失败' if saved['status'] == 'failed' else '已过期'}：{review_id}，"
                             + str((saved.get("output") or {}).get("reason") or (saved.get("output") or {}).get("error") or "快照已失效"))
            from logbus import logbus
            logbus.broadcast_mission({"task_id": int(review["task_id"]),
                "shadow_reviews": db.list_shadow_reviews(int(review["task_id"]), limit=20)}, task_id=int(review["task_id"]))
            set_task_context()

    thread = threading.Thread(target=worker, daemon=True, name=f"shadow-{review_id}")
    thread.start()
    return thread
