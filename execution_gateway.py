"""Deterministic execution boundary used by regression fixtures.

Production tools can be wrapped by the same result contract later; the fake
gateway deliberately never invokes a shell or network client.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
from typing import Any, Callable

from contracts import validate_tool_result


@dataclass(frozen=True)
class ToolRunResult:
    status: str
    exit_code: int | None = 0
    stdout: str = ""
    stderr: str = ""
    duration: float = 0.0
    timed_out: bool = False
    cancelled: bool = False
    request_kind: str = "target"
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def content_sha256(self) -> str:
        return sha256((self.stdout + "\n" + self.stderr).encode("utf-8")).hexdigest()


class ExecutionGateway:
    """Small interface separating a test action from its execution backend."""

    def run(self, invocation: dict[str, Any]) -> ToolRunResult:  # pragma: no cover - interface
        raise NotImplementedError


class FakeExecutionGateway(ExecutionGateway):
    """Exact-match fixture gateway; unknown invocations fail closed."""

    def __init__(self, responses: dict[str, ToolRunResult] | None = None,
                 handler: Callable[[dict[str, Any]], ToolRunResult] | None = None):
        self.responses = dict(responses or {})
        self.handler = handler
        self.calls: list[dict[str, Any]] = []

    @staticmethod
    def key(invocation: dict[str, Any]) -> str:
        import json
        return json.dumps(invocation, ensure_ascii=False, sort_keys=True, default=str)

    def run(self, invocation: dict[str, Any]) -> ToolRunResult:
        request = dict(invocation or {})
        self.calls.append(request)
        if self.handler:
            result = self.handler(request)
        else:
            result = self.responses.get(self.key(request))
        if result is None:
            return ToolRunResult(
                status="unsupported", exit_code=None,
                stderr="fixture invocation not defined", request_kind="adaptation",
            )
        validate_tool_result({
            "status": result.status, "exit_code": result.exit_code,
        })
        return result

    @property
    def target_requests(self) -> int:
        return sum(1 for c in self.calls if c.get("request_kind", "target") == "target")

    @property
    def adaptation_requests(self) -> int:
        return sum(1 for c in self.calls if c.get("request_kind") == "adaptation")
