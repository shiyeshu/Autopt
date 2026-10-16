import tempfile
import unittest
import threading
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
        import task_logging
        task_logging.set_task_context(task_id=self.task_id)
        def executor(cmd):
            task_logging.record_execution_result(cmd, "nonzero", 2, "out", "invalid option")
            return "执行完成"
        runtime = ContinuousRuntime(self.task_id, LiveExecutionGateway(executor))
        action = runtime.plan_action("help", {"cmd": "fixture --help", "request_kind": "adaptation"})
        result = runtime.run_tool(action["action_id"])
        self.assertEqual("nonzero", result.status)
        self.assertEqual(2, result.exit_code)
        self.assertEqual("adaptation", result.request_kind)
        events = database.list_mission_events(self.task_id)
        self.assertEqual(1, len(events))
        self.assertEqual(action["action_id"], events[0]["parent_action_id"])
        self.assertEqual("failed", database.get_action(self.task_id, action["action_id"])["status"])
        task_logging.set_task_context()

    def test_planned_invocation_cannot_be_replaced(self):
        runtime = ContinuousRuntime(self.task_id, self.gateway)
        action = runtime.plan_action("health", self.invocation)
        with self.assertRaises(ValueError):
            runtime.run_tool(action["action_id"], {"tool": "http", "url": "/other"})
        self.assertEqual([], self.gateway.calls)
        self.assertEqual("planned", database.get_action(self.task_id, action["action_id"])["status"])

    def test_live_gateway_fails_closed_without_executor_contract(self):
        gateway = LiveExecutionGateway(lambda cmd: "执行完成")
        self.assertEqual("spawn_error", gateway.run({"cmd": "fixture"}).status)

    def test_stop_after_plan_prevents_gateway_call(self):
        stop = threading.Event()
        runtime = ContinuousRuntime(self.task_id, self.gateway, stop_event=stop)
        action = runtime.plan_action("health", self.invocation)
        stop.set()
        with self.assertRaises(PermissionError):
            runtime.run_tool(action["action_id"])
        with self.assertRaises(PermissionError):
            runtime.plan_action("health again", self.invocation)
        self.assertEqual([], self.gateway.calls)

    def test_budget_stops_new_actions_and_counts_tool_calls(self):
        runtime = ContinuousRuntime(self.task_id, self.gateway, budget={"actions": 1, "tool_calls": 1})
        action = runtime.plan_action("health", self.invocation)
        runtime.run_tool(action["action_id"])
        self.assertEqual(1, runtime.usage["actions"])
        self.assertEqual(1, runtime.usage["tool_calls"])
        with self.assertRaises(PermissionError):
            runtime.plan_action("second", self.invocation)
        persisted = database.get_mission_runtime(self.task_id)
        self.assertEqual(1, persisted["usage"]["actions"])
        self.assertEqual(1, persisted["usage"]["tool_calls"])

    def test_checkpoint_and_unknown_action_reconcile_require_linked_event(self):
        runtime = ContinuousRuntime(self.task_id, self.gateway)
        action = runtime.plan_action("health", self.invocation)
        database.update_action(self.task_id, action["action_id"], "running")
        database.update_action(self.task_id, action["action_id"], "unknown")
        event = database.append_mission_event(self.task_id, "test", actor="main",
                                               parent_action_id=action["action_id"], payload={"status": "success"})
        self.assertTrue(database.reconcile_unknown_action(self.task_id, action["action_id"], "completed", event["event_id"]))
        self.assertEqual("completed", database.get_action(self.task_id, action["action_id"])["status"])

    def test_two_tasks_keep_actions_events_and_budgets_isolated(self):
        project = database.create_project("runtime-2")
        other_task = database.create_task(project, "other", "fixture://other")
        first = ContinuousRuntime(self.task_id, self.gateway, budget={"actions": 1, "tool_calls": 1})
        other_invocation = {"tool": "http", "url": "/other", "request_kind": "target"}
        other_gateway = FakeExecutionGateway({
            FakeExecutionGateway.key(other_invocation): ToolRunResult("success", stdout="other")
        })
        second = ContinuousRuntime(other_task, other_gateway, budget={"actions": 1, "tool_calls": 1})
        first_action = first.plan_action("first", self.invocation)
        second_action = second.plan_action("second", other_invocation)
        first.run_tool(first_action["action_id"])
        second.run_tool(second_action["action_id"])
        self.assertEqual(self.task_id, database.list_mission_events(self.task_id)[0]["task_id"])
        self.assertEqual(other_task, database.list_mission_events(other_task)[0]["task_id"])
        self.assertEqual(1, database.get_mission_runtime(self.task_id)["usage"]["tool_calls"])
        self.assertEqual(1, database.get_mission_runtime(other_task)["usage"]["tool_calls"])

    def test_report_context_has_structured_evidence_sources(self):
        runtime = ContinuousRuntime(self.task_id, self.gateway)
        action = runtime.plan_action("health", self.invocation)
        result = runtime.run_tool(action["action_id"])
        event = result.metadata["event"]
        database.upsert_finding(self.task_id, "finding_1", "fixture finding", "uncertain", "medium", [event["event_id"]])
        self.assertEqual(action["action_id"], database.list_actions(self.task_id)[0]["action_id"])
        self.assertEqual(event["event_id"], database.list_findings(self.task_id)[0]["evidence_ids"][0])

    def test_agent_entry_runs_wrapped_tool_and_commits_decision(self):
        import importlib.util
        if importlib.util.find_spec("langchain_core") is None:
            self.skipTest("LangChain integration requires project venv")
        import json
        import sys
        import types
        from unittest.mock import patch
        from continuous_agent import run_main_unit
        agents = types.ModuleType("agents")
        for name in ("get_batch_hint", "get_scene_hint", "get_work_dir_hint", "get_role_display_name"):
            setattr(agents, name, lambda *args: "fixture")
        agents.write_ui_log = lambda *args: None
        custom = types.ModuleType("tools.custom_tools")
        custom.execution_tool = None
        custom.list_custom_tool = None
        system = types.ModuleType("tools.system_tools")
        system.file_read_tool = None
        system.get_skill_content_tool = None
        def executor(cmd):
            import task_logging
            task_logging.record_execution_result(cmd, "success", 0, "fixture response")
            return "fixture response"
        def model_loop(role, tools, *args, **kwargs):
            output = json.loads(tools[0].invoke({"cmd": "fixture --probe"}))
            self.assertEqual("success", output["status"])
            return json.dumps({"decision": "report", "findings": [
                {"id": "finding_fixture", "evidence_ids": [output["event_id"]]}
            ]})
        agents.execute_agent_logic = model_loop
        import task_logging
        task_logging.set_task_context(task_id=self.task_id)
        self.addCleanup(task_logging.set_task_context)
        runtime = ContinuousRuntime(self.task_id, LiveExecutionGateway(executor))
        with patch.dict(sys.modules, {"agents": agents, "tools.custom_tools": custom, "tools.system_tools": system}):
            result = run_main_unit("fixture://target", "", "", 1, 1, runtime=runtime)
        self.assertEqual("report", result["main_decision"]["decision"])
        events = database.list_mission_events(self.task_id)
        self.assertEqual(["test", "decision"], [event["kind"] for event in events])
        self.assertEqual([events[0]["event_id"]], events[1]["payload"]["evidence_ids"])


if __name__ == "__main__":
    unittest.main()
