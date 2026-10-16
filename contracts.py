"""Runtime contracts shared by the mission, gateway and shadow review layers."""
from __future__ import annotations

from typing import Any, TypedDict


class ActionRecord(TypedDict, total=False):
    task_id: int
    action_id: str
    hypothesis_id: str
    kind: str
    intent: str
    payload: dict[str, Any]
    status: str
    expected: dict[str, Any]
    fingerprint: str
    retry_of: str


class ToolRunResultContract(TypedDict, total=False):
    status: str
    exit_code: int | None
    stdout: str
    stderr: str
    duration: float
    timed_out: bool
    cancelled: bool
    request_kind: str
    content_sha256: str


class ShadowReviewSuggestion(TypedDict, total=False):
    type: str
    claim: str
    evidence_ids: list[str]
    covered: bool
    impact: str
    suggested_check: dict[str, Any]
    requested_block: bool


ACTION_STATUSES = {"planned", "running", "completed", "failed", "cancelled", "unknown"}
RESULT_STATUSES = {"success", "nonzero", "timeout", "blocked", "cancelled", "spawn_error", "unsupported"}


def validate_main_decision(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or value.get("decision") not in {"continue", "redirect", "stop", "report"}:
        raise ValueError("decision must be continue, redirect, stop or report")
    for key in ("hypothesis_updates", "findings"):
        records = value.get(key, [])
        if not isinstance(records, list):
            raise ValueError(f"{key} must be an array")
        for record in records:
            if not isinstance(record, dict) or not isinstance(record.get("id"), str) or not record["id"]:
                raise ValueError(f"{key} entries require a string id")
            refs = record.get("evidence_ids", [])
            if not isinstance(refs, list) or not all(isinstance(ref, str) for ref in refs):
                raise ValueError("evidence_ids must be an array of strings")
    return value


def validate_action(value: dict[str, Any]) -> ActionRecord:
    if not isinstance(value, dict) or not str(value.get("action_id") or "").strip():
        raise ValueError("action_id is required")
    if value.get("status", "planned") not in ACTION_STATUSES:
        raise ValueError("invalid action status")
    if not isinstance(value.get("payload", {}), dict):
        raise ValueError("action payload must be an object")
    return value  # type: ignore[return-value]


def validate_tool_result(value: dict[str, Any]) -> ToolRunResultContract:
    if not isinstance(value, dict) or value.get("status") not in RESULT_STATUSES:
        raise ValueError("invalid tool result status")
    if value.get("exit_code") is not None and not isinstance(value.get("exit_code"), int):
        raise ValueError("exit_code must be integer or null")
    return value  # type: ignore[return-value]
