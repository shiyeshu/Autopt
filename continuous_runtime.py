"""Small runtime enforcing the continuous action protocol."""
from __future__ import annotations

import hashlib
import json
from typing import Any, Callable

import database as db
from contracts import validate_action, validate_tool_result
from execution_gateway import ExecutionGateway, ToolRunResult


class ContinuousRuntime:
    def __init__(self, task_id: int, gateway: ExecutionGateway,
                 scope_check: Callable[[dict[str, Any]], bool] | None = None):
        self.task_id = int(task_id)
        self.gateway = gateway
        self.scope_check = scope_check or (lambda invocation: bool(invocation.get("target", True)))

    def plan_action(self, intent: str, invocation: dict[str, Any], *, kind: str = "tool",
                    expected: dict[str, Any] | None = None, impact: str = "low",
                    hypothesis_id: str = "") -> dict:
        if not isinstance(invocation, dict) or not invocation:
            raise ValueError("structured invocation is required")
        if not self.scope_check(invocation):
            raise PermissionError("invocation is outside task scope")
        payload = {"invocation": dict(invocation), "impact": str(impact or "low")}
        fingerprint = hashlib.sha256(json.dumps(invocation, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]
        action = db.create_action(self.task_id, intent, payload, kind, expected, fingerprint, hypothesis_id)
        return validate_action(action)

    def run_tool(self, action_id: str, invocation: dict[str, Any] | None = None) -> ToolRunResult:
        action = db.get_action(self.task_id, action_id)
        if not action or action.get("status") != "planned":
            raise ValueError("action must exist and be planned")
        if db.action_blocked_by_lock(self.task_id, action_id):
            raise PermissionError("action is blocked by an active decision lock")
        actual = invocation or (action.get("payload") or {}).get("invocation") or {}
        if not self.scope_check(actual):
            raise PermissionError("invocation is outside task scope")
        if not db.update_action(self.task_id, action_id, "running"):
            raise RuntimeError("action could not be leased")
        try:
            result = self.gateway.run(actual)
            validate_tool_result({"status": result.status, "exit_code": result.exit_code})
            terminal = "completed" if result.status in {"success", "nonzero", "timeout", "blocked", "cancelled", "unsupported"} else "failed"
            db.update_action(self.task_id, action_id, terminal)
            db.append_mission_event(
                self.task_id, "test", actor="main", parent_action_id=action_id,
                payload={"tool_id": actual.get("tool") or actual.get("tool_id"),
                         "invocation": actual, "status": result.status,
                         "exit_code": result.exit_code, "timed_out": result.timed_out,
                         "cancelled": result.cancelled, "content_sha256": result.content_sha256},
                summary=(result.stdout or result.stderr or result.status)[:1000],
                content_sha256=result.content_sha256,
            )
            return result
        except Exception:
            db.update_action(self.task_id, action_id, "failed")
            raise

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
        return db.append_mission_event(
            self.task_id, "decision", actor="main",
            payload={"decision": decision, "evidence_ids": evidence_ids, "action_ids": action_ids},
            summary=str(decision.get("reason") or decision["decision"])[:1000],
        )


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
        return result.stdout or result.stderr or result.status

    execute.name = "execution_tool"
    return execute
