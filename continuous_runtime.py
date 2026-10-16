"""Small runtime enforcing the continuous action protocol."""
from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from typing import Any, Callable

import database as db
from contracts import validate_action, validate_tool_result
from execution_gateway import ExecutionGateway, ToolRunResult


class ContinuousRuntime:
    def __init__(self, task_id: int, gateway: ExecutionGateway,
                 scope_check: Callable[[dict[str, Any]], bool] | None = None,
                 stop_event=None, budget: dict[str, int] | None = None):
        self.task_id = int(task_id)
        self.gateway = gateway
        self.scope_check = scope_check or (lambda invocation: bool(invocation.get("target", True)))
        self.stop_event = stop_event
        self.budget = {"actions": None, "tool_calls": None, "tokens": None,
                       **(budget or {})}
        db.init_mission_runtime(self.task_id, {"budget": self.budget})
        persisted = db.get_mission_runtime(self.task_id)
        self.budget = persisted.get("config", {}).get("budget", self.budget)
        self.usage = dict(persisted.get("usage") or {"actions": 0, "tool_calls": 0, "tokens": 0})
        self.checkpoint = dict(persisted.get("checkpoint") or {})

    def _check_budget(self, key: str):
        limit = self.budget.get(key)
        if limit is not None and int(limit) >= 0 and self.usage.get(key, 0) >= int(limit):
            raise PermissionError(f"budget exhausted: {key}")

    def _reserve_budget(self, key: str, amount: int = 1):
        if not db.reserve_runtime_budget(self.task_id, key, amount):
            raise PermissionError(f"budget exhausted: {key}")
        self.usage[key] = self.usage.get(key, 0) + amount

    def _check_stopped(self):
        if self.stop_event is not None and self.stop_event.is_set():
            raise PermissionError("task has been stopped")

    def plan_action(self, intent: str, invocation: dict[str, Any], *, kind: str = "tool",
                    expected: dict[str, Any] | None = None, impact: str = "low",
                    hypothesis_id: str = "") -> dict:
        self._check_stopped()
        self._check_budget("actions")
        if not isinstance(invocation, dict) or not invocation:
            raise ValueError("structured invocation is required")
        if not self.scope_check(invocation):
            raise PermissionError("invocation is outside task scope")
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
        self.checkpoint = {"decision_event_id": event["event_id"],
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
