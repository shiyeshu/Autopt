import tempfile
import unittest
from pathlib import Path

import database
from continuous_runtime import ContinuousRuntime
from execution_gateway import FakeExecutionGateway, LiveExecutionGateway, ToolRunResult


class ContinuousRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="autopt-runtime-")
        self.old_db = database.DB_PATH
        database.DB_PATH = Path(self.tmp.name) / "test.db"
        database.init_db()
        project = database.create_project("runtime")
        self.task_id = database.create_task(project, "runtime", "fixture://target")
        self.invocation = {"tool": "http", "url": "/health", "request_kind": "target"}
        self.gateway = FakeExecutionGateway({
            FakeExecutionGateway.key(self.invocation): ToolRunResult("success", stdout="ok")
        })

    def tearDown(self):
        database.DB_PATH = self.old_db
        self.tmp.cleanup()

    def test_plan_run_commit_creates_linked_evidence(self):
        runtime = ContinuousRuntime(self.task_id, self.gateway)
        action = runtime.plan_action("health check", self.invocation)
        result = runtime.run_tool(action["action_id"])
        self.assertEqual("success", result.status)
        event = database.list_mission_events(self.task_id)[0]
        self.assertEqual(action["action_id"], event["parent_action_id"])
        decision = runtime.commit_decision({"decision": "report", "reason": "verified"}, evidence_ids=[event["event_id"]], action_ids=[action["action_id"]])
        self.assertEqual("decision", decision["kind"])

    def test_scope_and_unknown_evidence_are_rejected(self):
        runtime = ContinuousRuntime(self.task_id, self.gateway, scope_check=lambda inv: inv.get("url", "").startswith("/"))
        with self.assertRaises(PermissionError):
            runtime.plan_action("escape", {"tool": "http", "url": "https://outside"})
        with self.assertRaises(ValueError):
            runtime.commit_decision({"decision": "stop"}, evidence_ids=["evt_missing"])

    def test_live_gateway_adapts_existing_executor_without_bypassing_runtime(self):
        gateway = LiveExecutionGateway(lambda cmd: f"ran:{cmd}")
        result = gateway.run({"cmd": "fixture --help", "request_kind": "adaptation"})
        self.assertEqual("success", result.status)
        self.assertEqual("adaptation", result.request_kind)


if __name__ == "__main__":
    unittest.main()
