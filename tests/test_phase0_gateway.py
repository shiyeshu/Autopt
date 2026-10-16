import unittest

from execution_gateway import FakeExecutionGateway, ToolRunResult
from deterministic_model import DeterministicDecisionModel
from regression_fixtures import load_fixtures
from regression_runner import compare_suites, load_runner, run_suite
from contracts import validate_action, validate_tool_result


class Phase0GatewayTests(unittest.TestCase):
    def test_fixture_never_executes_unknown_commands_and_tracks_request_kind(self):
        gateway = FakeExecutionGateway({
            FakeExecutionGateway.key({"tool": "http", "url": "/", "request_kind": "target"}):
                ToolRunResult(status="success", stdout="fixture home", request_kind="target"),
        })
        ok = gateway.run({"tool": "http", "url": "/", "request_kind": "target"})
        missing = gateway.run({"tool": "http", "url": "/admin", "request_kind": "target"})
        adaptation = gateway.run({"tool": "http", "arg": "--help", "request_kind": "adaptation"})
        self.assertEqual("success", ok.status)
        self.assertEqual("unsupported", missing.status)
        self.assertEqual("adaptation", adaptation.request_kind)
        self.assertEqual(2, gateway.target_requests)
        self.assertEqual(1, gateway.adaptation_requests)
        self.assertEqual(3, len(gateway.calls))

    def test_result_digest_is_stable(self):
        one = ToolRunResult(status="success", stdout="same", stderr="")
        two = ToolRunResult(status="success", stdout="same", stderr="")
        self.assertEqual(one.content_sha256, two.content_sha256)

    def test_deterministic_model_replays_sequence_without_network(self):
        model = DeterministicDecisionModel([
            {"decision": "continue", "next_intent": "probe"},
            {"decision": "report", "next_intent": "finish"},
        ])
        self.assertEqual("continue", model.invoke()["decision"])
        self.assertEqual("report", model.invoke()["decision"])
        self.assertEqual("report", model.invoke()["decision"])
        self.assertEqual(3, model.calls)

    def test_fixture_catalog_is_offline_and_preserves_outcome_categories(self):
        fixtures = load_fixtures()
        self.assertGreaterEqual(len(fixtures), 5)
        self.assertEqual({"success", "timeout", "blocked"}, {f.expected_status for f in fixtures})
        self.assertIn("negative", {f.expected_finding_status for f in fixtures})
        for fixture in fixtures:
            gateway = fixture.gateway()
            for invocation in fixture.allowed_invocations:
                result = gateway.run(invocation)
                self.assertEqual(fixture.expected_status, result.status, fixture.name)
                self.assertEqual(1, len(gateway.calls), fixture.name)

    def test_fixture_runner_reports_target_and_adaptation_cost_separately(self):
        reports = [fixture.run() for fixture in load_fixtures()]
        self.assertTrue(all(report["passed"] for report in reports))
        adaptation = next(report for report in reports if report["fixture"] == "tool_adaptation")
        self.assertEqual(0, adaptation["target_requests"])
        self.assertEqual(1, adaptation["adaptation_requests"])

    def test_suite_metrics_are_comparable_between_engine_runs(self):
        metrics = run_suite("fixture")
        self.assertEqual(5, metrics.fixtures)
        self.assertEqual(5, metrics.passed)
        self.assertEqual(0, metrics.failed)
        self.assertEqual(4, metrics.target_requests)
        self.assertEqual(1, metrics.adaptation_requests)
        self.assertEqual(1, metrics.timeouts)
        self.assertEqual(1, metrics.blocked)
        self.assertEqual(1, metrics.expected_negative_fixtures)
        self.assertEqual("fixture", metrics.to_dict()["engine"])

    def test_contract_validation_rejects_malformed_runtime_records(self):
        validate_action({"action_id": "act_1", "status": "planned", "payload": {}})
        validate_tool_result({"status": "success", "exit_code": 0})
        with self.assertRaises(ValueError):
            validate_action({"action_id": "act_2", "status": "finished"})
        with self.assertRaises(ValueError):
            validate_tool_result({"status": "made_up"})

    def test_compare_suites_uses_same_fixture_set_and_reports_deltas(self):
        with self.assertRaises(ValueError):
            compare_suites()
        report = compare_suites(runners={"legacy": lambda f: f.run(), "continuous": lambda f: f.run()})
        self.assertEqual(5, report["metrics"]["legacy"]["fixtures"])
        self.assertEqual(5, report["metrics"]["continuous"]["fixtures"])
        self.assertEqual(0, report["deltas"]["continuous"]["failed"])

    def test_comparison_runner_loader_requires_explicit_callable(self):
        self.assertIs(load_runner("regression_runner:run_suite"), run_suite)
        with self.assertRaises(ValueError):
            load_runner("missing-format")


if __name__ == "__main__":
    unittest.main()
