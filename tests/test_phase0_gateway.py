import unittest

from execution_gateway import FakeExecutionGateway, ToolRunResult
from deterministic_model import DeterministicDecisionModel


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


if __name__ == "__main__":
    unittest.main()
