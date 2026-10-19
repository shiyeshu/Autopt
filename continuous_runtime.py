"""Small runtime enforcing the continuous action protocol."""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import replace
from typing import Any, Callable

import database as db
from contracts import validate_action, validate_tool_result
from execution_gateway import ExecutionGateway, ToolRunResult
from runtime_limits import BudgetExhausted


class ContinuousRuntime:
    def __init__(self, task_id: int, gateway: ExecutionGateway,
                 scope_check: Callable[[dict[str, Any]], bool] | None = None,
                 stop_event=None, budget: dict[str, int] | None = None, contract: dict | None = None):
        self.task_id = int(task_id)
        self.gateway = gateway
        self.scope_check = scope_check or (lambda invocation: bool(invocation.get("target", True)))
        self.stop_event = stop_event
        self.contract = contract or {}
        self.started_at = time.monotonic()
        self.budget = {"actions": None, "tool_calls": None, "tokens": None,
                       **(budget or {})}
        db.init_mission_runtime(self.task_id, {"budget": self.budget, "work_dir": getattr(gateway, "work_dir", "")})
        persisted = db.get_mission_runtime(self.task_id)
        self.budget = persisted.get("config", {}).get("budget", self.budget)
        self.usage = dict(persisted.get("usage") or {"actions": 0, "tool_calls": 0, "tokens": 0})
        self.checkpoint = dict(persisted.get("checkpoint") or {})
        from langchain_core.messages import messages_from_dict
        self.session_messages = messages_from_dict(self.checkpoint.get("session_messages") or [])

    def _check_budget(self, key: str):
        limit = self.budget.get(key)
        if limit is not None and int(limit) >= 0 and self.usage.get(key, 0) >= int(limit):
            raise BudgetExhausted(key, self.usage.get(key, 0), int(limit))

    def _reserve_budget(self, key: str, amount: int = 1):
        if not db.reserve_runtime_budget(self.task_id, key, amount):
            raise BudgetExhausted(key, self.usage.get(key, 0), int(self.budget.get(key) or 0))
        self.usage[key] = self.usage.get(key, 0) + amount

    def _check_stopped(self):
        self.refresh_contract()
        if self.stop_event is not None and self.stop_event.is_set():
            raise PermissionError("task has been stopped")
        wall_limit = self.contract.get("budgets", {}).get("wall_seconds")
        if wall_limit is not None and time.monotonic() - self.started_at > wall_limit:
            raise BudgetExhausted("wall_seconds", round(time.monotonic() - self.started_at), wall_limit)

    def reserve(self, key: str):
        self._check_stopped()
        self._check_budget(key)
        if key == "model_calls":
            self._check_budget("tokens")
        self._reserve_budget(key)

    def record_model_response(self, response):
        usage = getattr(response, "usage_metadata", None) or {}
        tokens = usage.get("total_tokens")
        if tokens is None:
            self._reserve_budget("unmetered_model_calls")
            return
        tokens = max(0, int(tokens))
        db.record_model_tokens(self.task_id, tokens)
        self.usage["tokens"] = self.usage.get("tokens", 0) + tokens
        db.append_mission_event(self.task_id, "observation", actor="main",
            payload={"type": "model_usage", "model_call": self.usage.get("model_calls", 0),
                     "usage": usage, "cumulative_tokens": self.usage["tokens"]},
            summary=f"MAIN 模型调用计量：本次 {tokens}，累计 {self.usage['tokens']} Token")

    def refresh_contract(self):
        task = db.get_task(self.task_id) or {}
        latest = json.loads(task.get('task_contract_json') or '{}')
        if latest.get('scope_revision', 0) != self.contract.get('scope_revision', 0):
            for key in ('targets', 'scope_hosts', 'scope_roots', 'excluded_hosts', 'scope_expansion', 'allow_subdomains', 'scope_policy', 'scope_revision', 'start_mode'):
                if key in latest:
                    self.contract[key] = latest[key]
            if hasattr(self.gateway, 'contract'):
                self.gateway.contract = self.contract
        return self.contract

    def before_model_call(self):
        self.refresh_contract()
        self.compact_session()
        self.reserve("model_calls")

    @staticmethod
    def estimate_context_tokens(messages):
        # A provider-independent estimate, including tool arguments and call IDs.
        # Include extra UTF-8 bytes so CJK is not priced like ASCII text.
        from langchain_core.messages.utils import count_tokens_approximately
        base = count_tokens_approximately(messages, chars_per_token=2.0)
        text = "".join(str(m.content) + repr(getattr(m, "tool_calls", [])) for m in messages)
        return base + (len(text.encode("utf-8")) - len(text) + 1) // 2

    def context_policy(self):
        def setting(key, default, low, high):
            try:
                value = int(db.get_setting(key, default))
            except (TypeError, ValueError):
                value = default
            return max(low, min(high, value))
        window = setting("MAIN_CONTEXT_WINDOW_TOKENS", 128000, 4096, 4000000)
        trigger_pct = setting("MAIN_CONTEXT_TRIGGER_PCT", 80, 50, 90)
        retain_pct = setting("MAIN_CONTEXT_RETAIN_PCT", 50, 10, trigger_pct - 10)
        return window, window * trigger_pct // 100, window * retain_pct // 100

    def compact_session(self):
        """Archive older groups only near the configured model context window.

        Below the threshold nothing is modified. This is independent of the
        cumulative mission budget; saving a checkpoint never triggers compaction.
        """
        from langchain_core.messages import messages_to_dict, HumanMessage, AIMessage, ToolMessage
        messages = self.session_messages
        window, trigger, retain = self.context_policy()
        before = self.estimate_context_tokens(messages)
        self.checkpoint["context_usage"] = {"estimated_tokens": before, "window_tokens": window,
                                            "trigger_tokens": trigger, "estimated": True}
        if not messages or before < trigger:
            return
        archive_ref = ""
        work = getattr(self.gateway, "work_dir", "")
        if work:
            from pathlib import Path
            import uuid
            archive_ref = "context/session-" + uuid.uuid4().hex + ".json"
            path = Path(work) / archive_ref
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(messages_to_dict(messages), ensure_ascii=False), encoding="utf-8")
        last_human = max((i for i, m in enumerate(messages) if isinstance(m, HumanMessage)), default=0)
        cursor = db.mission_event_cursor(self.task_id)
        evidence = db.list_mission_events(self.task_id, after_cursor=max(0, cursor - 40), kinds=["test"], limit=40)
        state = {"last_decision": {key: str((self.checkpoint.get("decision") or {}).get(key, ""))[:500]
                                   for key in ("decision", "reason", "next_intent")},
                 "hypotheses": [{"id": h["hypothesis_id"], "claim": h["claim"][:200], "status": h["status"]}
                                for h in db.list_hypotheses(self.task_id)[:8]],
                 "evidence": [{"event_id": e["event_id"], "summary": e["summary"][:120]} for e in evidence[-10:]],
                 "context_archive": archive_ref}
        current = [messages[last_human]] if last_human else []
        prefix = [messages[0], HumanMessage(content="已归档任务状态：" + json.dumps(state, ensure_ascii=False)),
                  AIMessage(content="已加载归档状态，后续结论仍须引用实际证据。"), *current]
        # Retain recent complete assistant/tool groups, with their original text.
        groups = []
        for message in messages[last_human + 1:]:
            if isinstance(message, AIMessage) or not groups:
                groups.append([])
            groups[-1].append(message)
        available = max(512, retain - self.estimate_context_tokens(prefix))
        kept, count = [], 0
        for group in reversed(groups):
            size = self.estimate_context_tokens(group)
            if count + size > available:
                if not kept:
                    # An unusually large latest result needs a preview. Ordinary
                    # recent results are never shortened merely to save cost.
                    cap = max(512, available * 2 // max(1, len(group)) - 400)
                    preview = []
                    for message in group:
                        content = str(message.content)
                        if len(content) > cap:
                            if isinstance(message, ToolMessage):
                                try:
                                    value = json.loads(content)
                                except ValueError:
                                    value = None
                                envelope = {key: value[key] for key in ("status", "event_id", "action_id", "artifact", "http_status") if key in value} if isinstance(value, dict) else {}
                                envelope.update({"preview": content[:cap], "context_compacted": True, "context_archive": archive_ref})
                                content = json.dumps(envelope, ensure_ascii=False)
                            else:
                                content = content[:cap] + "\n[完整内容已归档：" + archive_ref + "]"
                            message = message.model_copy(update={"content": content})
                        preview.append(message)
                    if self.estimate_context_tokens(preview) > available:
                        # Huge call arguments cannot be edited without changing
                        # their meaning. Archive the whole group instead.
                        preview = [AIMessage(content="最近调用组已归档，请通过任务证据及会话归档查阅：" + archive_ref)]
                    kept = preview
                break
            kept = group + kept
            count += size
        messages[:] = prefix + kept
        after = self.estimate_context_tokens(messages)
        self.checkpoint["context_compactions"] = int(self.checkpoint.get("context_compactions", 0)) + 1
        self.checkpoint["context_usage"]["estimated_tokens"] = after
        db.append_mission_event(self.task_id, "observation", actor="main",
            payload={"type": "context_compaction", "estimated_before": before, "estimated_after": after,
                     "window_tokens": window, "archive": archive_ref},
            summary=f"上下文接近窗口阈值，已归档早期历史：估算 {before:,} → {after:,} Token")

    def save_session(self):
        from langchain_core.messages import messages_to_dict
        self.checkpoint["session_messages"] = messages_to_dict(self.session_messages)
        db.save_runtime_checkpoint(self.task_id, self.checkpoint)

    def plan_action(self, intent: str, invocation: dict[str, Any], *, kind: str = "tool",
                    expected: dict[str, Any] | None = None, impact: str = "low",
                    hypothesis_id: str = "") -> dict:
        self._check_stopped()
        self._check_budget("actions")
        if not isinstance(invocation, dict) or not invocation:
            raise ValueError("structured invocation is required")
        if not self.scope_check(invocation):
            raise PermissionError("invocation is outside task scope")
        if self.contract and str((invocation.get("options") or {}).get("method", "GET")).upper() not in {"GET", "HEAD", "OPTIONS"}:
            if db.list_actions(self.task_id, statuses=["unknown"], limit=1):
                raise PermissionError("存在结果未知的历史动作，确认其结果前不能执行新的目标写入")
        payload = {"invocation": dict(invocation), "impact": str(impact or "low")}
        fingerprint = hashlib.sha256(json.dumps(invocation, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]
        self._reserve_budget("actions")
        action = db.create_action(self.task_id, intent, payload, kind, expected, fingerprint, hypothesis_id)
        return validate_action(action)

    def run_tool(self, action_id: str, invocation: dict[str, Any] | None = None) -> ToolRunResult:
        self._check_stopped()
        self._check_budget("tool_calls")
        action = db.get_action(self.task_id, action_id)
        if not action or action.get("status") != "planned":
            raise ValueError("action must exist and be planned")
        if db.action_blocked_by_lock(self.task_id, action_id):
            raise PermissionError("action is blocked by an active decision lock")
        planned = (action.get("payload") or {}).get("invocation") or {}
        if invocation is not None and invocation != planned:
            raise ValueError("invocation does not match the planned action")
        actual = planned
        if actual.get("request_kind", "target") == "target":
            self._check_budget("target_requests")
        if not self.scope_check(actual):
            raise PermissionError("invocation is outside task scope")
        self._reserve_budget("tool_calls")
        if not db.update_action(self.task_id, action_id, "running"):
            raise RuntimeError("action could not be leased")
        from task_logging import get_active_action_id, set_active_action
        previous = get_active_action_id()
        set_active_action(action_id)
        try:
            result = self.gateway.run(actual)
            requests = int(result.metadata.get("target_requests", 1 if result.request_kind == "target" else 0))
            if requests:
                self._reserve_budget("target_requests", requests)
            if result.metadata.get("request_measurement") == "network_tool_action" and result.status not in {"unsupported", "blocked", "spawn_error", "cancelled"}:
                self._reserve_budget("network_tool_actions")
            if result.request_kind == "target" and result.status not in {"blocked", "unsupported", "spawn_error", "cancelled"}:
                self._reserve_budget("target_actions")
            tokens = int((result.metadata or {}).get("tokens") or 0)
            if tokens:
                self._reserve_budget("tokens", tokens)
            validate_tool_result({"status": result.status, "exit_code": result.exit_code})
            terminal = "completed" if result.status == "success" else ("cancelled" if result.cancelled or result.status == "cancelled" else "failed")
            event = result.metadata.get("event")
            if not event:
                event = db.append_mission_event(
                    self.task_id, "test", actor="main", parent_action_id=action_id,
                    payload={"tool_id": actual.get("tool") or actual.get("tool_id"),
                         "invocation": actual, "status": result.status,
                         "request_kind": result.request_kind,
                         "exit_code": result.exit_code, "timed_out": result.timed_out,
                         "cancelled": result.cancelled, "content_sha256": result.content_sha256},
                    summary=(result.stdout or result.stderr or result.status)[:1000],
                    content_sha256=result.content_sha256,
                )
            db.update_action(self.task_id, action_id, terminal)
            return replace(result, metadata={**result.metadata, "event": event})
        except Exception:
            db.update_action(self.task_id, action_id, "unknown")
            raise
        finally:
            set_active_action(previous)

    def commit_decision(self, decision: dict[str, Any], *, evidence_ids: list[str] | None = None,
                        action_ids: list[str] | None = None) -> dict:
        if not isinstance(decision, dict) or decision.get("decision") not in {"continue", "redirect", "stop", "report"}:
            raise ValueError("invalid decision")
        evidence_ids = list(evidence_ids or [])
        action_ids = list(action_ids or [])
        for event_id in evidence_ids:
            if not db.get_mission_event(self.task_id, event_id):
                raise ValueError(f"unknown evidence event: {event_id}")
        for action_id in action_ids:
            if not db.get_action(self.task_id, action_id):
                raise ValueError(f"unknown action: {action_id}")
        event = db.append_mission_event(
            self.task_id, "decision", actor="main",
            payload={"decision": decision, "evidence_ids": evidence_ids, "action_ids": action_ids},
            summary=str(decision.get("reason") or decision["decision"])[:1000],
        )
        self.checkpoint = {**self.checkpoint, "decision_event_id": event["event_id"],
                           "action_ids": action_ids, "evidence_ids": evidence_ids,
                           "decision": decision}
        db.save_runtime_checkpoint(self.task_id, self.checkpoint)
        return event


def runtime_execution_tool(runtime: ContinuousRuntime):
    """Return a LangChain tool that cannot execute without an action record."""
    from langchain_core.tools import tool

    @tool
    def execute(cmd: str) -> str:
        """Plan and execute one authorized shell command through the runtime."""
        action = runtime.plan_action(
            "continuous execution", {"tool": "execution_tool", "cmd": cmd, "request_kind": "target"}
        )
        result = runtime.run_tool(action["action_id"])
        return json.dumps({"action_id": action["action_id"], "status": result.status,
                           "event_id": (result.metadata.get("event") or {}).get("event_id"),
                           "exit_code": result.exit_code, "stdout": result.stdout[:6000],
                           "stderr": result.stderr[:2000]}, ensure_ascii=False)

    execute.name = "execution_tool"
    return execute
