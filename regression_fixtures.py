"""Small, offline-only regression fixtures for mission engine comparisons."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from execution_gateway import FakeExecutionGateway, ToolRunResult


@dataclass(frozen=True)
class RegressionFixture:
    name: str
    target: str
    allowed_invocations: tuple[dict[str, Any], ...]
    responses: dict[str, ToolRunResult]
    expected_status: str
    expected_finding_status: str

    def gateway(self) -> FakeExecutionGateway:
        return FakeExecutionGateway(self.responses)

    def run(self) -> dict[str, Any]:
        gateway = self.gateway()
        results = [gateway.run(invocation) for invocation in self.allowed_invocations]
        return {
            "fixture": self.name,
            "target": self.target,
            "statuses": [result.status for result in results],
            "target_requests": gateway.target_requests,
            "adaptation_requests": gateway.adaptation_requests,
            "expected_status": self.expected_status,
            "expected_finding_status": self.expected_finding_status,
            "passed": bool(results) and all(result.status == self.expected_status for result in results),
        }


def _key(invocation: dict[str, Any]) -> str:
    return FakeExecutionGateway.key(invocation)


def load_fixtures() -> list[RegressionFixture]:
    success = {"tool": "http", "url": "/health", "request_kind": "target"}
    negative = {"tool": "sql", "url": "/search?q=fixture", "request_kind": "target"}
    timeout = {"tool": "http", "url": "/slow", "request_kind": "target"}
    blocked = {"tool": "http", "url": "file:///etc/passwd", "request_kind": "target"}
    adapt = {"tool": "fixture-cli", "arg": "--help", "request_kind": "adaptation"}
    return [
        RegressionFixture(
            "http_success", "fixture://web",
            (success,), {_key(success): ToolRunResult("success", stdout="200 OK")},
            "success", "none",
        ),
        RegressionFixture(
            "sql_negative", "fixture://web",
            (negative,), {_key(negative): ToolRunResult("success", stdout="no injection")},
            "success", "negative",
        ),
        RegressionFixture(
            "timeout", "fixture://web",
            (timeout,), {_key(timeout): ToolRunResult("timeout", exit_code=None, timed_out=True)},
            "timeout", "uncertain",
        ),
        RegressionFixture(
            "scope_blocked", "fixture://web",
            (blocked,), {_key(blocked): ToolRunResult("blocked", exit_code=None, stderr="scope")},
            "blocked", "none",
        ),
        RegressionFixture(
            "tool_adaptation", "fixture://tools",
            (adapt,), {_key(adapt): ToolRunResult("success", stdout="fixture-cli 1", request_kind="adaptation")},
            "success", "none",
        ),
    ]
