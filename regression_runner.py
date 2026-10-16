"""Offline fixture-suite runner and comparable engine metrics."""
from __future__ import annotations

from dataclasses import dataclass, asdict
import argparse
import importlib
import json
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
    expected_negative_fixtures: int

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
        expected_negative_fixtures=sum(row.get("expected_finding_status") == "negative" for row in reports),
    )


def compare_suites(fixtures: list[RegressionFixture] | None = None,
                   runners: dict[str, Callable[[RegressionFixture], dict[str, Any]]] | None = None) -> dict[str, Any]:
    """Run the same fixtures for each engine and return auditable deltas."""
    if not runners:
        raise ValueError("explicit engine runners are required")
    rows = list(fixtures) if fixtures is not None else load_fixtures()
    reports = {name: [runner(fixture) for fixture in rows] for name, runner in runners.items()}
    metrics = {}
    for name, results in reports.items():
        iterator = iter(results)
        metrics[name] = run_suite(name, rows, lambda fixture: next(iterator))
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
    return {"metrics": {name: value.to_dict() for name, value in metrics.items()},
            "deltas": deltas, "reports": reports}


def load_runner(spec: str) -> Callable[[RegressionFixture], dict[str, Any]]:
    """Load an explicitly supplied ``module:function`` fixture runner."""
    module_name, separator, function_name = str(spec or "").partition(":")
    if not separator or not module_name or not function_name:
        raise ValueError("runner must use module:function syntax")
    runner = getattr(importlib.import_module(module_name), function_name, None)
    if not callable(runner):
        raise ValueError(f"runner is not callable: {spec}")
    return runner


def main(argv: list[str] | None = None) -> int:
    """Run built-in offline integration or two explicit module adapters."""
    parser = argparse.ArgumentParser(description="Compare legacy and continuous fixture runners")
    parser.add_argument("--offline", action="store_true", help="use built-in deterministic engine adapters")
    parser.add_argument("--legacy", help="module:function adapter")
    parser.add_argument("--continuous", help="module:function adapter")
    parser.add_argument("--output", help="optional JSON report path")
    args = parser.parse_args(argv)
    if args.offline:
        if args.legacy or args.continuous:
            parser.error("--offline cannot be combined with external adapters")
        args.legacy, args.continuous = "regression_engines:legacy", "regression_engines:continuous"
    elif not args.legacy or not args.continuous:
        parser.error("supply --offline or both --legacy and --continuous")
    report = compare_suites(runners={
        "legacy": load_runner(args.legacy),
        "continuous": load_runner(args.continuous),
    })
    report["mode"] = "deterministic_integration" if args.offline else "external_adapters"
    rendered = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if args.output:
        from pathlib import Path
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(rendered + "\n")
    print(rendered)
    return int(any(metrics["failed"] for metrics in report["metrics"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
