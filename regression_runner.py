"""Offline fixture-suite runner and comparable engine metrics."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any, Callable

from regression_fixtures import RegressionFixture, load_fixtures


@dataclass(frozen=True)
class SuiteMetrics:
    engine: str
    fixtures: int
    passed: int
    failed: int
    target_requests: int
    adaptation_requests: int
    timeouts: int
    blocked: int
    negative_findings: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def run_suite(engine: str = "fixture", fixtures: list[RegressionFixture] | None = None,
              runner: Callable[[RegressionFixture], dict[str, Any]] | None = None) -> SuiteMetrics:
    rows = fixtures if fixtures is not None else load_fixtures()
    if engine != "fixture" and runner is None:
        raise ValueError("an engine runner is required; fixture replay is not an engine comparison")
    execute = runner or (lambda fixture: fixture.run())
    reports = [execute(fixture) for fixture in rows]
    return SuiteMetrics(
        engine=str(engine), fixtures=len(reports),
        passed=sum(bool(row.get("passed")) for row in reports),
        failed=sum(not bool(row.get("passed")) for row in reports),
        target_requests=sum(int(row.get("target_requests") or 0) for row in reports),
        adaptation_requests=sum(int(row.get("adaptation_requests") or 0) for row in reports),
        timeouts=sum("timeout" in (row.get("statuses") or []) for row in reports),
        blocked=sum("blocked" in (row.get("statuses") or []) for row in reports),
        negative_findings=sum(row.get("expected_finding_status") == "negative" for row in reports),
    )


def compare_suites(fixtures: list[RegressionFixture] | None = None,
                   runners: dict[str, Callable[[RegressionFixture], dict[str, Any]]] | None = None) -> dict[str, Any]:
    """Run the same fixtures for each engine and return auditable deltas."""
    if not runners:
        raise ValueError("explicit engine runners are required")
    metrics = {name: run_suite(name, fixtures, runner) for name, runner in runners.items()}
    baseline = metrics.get("legacy")
    deltas = {}
    if baseline:
        for name, value in metrics.items():
            deltas[name] = {
                "passed": value.passed - baseline.passed,
                "target_requests": value.target_requests - baseline.target_requests,
                "adaptation_requests": value.adaptation_requests - baseline.adaptation_requests,
                "failed": value.failed - baseline.failed,
            }
    return {"metrics": {name: value.to_dict() for name, value in metrics.items()}, "deltas": deltas}
